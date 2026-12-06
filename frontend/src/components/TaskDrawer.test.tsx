import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Api, TaskDetail } from "../api";
import { ApiError } from "../api";
import { aDetail, aQuestion, aTask, renderWithApi } from "../test/harness";
import { TaskDrawer } from "./TaskDrawer";

const drawer = (detail: TaskDetail, calls: Partial<Api> = {}) => {
  const onClose = vi.fn();
  const onOpenTask = vi.fn();
  renderWithApi(<TaskDrawer taskId={detail.task.id} onClose={onClose} onOpenTask={onOpenTask} />, {
    task: () => Promise.resolve(detail),
    ...calls,
  });
  return { onClose, onOpenTask };
};

describe("TaskDrawer", () => {
  it("shows the task with a plain-language status", async () => {
    // Arrange / Act
    drawer(aDetail({ id: 5, title: "Add rate limiting", description: "Limit uploads to 10 per minute." }));

    // Assert
    expect(await screen.findByRole("heading", { name: "#5 Add rate limiting" })).toBeInTheDocument();
    expect(screen.getByText("Limit uploads to 10 per minute.")).toBeInTheDocument();
    expect(screen.getByText(/Any agent can claim it\./)).toBeInTheDocument();
  });

  it("says so when the task cannot be loaded", async () => {
    // Arrange / Act
    drawer(aDetail({ id: 5 }), { task: () => Promise.reject(new ApiError(404, "Task 5 does not exist.")) });

    // Assert
    expect(await screen.findByRole("alert")).toHaveTextContent("Task 5 does not exist.");
  });

  it("saves only the fields the owner changed", async () => {
    // Arrange: an agent may change the other fields while the form is open.
    const detail = aDetail({ id: 5, title: "Old title", description: "Brief", assignee: "alice" });
    const updateTask = vi.fn(() => Promise.resolve(detail.task));
    drawer(detail, { updateTask });
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));

    // Act
    const title = screen.getByLabelText("Title");
    await userEvent.clear(title);
    await userEvent.type(title, "New title");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    // Assert
    expect(updateTask).toHaveBeenCalledWith(5, { title: "New title" });
  });

  it("does not call the server when nothing was edited", async () => {
    // Arrange
    const updateTask = vi.fn();
    drawer(aDetail({ id: 5 }), { updateTask });
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));

    // Act
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    // Assert
    expect(await screen.findByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(updateTask).not.toHaveBeenCalled();
  });

  it("removes a reservation when the field is emptied", async () => {
    // Arrange
    const detail = aDetail({ id: 5, assignee: "alice" });
    const updateTask = vi.fn(() => Promise.resolve(detail.task));
    drawer(detail, { updateTask });
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));

    // Act
    await userEvent.clear(screen.getByLabelText("Reserved for"));
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    // Assert
    expect(updateTask).toHaveBeenCalledWith(5, { assignee: "" });
  });

  it("lets the owner take a task back from the agent holding it", async () => {
    // Arrange
    const detail = aDetail({
      id: 5,
      status: "in_progress",
      claimed_by: "alice",
      lease_expires_at: "2099-01-01T00:00:00Z",
    });
    const releaseTask = vi.fn(() => Promise.resolve(detail.task));
    drawer(detail, { releaseTask });

    // Act
    await userEvent.click(await screen.findByRole("button", { name: "Take back from alice" }));

    // Assert
    expect(releaseTask).toHaveBeenCalledWith(5, expect.stringContaining("Taken back by the owner"));
  });

  it("offers to reopen a finished task instead of cancelling it", async () => {
    // Arrange
    const detail = aDetail({ id: 5, status: "done", claimed_by: "alice", handoff: "All done." });
    const requeueTask = vi.fn(() => Promise.resolve(detail.task));
    drawer(detail, { requeueTask });

    // Act
    await userEvent.click(await screen.findByRole("button", { name: "Reopen" }));

    // Assert
    expect(requeueTask).toHaveBeenCalledWith(5);
    expect(screen.queryByRole("button", { name: "Cancel task" })).not.toBeInTheDocument();
    expect(screen.getByText("All done.")).toBeInTheDocument();
  });

  it("cancels an open task", async () => {
    // Arrange
    const detail = aDetail({ id: 5 });
    const cancelTask = vi.fn(() => Promise.resolve(detail.task));
    drawer(detail, { cancelTask });

    // Act
    await userEvent.click(await screen.findByRole("button", { name: "Cancel task" }));

    // Assert
    expect(cancelTask).toHaveBeenCalledWith(5);
  });

  it("addresses a comment to the agent working on the task", async () => {
    // Arrange: a broadcast would land in every agent's inbox.
    const detail = aDetail({
      id: 5,
      project_id: "api",
      status: "in_progress",
      claimed_by: "alice",
      lease_expires_at: "2099-01-01T00:00:00Z",
    });
    const sendMessage = vi.fn(() => Promise.reject(new ApiError(0, "not needed")));
    drawer(detail, { sendMessage });

    // Act
    await userEvent.type(await screen.findByLabelText("Comment on this task"), "Check the tests");
    await userEvent.click(screen.getByRole("button", { name: "Post comment" }));

    // Assert
    expect(sendMessage).toHaveBeenCalledWith({
      body: "Check the tests",
      recipient: "alice",
      project_id: "api",
      task_id: 5,
    });
  });

  it("links a pull request only when it is a web address", async () => {
    // Arrange: a javascript: link would run with the owner's token.
    drawer(aDetail({ id: 5, status: "done", handoff: "Shipped the fix.", branch: "fix", pr_url: "javascript:alert(1)" }));

    // Act
    await screen.findByText("Shipped the fix.");

    // Assert
    expect(screen.queryByRole("link", { name: "Pull request" })).not.toBeInTheDocument();
  });

  it("links a pull request with a web address", async () => {
    // Arrange / Act
    drawer(aDetail({ id: 5, status: "done", handoff: "Shipped the fix.", pr_url: "https://example.com/pr/1" }));

    // Assert
    expect(await screen.findByRole("link", { name: "Pull request" })).toHaveAttribute(
      "href",
      "https://example.com/pr/1",
    );
  });

  it("points the owner to an unanswered question", async () => {
    // Arrange / Act
    drawer(aDetail({ id: 5, status: "blocked" }, { questions: [aQuestion({ task_id: 5 })] }));

    // Assert
    expect(await screen.findByText(/Not answered yet/)).toBeInTheDocument();
    expect(screen.getByText(/Parked until you answer/)).toBeInTheDocument();
  });

  it("opens a prerequisite and closes on request", async () => {
    // Arrange
    const { onClose, onOpenTask } = drawer(aDetail({ id: 5, depends_on: [2], blocked_by: [2], ready: false }));

    // Act
    await userEvent.click(await screen.findByRole("button", { name: "#2" }));
    await userEvent.click(screen.getByRole("button", { name: "Close" }));

    // Assert
    expect(onOpenTask).toHaveBeenCalledWith(2);
    expect(onClose).toHaveBeenCalledOnce();
    expect(screen.getByText(/Held until #2 is done\./)).toBeInTheDocument();
  });

  it("lets the owner answer an open question directly inside the drawer", async () => {
    // Arrange
    const answerQuestion = vi.fn(() => Promise.resolve(aQuestion({ id: 9, status: "answered", answer: "Use UTC" })));
    drawer(
      aDetail(
        { id: 5, status: "blocked" },
        { questions: [aQuestion({ id: 9, task_id: 5, asked_by: "alice", body: "UTC or local?" })] },
      ),
      { answerQuestion },
    );

    // Act
    const input = await screen.findByLabelText("Answer question #9 from alice");
    await userEvent.type(input, "Use UTC");
    await userEvent.click(screen.getByRole("button", { name: "Send answer" }));

    // Assert
    expect(answerQuestion).toHaveBeenCalledWith(9, "Use UTC");
  });

  it("lets the owner edit prerequisite dependencies when open tasks are provided", async () => {
    // Arrange
    const detail = aDetail({ id: 5, project_id: "demo", depends_on: [] });
    const prereq = aTask({ id: 2, project_id: "demo", title: "Setup schema" });
    const updateTask = vi.fn(() => Promise.resolve(detail.task));
    renderWithApi(
      <TaskDrawer taskId={5} availableTasks={[prereq, detail.task]} onClose={vi.fn()} onOpenTask={vi.fn()} />,
      { task: () => Promise.resolve(detail), updateTask },
    );
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));

    // Act
    await userEvent.selectOptions(screen.getByLabelText("Start only after"), ["2"]);
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    // Assert
    expect(updateTask).toHaveBeenCalledWith(5, { depends_on: [2] });
  });
});
