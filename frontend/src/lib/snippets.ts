/** Copy-ready MCP client setup snippets generated for a freshly issued agent token. */

export type ClientId =
  | "claude-code"
  | "cursor"
  | "copilot"
  | "codex"
  | "gemini"
  | "t3code"
  | "stdio"
  | "chatgpt";

export interface ClientSnippet {
  id: ClientId;
  label: string;
  /** Where the user runs or pastes this snippet. */
  target: string;
  code: string;
}

const mcpUrl = (origin: string): string => {
  const cleaned = origin.replace(/\/+$/, "");
  return cleaned.endsWith("/mcp") ? cleaned : `${cleaned}/mcp`;
};

const baseOrigin = (origin: string): string => {
  const cleaned = origin.replace(/\/+$/, "");
  return cleaned.endsWith("/mcp") ? cleaned.slice(0, -4) : cleaned;
};

/**
 * Build copy-paste configuration snippets for every major MCP coding client.
 *
 * @param origin - Board origin (e.g. ``window.location.origin``).
 * @param agent - Agent name the personal token belongs to.
 * @param token - Newly issued personal token secret.
 * @returns Ordered list of client setup snippets.
 */
export const buildClientSnippets = (
  origin: string,
  agent: string,
  token: string,
): ClientSnippet[] => {
  const url = mcpUrl(origin);
  const root = baseOrigin(origin);

  return [
    {
      id: "claude-code",
      label: "Claude Code",
      target: "Run in your terminal",
      code: `claude mcp add --transport http agenthub ${url} --header "Authorization: Bearer ${token}"`,
    },
    {
      id: "cursor",
      label: "Cursor",
      target: "Add to ~/.cursor/mcp.json",
      code: JSON.stringify(
        {
          mcpServers: {
            agenthub: {
              url,
              headers: { Authorization: `Bearer ${token}` },
            },
          },
        },
        null,
        2,
      ),
    },
    {
      id: "copilot",
      label: "VS Code / Copilot",
      target: "Add to .vscode/mcp.json",
      code: JSON.stringify(
        {
          servers: {
            agenthub: {
              type: "http",
              url,
              headers: { Authorization: `Bearer ${token}` },
            },
          },
        },
        null,
        2,
      ),
    },
    {
      id: "codex",
      label: "Codex CLI",
      target: "Export token & add to ~/.codex/config.toml",
      code: [
        `export AGENTHUB_MCP_TOKEN="${token}"`,
        "",
        "[mcp_servers.agenthub]",
        `url = "${url}"`,
        'bearer_token_env_var = "AGENTHUB_MCP_TOKEN"',
      ].join("\n"),
    },
    {
      id: "gemini",
      label: "Gemini CLI",
      target: "Add to ~/.gemini/settings.json",
      code: JSON.stringify(
        {
          mcpServers: {
            agenthub: {
              httpUrl: url,
              headers: { Authorization: `Bearer ${token}` },
            },
          },
        },
        null,
        2,
      ),
    },
    {
      id: "t3code",
      label: "T3 Code",
      target: `Not needed for Claude Code, Codex, Antigravity, Grok Build and OpenCode: run agenthub setup for those. Settings → Tools → Add server, choose URL, then Add header. All agents in T3 Code will share the name ${agent}.`,
      // Form values rather than JSON: T3 Code falls back to default settings
      // when its settings.json has a typo, so hand-editing it is risky.
      code: [
        "Name:   agenthub",
        `URL:    ${url}`,
        "Header: Authorization",
        `Value:  Bearer ${token}`,
      ].join("\n"),
    },
    {
      id: "stdio",
      label: "Stdio",
      target: "Claude Desktop / Zed (local DB, no HTTP server required)",
      code: JSON.stringify(
        {
          mcpServers: {
            agenthub: {
              command: "uvx",
              args: ["agenthub", "mcp", "--agent", agent],
            },
          },
        },
        null,
        2,
      ),
    },
    {
      id: "chatgpt",
      label: "ChatGPT",
      target: "Custom connector URL (requires HTTPS + AGENTHUB_URL_KEY_AUTH=1)",
      code: `${root}/k/${token}/mcp`,
    },
  ];
};
