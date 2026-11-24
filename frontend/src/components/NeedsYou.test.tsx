import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Question } from "../api";
import { ApiError } from "../api";
import { aProject, aQuestion, aTask, renderWithApi } from "../test/harness";
import { NeedsYou } from "./NeedsYou";

const answered = (question: Question): Promise<Question> => Promise.resolve({ ...question, status: "answered" });

describe("NeedsYou", () => {
  it("stays out of the way when nothing is waiting", () => {
    // Arrange / Act
    const { container } = renderWithApi(<NeedsYou questions={[]} tasks={[]} projects={[]} onOpenTask={vi.fn()} />);

    // Assert
    expect(container).toBeEmptyDOMElement();
  });

  it("counts what is waiting in its heading", () => {
    // Arrange / Act
    renderWithApi(
      <NeedsYou
        questions={[aQuestion({ id: 1 }), aQuestion({ id: 2 })]}
        tasks={[]}
        projects={[aProject()]}
        onOpenTask={vi.fn()}
      />,
    );

    // Assert
    expect(screen.getByRole("heading", { name: "2 things need you" })).toBeInTheDocument();
  });

  it("sends a typed answer to the question it belongs to", async () => {
    // Arrange
    const question = aQuestion({ id: 9 });
    const answerQuestion = vi.fn(() => answered(question));
    renderWithApi(<NeedsYou questions={[question]} tasks={[]} projects={[aProject()]} onOpenTask={vi.fn()} />, {
      answerQuestion,
    });
    const send = screen.getByRole("button", { name: "Send answer" });

    // Act
    const disabledWhenEmpty = send.hasAttribute("disabled");
    await userEvent.type(screen.getByLabelText("Answer to alice"), "Use Postgres");
    await userEvent.click(send);

    // Assert
    expect(disabledWhenEmpty).toBe(true);
    expect(answerQuestion).toHaveBeenCalledWith(9, "Use Postgres");
  });

  it("settles an approval with one click", async () => {
    // Arrange
    const question = aQuestion({ id: 4, kind: "approval", body: "May I delete the old table?" });
    const answerQuestion = vi.fn(() => answered(question));
    renderWithApi(<NeedsYou questions={[question]} tasks={[]} projects={[aProject()]} onOpenTask={vi.fn()} />, {
      answerQuestion,
    });

    // Act
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));

    // Assert
    expect(answerQuestion).toHaveBeenCalledWith(4, "Approved.");
  });

  it("attaches the owner's note to a declined approval", async () => {
    // Arrange
    const question = aQuestion({ id: 4, kind: "approval" });
    const answerQuestion = vi.fn(() => answered(question));
    renderWithApi(<NeedsYou questions={[question]} tasks={[]} projects={[aProject()]} onOpenTask={vi.fn()} />, {
      answerQuestion,
    });

    // Act
    await userEvent.type(screen.getByLabelText("Answer to alice"), "Keep it for now");
    await userEvent.click(screen.getByRole("button", { name: "Decline" }));

    // Assert
    expect(answerQuestion).toHaveBeenCalledWith(4, "Declined. Keep it for now");
  });

  it("shows why an answer could not be saved", async () => {
    // Arrange
    const answerQuestion = vi.fn(() => Promise.reject(new ApiError(409, "Question 1 is already answered.")));
    renderWithApi(<NeedsYou questions={[aQuestion()]} tasks={[]} projects={[aProject()]} onOpenTask={vi.fn()} />, {
      answerQuestion,
    });

    // Act
    await userEvent.type(screen.getByLabelText("Answer to alice"), "Use Postgres");
    await userEvent.click(screen.getByRole("button", { name: "Send answer" }));

    // Assert
    expect(await screen.findByRole("alert")).toHaveTextContent("Question 1 is already answered.");
  });

  it("keeps the answer buttons next to the gist of a long question", () => {
    // Arrange
    const body = "May I delete branch x?\n\nWhat I checked:\n- merged into main\n- no stashes\n\nRecovery: `git branch x abc`";

    // Act
    const { container } = renderWithApi(
      <NeedsYou
        questions={[aQuestion({ kind: "approval", body })]}
        tasks={[]}
        projects={[aProject()]}
        onOpenTask={vi.fn()}
      />,
    );

    // Assert: the details wait behind a toggle instead of pushing Approve off screen.
    expect(container.textContent).toContain("May I delete branch x?");
    expect(container.textContent).not.toContain("no stashes");
    expect(screen.getByRole("button", { name: "Show the full question" })).toBeInTheDocument();
  });

  it("confirms which question the answer went to, even after the card is gone", async () => {
    // Arrange
    const question = aQuestion({ id: 3, kind: "approval", asked_by: "bot@repo", task_id: 8 });
    const tasks = [aTask({ id: 8, title: "Remove the stale branch", status: "blocked" })];
    const answerQuestion = vi.fn(() => answered(question));
    const view = renderWithApi(
      <NeedsYou questions={[question]} tasks={tasks} projects={[aProject()]} onOpenTask={vi.fn()} />,
      { answerQuestion },
    );

    // Act
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    view.rerender(<NeedsYou questions={[]} tasks={tasks} projects={[aProject()]} onOpenTask={vi.fn()} />);

    // Assert
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("bot@repo");
    expect(status).toHaveTextContent("#8 Remove the stale branch");
    expect(status).toHaveTextContent("Approved.");
  });

  it("lets the owner dismiss the confirmation", async () => {
    // Arrange
    const question = aQuestion({ kind: "approval" });
    const answerQuestion = vi.fn(() => answered(question));
    const view = renderWithApi(
      <NeedsYou questions={[question]} tasks={[]} projects={[aProject()]} onOpenTask={vi.fn()} />,
      { answerQuestion },
    );
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    view.rerender(<NeedsYou questions={[]} tasks={[]} projects={[aProject()]} onOpenTask={vi.fn()} />);

    // Act
    await userEvent.click(await screen.findByRole("button", { name: "Dismiss" }));

    // Assert
    expect(view.container).toBeEmptyDOMElement();
  });

  it("links to the parked task and says it is waiting", async () => {
    // Arrange
    const onOpenTask = vi.fn();
    renderWithApi(
      <NeedsYou
        questions={[aQuestion({ task_id: 3 })]}
        tasks={[aTask({ id: 3, title: "Migrate data", status: "blocked" })]}
        projects={[aProject({ name: "Billing" })]}
        onOpenTask={onOpenTask}
      />,
    );

    // Act
    await userEvent.click(screen.getByRole("button", { name: "#3 Migrate data" }));

    // Assert
    expect(onOpenTask).toHaveBeenCalledWith(3);
    expect(screen.getByText(/in Billing/)).toBeInTheDocument();
    expect(screen.getByText("The task is parked until you answer.")).toBeInTheDocument();
  });
});
