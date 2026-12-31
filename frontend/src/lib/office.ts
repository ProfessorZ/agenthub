import type { Activity, Agent, AgentSession, LastResult, Project, Question, Task } from "../api";
import { previewLine, timeAgo } from "./format";

/** How long a visiting agent that left keeps its (empty) desk; members keep theirs for good. */
const DESK_KEPT_MS = 24 * 60 * 60_000;

/** A busy session reports every finished tool call, but one call can take minutes. */
const BUSY_BUT_SILENT_MS = 10 * 60_000;

/** After this long with nothing to do, an agent nods off on the sofa. */
const NAP_AFTER_MS = 10 * 60_000;

/**
 * What an agent is doing, as far as the board can tell.
 *
 * - `working`: holds a task and is in touch, or its session is busy.
 * - `quiet`: should be working, but rests or has not been in touch for a while.
 * - `waiting`: needs the owner, for a question or a prompt in its own window.
 * - `idle`: in touch, with nothing on its plate.
 * - `away`: out of touch, with nothing on its plate.
 */
export type AgentState = "working" | "quiet" | "waiting" | "idle" | "away";

/** One agent as the office draws it. */
export interface OfficeAgent {
  id: string;
  /** What its nameplate says: a member goes by its role in its own project's office. */
  name: string;
  kind: Agent["kind"];
  /** Has a permanent desk in this office. In another project's office a member is a visitor. */
  member: boolean;
  /** For a subagent that is only here for one assignment: the agent it works for. */
  helperOf: string | null;
  /** Everyone of the same crew wears the same shirt: a folder, or else a kind of agent. */
  crew: string;
  /** What it is for, in its own words; may be empty. */
  purpose: string;
  lastResult: LastResult | null;
  state: AgentState;
  /** Has a question open for the owner, whatever else it is doing. */
  asking: boolean;
  /** Shows a prompt in its own window. The board can point at it, not answer it. */
  prompting: boolean;
  /** What it used its last tool for, while its session is busy. */
  activity: Activity | null;
  /** Folder of its open session, if its hooks report one. */
  folder: string | null;
  /** The task to open for this agent, if there is one. */
  taskId: number | null;
  /** Null when the task belongs to a project that is not on screen. */
  taskTitle: string | null;
  /** Tasks held besides `taskId`. */
  moreTasks: number;
  /** When it first came in. */
  since: string;
  lastSeenAt: string;
}

interface OfficeInput {
  agents: readonly Agent[];
  /** Open tasks of the project on screen, or of every project. */
  tasks: readonly Task[];
  /** Open questions across all projects, so an agent's state never depends on the filter. */
  questions: readonly Question[];
  /** The project on screen, or null for all of them. */
  project: Pick<Project, "id" | "folders"> | null;
  now: Date;
}

/** What a session reports, unless it rests; then its tasks and questions decide. */
const reportedState = (
  { state, last_event_at }: Pick<AgentSession, "state" | "last_event_at">,
  now: Date,
): AgentState | null => {
  if (state === "needs_you") return "waiting";
  if (state === "idle") return null;
  const silent = now.getTime() - new Date(last_event_at).getTime();
  return silent < BUSY_BUT_SILENT_MS ? "working" : "quiet";
};

const stateOf = (agent: Agent, asking: boolean, now: Date): AgentState => {
  const { session } = agent;
  const holds = agent.current_task_ids.length > 0;
  const reported = session ? reportedState(session, now) : null;
  if (reported !== null) return reported;
  // A session that rests keeps its claim, and with it the task from others.
  if (holds) return agent.online && !session ? "working" : "quiet";
  // Shown even if the agent has left: the question still needs the owner.
  if (asking) return "waiting";
  return agent.online ? "idle" : "away";
};

/** Drop the folder from a member's name: "shop/qa-tester" fills the role "qa-tester". */
const roleOf = (id: string): string => id.slice(id.indexOf("/") + 1);

/** Seat the helpers of an agent, who have nothing on the board themselves. */
const helpersOf = (agent: Agent, now: Date): OfficeAgent[] =>
  (agent.session?.helpers ?? []).map((helper) => ({
    id: helper.id,
    name: helper.role,
    kind: agent.kind,
    member: false,
    helperOf: agent.id,
    crew: agent.session?.folder ?? agent.kind,
    purpose: "",
    lastResult: null,
    state: reportedState(helper, now) ?? "idle",
    asking: false,
    prompting: helper.state === "needs_you",
    activity: helper.activity,
    folder: agent.session?.folder ?? null,
    taskId: null,
    taskTitle: null,
    moreTasks: 0,
    since: helper.started_at,
    lastSeenAt: helper.last_event_at,
  }));

/**
 * Work out who is in the office and what each of them is doing.
 *
 * The result is ordered by when agents first joined, because the server lists
 * them by latest activity and desks must not reshuffle on every refresh. In a
 * project's office its own team comes first, so that visitors who come and go
 * never move a member's desk. Helpers come last, since they stay the shortest.
 *
 * @param input - What the board has loaded, and the project on screen.
 * @returns Agents with a desk in this office, in desk order.
 */
export const staffOffice = ({ agents, tasks, questions, project, now }: OfficeInput): OfficeAgent[] => {
  const taskById = new Map(tasks.map((task) => [task.id, task]));

  const isOurs = (folder: string | null | undefined): boolean =>
    typeof folder === "string" && project !== null && project.folders.includes(folder.toLowerCase());

  // Without a project on screen nobody is on home ground, and everyone is listed alike.
  const isHome = (agent: Agent): boolean => isOurs(agent.team);

  const belongs = (agent: Agent): boolean =>
    project === null ||
    isHome(agent) ||
    agent.current_project_id === project.id ||
    agent.current_task_ids.some((id) => taskById.get(id)?.project_id === project.id) ||
    questions.some((question) => question.asked_by === agent.id && question.project_id === project.id) ||
    // A session need not have told the board its project; its folder is a fair guess.
    isOurs(agent.session?.folder);

  const present = agents.filter((agent) => agent.kind !== "human" && belongs(agent));
  const staff = present
    .sort(
      (a, b) =>
        Number(isHome(b)) - Number(isHome(a)) ||
        a.first_seen_at.localeCompare(b.first_seen_at) ||
        a.id.localeCompare(b.id),
    )
    .map((agent): OfficeAgent => {
      const asked = questions.filter((question) => question.asked_by === agent.id);
      const question = asked.find((each) => each.blocking) ?? asked[0];
      const held = agent.current_task_ids;
      const heldHere = held.find((id) => taskById.has(id)) ?? held[0];
      const taskId = heldHere ?? question?.task_id ?? null;
      return {
        id: agent.id,
        // A namesake from another team keeps its full name, or two desks would read the same.
        name: isHome(agent) ? roleOf(agent.id) : agent.id,
        kind: agent.kind,
        member: project === null ? Boolean(agent.team) : isHome(agent),
        helperOf: null,
        crew: agent.team ?? agent.session?.folder ?? agent.kind,
        purpose: agent.description,
        lastResult: agent.last_result ?? null,
        state: stateOf(agent, question !== undefined, now),
        asking: question !== undefined,
        prompting: agent.session?.state === "needs_you",
        activity: agent.session?.activity ?? null,
        folder: agent.session?.folder ?? null,
        taskId,
        taskTitle: taskId === null ? null : (taskById.get(taskId)?.title ?? null),
        moreTasks: Math.max(0, held.length - 1),
        since: agent.first_seen_at,
        lastSeenAt: agent.last_seen_at,
      };
    })
    .filter(
      ({ member, state, lastSeenAt }) =>
        member || state !== "away" || now.getTime() - new Date(lastSeenAt).getTime() < DESK_KEPT_MS,
    );
  const helpers = present
    .flatMap((agent) => helpersOf(agent, now))
    .sort((a, b) => a.since.localeCompare(b.since) || a.id.localeCompare(b.id));
  return [...staff, ...helpers];
};

/** Tell whether an agent has been idle for so long that it dozes off. */
export const isNapping = ({ state, lastSeenAt }: OfficeAgent, now: Date): boolean =>
  state === "idle" && now.getTime() - new Date(lastSeenAt).getTime() >= NAP_AFTER_MS;

const BUSY_WITH: Record<Activity, string> = {
  edit: "editing",
  run: "running commands",
  read: "reading",
  web: "browsing the web",
  delegate: "briefing helpers",
};

/**
 * Say that nobody fills a member's role, to follow its name.
 *
 * @param agent - The member that is away.
 * @param now - Reference time for "last seen".
 * @returns A phrase such as "not in right now, last seen 3 h ago".
 */
export const describeAbsence = ({ lastSeenAt }: OfficeAgent, now: Date): string =>
  `not in right now, last seen ${timeAgo(lastSeenAt, now)}`;

/** An empty desk says what its member last did, or else what it is for. */
const describeEmptyDesk = (agent: OfficeAgent, now: Date): string => {
  const { lastResult, purpose } = agent;
  if (lastResult === null) return previewLine(purpose) || describeAbsence(agent, now);
  return `last finished #${lastResult.task_id} ${lastResult.title}, ${timeAgo(lastResult.finished_at, now)}`;
};

/**
 * Put an agent's state into words, to follow its name.
 *
 * @param agent - The agent to describe.
 * @param now - Reference time for "last seen".
 * @returns A phrase such as "working on #2 Add retries".
 */
export const describeAgent = (agent: OfficeAgent, now: Date): string => {
  const title = agent.taskTitle === null ? "" : ` ${agent.taskTitle}`;
  const more = agent.moreTasks > 0 ? ` and ${agent.moreTasks} more` : "";
  const task = agent.taskId === null ? null : `#${agent.taskId}${title}${more}`;
  const question = agent.asking ? ", has a question for you" : "";
  const lastSeen = `last seen ${timeAgo(agent.lastSeenAt, now)}`;
  // A helper has no window: its prompts show up in that of the session it works for.
  const window = agent.helperOf === null ? "its own window" : `the window of ${agent.helperOf}`;
  const place = agent.helperOf === null ? `in ${agent.folder}` : `for ${agent.helperOf}`;
  if (agent.prompting) return `needs you in ${window}${question}`;
  switch (agent.state) {
    case "working":
      if (task !== null) return `working on ${task}${question}`;
      return `${agent.activity === null ? "working" : BUSY_WITH[agent.activity]} ${place}${question}`;
    case "quiet":
      return `${task === null ? `busy ${place}` : `holding ${task}`}, ${lastSeen}${question}`;
    case "waiting":
      return task === null ? "waiting on you" : `waiting on you about ${task}`;
    case "idle":
      if (agent.folder === null) return "between tasks";
      return `${isNapping(agent, now) ? "napping" : "idle"} in ${agent.folder}`;
    case "away":
      return agent.member ? describeEmptyDesk(agent, now) : `away, ${lastSeen}`;
  }
};

/** A position on the office floor, counted in cells from the top left. */
export interface Cell {
  col: number;
  row: number;
}

export interface OfficeLayout {
  /** Rows per area, top to bottom. */
  rows: { front: number; desks: number; kitchen: number };
  /** The owner's own desk, at the head of the front area. */
  owner: Cell;
  /** The counter, at the head of the kitchen. */
  kitchen: Cell;
  /** Every agent's desk, whether or not the agent is at it. */
  desks: Map<string, Cell>;
  /** Where each agent is right now. */
  spots: Map<string, Cell>;
  /**
   * The same places by name, such as "desk 3". A row that comes or goes moves
   * the cells below it, but not the people: their place stays what it was.
   */
  places: Map<string, string>;
}

/** Which desk each agent has, counted from the first one in the office. */
export type Seats = ReadonlyMap<string, number>;

/**
 * Give everyone a desk without moving anybody who has one.
 *
 * Helpers come and go all the time. If the others closed the gaps, the whole
 * office would be on its feet whenever one of them leaves.
 *
 * @param taken - The desks so far.
 * @param ids - Who needs a desk now, in order of preference.
 * @returns A desk for each of them; newcomers get the first free ones.
 */
export const assignSeats = (taken: Seats, ids: readonly string[]): Seats => {
  const kept = ids.flatMap((id) => {
    const seat = taken.get(id);
    return seat === undefined ? [] : [seat];
  });
  const occupied = new Set(kept);
  const free = Array.from({ length: ids.length }, (_, seat) => seat).filter((seat) => !occupied.has(seat));
  const newcomers = ids.filter((id) => !taken.has(id));
  const given = new Map(newcomers.map((id, index) => [id, free[index] as number]));
  return new Map(ids.map((id) => [id, taken.get(id) ?? (given.get(id) as number)]));
};

/** What part of the day it is outside. */
export type Sky = "night" | "dawn" | "day" | "dusk";

/** Tell what to paint behind the windows, by the clock on this machine. */
export const skyAt = (now: Date): Sky => {
  const hour = now.getHours();
  if (hour < 6 || hour >= 20) return "night";
  if (hour < 8) return "dawn";
  return hour < 18 ? "day" : "dusk";
};

/**
 * Lay the office out on a grid of equal cells.
 *
 * Agents waiting on the owner line up at the owner's desk, agents between
 * tasks stand in the kitchen, and everyone else is at their own desk. Desks
 * stay assigned while their agent is elsewhere, so nobody else has to move.
 *
 * @param agents - Agents in desk order, from `staffOffice`.
 * @param columns - How many cells fit side by side; at least 1.
 * @param seats - Who has which desk; by default everyone in order.
 * @returns A cell for every desk and agent.
 */
export const layoutOffice = (
  agents: readonly OfficeAgent[],
  columns: number,
  seats: Seats = new Map(agents.map(({ id }, index) => [id, index])),
): OfficeLayout => {
  const at = (index: number, firstRow: number): Cell => ({
    col: index % columns,
    row: firstRow + Math.floor(index / columns),
  });
  const waiting = agents.filter(({ state }) => state === "waiting");
  const idle = agents.filter(({ state }) => state === "idle");

  // The first cell of the front and the kitchen holds furniture.
  const front = Math.ceil((waiting.length + 1) / columns);
  const deskRows = Math.max(1, Math.ceil((Math.max(-1, ...seats.values()) + 1) / columns));
  const kitchen = Math.ceil((idle.length + 1) / columns);

  const desks = new Map([...seats].map(([id, seat]) => [id, at(seat, front)]));
  const spots = new Map(desks);
  const places = new Map([...seats].map(([id, seat]) => [id, `desk ${seat}`]));
  waiting.forEach(({ id }, index) => {
    spots.set(id, at(index + 1, 0));
    places.set(id, `queue ${index}`);
  });
  idle.forEach(({ id }, index) => {
    spots.set(id, at(index + 1, front + deskRows));
    places.set(id, `lounge ${index}`);
  });

  return {
    rows: { front, desks: deskRows, kitchen },
    owner: at(0, 0),
    kitchen: at(0, front + deskRows),
    desks,
    spots,
    places,
  };
};
