"""Connect the coding agents on this machine by installing a plugin into each.

The plugin bundles three things: hooks, so that sessions show up on the board
by themselves; the board's tools, running locally and therefore without a
token; and the skills. What differs per agent is in `agenthub.hosts`. Each one
installs the plugin with its own command, so that nothing here has to edit an
agent's configuration.
"""

import json
import shlex
import shutil
import subprocess
import sys
import urllib.request
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path

from agenthub import db
from agenthub.config import Settings
from agenthub.hosts import HOSTS, BoardLink, Host, SetupError
from agenthub.store import sessions

__all__ = ["HOSTS", "Host", "SetupError"]

_COMMAND_TIMEOUT = 120
_PROBE_SECONDS = 2
# Where to reach a board that listens on every interface.
_LOCAL_ADDRESS = {"0.0.0.0": "127.0.0.1", "::": "::1"}


def is_installed(host: Host) -> bool:
    """Tell whether an agent's command line is available."""
    return shutil.which(host.command) is not None


def run_command(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run an agent's command line and capture what it says.

    Raises:
        SetupError: If it cannot be started or never finishes.
    """
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=_COMMAND_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SetupError(f"`{shlex.join(command)}` did not finish: {error}") from error


def lasting_python() -> str:
    """Return the Python that runs agenthub, if it will still be there tomorrow.

    Raises:
        SetupError: If agenthub runs from a temporary environment.
    """
    if any(part.startswith(("archive-v", "builds-v")) for part in Path(sys.executable).parts):
        raise SetupError(
            "agenthub is running from uv's cache, which can be emptied at any time. Install it"
            " first (`uv tool install`) and run `agenthub setup` again."
        )
    return sys.executable


def check_python(python: str) -> None:
    """Make sure the plugin will be able to start the board's tools.

    Raises:
        SetupError: If agenthub cannot be started the way the plugin does it.
    """
    result = run_command([python, "-I", "-m", "agenthub.cli", "--help"])
    if result.returncode != 0:
        raise SetupError(
            f"{python} cannot start agenthub on its own: {result.stderr.strip()[-300:]}"
        )


def running_board(settings: Settings) -> str | None:
    """Ask the board on this machine, if one is running, which one it is.

    Returns:
        Its id (`db.board_id`); an empty string if it is too old to say; None if there
        is no board at the configured address.
    """
    host = _LOCAL_ADDRESS.get(settings.host, settings.host)
    if ":" in host:
        # An IPv6 address, which has to stand in brackets before a port.
        host = f"[{host}]"
    try:
        with urllib.request.urlopen(
            f"http://{host}:{settings.port}/api/health", timeout=_PROBE_SECONDS
        ) as answer:
            health = json.load(answer)
    except (OSError, ValueError):
        return None
    if not isinstance(health, dict) or health.get("status") != "ok":
        return None
    return str(health.get("board", ""))


def plugin_root(host: Host, settings: Settings) -> Path:
    """Return the folder that holds the plugin generated for an agent."""
    # Absolute, because agents run elsewhere and would take a relative path such
    # as data/plugins for the name of a GitHub repository.
    return settings.data_dir.resolve() / "plugins" / host.id


def board_link(settings: Settings, *, python: str) -> BoardLink:
    """Collect what a plugin needs to reach the board and agree with it."""
    defaults = Settings(data_dir=settings.data_dir, token="", agent_token="")
    env = {"AGENTHUB_DATA_DIR": str(settings.data_dir.resolve())}
    # Whoever runs setup may not have set the variable that the server got. With
    # the wrong name, an agent could act as the real owner.
    owner = db.board_owner(settings.db_path) or settings.owner
    if owner != defaults.owner:
        env["AGENTHUB_OWNER"] = owner
    if settings.lease != defaults.lease:
        env["AGENTHUB_LEASE_MINUTES"] = str(int(settings.lease.total_seconds() // 60))
    return BoardLink(python=python, db_path=settings.db_path.resolve(), env=env)


def connect(host: Host, settings: Settings, *, python: str) -> None:
    """Generate the plugin and have the agent install it, replacing an older one.

    Args:
        host: The agent to connect.
        settings: Settings of the board to connect it to.
        python: Interpreter that has agenthub installed.

    Raises:
        SetupError: If the agent refuses the plugin.
    """
    # Agents run a copy of the plugin and mostly keep the old one while its
    # version number stays the same. It may also stem from another data folder.
    # Usually there is nothing to remove, which counts as a failure.
    with suppress(SetupError):
        host.remove(run_command)
    root = plugin_root(host, settings)
    shutil.rmtree(root, ignore_errors=True)
    for path, content in host.files(board_link(settings, python=python)).items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    host.install(run_command, root)


def is_connected(host: Host, settings: Settings) -> bool:
    """Tell whether an agent has the plugin, from this data folder or another."""
    if plugin_root(host, settings).exists():
        return True
    return is_installed(host) and host.is_connected(run_command)


def disconnect(host: Host, settings: Settings) -> None:
    """Have the agent uninstall the plugin, then delete the generated files.

    Args:
        host: The agent to disconnect.
        settings: Settings of the board it was connected to.

    Raises:
        SetupError: If the agent still has the plugin afterwards.
    """
    if is_installed(host):
        try:
            host.remove(run_command)
        except SetupError:
            # Removed by hand before: then there is nothing left to complain about.
            if host.is_connected(run_command):
                raise
    shutil.rmtree(plugin_root(host, settings), ignore_errors=True)
    if settings.db_path.exists():
        with db.connect(settings.db_path, settings.busy_timeout_ms) as conn:
            db.migrate(conn)
            # Nothing is left that could report their end.
            sessions.end_all(conn, kind=host.kind, now=db.utc_now())


def entries_made_by_hand(host: Host) -> list[str]:
    """Find older board connections that would now give an agent every tool twice.

    Args:
        host: The agent to look at.

    Returns:
        The commands that remove them.
    """
    try:
        return host.entries_made_by_hand()
    except (OSError, ValueError, AttributeError, TypeError):
        # Only advice: a config that cannot be read must not stop the setup.
        return []
