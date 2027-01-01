"""Antigravity's command line, `agy`."""

import json
import os
from collections.abc import Iterator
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
    require_version,
    shared_files,
    tool_server,
)

# Older versions could refuse a tool call because of what a hook answered.
_OLDEST = (1, 5, 30)


def _files(link: BoardLink) -> dict[str, str]:
    # Hooks run inside the plugin's folder.
    command = hook_command(link, script=f"./hooks/{HOOK_FILE}", kind="antigravity")
    handler = {"type": "command", "command": command, "timeout": HOOK_SECONDS}
    hooks = {
        "PreInvocation": [handler],
        # Only the tool that asks the user something. There is no event for
        # "waiting for a permission", so that state stays invisible.
        "PreToolUse": [{"matcher": "ask_question", "hooks": [handler]}],
        "Stop": [handler],
    }
    return {
        f"{PLUGIN}/plugin.json": manifest(),
        f"{PLUGIN}/hooks.json": as_json({PLUGIN: hooks}),
        # The model sees the server as agenthub_board.
        f"{PLUGIN}/mcp_config.json": as_json({"mcpServers": {"board": tool_server(link)}}),
        **shared_files(),
    }


def _config() -> Path:
    return Path.home() / ".gemini" / "config"


def _t3_code_links() -> Iterator[Path]:
    """Yield where T3 Code looks for the plugin.

    It runs `agy` with a settings folder of its own, so a plugin that is
    installed the normal way does not exist there.
    """
    root = Path(os.environ.get("T3CODE_HOME") or Path.home() / ".t3")
    for config in sorted(root.glob("userdata/providers/antigravity/*/config")):
        yield config / "plugins" / PLUGIN


def _installed() -> Path:
    return _config() / "plugins" / PLUGIN


def _unlink_from_t3_code() -> None:
    for link in _t3_code_links():
        # Only what setup made itself: a real folder there belongs to someone,
        # and so does a link to another place.
        if link.is_symlink() and link.readlink() == _installed():
            link.unlink()


def _link_to_t3_code() -> None:
    for link in _t3_code_links():
        # A link that leads nowhere does not "exist", but it is still there.
        if link.exists() or link.is_symlink():
            continue
        link.parent.mkdir(exist_ok=True)
        link.symlink_to(_installed(), target_is_directory=True)


def _install(run: Run, root: Path) -> None:
    require_version(run, "agy", _OLDEST, update="agy update")
    checked(run, "agy", "plugin", "install", str(root / PLUGIN))
    try:
        _link_to_t3_code()
    except OSError as error:
        raise SetupError(f"It works in `agy`, but not inside T3 Code: {error}") from error


def _remove(run: Run) -> None:
    _unlink_from_t3_code()
    checked(run, "agy", "plugin", "uninstall", PLUGIN)


def _entries_made_by_hand() -> list[str]:
    config = json.loads((_config() / "mcp_config.json").read_text(encoding="utf-8"))
    return ["agy mcp remove agenthub"] if PLUGIN in config.get("mcpServers", {}) else []


ANTIGRAVITY = Host(
    id="antigravity",
    kind="antigravity",
    label="Antigravity",
    command="agy",
    next_step=(
        "Sessions show up at their first prompt. It can't tell the board when it waits for a"
        " permission, only when it asks you a question."
    ),
    files=_files,
    install=_install,
    remove=_remove,
    is_connected=lambda run: PLUGIN in listed_plugins(run, "agy"),
    entries_made_by_hand=_entries_made_by_hand,
)
