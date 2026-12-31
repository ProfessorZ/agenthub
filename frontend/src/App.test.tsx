import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";
import { aDetail, aMember, aProject } from "./test/harness";

const last_result = { task_id: 12, title: "Add retries", finished_at: "2026-01-01T10:00:00Z" };

/** What the server has to say to a board with one absent team member. */
const ANSWERS: Record<string, unknown> = {
  "/api/me": { owner: "owner", lease_minutes: 30 },
  "/api/projects": [aProject({ id: "shop", name: "Shop" })],
  "/api/agents": [aMember({ last_result })],
  "/api/agents/shop%2Fqa-tester/memories": [],
  "/api/tasks/12": aDetail({ id: 12, title: "Add retries", status: "done" }),
};

describe("App", () => {
  beforeEach(() => {
    window.localStorage.setItem("agenthub.token", "secret");
    vi.stubGlobal("fetch", (path: string) =>
      Promise.resolve(Response.json(ANSWERS[path.split("?")[0] ?? ""] ?? [])),
    );
  });
  afterEach(() => {
    window.localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("leads from a member's desk to its last task and back", async () => {
    // Arrange
    render(
      <QueryClientProvider client={new QueryClient()}>
        <App />
      </QueryClientProvider>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "Office" }));
    const desk = await screen.findByRole("button", { name: /^shop\/qa-tester, team member/ });

    // Act
    await userEvent.click(desk);
    await userEvent.click(await screen.findByRole("button", { name: "#12 Add retries" }));

    // Assert: the task takes the dialog's place instead of stacking on top of it
    expect(await screen.findByRole("dialog", { name: "#12 Add retries" })).toBeInTheDocument();
    expect(screen.getAllByRole("dialog")).toHaveLength(1);

    // Act
    await userEvent.click(screen.getByRole("button", { name: "Close" }));

    // Assert
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(desk).toHaveFocus();
  });

  it("keeps the keyboard focus on the page when a member and its desk are gone", async () => {
    // Arrange: a server that forgets the member once it is removed
    let team: unknown = ANSWERS["/api/agents"];
    vi.stubGlobal("fetch", (path: string, request?: RequestInit) => {
      if (request?.method === "DELETE") {
        team = [];
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      const route = path.split("?")[0] ?? "";
      return Promise.resolve(Response.json(route === "/api/agents" ? team : (ANSWERS[route] ?? [])));
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <App />
      </QueryClientProvider>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "Office" }));
    await userEvent.click(await screen.findByRole("button", { name: /^shop\/qa-tester, team member/ }));

    // Act
    await userEvent.click(await screen.findByRole("button", { name: "Remove from the team" }));
    await userEvent.click(screen.getByRole("button", { name: "Remove and delete its notes" }));

    // Assert
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /team member/ })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "Office" })).toHaveFocus();
  });
});
