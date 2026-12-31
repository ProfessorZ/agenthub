import { describe, expect, it } from "vitest";

import type { Agent, Project, Question, Task } from "../api";
import { NOW, aHelper, aMember, aProject, aQuestion, aSession, aTask, anAgent } from "../test/harness";
import { assignSeats, describeAgent, layoutOffice, skyAt, staffOffice } from "./office";
import type { OfficeAgent } from "./office";

interface Scene {
  agents: Agent[];
  tasks?: Task[];
  questions?: Question[];
  project?: Project | null;
}

const SHOP = aProject({ id: "shop" });

const staff = ({ agents, tasks = [], questions = [], project = null }: Scene): OfficeAgent[] =>
  staffOffice({ agents, tasks, questions, project, now: NOW });

const only = (scene: Scene): OfficeAgent => {
  const [first, ...rest] = staff(scene);
  if (first === undefined || rest.length > 0) throw new Error("Expected exactly one agent in the office");
  return first;
};

const anOfficeAgent = (overrides: Partial<OfficeAgent> = {}): OfficeAgent => ({
  id: "alice",
  name: "alice",
  kind: "claude",
  member: false,
  helperOf: null,
  crew: "claude",
  purpose: "",
  lastResult: null,
  state: "idle",
  asking: false,
  prompting: false,
  activity: null,
  folder: null,
  taskId: null,
  taskTitle: null,
  moreTasks: 0,
  since: "2026-01-01T09:00:00Z",
  lastSeenAt: "2026-01-01T11:59:00Z",
  ...overrides,
});

describe("staffOffice", () => {
  it("shows an active agent that holds a task as working on it", () => {
    // Arrange
    const agents = [anAgent({ current_task_ids: [2] })];
    const tasks = [aTask({ id: 2, title: "Add retries", status: "in_progress", claimed_by: "alice" })];

    // Act
    const agent = only({ agents, tasks });

    // Assert
    expect(agent).toMatchObject({ state: "working", asking: false, taskId: 2, taskTitle: "Add retries" });
  });

  it("shows an agent that went silent while holding a task as quiet, not gone", () => {
    // A claim outlives presence, so the work is still theirs until the lease lapses.
    const agent = only({ agents: [anAgent({ online: false, current_task_ids: [2] })] });

    expect(agent).toMatchObject({ state: "quiet", taskId: 2 });
  });

  it("shows an agent whose task is parked on a question as waiting on the owner", () => {
    // Arrange: parking drops the claim, so only the question links agent and task.
    const agents = [anAgent({ current_task_ids: [] })];
    const tasks = [aTask({ id: 3, title: "Migrate invoices", status: "blocked", assignee: "alice" })];
    const questions = [aQuestion({ asked_by: "alice", task_id: 3 })];

    // Act
    const agent = only({ agents, tasks, questions });

    // Assert
    expect(agent).toMatchObject({ state: "waiting", asking: true, taskId: 3, taskTitle: "Migrate invoices" });
  });

  it("keeps an agent waiting on the owner after it goes offline", () => {
    // The question is the owner's to settle whether or not the agent is around.
    const agent = only({
      agents: [anAgent({ online: false, last_seen_at: "2025-12-20T12:00:00Z" })],
      questions: [aQuestion({ asked_by: "alice", blocking: false })],
    });

    expect(agent.state).toBe("waiting");
  });

  it("flags a question from an agent that carries on working", () => {
    const agent = only({
      agents: [anAgent({ current_task_ids: [2] })],
      questions: [aQuestion({ asked_by: "alice", task_id: 9, blocking: false })],
    });

    expect(agent).toMatchObject({ state: "working", asking: true, taskId: 2 });
  });

  it("leads with the blocking question when an agent asked several", () => {
    const agent = only({
      agents: [anAgent()],
      questions: [
        aQuestion({ id: 1, asked_by: "alice", task_id: 8, blocking: false }),
        aQuestion({ id: 2, asked_by: "alice", task_id: 9, blocking: true }),
      ],
    });

    expect(agent.taskId).toBe(9);
  });

  it("tells agents between tasks apart from agents that left", () => {
    // Act
    const agents = staff({
      agents: [
        anAgent({ id: "here" }),
        anAgent({ id: "left", online: false, last_seen_at: "2026-01-01T09:00:00Z" }),
      ],
    });

    // Assert
    expect(agents.map(({ id, state }) => [id, state])).toEqual([
      ["here", "idle"],
      ["left", "away"],
    ]);
  });

  it("clears the desk of an agent nobody has seen for a day", () => {
    const agents = staff({ agents: [anAgent({ online: false, last_seen_at: "2025-12-31T11:00:00Z" })] });

    expect(agents).toEqual([]);
  });

  it("leaves out the owner, who has a desk of their own", () => {
    expect(staff({ agents: [anAgent({ id: "owner", kind: "human" })] })).toEqual([]);
  });

  it("keeps desk order steady when the server reorders agents by activity", () => {
    // Arrange: the API lists the most recently active agent first.
    const first = anAgent({ id: "first", first_seen_at: "2026-01-01T08:00:00Z" });
    const second = anAgent({ id: "second", first_seen_at: "2026-01-01T09:00:00Z" });

    // Act
    const before = staff({ agents: [first, second] });
    const after = staff({ agents: [second, first] });

    // Assert
    expect(before.map(({ id }) => id)).toEqual(["first", "second"]);
    expect(after).toEqual(before);
  });

  it("limits a project's office to agents with business there", () => {
    // Arrange
    const agents = [
      anAgent({ id: "member", current_project_id: "api" }),
      anAgent({ id: "holder", current_project_id: "web", current_task_ids: [5] }),
      anAgent({ id: "asker", current_project_id: "web" }),
      anAgent({ id: "stranger", current_project_id: "web" }),
    ];

    // Act
    const office = staff({
      agents,
      tasks: [aTask({ id: 5, project_id: "api", status: "in_progress", claimed_by: "holder" })],
      questions: [aQuestion({ asked_by: "asker", project_id: "api" })],
      project: aProject({ id: "api" }),
    });

    // Assert
    expect(office.map(({ id }) => id).sort()).toEqual(["asker", "holder", "member"]);
  });

  it("prefers the held task that belongs to the project on screen", () => {
    const agent = only({
      agents: [anAgent({ current_project_id: "api", current_task_ids: [4, 5] })],
      tasks: [aTask({ id: 5, project_id: "api", title: "Ours", status: "in_progress" })],
      project: aProject({ id: "api" }),
    });

    expect(agent).toMatchObject({ taskId: 5, taskTitle: "Ours", moreTasks: 1 });
  });

  it("still names a held task whose details are not loaded", () => {
    const agent = only({ agents: [anAgent({ current_task_ids: [12] })] });

    expect(agent).toMatchObject({ taskId: 12, taskTitle: null });
  });
});

describe("describeAgent", () => {
  it.each<[string, Partial<OfficeAgent>, string]>([
    ["work", { state: "working", taskId: 2, taskTitle: "Add retries" }, "working on #2 Add retries"],
    ["several tasks", { state: "working", taskId: 2, moreTasks: 2 }, "working on #2 and 2 more"],
    [
      "work with an open question",
      { state: "working", taskId: 2, asking: true },
      "working on #2, has a question for you",
    ],
    [
      "silence",
      { state: "quiet", taskId: 2, lastSeenAt: "2026-01-01T11:48:00Z" },
      "holding #2, last seen 12 min ago",
    ],
    ["a parked task", { state: "waiting", asking: true, taskId: 3 }, "waiting on you about #3"],
    ["a general question", { state: "waiting", asking: true }, "waiting on you"],
    ["no work", { state: "idle" }, "between tasks"],
    ["absence", { state: "away", lastSeenAt: "2026-01-01T09:00:00Z" }, "away, last seen 3 h ago"],
  ])("puts %s into words", (_, overrides, expected) => {
    expect(describeAgent(anOfficeAgent(overrides), NOW)).toBe(expected);
  });
});

describe("staffOffice with sessions reported by hooks", () => {
  it("shows a session that is busy without a task from the board as working", () => {
    const agent = only({ agents: [anAgent({ session: aSession() })] });

    expect(agent).toMatchObject({ state: "working", folder: "shop", taskId: null });
  });

  it("queues a session that shows a prompt in its own window, without calling it a question", () => {
    const agent = only({ agents: [anAgent({ session: aSession({ state: "needs_you" }) })] });

    expect(agent).toMatchObject({ state: "waiting", prompting: true, asking: false });
  });

  it("sends a session that finished its turn to the kitchen", () => {
    const agent = only({ agents: [anAgent({ session: aSession({ state: "idle" }) })] });

    expect(agent.state).toBe("idle");
  });

  it("shows a session that rests while it holds a task as quiet", () => {
    // Its claim keeps the task from everyone else, so this should stand out.
    const agent = only({
      agents: [anAgent({ current_task_ids: [2], session: aSession({ state: "idle" }) })],
    });

    expect(agent.state).toBe("quiet");
  });

  it("keeps a session that ended its turn with a question waiting on the owner", () => {
    const agent = only({
      agents: [anAgent({ session: aSession({ state: "idle" }) })],
      questions: [aQuestion({ asked_by: "alice" })],
    });

    expect(agent).toMatchObject({ state: "waiting", asking: true, prompting: false });
  });

  it("dozes off when a busy session has not been heard from for ten minutes", () => {
    const at = (last_event_at: string) =>
      only({ agents: [anAgent({ session: aSession({ last_event_at }) })] }).state;

    expect(at("2026-01-01T11:51:00Z")).toBe("working");
    expect(at("2026-01-01T11:49:00Z")).toBe("quiet");
  });

  it("puts a session in the project named after its folder", () => {
    // Arrange: neither agent has told the board which project it works on
    const agents = [
      anAgent({ id: "here", current_project_id: null, session: aSession({ folder: "Shop" }) }),
      anAgent({ id: "elsewhere", current_project_id: null, session: aSession({ folder: "blog" }) }),
    ];

    // Act / Assert
    expect(staff({ agents, project: SHOP }).map(({ id }) => id)).toEqual(["here"]);
    expect(staff({ agents })).toHaveLength(2);
  });

  it("puts a session in the project whose repository its folder is", () => {
    // Arrange: the project has a name of its own
    const project = aProject({ id: "corner-shop", folders: ["corner-shop", "storefront"] });
    const agents = [
      anAgent({ id: "here", current_project_id: null, session: aSession({ folder: "StoreFront" }) }),
      anAgent({ id: "elsewhere", current_project_id: null, session: aSession({ folder: "harbor-map" }) }),
    ];

    // Act / Assert
    expect(staff({ agents, project }).map(({ id }) => id)).toEqual(["here"]);
  });

  it.each([
    [{ state: "working" }, "working in shop"],
    [{ state: "needs_you" }, "needs you in its own window"],
    [{ state: "idle" }, "idle in shop"],
    [{ state: "working", last_event_at: "2026-01-01T11:40:00Z" }, "busy in shop, last seen 20 min ago"],
  ] as const)("describes a session without a task: %o", (session, words) => {
    const agent = only({
      agents: [
        anAgent({
          last_seen_at: "last_event_at" in session ? session.last_event_at : "2026-01-01T11:59:30Z",
          session: aSession(session),
        }),
      ],
    });

    expect(describeAgent(agent, NOW)).toBe(words);
  });
});

describe("staffOffice with a team", () => {
  const LAST_YEAR = "2025-06-01T09:00:00Z";
  const ids = (scene: Scene): string[] => staff(scene).map(({ id }) => id);

  it("keeps a member's desk however long nobody has filled its role", () => {
    // Arrange
    const member = aMember({ last_seen_at: LAST_YEAR });
    const visitor = anAgent({ online: false, last_seen_at: LAST_YEAR });

    // Act
    const agent = only({ agents: [member, visitor] });

    // Assert
    expect(agent).toMatchObject({ id: "shop/qa-tester", member: true, state: "away" });
  });

  it("puts a member in the project named after its team, whatever the capitals", () => {
    // Arrange
    const agents = [
      aMember({ id: "Shop/qa-tester", team: "Shop" }),
      aMember({ id: "blog/qa-tester", team: "blog" }),
    ];

    // Act / Assert
    expect(ids({ agents, project: SHOP })).toEqual(["Shop/qa-tester"]);
    expect(ids({ agents })).toHaveLength(2);
  });

  it("gives a team its desks in the project of its repository", () => {
    // Arrange
    const project = aProject({ id: "corner-shop", folders: ["corner-shop", "storefront"] });
    const agents = [aMember({ id: "StoreFront/qa-tester", team: "StoreFront" }), aMember()];

    // Act
    const agent = only({ agents, project });

    // Assert
    expect(agent).toMatchObject({ id: "StoreFront/qa-tester", name: "qa-tester", member: true });
  });

  it("seats the project's members before its visitors", () => {
    // Arrange: the visitors joined first, and one belongs to another team
    const agents = [
      anAgent({ id: "claude@shop", current_project_id: "shop", first_seen_at: "2026-01-01T06:00:00Z" }),
      aMember({ id: "blog/writer", team: "blog", current_project_id: "shop", first_seen_at: "2026-01-01T07:00:00Z" }),
      aMember({ id: "shop/reviewer", first_seen_at: "2026-01-01T09:00:00Z" }),
      aMember({ id: "shop/qa-tester", first_seen_at: "2026-01-01T08:00:00Z" }),
    ];
    const seated = ["shop/qa-tester", "shop/reviewer", "claude@shop", "blog/writer"];

    // Act / Assert: the server's order changes with every sign of life, the desks don't
    expect(ids({ agents, project: SHOP })).toEqual(seated);
    expect(ids({ agents: [...agents].reverse(), project: SHOP })).toEqual(seated);
  });

  it("keeps everyone in the order they joined when all projects are on screen", () => {
    const agents = [
      aMember({ first_seen_at: "2026-01-01T08:00:00Z" }),
      anAgent({ id: "claude@shop", first_seen_at: "2026-01-01T07:00:00Z" }),
    ];

    expect(ids({ agents })).toEqual(["claude@shop", "shop/qa-tester"]);
  });

  it("names a member by its role in its own project, and in full elsewhere", () => {
    // Arrange: a namesake from another team is helping out
    const agents = [aMember(), aMember({ id: "blog/qa-tester", team: "blog", current_project_id: "shop" })];
    const names = (project: Project | null): string[] => staff({ agents, project }).map(({ name }) => name);

    // Act / Assert
    expect(names(SHOP).sort()).toEqual(["blog/qa-tester", "qa-tester"]);
    expect(names(null).sort()).toEqual(["blog/qa-tester", "shop/qa-tester"]);
  });

  it("treats a member of another team as a visitor, who keeps no desk here", () => {
    // Arrange: the board remembers the last project it worked on, also long after
    const blogger = (last_seen_at: string): Agent =>
      aMember({ id: "blog/writer", team: "blog", current_project_id: "shop", last_seen_at });
    const thisMorning = blogger("2026-01-01T09:00:00Z");
    const lastYear = blogger(LAST_YEAR);

    // Act / Assert
    expect(only({ agents: [thisMorning], project: SHOP })).toMatchObject({ member: false, state: "away" });
    expect(ids({ agents: [lastYear], project: SHOP })).toEqual([]);
    expect(ids({ agents: [lastYear], project: aProject({ id: "blog" }) })).toEqual(["blog/writer"]);
    expect(ids({ agents: [lastYear] })).toEqual(["blog/writer"]);
  });

  it("treats a second copy of a member as a visitor", () => {
    // Arrange
    const copy = anAgent({ id: "shop/qa-tester-2", team: null, session: aSession() });

    // Act
    const agent = only({ agents: [copy], project: SHOP });

    // Assert
    expect(agent).toMatchObject({ member: false, name: "shop/qa-tester-2", state: "working" });
  });

  it("treats agents from a server that knows no teams as visitors", () => {
    // Arrange: neither field is in the answer
    const { team: _team, last_result: _lastResult, ...older } = anAgent();

    // Act
    const agent = only({ agents: [older] });

    // Assert
    expect(agent).toMatchObject({ member: false, lastResult: null });
  });

  it("shows a member at work like anyone else", () => {
    const agent = only({ agents: [aMember({ online: true, session: aSession() })] });

    expect(agent).toMatchObject({ member: true, state: "working" });
    expect(describeAgent(agent, NOW)).toBe("working in shop");
  });
});

describe("describeAgent for an absent member", () => {
  const words = (overrides: Partial<Agent>): string => describeAgent(only({ agents: [aMember(overrides)] }), NOW);
  const last_result = { task_id: 12, title: "Add retries", finished_at: "2026-01-01T10:00:00Z" };

  it("leads with what it finished last", () => {
    expect(words({ last_result })).toBe("last finished #12 Add retries, 2 h ago");
  });

  it("falls back to its purpose while it has not finished anything", () => {
    expect(words({})).toBe("Tries finished work the way a user would.");
  });

  it("cuts a purpose that runs on over several lines", () => {
    const purpose = words({ description: `Use this agent to test.\n\nExamples:\n${"word ".repeat(60)}` });

    expect(purpose).toMatch(/^Use this agent to test\. Examples: word .*…$/);
    expect(purpose.length).toBeLessThanOrEqual(120);
  });

  it("says it is not in when there is nothing else to tell", () => {
    expect(words({ description: " " })).toBe("not in right now, last seen 3 h ago");
  });
});

describe("staffOffice with helpers", () => {
  const swarm = (...helpers: Parameters<typeof aHelper>[0][]): Agent =>
    anAgent({
      id: "claude@shop",
      current_project_id: null,
      last_seen_at: "2026-01-01T11:59:30Z",
      session: aSession({ helpers: helpers.map(aHelper) }),
    });

  it("gives every helper a desk of its own, after everyone else", () => {
    // Arrange: they started before the visitor came in
    const agents = [
      swarm({ id: "h2", started_at: "2026-01-01T11:20:00Z" }, { id: "h1", started_at: "2026-01-01T11:10:00Z" }),
      anAgent({ id: "zoe", first_seen_at: "2026-01-01T11:50:00Z" }),
    ];

    // Act
    const office = staff({ agents });

    // Assert
    expect(office.map(({ id }) => id)).toEqual(["claude@shop", "zoe", "h1", "h2"]);
    expect(office[2]).toMatchObject({ name: "general-purpose", helperOf: "claude@shop", member: false, taskId: null });
  });

  it("shows them only where the agent they work for is", () => {
    const agents = [swarm({})];

    expect(staff({ agents, project: SHOP })).toHaveLength(2);
    expect(staff({ agents, project: aProject({ id: "blog" }) })).toEqual([]);
  });

  it("dresses them like the session they work for", () => {
    const [boss, helper] = staff({ agents: [swarm({})] });

    expect(helper?.crew).toBe(boss?.crew);
  });

  it.each([
    [{}, "working", "working for claude@shop"],
    [{ activity: "edit" }, "working", "editing for claude@shop"],
    [{ state: "needs_you" }, "waiting", "needs you in the window of claude@shop"],
    [{ last_event_at: "2026-01-01T11:40:00Z" }, "quiet", "busy for claude@shop, last seen 20 min ago"],
  ] as const)("says what one is up to: %o", (overrides, state, words) => {
    const helper = staff({ agents: [swarm(overrides)] })[1] as OfficeAgent;

    expect(helper.state).toBe(state);
    expect(describeAgent(helper, NOW)).toBe(words);
  });

  it("does without them when an older server sends none", () => {
    const { helpers: _helpers, activity: _activity, ...older } = aSession();

    expect(only({ agents: [anAgent({ session: older as ReturnType<typeof aSession> })] }).activity).toBeNull();
  });
});

describe("describeAgent by activity", () => {
  it.each([
    ["edit", "editing in shop"],
    ["run", "running commands in shop"],
    ["read", "reading in shop"],
    ["web", "browsing the web in shop"],
    ["delegate", "briefing helpers in shop"],
    [null, "working in shop"],
  ] as const)("puts %s into words", (activity, words) => {
    const agent = anOfficeAgent({ state: "working", folder: "shop", activity });

    expect(describeAgent(agent, NOW)).toBe(words);
  });

  it("names the task rather than the tool", () => {
    const agent = anOfficeAgent({ state: "working", folder: "shop", activity: "run", taskId: 2, taskTitle: "Add retries" });

    expect(describeAgent(agent, NOW)).toBe("working on #2 Add retries");
  });

  it("nods off after ten minutes with nothing to do", () => {
    const idle = (lastSeenAt: string) =>
      describeAgent(anOfficeAgent({ state: "idle", folder: "shop", lastSeenAt }), NOW);

    expect(idle("2026-01-01T11:51:00Z")).toBe("idle in shop");
    expect(idle("2026-01-01T11:50:00Z")).toBe("napping in shop");
  });
});

describe("assignSeats", () => {
  const seats = (entries: Record<string, number>) => new Map(Object.entries(entries));

  it("seats a new office in order", () => {
    expect(assignSeats(new Map(), ["a", "b"])).toEqual(seats({ a: 0, b: 1 }));
  });

  it("moves nobody when someone leaves, and gives the free desk to the next", () => {
    // Act
    const without = assignSeats(seats({ a: 0, b: 1, c: 2 }), ["a", "c"]);
    const refilled = assignSeats(without, ["a", "d", "c", "e"]);

    // Assert
    expect(without).toEqual(seats({ a: 0, c: 2 }));
    expect(refilled).toEqual(seats({ a: 0, d: 1, c: 2, e: 3 }));
  });

  it("never gives two agents the same desk", () => {
    const next = assignSeats(seats({ a: 5, b: 1 }), ["a", "b", "c", "d", "e", "f"]);

    expect(new Set(next.values()).size).toBe(6);
  });
});

describe("skyAt", () => {
  it.each([
    [3, "night"],
    [7, "dawn"],
    [12, "day"],
    [19, "dusk"],
    [23, "night"],
  ] as const)("at %i o'clock it is %s", (hour, sky) => {
    expect(skyAt(new Date(2026, 0, 1, hour))).toBe(sky);
  });
});

describe("layoutOffice", () => {
  it("leaves the desk of someone who left open", () => {
    // Arrange
    const agents = [anOfficeAgent({ id: "a", state: "working" }), anOfficeAgent({ id: "c", state: "working" })];
    const seats = new Map([["a", 0], ["c", 5]]);

    // Act
    const office = layoutOffice(agents, 4, seats);

    // Assert
    expect(office.rows.desks).toBe(2);
    expect(office.desks.get("c")).toEqual({ col: 1, row: 2 });
  });

  it("sends each agent to the place that matches its state", () => {
    // Arrange
    const agents = [
      anOfficeAgent({ id: "busy", state: "working" }),
      anOfficeAgent({ id: "asleep", state: "quiet" }),
      anOfficeAgent({ id: "asker", state: "waiting" }),
      anOfficeAgent({ id: "free", state: "idle" }),
    ];

    // Act
    const office = layoutOffice(agents, 4);

    // Assert: front row, one row of desks, then the kitchen.
    expect(office.rows).toEqual({ front: 1, desks: 1, kitchen: 1 });
    expect(office.spots.get("busy")).toEqual({ col: 0, row: 1 });
    expect(office.spots.get("asleep")).toEqual({ col: 1, row: 1 });
    expect(office.spots.get("asker")).toEqual({ col: 1, row: 0 });
    expect(office.spots.get("free")).toEqual({ col: 1, row: 2 });
  });

  it("knows that a place is still the same when the room grows above it", () => {
    // Arrange: a fifth agent needs a second row of desks
    const idle = anOfficeAgent({ id: "idle", state: "idle" });
    const four = [idle, ...["a", "b", "c"].map((id) => anOfficeAgent({ id, state: "working" }))];

    // Act
    const before = layoutOffice(four, 4);
    const after = layoutOffice([...four, anOfficeAgent({ id: "d", state: "waiting" })], 4);

    // Assert
    expect(after.spots.get("idle")).not.toEqual(before.spots.get("idle"));
    expect(after.places.get("idle")).toBe(before.places.get("idle"));
    expect(new Set(after.places.values()).size).toBe(5);
  });

  it("keeps a desk for an agent that is standing elsewhere", () => {
    // Arrange
    const waiting = [anOfficeAgent({ id: "a", state: "waiting" }), anOfficeAgent({ id: "b", state: "working" })];
    const answered = [anOfficeAgent({ id: "a", state: "working" }), anOfficeAgent({ id: "b", state: "working" })];

    // Act
    const before = layoutOffice(waiting, 4);
    const after = layoutOffice(answered, 4);

    // Assert: nobody else has to move when an agent returns to its desk.
    expect(before.desks.get("a")).toEqual({ col: 0, row: 1 });
    expect(after.spots.get("a")).toEqual(before.desks.get("a"));
    expect(after.spots.get("b")).toEqual(before.spots.get("b"));
  });

  it("adds rows instead of stacking agents when an area is full", () => {
    // Arrange
    const agents = Array.from({ length: 5 }, (_, index) => anOfficeAgent({ id: `a${index}`, state: "waiting" }));

    // Act
    const office = layoutOffice(agents, 2);

    // Assert
    expect(office.rows).toEqual({ front: 3, desks: 3, kitchen: 1 });
    const taken = [...office.spots.values(), ...office.desks.values(), office.owner, office.kitchen];
    expect(new Set(taken.map(({ col, row }) => `${col},${row}`)).size).toBe(taken.length);
  });
});
