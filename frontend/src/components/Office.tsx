import { useCallback, useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties, RefObject } from "react";

import type { Agent, Project, Question, Task } from "../api";
import { useNow } from "../hooks";
import { lookOf } from "../lib/looks";
import { assignSeats, describeAgent, isNapping, layoutOffice, skyAt, staffOffice } from "../lib/office";
import type { AgentState, Cell, OfficeAgent, Seats } from "../lib/office";
import { OfficeCat } from "./OfficeCat";
import {
  Desk,
  Lift,
  LoungeFurniture,
  OwnerDesk,
  Person,
  PromptBubble,
  QuestionBubble,
  SnoozeBubble,
  Wall,
  WallClock,
  Whiteboard,
  isSofa,
} from "./OfficeSprites";
import type { Pose } from "./OfficeSprites";
import { mayMove, measureFloor, useOpened, useWalk, walkAlong } from "./officeMotion";

/** Narrowest cell that fits a desk and a readable nameplate, in CSS pixels. */
const MIN_CELL_WIDTH = 168;

/** Fewer columns than this would put the queue below the owner's desk. */
const MIN_COLUMNS = 2;

/** Chair per kind of agent. No amber: that colour means "needs you". */
const CHAIR: Record<Agent["kind"], string> = {
  claude: "#d8734f",
  codex: "#2f9c8c",
  chatgpt: "#5c9e4f",
  cursor: "#7d6bd6",
  copilot: "#5f7ea8",
  gemini: "#3f86e8",
  opencode: "#a8588f",
  antigravity: "#4aa3c7",
  grok: "#4d5566",
  human: "#8792a6",
  other: "#8792a6",
};

const STATE_LABEL: [AgentState, string][] = [
  ["waiting", "waiting on you"],
  ["working", "working"],
  ["quiet", "gone quiet"],
  ["idle", "between tasks"],
  ["away", "away"],
];

const summarize = (staff: readonly OfficeAgent[]): string =>
  STATE_LABEL.map(([state, label]) => [staff.filter((agent) => agent.state === state).length, label] as const)
    .filter(([count]) => count > 0)
    .map(([count, label]) => `${count} ${label}`)
    .join(", ");

/** What the owner's desk says about the agents that need them. */
const ownerPlate = (staff: readonly OfficeAgent[]): string => {
  // Counts everyone who needs something, not just the queue: some carry on working.
  const count = staff.filter((agent) => agent.asking || agent.prompting).length;
  const needs = count === 1 ? "needs" : "need";
  if (count === 0) return "nobody is waiting";
  // Prompts are answered in the agent's own window, questions here.
  if (staff.every((agent) => !agent.prompting)) return `${count} ${needs} an answer`;
  if (staff.every((agent) => !agent.asking)) return `${count} ${needs} your OK`;
  return `${count} ${needs} you`;
};

/** How many cells fit side by side; null until the floor has been measured. */
const useColumns = (floor: RefObject<HTMLDivElement | null>, present: boolean): number | null => {
  const [columns, setColumns] = useState<number | null>(null);
  useLayoutEffect(() => {
    const element = floor.current;
    if (!present || element === null) return;
    const measure = () =>
      setColumns(Math.max(MIN_COLUMNS, Math.floor(element.clientWidth / MIN_CELL_WIDTH)));
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [floor, present]);
  return columns;
};

const cellStyle = ({ col, row }: Cell, columns: number): CSSProperties => ({
  left: `${(col / columns) * 100}%`,
  top: `calc(var(--cell-height) * ${row})`,
  width: `${100 / columns}%`,
});

/** Fill in the colours that the sprites of an agent are drawn with. */
const colours = ({ id, crew, kind }: OfficeAgent): CSSProperties => {
  const { hair, skin, shirt, trousers } = lookOf(id, crew);
  return {
    "--hair": hair,
    "--skin": skin,
    "--shirt": shirt,
    "--trousers": trousers,
    "--chair": CHAIR[kind],
  } as CSSProperties;
};

/** Subagents wear a cap: helpers, and the members of a permanent team. */
const wearsCap = ({ helperOf, member, id, crew }: OfficeAgent): boolean =>
  helperOf !== null || member || id.toLowerCase().startsWith(`${crew.toLowerCase()}/`);

const poseOf = (agent: OfficeAgent, cell: Cell, lounge: Lounge, now: Date): Pose => {
  if (agent.state === "working") return "typing";
  if (agent.state === "quiet") return "slumped";
  if (agent.state === "waiting") return "waiting";
  // Only a sofa is made for sleeping; at the bookshelf one stays on one's feet.
  return isNapping(agent, now) && isSofa(lounge.indexOf(cell)) ? "napping" : "coffee";
};

/** The rows at the bottom of the office, counted from the counter. */
interface Lounge {
  indexOf: (cell: Cell) => number;
}

interface OccupantProps {
  agent: OfficeAgent;
  cell: Cell;
  place: string;
  columns: number;
  lounge: Lounge;
  now: Date;
  opened: RefObject<boolean>;
  onLift: () => void;
  onOpenTask: (taskId: number) => void;
  onOpenMember: (memberId: string) => void;
}

const Occupant = ({
  agent,
  cell,
  place,
  columns,
  lounge,
  now,
  opened,
  onLift,
  onOpenTask,
  onOpenMember,
}: OccupantProps) => {
  const { id, name, member, state, asking, prompting, taskId, helperOf } = agent;
  const element = useRef<HTMLLIElement>(null);
  const present = state !== "away";
  const facing = useWalk({ element, cell, place, columns, present, opened, onLift });
  const { hairstyle } = lookOf(id, agent.crew);
  const pose = facing === null ? poseOf(agent, cell, lounge, now) : "walking";
  const doing = describeAgent(agent, now);
  const content = (
    <>
      {present && (
        <Person pose={pose} hairstyle={hairstyle} cap={wearsCap(agent)} facing={facing ?? "down"} />
      )}
      {prompting ? <PromptBubble /> : asking && <QuestionBubble />}
      {(pose === "napping" || (pose === "slumped" && !asking)) && <SnoozeBubble />}
      <span className="plate">
        <strong>{name}</strong>
        <span>{doing}</span>
      </span>
    </>
  );
  const render = () => {
    if (member) {
      // The plant on the desk is only there to see, so the label says it too.
      const label = `${name}, team member, ${doing}`;
      return (
        <button
          type="button"
          className="bot"
          aria-haspopup="dialog"
          aria-label={label}
          title={label}
          onClick={() => onOpenMember(id)}
        >
          {content}
        </button>
      );
    }
    // Without a task there is nothing to open, so nothing that looks clickable.
    if (taskId === null) {
      return (
        <div className="bot" title={`${name}, ${helperOf === null ? "" : "helper, "}${doing}`}>
          {content}
        </div>
      );
    }
    return (
      <button
        type="button"
        className="bot"
        aria-label={`${name}, ${doing}`}
        title={`${name}, ${doing}`}
        onClick={() => onOpenTask(taskId)}
      >
        {content}
      </button>
    );
  };
  return (
    <li
      ref={element}
      className={`cell occupant is-${pose}`}
      style={{ ...cellStyle(cell, columns), ...colours(agent) }}
    >
      {render()}
    </li>
  );
};

/** Someone on the way out: no longer on the board, but still in the room. */
interface Leaver {
  key: string;
  agent: OfficeAgent;
  cell: Cell;
}

interface DepartureProps {
  leaver: Leaver;
  columns: number;
  onGone: (key: string) => void;
}

const Departure = ({ leaver: { key, agent, cell }, columns, onGone }: DepartureProps) => {
  const element = useRef<HTMLDivElement>(null);
  const [isTurned, setIsTurned] = useState<"up" | "down" | "left" | "right">("down");
  useLayoutEffect(() => {
    const target = element.current;
    if (target === null) return;
    const walk = new AbortController();
    const plan = measureFloor(target, columns);
    const from = plan.at(cell);
    const route = { from, to: plan.lift, home: from, aisle: plan.aisleTo(cell.row) };
    void walkAlong(target, route, setIsTurned, walk.signal).then((arrived) => {
      if (arrived) onGone(key);
    });
    return () => walk.abort();
    // Once on the way nothing changes the route, not even a new window size.
  }, []);
  return (
    <div
      ref={element}
      className="cell occupant is-walking"
      style={{ ...cellStyle(cell, columns), ...colours(agent) }}
      aria-hidden="true"
    >
      <Person
        pose="walking"
        hairstyle={lookOf(agent.id, agent.crew).hairstyle}
        cap={wearsCap(agent)}
        facing={isTurned}
      />
    </div>
  );
};

/** Notice who left since the last time, so that they can walk out. */
const useLeavers = (
  staff: readonly OfficeAgent[],
  spots: ReadonlyMap<string, Cell>,
  onLift: () => void,
): [Leaver[], (key: string) => void] => {
  const [leavers, setLeavers] = useState<Leaver[]>([]);
  const before = useRef<Leaver[]>([]);
  const departures = useRef(0);
  useLayoutEffect(() => {
    const here = staff
      .filter(({ state }) => state !== "away")
      .map((agent) => ({ key: agent.id, agent, cell: spots.get(agent.id) as Cell }));
    const ids = new Set(here.map(({ key }) => key));
    const gone = before.current.filter(({ key }) => !ids.has(key));
    before.current = here;
    if (gone.length === 0 || !mayMove()) return;
    departures.current += 1;
    // The same agent can come back and leave again before the first walk ends.
    const leaving = gone.map((leaver) => ({ ...leaver, key: `${leaver.key} ${departures.current}` }));
    setLeavers((others) => [...others, ...leaving]);
  });
  const onGone = useCallback(
    (key: string) => {
      onLift();
      setLeavers((others) => others.filter((leaver) => leaver.key !== key));
    },
    [onLift],
  );
  return [leavers, onGone];
};

/** Keep everyone at the desk they have while others come and go. */
const useSeats = (ids: readonly string[]): Seats => {
  const taken = useRef<Seats>(new Map());
  const seats = assignSeats(taken.current, ids);
  useLayoutEffect(() => {
    taken.current = seats;
  });
  return seats;
};

interface FloorProps {
  staff: OfficeAgent[];
  columns: number;
  now: Date;
  onLift: () => void;
  onOpenTask: (taskId: number) => void;
  onOpenMember: (memberId: string) => void;
}

const Floor = ({ staff, columns, now, onLift, onOpenTask, onOpenMember }: FloorProps) => {
  const seats = useSeats(staff.map(({ id }) => id));
  const { rows, owner, desks, spots, places } = layoutOffice(staff, columns, seats);
  const opened = useOpened();
  const [leavers, onGone] = useLeavers(staff, spots, onLift);

  const cellsOf = (first: number, count: number): Cell[] =>
    Array.from({ length: count * columns }, (_, index) => ({
      col: index % columns,
      row: first + Math.floor(index / columns),
    }));
  const taken = new Set([...desks.values()].map(({ col, row }) => `${col},${row}`));
  // Spare desks finish the last row, so a small team still sits in an office.
  const spare = cellsOf(rows.front, rows.desks).filter(({ col, row }) => !taken.has(`${col},${row}`));
  const loungeRow = rows.front + rows.desks;
  const lounge: Lounge = { indexOf: ({ col, row }) => (row - loungeRow) * columns + col };
  const total = loungeRow + rows.kitchen;
  const queue = staff.filter(({ state }) => state === "waiting").length;
  // Between the queue and the lift, if there is room.
  const board: Cell | null = queue + 3 < columns ? { col: columns - 2, row: 0 } : null;

  return (
    <div className="office-plan" style={{ height: `calc(var(--cell-height) * ${total})` }}>
      <div aria-hidden="true">
        <div
          className="lounge"
          style={{
            top: `calc(var(--cell-height) * ${loungeRow})`,
            height: `calc(var(--cell-height) * ${rows.kitchen})`,
          }}
        />
        <div className="cell" style={cellStyle(owner, columns)}>
          <div className="rug" />
          <OwnerDesk />
          <span className="plate">
            <strong>You</strong>
            <span>{ownerPlate(staff)}</span>
          </span>
        </div>
        {board !== null && (
          <div className="cell" style={cellStyle(board, columns)}>
            <Whiteboard />
          </div>
        )}
        {cellsOf(loungeRow, rows.kitchen).map((cell) => (
          <div key={`${cell.col},${cell.row}`} className="cell" style={cellStyle(cell, columns)}>
            <LoungeFurniture index={lounge.indexOf(cell)} />
          </div>
        ))}
        {spare.map((cell) => (
          <div key={`${cell.col},${cell.row}`} className="cell" style={cellStyle(cell, columns)}>
            <Desk screen={null} />
          </div>
        ))}
        {staff.map((agent) => (
          <div
            key={agent.id}
            className="cell"
            style={{ ...cellStyle(desks.get(agent.id) as Cell, columns), ...colours(agent) }}
          >
            <Desk
              screen={agent.state === "working" ? (agent.activity ?? "other") : null}
              permanent={agent.member}
            />
            {(agent.state === "waiting" || agent.state === "idle") && (
              <span className="plate plate-empty">
                <strong>{agent.name}</strong>
              </span>
            )}
          </div>
        ))}
      </div>
      <ul className="plain" aria-label="Agents in the office">
        {staff.map((agent) => (
          <Occupant
            key={agent.id}
            agent={agent}
            cell={spots.get(agent.id) as Cell}
            place={places.get(agent.id) as string}
            columns={columns}
            lounge={lounge}
            now={now}
            opened={opened}
            onLift={onLift}
            onOpenTask={onOpenTask}
            onOpenMember={onOpenMember}
          />
        ))}
      </ul>
      {leavers.map((leaver) => (
        <Departure key={leaver.key} leaver={leaver} columns={columns} onGone={onGone} />
      ))}
      <OfficeCat
        columns={columns}
        rows={total}
        company={staff.filter((agent) => isNapping(agent, now)).map(({ id }) => spots.get(id) as Cell)}
      />
    </div>
  );
};

interface OfficeProps {
  agents: Agent[];
  /** Open tasks of the project on screen, or of every project. */
  tasks: Task[];
  /** Open questions across all projects. */
  questions: Question[];
  /** The project on screen, or null for all of them. */
  project: Project | null;
  onOpenTask: (taskId: number) => void;
  /** Opens the dialog about a team member. */
  onOpenMember: (memberId: string) => void;
  /** Opens the dialog that issues tokens and shows how to connect. */
  onConnect: () => void;
}

/**
 * The board as an office: agents come in by the lift, type at their desks,
 * queue at yours when they need you, and hang around the lounge when they have
 * nothing to do.
 */
export const Office = ({
  agents,
  tasks,
  questions,
  project,
  onOpenTask,
  onOpenMember,
  onConnect,
}: OfficeProps) => {
  const now = useNow();
  const floor = useRef<HTMLDivElement>(null);
  const staff = staffOffice({ agents, tasks, questions, project, now });
  const occupied = staff.length > 0;
  const columns = useColumns(floor, occupied);
  // Counts the times the doors opened: a new number plays the animation again.
  const [rides, setRides] = useState(0);
  const onLift = useCallback(() => setRides((count) => count + 1), []);

  if (!occupied) {
    return (
      <div className="blank">
        <h3>Nobody is in yet</h3>
        <p>
          Run <code>agenthub setup</code> in a terminal, and your coding agents show up here by themselves;
          subagents with an agent file get a desk that stays theirs. Connect other agents, or agents on another
          machine, with a token.
        </p>
        <button type="button" onClick={onConnect}>
          Connect with a token
        </button>
      </div>
    );
  }
  return (
    <section className="office" aria-label="Office">
      <p className="fine">{summarize(staff)}</p>
      <div className={`office-room sky-${skyAt(now)}`}>
        <div className="office-wall" aria-hidden="true">
          <Wall />
          <div key={rides} className={rides === 0 ? "lift-shaft" : "lift-shaft is-opening"}>
            <WallClock now={now} />
            <Lift />
          </div>
        </div>
        <div className="office-floor" ref={floor}>
          {columns !== null && (
            <Floor
              staff={staff}
              columns={columns}
              now={now}
              onLift={onLift}
              onOpenTask={onOpenTask}
              onOpenMember={onOpenMember}
            />
          )}
        </div>
      </div>
    </section>
  );
};
