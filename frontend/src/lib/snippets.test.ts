import { describe, expect, it } from "vitest";

import { buildClientSnippets } from "./snippets";

describe("buildClientSnippets", () => {
  it("generates copy-ready configs for every supported MCP client", () => {
    const snippets = buildClientSnippets("http://127.0.0.1:8787", "cursor@laptop", "tok-secret");
    const byId = Object.fromEntries(snippets.map((item) => [item.id, item]));

    expect(byId["claude-code"]?.code).toContain("http://127.0.0.1:8787/mcp");
    expect(byId["claude-code"]?.code).toContain("Bearer tok-secret");

    const cursorJson = JSON.parse(byId.cursor?.code ?? "{}");
    expect(cursorJson.mcpServers.agenthub.url).toBe("http://127.0.0.1:8787/mcp");
    expect(cursorJson.mcpServers.agenthub.headers.Authorization).toBe("Bearer tok-secret");

    const copilotJson = JSON.parse(byId.copilot?.code ?? "{}");
    expect(copilotJson.servers.agenthub.type).toBe("http");
    expect(copilotJson.servers.agenthub.url).toBe("http://127.0.0.1:8787/mcp");

    expect(byId.codex?.code).toContain('export AGENTHUB_MCP_TOKEN="tok-secret"');
    expect(byId.codex?.code).toContain('url = "http://127.0.0.1:8787/mcp"');

    const geminiJson = JSON.parse(byId.gemini?.code ?? "{}");
    expect(geminiJson.mcpServers.agenthub.httpUrl).toBe("http://127.0.0.1:8787/mcp");

    const stdioJson = JSON.parse(byId.stdio?.code ?? "{}");
    expect(stdioJson.mcpServers.agenthub.args).toEqual(["agenthub", "mcp", "--agent", "cursor@laptop"]);

    expect(byId.chatgpt?.code).toBe("http://127.0.0.1:8787/k/tok-secret/mcp");
  });

  it("lists the values T3 Code asks for when you add a server", () => {
    // Act
    const snippets = buildClientSnippets("http://127.0.0.1:8787", "t3code@laptop", "tok-secret");
    const t3code = snippets.find((item) => item.id === "t3code");

    // Assert
    expect(t3code?.target).toContain("Settings → Tools → Add server");
    expect(t3code?.target).toContain("choose URL");
    expect(t3code?.target).toContain("share the name t3code@laptop");
    expect(t3code?.code.split("\n")).toEqual([
      "Name:   agenthub",
      "URL:    http://127.0.0.1:8787/mcp",
      "Header: Authorization",
      "Value:  Bearer tok-secret",
    ]);
  });

  it("avoids doubling /mcp when the origin already includes it", () => {
    const snippets = buildClientSnippets("https://board.example.com/mcp/", "alice", "tok");
    const cursor = snippets.find((item) => item.id === "cursor");
    const chatgpt = snippets.find((item) => item.id === "chatgpt");

    expect(cursor?.code).toContain("https://board.example.com/mcp");
    expect(cursor?.code).not.toContain("/mcp/mcp");
    expect(chatgpt?.code).toBe("https://board.example.com/k/tok/mcp");
  });
});
