"""Grok Build, xAI's `grok`.

Grok also loads the plugins that are installed in Claude Code. Both plugins
have the same name on purpose: then Grok uses only its own copy, and a session
is not reported twice.
"""

import os
import tomllib
from contextlib import suppress
from pathlib import Path

from agenthub.hosts.base import (
    HOOK_FILE,
    HOOK_SECONDS,
    PLUGIN,
    BoardLink,
    Host,
    Run,
    SetupError,
    as_json,
    checked,
    hook_command,
    listed_plugins,
    manifest,
    shared_files,
    tool_server,
)
from agenthub.hosts.marketplace import claude_entries

_EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PostToolUse",
    "PostToolUseFailure",
    "PermissionDenied",
    "Notification",
    "Stop",
    "StopFailure",
    "StopCancelled",
    "SubagentStart",
    "SubagentStop",
    "SessionEnd",
)
# Each uninstall removes one copy, and a copy from another data folder is kept
# next to the current one.
_MOST_COPIES = 5


def _files(link: BoardLink) -> dict[str, str]:
    script = f'"${{GROK_PLUGIN_ROOT}}/hooks/{HOOK_FILE}"'
    # Python exits with 2 if the script is missing, which Grok reads as "refuse
    # this prompt".
    command = f"{hook_command(link, script=script, kind='grok')} || true"
    handler = {"type": "command", "command": command, "timeout": HOOK_SECONDS}
    # Grok ignores what a start hook prints. The tool server tells the model the
    # session's name instead.
    server = tool_server(link, "--session-of", "grok")
    return {
        f"{PLUGIN}/plugin.json": manifest(),
        f"{PLUGIN}/.mcp.json": as_json({"mcpServers": {"agenthub": server}}),
        f"{PLUGIN}/hooks/hooks.json": as_json(
            {"hooks": {event: [{"hooks": [handler]}] for event in _EVENTS}}
        ),
        **shared_files(),
    }


def _uninstall_all(run: Run) -> None:
    for _ in range(_MOST_COPIES):
        if run(["grok", "plugin", "uninstall", PLUGIN]).returncode != 0:
            return


def _install(run: Run, root: Path) -> None:
    # Without --trust Grok only prints that it is needed. The user has just
    # agreed to the same three things in our own words.
    checked(run, "grok", "plugin", "install", str(root / PLUGIN), "--trust")
    # A plugin that was once switched off stays off when it is installed again.
    checked(run, "grok", "plugin", "enable", PLUGIN)


def _remove(run: Run) -> None:
    # Switched off as well, or Grok would go on with the copy in Claude Code.
    run(["grok", "plugin", "disable", PLUGIN])
    _uninstall_all(run)
    if _is_connected(run):
        raise SetupError("`grok plugin uninstall agenthub` left the plugin in place.")


def _is_connected(run: Run) -> bool:
    return PLUGIN in listed_plugins(run, "grok")


def _entries_made_by_hand() -> list[str]:
    advice = []
    with suppress(OSError):
        # Grok reads these too, and they replace the plugin's tools.
        advice += claude_entries()
    folder = os.environ.get("GROK_HOME")
    path = (Path(folder) if folder else Path.home() / ".grok") / "config.toml"
    with suppress(OSError):
        config = tomllib.loads(path.read_text(encoding="utf-8"))
        if PLUGIN in config.get("mcp_servers", {}):
            advice.append("grok mcp remove agenthub")
    return advice


GROK = Host(
    id="grok",
    kind="grok",
    label="Grok Build",
    command="grok",
    next_step=(
        "Restart open sessions to connect them. Grok may now ask once per folder whether you"
        " trust it."
    ),
    files=_files,
    install=_install,
    remove=_remove,
    is_connected=_is_connected,
    entries_made_by_hand=_entries_made_by_hand,
)
