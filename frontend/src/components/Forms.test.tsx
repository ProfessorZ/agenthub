import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api";
import { aProject, aTask, renderWithApi } from "../test/harness";
import { NewProjectDialog, NewTaskDialog } from "./Forms";

const PROJECTS = [aProject({ id: "api", name: "API" }), aProject({ id: "web", name: "Web" })];

describe("NewTaskDialog", () => {
  it("queues a task in the project the board is showing", async () => {
    // Arrange
    const createTask = vi.fn(() => Promise.resolve(aTask()));
    const onClose = vi.fn();
    renderWithApi(<NewTaskDialog projects={PROJECTS} projectId="web" onClose={onClose} />, {
      createTask,
      openTasks: () => Promise.resolve([]),
    });

    // Act
    await userEvent.type(screen.getByLabelText("Title"), "Add dark mode");
    await userEvent.type(screen.getByLabelText("Brief"), "Follow the system setting.");
    await userEvent.selectOptions(screen.getByLabelText("Priority"), "high");
    await userEvent.type(screen.getByLabelText("Reserve for"), " alice ");
    await userEvent.click(screen.getByRole("button", { name: "Queue task" }));

    // Assert
    expect(createTask).toHaveBeenCalledWith({
      project_id: "web",
      title: "Add dark mode",
      description: "Follow the system setting.",
      priority: "high",
      assignee: "alice",
      depends_on: [],
    });
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  });

  it("leaves the task open to anyone when no agent is named", async () => {
    // Arrange
    const createTask = vi.fn(() => Promise.resolve(aTask()));
    renderWithApi(<NewTaskDialog projects={PROJECTS} projectId={null} onClose={vi.fn()} />, {
      createTask,
      openTasks: () => Promise.resolve([]),
    });

    // Act
    await userEvent.type(screen.getByLabelText("Title"), "Add dark mode");
    await userEvent.click(screen.getByRole("button", { name: "Queue task" }));

    // Assert
    expect(createTask).toHaveBeenCalledWith(expect.objectContaining({ project_id: "api", assignee: null }));
  });

  it("falls back to an existing project when the shown one was archived", () => {
    // Arrange / Act
    renderWithApi(<NewTaskDialog projects={PROJECTS} projectId="gone" onClose={vi.fn()} />, {
      openTasks: () => Promise.resolve([]),
    });

    // Assert
    expect(screen.getByLabelText("Project")).toHaveValue("api");
  });

  it("drops chosen prerequisites when the project changes", async () => {
    // Arrange: they belong to the other project and would be sent unseen.
    const createTask = vi.fn(() => Promise.resolve(aTask()));
    const openTasks = vi.fn((projectId: string | null) =>
      Promise.resolve(projectId === "api" ? [aTask({ id: 3, title: "Set up CI" })] : []),
    );
    renderWithApi(<NewTaskDialog projects={PROJECTS} projectId="api" onClose={vi.fn()} />, {
      createTask,
      openTasks,
    });
    await userEvent.selectOptions(await screen.findByLabelText("Start only after"), "3");

    // Act
    await userEvent.selectOptions(screen.getByLabelText("Project"), "web");
    await userEvent.type(screen.getByLabelText("Title"), "Add dark mode");
    await userEvent.click(screen.getByRole("button", { name: "Queue task" }));

    // Assert
    expect(createTask).toHaveBeenCalledWith(expect.objectContaining({ project_id: "web", depends_on: [] }));
  });

  it("sends the chosen prerequisites", async () => {
    // Arrange
    const createTask = vi.fn(() => Promise.resolve(aTask()));
    renderWithApi(<NewTaskDialog projects={PROJECTS} projectId="api" onClose={vi.fn()} />, {
      createTask,
      openTasks: () => Promise.resolve([aTask({ id: 3, title: "Set up CI" })]),
    });

    // Act
    await userEvent.selectOptions(await screen.findByLabelText("Start only after"), "3");
    await userEvent.type(screen.getByLabelText("Title"), "Add dark mode");
    await userEvent.click(screen.getByRole("button", { name: "Queue task" }));

    // Assert
    expect(createTask).toHaveBeenCalledWith(expect.objectContaining({ depends_on: [3] }));
  });

  it("keeps the dialog open and explains a refusal", async () => {
    // Arrange
    const onClose = vi.fn();
    renderWithApi(<NewTaskDialog projects={PROJECTS} projectId="api" onClose={onClose} />, {
      createTask: () => Promise.reject(new ApiError(422, "Title must be at most 200 characters.")),
      openTasks: () => Promise.resolve([]),
    });

    // Act
    await userEvent.type(screen.getByLabelText("Title"), "Too long");
    await userEvent.click(screen.getByRole("button", { name: "Queue task" }));

    // Assert
    expect(await screen.findByRole("alert")).toHaveTextContent("Title must be at most 200 characters.");
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("NewProjectDialog", () => {
  it("creates the project and switches the board to it", async () => {
    // Arrange
    const createProject = vi.fn(() => Promise.resolve(aProject({ id: "billing", name: "Billing" })));
    const onCreated = vi.fn();
    const onClose = vi.fn();
    renderWithApi(<NewProjectDialog onClose={onClose} onCreated={onCreated} />, { createProject });

    // Act
    await userEvent.type(screen.getByLabelText("Name"), "Billing");
    await userEvent.click(screen.getByRole("button", { name: "Add project" }));

    // Assert: an empty repository field is sent as "none", not as "".
    expect(createProject).toHaveBeenCalledWith({ name: "Billing", description: "", repo_url: null });
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith("billing"));
    expect(onClose).toHaveBeenCalledOnce();
  });
});
