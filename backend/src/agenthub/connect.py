"""Generate ready-to-paste MCP client configuration snippets."""

import json
from dataclasses import dataclass

from agenthub.errors import InvalidError


@dataclass(frozen=True)
class ClientTemplate:
    """Metadata describing a supported MCP client integration."""

    id: str
    label: str
    target: str


CLIENTS: tuple[ClientTemplate, ...] = (
    ClientTemplate("claude-code", "Claude Code", "Terminal command"),
    ClientTemplate("cursor", "Cursor", "~/.cursor/mcp.json"),
    ClientTemplate("copilot", "VS Code / Copilot", ".vscode/mcp.json"),
    ClientTemplate("codex", "Codex CLI", "~/.codex/config.toml"),
    ClientTemplate("gemini", "Gemini CLI", "~/.gemini/settings.json"),
    ClientTemplate("t3code", "T3 Code", "Settings → Tools → Add server"),
    ClientTemplate("stdio", "Stdio (Claude Desktop / Zed)", "mcpServers JSON"),
    ClientTemplate("chatgpt", "ChatGPT", "Custom connector URL"),
)

CLIENT_IDS: tuple[str, ...] = tuple(client.id for client in CLIENTS)


def _mcp_url(base_url: str) -> str:
    cleaned = base_url.rstrip("/")
    return cleaned if cleaned.endswith("/mcp") else f"{cleaned}/mcp"


def _base_origin(url: str) -> str:
    cleaned = url.rstrip("/")
    return cleaned[:-4] if cleaned.endswith("/mcp") else cleaned


def render_snippet(
    client: str,
    *,
    url: str,
    agent: str,
    token: str | None = None,
) -> str:
    """Return a copy-ready MCP configuration snippet for ``client``.

    Args:
        client: One of ``CLIENT_IDS``.
        url: Base board URL or full ``/mcp`` endpoint URL.
        agent: Agent name the client will identify as.
        token: Issued personal token, or None to emit a placeholder.

    Returns:
        Formatted command or configuration text.

    Raises:
        InvalidError: If ``client`` is not recognised.
    """
    mcp_url = _mcp_url(url)
    secret = token or "<AGENT_TOKEN>"

    if client == "claude-code":
        return (
            f"claude mcp add --transport http agenthub {mcp_url} "
            f'--header "Authorization: Bearer {secret}"'
        )

    if client == "cursor":
        payload = {
            "mcpServers": {
                "agenthub": {
                    "url": mcp_url,
                    "headers": {"Authorization": f"Bearer {secret}"},
                }
            }
        }
        return json.dumps(payload, indent=2)

    if client == "copilot":
        payload = {
            "servers": {
                "agenthub": {
                    "type": "http",
                    "url": mcp_url,
                    "headers": {"Authorization": f"Bearer {secret}"},
                }
            }
        }
        return json.dumps(payload, indent=2)

    if client == "codex":
        env_line = (
            f'export AGENTHUB_MCP_TOKEN="{secret}"\n\n'
            "# Add to ~/.codex/config.toml:\n"
        )
        toml_body = (
            "[mcp_servers.agenthub]\n"
            f'url = "{mcp_url}"\n'
            'bearer_token_env_var = "AGENTHUB_MCP_TOKEN"'
        )
        return env_line + toml_body

    if client == "gemini":
        payload = {
            "mcpServers": {
                "agenthub": {
                    "httpUrl": mcp_url,
                    "headers": {"Authorization": f"Bearer {secret}"},
                }
            }
        }
        return json.dumps(payload, indent=2)

    if client == "t3code":
        # Form values rather than JSON: T3 Code falls back to default settings
        # when its settings.json has a typo, so hand-editing it is risky.
        return (
            "# Not needed for Claude Code, Codex, Antigravity, Grok Build and OpenCode:\n"
            "# `agenthub setup` covers those.\n"
            "# T3 Code: Settings → Tools → Add server, choose URL, then Add header.\n"
            f"# All agents in T3 Code will share the board name '{agent}'.\n"
            "Name:   agenthub\n"
            f"URL:    {mcp_url}\n"
            "Header: Authorization\n"
            f"Value:  Bearer {secret}"
        )

    if client == "stdio":
        payload = {
            "mcpServers": {
                "agenthub": {
                    "command": "uvx",
                    "args": ["agenthub", "mcp", "--agent", agent],
                }
            }
        }
        return json.dumps(payload, indent=2)

    if client == "chatgpt":
        origin = _base_origin(mcp_url)
        return (
            "# Requires AGENTHUB_URL_KEY_AUTH=1 and HTTPS (tunnel or reverse proxy):\n"
            f"{origin}/k/{secret}/mcp"
        )

    supported = ", ".join(CLIENT_IDS)
    raise InvalidError(f"Unknown client '{client}'. Choose one of: {supported}.")
