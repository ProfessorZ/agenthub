import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Agent, Api, Memory, Task } from "../api";
import { ApiError } from "../api";
import { NOW, aMember, aMemory, aSession, aTask, renderWithApi } from "../test/harness";
import { TeamMemberDialog } from "./TeamMember";

const IN_PROGRESS = aTask({ id: 2, title: "Check the cart", status: "in_progress" });

const member = (
  agent: Partial<Agent> = {},
  calls: Partial<Api> = {},
  tasks: Task[] = [IN_PROGRESS],
) => {
  const onClose = vi.fn();
  const onRemoved = vi.fn();
  const onOpenTask = vi.fn();
  const ui = (agents: Agent[]) => (
    <TeamMemberDialog
      memberId="shop/qa-tester"
      agents={agents}
      tasks={tasks}
      questions={[]}
      onClose={onClose}
      onRemoved={onRemoved}
      onOpenTask={onOpenTask}
    />
  );
  const view = renderWithApi(ui([aMember(agent)]), { memories: () => Promise.resolve([]), ...calls });
  return { onClose, onRemoved, onOpenTask, update: (agents: Agent[]) => view.rerender(ui(agents)) };
};

/** A list of notes that shrinks when one is deleted, as the server's does. */
const notebook = (...initial: Memory[]) => {
  let notes = initial;
  return {
    memories: vi.fn(() => Promise.resolve(notes)),
    deleteMemory: vi.fn((id: number) => {
      notes = notes.filter((note) => note.id !== id);
      return Promise.resolve();
    }),
  };
};

describe("TeamMemberDialog", () => {
  beforeEach(() => {
    // Only the clock is faked; timers stay real so user events still run.
    vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("introduces a member that has done nothing yet", async () => {
    // Arrange / Act
    member();

    // Assert
    expect(screen.getByRole("dialog", { name: "shop/qa-tester" })).toBeInTheDocument();
    expect(screen.getByText("Tries finished work the way a user would.")).toBeInTheDocument();
    expect(screen.getByText("Not in right now, last seen 3 h ago.")).toBeInTheDocument();
    expect(screen.getByText("Nothing finished yet.")).toBeInTheDocument();
    expect(await screen.findByText("No notes yet.")).toBeInTheDocument();
  });

  it("links to the task it is working on", async () => {
    // Arrange
    const { onOpenTask } = member({ online: true, session: aSession(), current_task_ids: [2] });

    // Act
    await userEvent.click(screen.getByRole("button", { name: "Open #2" }));

    // Assert
    expect(screen.getByText(/^Working on #2 Check the cart\./)).toBeInTheDocument();
    expect(onOpenTask).toHaveBeenCalledWith(2);
  });

  it("links to the task it finished last", async () => {
    // Arrange
    const { onOpenTask } = member({
      last_result: { task_id: 12, title: "Add retries", finished_at: "2026-01-01T10:00:00Z" },
    });

    // Act
    await userEvent.click(screen.getByRole("button", { name: "#12 Add retries" }));

    // Assert
    expect(onOpenTask).toHaveBeenCalledWith(12);
  });

  it("lists the queued tasks that are kept for it", async () => {
    // Arrange
    const { onOpenTask } = member({}, {}, [
      IN_PROGRESS,
      aTask({ id: 3, title: "Test coupons", assignee: "shop/qa-tester" }),
      aTask({ id: 4, title: "Someone else's", assignee: "shop/designer" }),
      aTask({ id: 5, title: "Anyone's" }),
      aTask({ id: 6, title: "Already on it", assignee: "shop/qa-tester", status: "in_progress" }),
    ]);

    // Act
    const list = within(screen.getByRole("region", { name: "Waiting for it" }));
    await userEvent.click(list.getByRole("button", { name: "#3 Test coupons" }));

    // Assert
    expect(list.getAllByRole("button")).toHaveLength(1);
    expect(list.getByText(/start that subagent/)).toBeInTheDocument();
    expect(onOpenTask).toHaveBeenCalledWith(3);
  });

  it("does not mention waiting tasks when there are none", () => {
    // Arrange / Act
    member();

    // Assert
    expect(screen.queryByText("Waiting for it")).not.toBeInTheDocument();
  });

  describe("purpose", () => {
    it("saves a new purpose and hands focus back to the edit button", async () => {
      // Arrange
      const updateAgent = vi.fn(() => Promise.resolve(aMember()));
      member({}, { updateAgent });
      await userEvent.click(screen.getByRole("button", { name: "Edit purpose" }));
      const field = screen.getByLabelText("Purpose");
      expect(field).toHaveFocus();

      // Act
      await userEvent.clear(field);
      await userEvent.type(field, " Tests the checkout ");
      await userEvent.click(screen.getByRole("button", { name: "Save purpose" }));

      // Assert
      expect(updateAgent).toHaveBeenCalledWith("shop/qa-tester", { description: "Tests the checkout" });
      await waitFor(() => expect(screen.getByRole("button", { name: "Edit purpose" })).toHaveFocus());
    });

    it("does not overwrite what is being typed when the board refreshes", async () => {
      // Arrange
      const { update } = member();
      await userEvent.click(screen.getByRole("button", { name: "Edit purpose" }));
      await userEvent.type(screen.getByLabelText("Purpose"), " Daily.");

      // Act
      update([aMember({ description: "Something else" })]);

      // Assert
      expect(screen.getByLabelText("Purpose")).toHaveValue("Tries finished work the way a user would. Daily.");
    });

    it("leaves the purpose alone when the edit is discarded", async () => {
      // Arrange: any call to the server would fail the test's API client
      member();
      await userEvent.click(screen.getByRole("button", { name: "Edit purpose" }));
      await userEvent.type(screen.getByLabelText("Purpose"), " Daily.");

      // Act
      await userEvent.click(screen.getByRole("button", { name: "Discard" }));

      // Assert
      expect(screen.getByText("Tries finished work the way a user would.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Edit purpose" })).toHaveFocus();
    });

    it("keeps the text when saving fails", async () => {
      // Arrange
      member({}, { updateAgent: () => Promise.reject(new ApiError(0, "Can't reach the Agenthub server.")) });
      await userEvent.click(screen.getByRole("button", { name: "Edit purpose" }));
      await userEvent.type(screen.getByLabelText("Purpose"), " Daily.");

      // Act
      await userEvent.click(screen.getByRole("button", { name: "Save purpose" }));

      // Assert
      expect(await screen.findByRole("alert")).toHaveTextContent("Can't reach the Agenthub server.");
      expect(screen.getByLabelText("Purpose")).toHaveValue("Tries finished work the way a user would. Daily.");
    });
  });

  describe("notes", () => {
    it("says so while the notes are loading", () => {
      member({}, { memories: () => new Promise(() => undefined) });

      expect(screen.getByText("Loading its notes…")).toBeInTheDocument();
      expect(screen.queryByText("No notes yet.")).not.toBeInTheDocument();
    });

    it("shows why the notes could not be loaded, without calling them empty", async () => {
      // Arrange / Act
      member({}, { memories: () => Promise.reject(new ApiError(500, "The database is locked.")) });

      // Assert
      expect(await screen.findByRole("alert")).toHaveTextContent("The database is locked.");
      expect(screen.queryByText("No notes yet.")).not.toBeInTheDocument();
      expect(screen.queryByText("Loading its notes…")).not.toBeInTheDocument();
    });

    it("deletes one note and keeps the reader in the list", async () => {
      // Arrange
      const calls = notebook(aMemory({ id: 7, text: "Seed first." }), aMemory({ id: 8, text: "Use port 8951." }));
      member({}, calls);

      // Act
      await userEvent.click(await screen.findByRole("button", { name: "Delete note: Seed first." }));

      // Assert: the pressed button is gone, so focus moves to the heading of the list
      await waitFor(() => expect(screen.queryByText("Seed first.")).not.toBeInTheDocument());
      expect(calls.deleteMemory).toHaveBeenCalledWith(7);
      expect(screen.getByText("Use port 8951.")).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: "Its notes" })).toHaveFocus();
    });

    it("shows a failed delete next to the note", async () => {
      // Arrange
      member(
        {},
        {
          memories: () => Promise.resolve([aMemory({ text: "Seed first." })]),
          deleteMemory: () => Promise.reject(new ApiError(0, "Can't reach the Agenthub server.")),
        },
      );

      // Act
      await userEvent.click(await screen.findByRole("button", { name: "Delete note: Seed first." }));

      // Assert
      expect(await screen.findByRole("alert")).toHaveTextContent("Can't reach the Agenthub server.");
      expect(screen.getByText("Seed first.")).toBeInTheDocument();
    });
  });

  describe("leaving the team", () => {
    const askToRemove = () => userEvent.click(screen.getByRole("button", { name: "Remove from the team" }));
    const confirm = () => userEvent.click(screen.getByRole("button", { name: "Remove and delete its notes" }));

    it("says what is lost and what stays before it removes a member", async () => {
      // Arrange
      const removeAgent = vi.fn(() => Promise.resolve());
      const { onRemoved } = member({}, { removeAgent });

      // Act
      await askToRemove();

      // Assert
      const question = screen.getByRole("group", { name: /Remove shop\/qa-tester from the team\?/ });
      expect(question).toHaveTextContent("Its notes are deleted");
      expect(question).toHaveTextContent("tasks and handoffs stay");
      expect(question).toHaveTextContent("rejoins by itself if it works here again");
      expect(removeAgent).not.toHaveBeenCalled();

      // Act
      await confirm();

      // Assert
      expect(removeAgent).toHaveBeenCalledWith("shop/qa-tester");
      await waitFor(() => expect(onRemoved).toHaveBeenCalledOnce());
    });

    it("starts the confirmation on the harmless answer and returns focus after it", async () => {
      // Arrange
      member();
      await askToRemove();
      expect(screen.getByRole("button", { name: "Keep on the team" })).toHaveFocus();

      // Act
      await userEvent.keyboard("{Enter}");

      // Assert
      expect(screen.getByRole("button", { name: "Remove from the team" })).toHaveFocus();
    });

    it("stays open and says why when the member started working in the meantime", async () => {
      // Arrange: the board on screen has not caught up with the server yet
      const refusal = "'shop/qa-tester' is working right now. Try again when it is done.";
      const { onClose, onRemoved } = member({}, { removeAgent: () => Promise.reject(new ApiError(409, refusal)) });
      await askToRemove();

      // Act
      await confirm();

      // Assert
      expect(await screen.findByRole("alert")).toHaveTextContent(refusal);
      expect(onClose).not.toHaveBeenCalled();
      expect(onRemoved).not.toHaveBeenCalled();
    });

    it.each<[string, Partial<Agent>, string]>([
      [
        "is at work",
        { online: true, session: aSession(), current_task_ids: [2] },
        "It is working right now. You can remove it when it is done.",
      ],
      [
        "left a task unfinished",
        { current_task_ids: [2] },
        "It still holds #2. You can remove it once that is finished or taken back.",
      ],
    ])("does not offer to remove a member that %s", (_, agent, reason) => {
      member(agent);

      const button = screen.getByRole("button", { name: "Remove from the team" });
      expect(button).toBeDisabled();
      expect(button).toHaveAccessibleDescription(reason);
    });

    it.each<[string, Agent[]]>([
      ["is gone from the board", []],
      ["is an ordinary agent again", [aMember({ team: null })]],
    ])("says so when the member %s", (_, agents) => {
      // Arrange
      const { update } = member();

      // Act: it was removed in another window
      update(agents);

      // Assert
      expect(screen.getByText("Not on the team any more.")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Remove from the team" })).not.toBeInTheDocument();
    });
  });

  it("speaks of notes, never of the machinery behind them", async () => {
    // Arrange / Act
    member({}, { memories: () => Promise.resolve([aMemory()]) });
    await screen.findByText(/seeded database/);
    await userEvent.click(screen.getByRole("button", { name: "Remove from the team" }));

    // Assert
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("It writes these itself and reads them when it starts.");
    expect(dialog).not.toHaveTextContent(/memor|session|agent id/i);
  });
});
