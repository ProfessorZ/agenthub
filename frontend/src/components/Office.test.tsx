import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { NOW, aHelper, aMember, aProject, aQuestion, aSession, aTask, anAgent } from "../test/harness";
import { Office } from "./Office";

const office = (props: Partial<Parameters<typeof Office>[0]> = {}) => {
  const onOpenTask = vi.fn();
  const onOpenMember = vi.fn();
  const onConnect = vi.fn();
  const all = {
    agents: [],
    tasks: [],
    questions: [],
    project: null,
    onOpenTask,
    onOpenMember,
    onConnect,
    ...props,
  };
  const view = render(<Office {...all} />);
  return {
    onOpenTask,
    onOpenMember,
    onConnect,
    update: (next: Partial<Parameters<typeof Office>[0]>) => view.rerender(<Office {...all} {...next} />),
  };
};

describe("Office", () => {
  beforeEach(() => {
    // Only the clock is faked; timers stay real so user events still run.
    vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("explains how to get agents in when the office is empty", async () => {
    // Arrange
    const { onConnect } = office();

    // Act
    await userEvent.click(screen.getByRole("button", { name: "Connect with a token" }));

    // Assert
    expect(screen.getByRole("heading", { name: "Nobody is in yet" })).toBeInTheDocument();
    expect(screen.getByText("agenthub setup")).toBeInTheDocument();
    expect(screen.getByText(/subagents with an agent file get a desk that stays theirs/)).toBeInTheDocument();
    expect(onConnect).toHaveBeenCalledOnce();
  });

  it("opens the task an agent is working on", async () => {
    // Arrange
    const { onOpenTask } = office({
      agents: [anAgent({ current_task_ids: [2] })],
      tasks: [aTask({ id: 2, title: "Add retries", status: "in_progress", claimed_by: "alice" })],
    });

    // Act
    await userEvent.click(screen.getByRole("button", { name: "alice, working on #2 Add retries" }));

    // Assert
    expect(onOpenTask).toHaveBeenCalledWith(2);
  });

  it("says in words what every agent is doing", () => {
    // Arrange / Act
    office({
      agents: [
        anAgent({ id: "asker" }),
        anAgent({ id: "free" }),
        anAgent({ id: "gone", online: false, last_seen_at: "2026-01-01T09:00:00Z" }),
      ],
      questions: [aQuestion({ asked_by: "asker", task_id: 3 })],
    });

    // Assert
    expect(screen.getByRole("button", { name: "asker, waiting on you about #3" })).toBeInTheDocument();
    expect(screen.getByText("between tasks")).toBeInTheDocument();
    expect(screen.getByText("away, last seen 3 h ago")).toBeInTheDocument();
    expect(screen.getByText("1 waiting on you, 1 between tasks, 1 away")).toBeInTheDocument();
  });

  it("counts a question from an agent that is still working at the owner's desk", () => {
    // Arrange / Act
    office({
      agents: [anAgent({ current_task_ids: [2] })],
      questions: [aQuestion({ asked_by: "alice", blocking: false })],
    });

    // Assert: the needs-you band shows this question, so the desk must not deny it.
    expect(screen.getByText("1 needs an answer")).toBeInTheDocument();
    expect(screen.queryByText("nobody is waiting")).not.toBeInTheDocument();
  });

  it.each([
    [["needs_you"], 0, "1 needs your OK"],
    [["needs_you", "needs_you"], 0, "2 need your OK"],
    [["needs_you"], 1, "2 need you"],
  ] as const)("tells prompts apart from questions at the owner's desk", (states, asked, plate) => {
    // Arrange / Act: a prompt can only be answered in the agent's own window
    office({
      agents: [
        ...states.map((state, index) => anAgent({ id: `prompt-${index}`, session: aSession({ state }) })),
        ...(asked > 0 ? [anAgent({ id: "asker" })] : []),
      ],
      questions: asked > 0 ? [aQuestion({ asked_by: "asker" })] : [],
    });

    // Assert
    expect(screen.getByText(plate)).toBeInTheDocument();
  });

  it("does not offer a click where there is no task to open", () => {
    office({ agents: [anAgent({ id: "free" })] });

    expect(within(screen.getByRole("list")).queryByRole("button")).not.toBeInTheDocument();
  });

  it("keeps an agent's element, and keyboard focus, when it moves", () => {
    // Arrange
    const questions = [aQuestion({ asked_by: "alice", task_id: 3 })];
    const { update } = office({ agents: [anAgent()], questions });
    const before = screen.getByRole("button", { name: /^alice/ });
    before.focus();

    // Act: the owner answers and alice picks the task up again.
    update({ agents: [anAgent({ current_task_ids: [3] })], questions: [] });

    // Assert
    expect(screen.getByRole("button", { name: "alice, working on #3" })).toBe(before);
    expect(before).toHaveFocus();
  });

  it("opens an absent member from its desk", async () => {
    // Arrange
    const last_result = { task_id: 12, title: "Add retries", finished_at: "2026-01-01T10:00:00Z" };
    const { onOpenMember, onOpenTask } = office({ agents: [aMember({ last_result })], project: aProject({ id: "shop" }) });

    // Act
    await userEvent.click(
      screen.getByRole("button", { name: "qa-tester, team member, last finished #12 Add retries, 2 h ago" }),
    );

    // Assert
    expect(onOpenMember).toHaveBeenCalledWith("shop/qa-tester");
    expect(onOpenTask).not.toHaveBeenCalled();
  });

  it("opens the member rather than its task while it is at work", async () => {
    // Arrange
    const { onOpenMember, onOpenTask } = office({
      agents: [aMember({ online: true, session: aSession(), current_task_ids: [2] })],
      project: aProject({ id: "shop" }),
    });

    // Act
    await userEvent.click(screen.getByRole("button", { name: "qa-tester, team member, working on #2" }));

    // Assert
    expect(onOpenMember).toHaveBeenCalledWith("shop/qa-tester");
    expect(onOpenTask).not.toHaveBeenCalled();
  });

  it("spells out whose member it is when all projects are on screen", () => {
    office({ agents: [aMember(), aMember({ id: "blog/qa-tester", team: "blog" })] });

    expect(screen.getByText("shop/qa-tester")).toBeInTheDocument();
    expect(screen.getByText("blog/qa-tester")).toBeInTheDocument();
  });

  it("keeps the same name on a member's desk while it stands elsewhere", () => {
    // Arrange / Act: a member with a question queues at the owner's desk
    office({
      agents: [aMember()],
      questions: [aQuestion({ asked_by: "shop/qa-tester" })],
      project: aProject({ id: "shop" }),
    });

    // Assert: once on the robot, once on the desk it left
    expect(screen.getAllByText("qa-tester")).toHaveLength(2);
  });

  it("shows the helpers of a session, with nothing to click", () => {
    // Arrange / Act
    const session = aSession({ helpers: [aHelper({ activity: "edit" }), aHelper({ id: "claude:h2", role: "Explore" })] });
    office({ agents: [anAgent({ id: "claude@shop", session })] });

    // Assert
    expect(screen.getByTitle("general-purpose, helper, editing for claude@shop").tagName).toBe("DIV");
    expect(screen.getByTitle("Explore, helper, working for claude@shop")).toBeInTheDocument();
    expect(screen.getByText("3 working")).toBeInTheDocument();
  });

  it("counts a helper's prompt among those that need you", () => {
    const session = aSession({ helpers: [aHelper({ state: "needs_you" })] });
    office({ agents: [anAgent({ id: "claude@shop", session })] });

    expect(screen.getByText("1 needs your OK")).toBeInTheDocument();
  });

  it("lets you pet the cat", async () => {
    // Arrange
    office({ agents: [anAgent()] });
    const cat = screen.getByRole("button", { name: "Pet the office cat" });

    // Act
    await userEvent.click(cat);

    // Assert
    expect(cat.querySelector(".heart")).not.toBeNull();
  });
});
