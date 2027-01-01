"""Claude Code and Codex, which install plugins from a marketplace.

Any folder with the right file in it is a marketplace, so the generated one
holds exactly one plugin.
"""

import json
import os
import shlex
import tomllib
from pathlib import Path

from agenthub.hosts.base import (
    DESCRIPTION,
    HOOK_SECONDS,
    PLUGIN,
    BoardLink,
    Host,
    Run,
    as_json,
    checked,
    hook_command,
    manifest,
    shared_files,
    tool_server,
)

MARKETPLACE = "agenthub-local"
_SELECTOR = f"{PLUGIN}@{MARKETPLACE}"
# Codex allows its last two hooks no more than this.
_FINAL_HOOK_SECONDS = 3
# The start hooks hand the agent its name, and nothing runs after the end.
_AGENT_WAITS_FOR = frozenset({"SessionStart", "SubagentStart", "SessionEnd"})

_SHARED_EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PostToolUse",
    "PermissionRequest",
    "Stop",
    "Interrupt",
    "SessionEnd",
)
_CLAUDE_EVENTS = (
    *_SHARED_EVENTS,
    "PostToolUseFailure",
    "PermissionDenied",
    "Notification",
    "StopFailure",
    "SubagentStart",
    "SubagentStop",
)


def _hooks(link: BoardLink, *, kind: str, root: str, events: tuple[str, ...]) -> str:
    command = hook_command(link, script=f'"${{{root}}}/hooks/agenthub_hook.py"', kind=kind)

    def entry(event: str) -> dict[str, object]:
        final = event in {"SessionEnd", "Interrupt"}
        return {
            "type": "command",
            "command": command,
            "timeout": _FINAL_HOOK_SECONDS if final else HOOK_SECONDS,
            **({} if event in _AGENT_WAITS_FOR else {"async": True}),
        }

    return as_json({"hooks": {event: [{"hooks": [entry(event)]}] for event in events}})


def _tools(link: BoardLink) -> str:
    return as_json({"mcpServers": {"agenthub": tool_server(link)}})


def _claude_files(link: BoardLink) -> dict[str, str]:
    plugin = {"name": PLUGIN, "source": f"./{PLUGIN}", "description": DESCRIPTION}
    marketplace = {"name": MARKETPLACE, "owner": {"name": "Agenthub"}, "plugins": [plugin]}
    return {
        ".claude-plugin/marketplace.json": as_json(marketplace),
        f"{PLUGIN}/.claude-plugin/plugin.json": manifest(),
        f"{PLUGIN}/.mcp.json": _tools(link),
        f"{PLUGIN}/hooks/hooks.json": _hooks(
            link, kind="claude", root="CLAUDE_PLUGIN_ROOT", events=_CLAUDE_EVENTS
        ),
        **shared_files(),
    }


def _codex_files(link: BoardLink) -> dict[str, str]:
    plugin = {"name": PLUGIN, "source": {"source": "local", "path": f"./{PLUGIN}"}}
    return {
        ".agents/plugins/marketplace.json": as_json({"name": MARKETPLACE, "plugins": [plugin]}),
        # Claude Code finds these two by itself; Codex wants to be told.
        f"{PLUGIN}/.codex-plugin/plugin.json": manifest(
            skills="./skills/", mcpServers="./.mcp.json"
        ),
        f"{PLUGIN}/.mcp.json": _tools(link),
        f"{PLUGIN}/hooks/hooks.json": _hooks(
            link, kind="codex", root="PLUGIN_ROOT", events=_SHARED_EVENTS
        ),
        **shared_files(),
    }


def _install(command: str, verb: str, run: Run, root: Path) -> None:
    checked(run, command, "plugin", "marketplace", "add", str(root))
    checked(run, command, "plugin", verb, _SELECTOR)


def _remove(command: str, verb: str, run: Run) -> None:
    # Fails when the plugin was already removed by hand, which is fine:
    # removing the marketplace is what has to succeed.
    run([command, "plugin", verb, _SELECTOR])
    checked(run, command, "plugin", "marketplace", "remove", MARKETPLACE)


def _knows_marketplace(command: str, run: Run) -> bool:
    return MARKETPLACE in run([command, "plugin", "marketplace", "list"]).stdout


def claude_entries() -> list[str]:
    """Find agenthub servers that were added to Claude Code by hand."""
    folder = os.environ.get("CLAUDE_CONFIG_DIR")
    path = (Path(folder) if folder else Path.home()) / ".claude.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    advice = []
    if PLUGIN in config.get("mcpServers", {}):
        advice.append("claude mcp remove agenthub --scope user")
    for project, entry in config.get("projects", {}).items():
        if PLUGIN in entry.get("mcpServers", {}):
            command = "claude mcp remove agenthub --scope local"
            advice.append(f"cd {shlex.quote(project)} && {command}")
    return advice


def _codex_entries() -> list[str]:
    folder = os.environ.get("CODEX_HOME")
    path = (Path(folder) if folder else Path.home() / ".codex") / "config.toml"
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    return ["codex mcp remove agenthub"] if PLUGIN in config.get("mcp_servers", {}) else []


CLAUDE_CODE = Host(
    id="claude-code",
    kind="claude",
    label="Claude Code",
    command="claude",
    next_step="Type /reload-plugins in open sessions, or restart them, to connect them.",
    files=_claude_files,
    install=lambda run, root: _install("claude", "install", run, root),
    remove=lambda run: _remove("claude", "uninstall", run),
    is_connected=lambda run: _knows_marketplace("claude", run),
    entries_made_by_hand=claude_entries,
)

CODEX = Host(
    id="codex",
    kind="codex",
    label="Codex",
    command="codex",
    next_step=(
        "The next time you start `codex`, it asks you to review the new hooks (or type"
        " /hooks). Its sessions show up once you trust them."
    ),
    files=_codex_files,
    install=lambda run, root: _install("codex", "add", run, root),
    remove=lambda run: _remove("codex", "remove", run),
    is_connected=lambda run: _knows_marketplace("codex", run),
    entries_made_by_hand=_codex_entries,
)
