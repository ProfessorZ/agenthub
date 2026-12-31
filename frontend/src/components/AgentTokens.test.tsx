import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Agent, AgentToken, Api } from "../api";
import { ApiError } from "../api";
import { aMember, anAgent, renderWithApi } from "../test/harness";
import { AgentTokensDialog } from "./AgentTokens";

const held = (agent: string): AgentToken => ({ agent, created_at: "2026-01-01T10:00:00Z" });

const dialog = (calls: Partial<Api>, agents: Agent[] = []) =>
  renderWithApi(<AgentTokensDialog agents={agents} onClose={vi.fn()} />, {
    agentTokens: () => Promise.resolve([]),
    ...calls,
  });

describe("AgentTokensDialog", () => {
  it("explains what happens while no agent has a token", async () => {
    // Arrange / Act
    dialog({});

    // Assert
    expect(await screen.findByText(/No agent has a personal token yet/)).toBeInTheDocument();
  });

  it("lists the agents that hold a token", async () => {
    // Arrange / Act
    dialog({ agentTokens: () => Promise.resolve([held("alice"), held("bob")]) });

    // Assert
    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(screen.getByText("bob")).toBeInTheDocument();
  });

  it("does not suggest a token for a team member, also while it is away", () => {
    // Arrange / Act: a token for its name would lock the member out
    dialog({}, [aMember(), anAgent({ id: "cursor" })]);

    // Assert
    const suggestions = [...document.querySelectorAll("datalist option")];
    expect(suggestions.map((option) => option.getAttribute("value"))).toEqual(["cursor"]);
  });

  it("shows a new token once, for the trimmed name", async () => {
    // Arrange
    const issueAgentToken = vi.fn((agent: string) => Promise.resolve({ agent, token: "tok-123" }));
    dialog({ issueAgentToken });

    // Act
    await userEvent.type(screen.getByLabelText("Agent name"), " alice ");
    await userEvent.click(screen.getByRole("button", { name: "Issue token" }));

    // Assert
    expect(issueAgentToken).toHaveBeenCalledWith("alice");
    expect(await screen.findByText("tok-123")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("can't be shown again");
    await waitFor(() => expect(screen.getByLabelText("Agent name")).toHaveValue(""));
  });

  it("copies the token to the clipboard", async () => {
    // Arrange
    const user = userEvent.setup();
    dialog({ issueAgentToken: (agent) => Promise.resolve({ agent, token: "tok-123" }) });
    await user.type(screen.getByLabelText("Agent name"), "alice");
    await user.click(screen.getByRole("button", { name: "Issue token" }));

    // Act
    await user.click(await screen.findByRole("button", { name: "Copy token" }));

    // Assert
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe("tok-123");
  });

  it("revokes a token", async () => {
    // Arrange
    const revokeAgentToken = vi.fn(() => Promise.resolve());
    dialog({ agentTokens: () => Promise.resolve([held("alice")]), revokeAgentToken });

    // Act
    await userEvent.click(await screen.findByRole("button", { name: "Revoke token of alice" }));

    // Assert
    expect(revokeAgentToken).toHaveBeenCalledWith("alice");
  });

  it("replaces a token and shows the new one", async () => {
    // Arrange
    const issueAgentToken = vi.fn((agent: string) => Promise.resolve({ agent, token: "tok-new" }));
    dialog({ agentTokens: () => Promise.resolve([held("alice")]), issueAgentToken });

    // Act
    await userEvent.click(await screen.findByRole("button", { name: "Replace token of alice" }));

    // Assert
    expect(issueAgentToken).toHaveBeenCalledWith("alice");
    expect(await screen.findByText("tok-new")).toBeInTheDocument();
  });

  it("explains a refused name", async () => {
    // Arrange
    dialog({
      issueAgentToken: () => Promise.reject(new ApiError(422, "The name 'owner' is reserved.")),
    });

    // Act
    await userEvent.type(screen.getByLabelText("Agent name"), "owner");
    await userEvent.click(screen.getByRole("button", { name: "Issue token" }));

    // Assert
    expect(await screen.findByRole("alert")).toHaveTextContent("The name 'owner' is reserved.");
  });

  it("shows tabbed client setup snippets with keyboard navigation and clipboard copy", async () => {
    // Arrange
    const user = userEvent.setup();
    dialog({ issueAgentToken: (agent) => Promise.resolve({ agent, token: "tok-999" }) });
    await user.type(screen.getByLabelText("Agent name"), "cursor@laptop");
    await user.click(screen.getByRole("button", { name: "Issue token" }));

    // Act: switch from Claude Code to Cursor using ArrowRight
    const claudeTab = await screen.findByRole("tab", { name: "Claude Code" });
    expect(claudeTab).toHaveAttribute("aria-selected", "true");
    claudeTab.focus();
    await user.keyboard("{ArrowRight}");

    // Assert
    const cursorTab = screen.getByRole("tab", { name: "Cursor" });
    expect(cursorTab).toHaveAttribute("aria-selected", "true");
    expect(cursorTab).toHaveFocus();
    const panel = screen.getByRole("tabpanel", { name: "Cursor" });
    expect(panel).toHaveTextContent("mcpServers");
    expect(panel).toHaveTextContent("Bearer tok-999");

    // Act: copy the Cursor snippet
    await user.click(screen.getByRole("button", { name: "Copy snippet for Cursor" }));
    expect(await navigator.clipboard.readText()).toContain('"mcpServers"');
  });
});
