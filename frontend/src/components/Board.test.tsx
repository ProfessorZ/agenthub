import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Task } from "../api";
import { NOW, aTask, renderWithApi } from "../test/harness";
import { Board } from "./Board";

const lane = (title: string): HTMLElement => {
  const section = screen.getByRole("heading", { name: new RegExp(`^${title}`) }).closest("section");
  if (section === null) throw new Error(`No lane titled ${title}`);
  return section;
};

const board = (tasks: Task[], props: Partial<Parameters<typeof Board>[0]> = {}) => {
  const onOpenTask = vi.fn();
  const onNewTask = vi.fn();
  renderWithApi(
    <Board
      tasks={tasks}
      finishedTotal={tasks.filter((task) => task.status === "done" || task.status === "cancelled").length}
      leaseMinutes={30}
      projectName={null}
      onOpenTask={onOpenTask}
      onNewTask={onNewTask}
      {...props}
    />,
  );
  return { onOpenTask, onNewTask };
};

describe("Board", () => {
  beforeEach(() => {
    // Only the clock is faked; timers stay real so user events still run.
    vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("invites the owner to queue a task when there are none", async () => {
    // Arrange
    const { onNewTask } = board([]);

    // Act
    await userEvent.click(screen.getByRole("button", { name: "Queue a task" }));

    // Assert
    expect(screen.getByRole("heading", { name: "Nothing queued yet" })).toBeInTheDocument();
    expect(onNewTask).toHaveBeenCalledOnce();
  });

  it("sorts tasks into the lane that matches their state", () => {
    // Arrange / Act
    board([
      aTask({ id: 1, title: "Ready work" }),
      aTask({ id: 2, title: "Held work", ready: false, blocked_by: [1] }),
      aTask({
        id: 3,
        title: "Running work",
        status: "in_progress",
        claimed_by: "alice",
        lease_expires_at: "2026-01-01T12:20:00Z",
      }),
      aTask({ id: 4, title: "Parked work", status: "blocked", assignee: "bob" }),
      aTask({ id: 5, title: "Old work", status: "done", claimed_by: "carol" }),
    ]);

    // Assert
    const upNext = within(lane("Up next"));
    expect(upNext.getByRole("button", { name: /#1 Ready work/ })).toBeInTheDocument();
    expect(upNext.getByRole("button", { name: /#2 Held work.*after #1/ })).toBeInTheDocument();
    expect(within(lane("In progress")).getByRole("button", { name: /#3 Running work.*alice/ })).toBeInTheDocument();
    expect(within(lane("Waiting on you")).getByRole("button", { name: /#4 Parked work.*asked by bob/ })).toBeInTheDocument();
    expect(within(lane("Finished")).getByRole("button", { name: /#5 Old work.*carol/ })).toBeInTheDocument();
  });

  it("tells how long a claim has left", () => {
    // Arrange / Act
    board([
      aTask({ status: "in_progress", claimed_by: "alice", lease_expires_at: "2026-01-01T12:20:00Z" }),
    ]);

    // Assert
    expect(screen.getByText("Claim lapses in 20 minutes")).toBeInTheDocument();
  });

  it("opens a task when its row is clicked", async () => {
    // Arrange
    const { onOpenTask } = board([aTask({ id: 7, title: "Open me" })]);

    // Act
    await userEvent.click(screen.getByRole("button", { name: /#7 Open me/ }));

    // Assert
    expect(onOpenTask).toHaveBeenCalledWith(7);
  });

  it("names the project on each row when the board spans all projects", () => {
    // Arrange / Act
    board([aTask({ project_id: "api" })], { projectName: (id) => `Project ${id}` });

    // Assert
    expect(screen.getByRole("button", { name: /Project api/ })).toBeInTheDocument();
  });

  it("explains an empty lane instead of leaving it blank", () => {
    // Arrange / Act
    board([aTask()]);

    // Assert
    expect(within(lane("In progress")).getByText("No agent is working right now.")).toBeInTheDocument();
  });

  it("shows a few finished tasks until asked for the rest", async () => {
    // Arrange
    const finished = Array.from({ length: 10 }, (_, index) =>
      aTask({ id: index + 1, title: `Finished ${index + 1}`, status: "done" }),
    );
    board(finished, { finishedTotal: 25 });
    const rows = () => within(lane("Finished")).getAllByRole("button", { name: /Finished \d+/ });

    // Act
    const before = rows().length;
    await userEvent.click(screen.getByRole("button", { name: "Show the latest 10" }));

    // Assert: the owner is told that older tasks exist but are not loaded.
    expect(before).toBe(8);
    expect(rows()).toHaveLength(10);
    expect(screen.getByText(/10 most recent of 25/)).toBeInTheDocument();
  });
});
