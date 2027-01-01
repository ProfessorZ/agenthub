"""What connecting a coding agent comes down to, whichever agent it is."""

import json
import re
import shlex
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path

from agenthub import hook
from agenthub.errors import BoardError

PLUGIN = "agenthub"
DESCRIPTION = "Shows this agent's sessions on the Agenthub board and adds the board's tools."
HOOK_FILE = "agenthub_hook.py"
HOOK_SECONDS = 5
# -I keeps Python from importing out of the folder the agent works in.
TOOL_ARGUMENTS = ("-I", "-m", "agenthub.cli", "mcp")

Run = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


class SetupError(BoardError):
    """Connecting or disconnecting an agent did not work."""


@dataclass(frozen=True)
class BoardLink:
    """How a plugin reaches the board.

    Attributes:
        python: Interpreter that has agenthub installed.
        db_path: Database of the board.
        env: Settings the board's tools need to use that same board.
    """

    python: str
    db_path: Path
    env: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Host:
    """A coding agent that can be connected.

    Attributes:
        id: Name used on the command line.
        kind: What the board calls this sort of agent.
        label: Name shown to people.
        command: The agent's executable.
        next_step: What the user still has to do or know.
        files: Builds the plugin: file contents by relative path.
        install: Has the agent install the plugin from the folder it was written to.
        remove: Has the agent drop the plugin, wherever it came from. Raises
            `SetupError` if that fails, also when there was none.
        is_connected: Tells whether the agent has the plugin now.
        entries_made_by_hand: Finds older connections that would now give the
            agent every tool twice, as the commands that remove them.
    """

    id: str
    kind: str
    label: str
    command: str
    next_step: str
    files: Callable[[BoardLink], dict[str, str]]
    install: Callable[[Run, Path], None]
    remove: Callable[[Run], None]
    is_connected: Callable[[Run], bool]
    entries_made_by_hand: Callable[[], list[str]]


def checked(run: Run, *command: str) -> str:
    """Run an agent's command, insist that it works, and return what it printed.

    Raises:
        SetupError: If the command reports a failure.
    """
    result = run(command)
    if result.returncode != 0:
        said = (result.stderr.strip() or result.stdout.strip())[-500:]
        raise SetupError(f"`{shlex.join(command)}` failed: {said}")
    return result.stdout


def require_version(run: Run, command: str, oldest: tuple[int, int, int], *, update: str) -> None:
    """Insist that an agent is recent enough for its plugin.

    Args:
        run: Runs the agent's command line.
        command: The agent's executable.
        oldest: The first version that will do.
        update: The command that gets a newer one.

    Raises:
        SetupError: If the agent says it is older.
    """
    found = re.search(r"(\d+)\.(\d+)\.(\d+)", run([command, "--version"]).stdout)
    if found and tuple(int(part) for part in found.groups()) < oldest:
        needed = ".".join(str(part) for part in oldest)
        raise SetupError(
            f"{command} {found[0]} is too old. Run `{update}` to get {needed} or later."
        )


def listed_plugins(run: Run, command: str) -> list[str]:
    """Return the names in the output of an agent's `plugin list --json`."""
    try:
        listed = json.loads(run([command, "plugin", "list", "--json"]).stdout)
        return [str(entry["name"]) for entry in listed]
    except (ValueError, TypeError, KeyError):
        return []


def as_json(document: Mapping[str, object]) -> str:
    """Write a configuration file the way people like to read it."""
    return json.dumps(document, indent=2) + "\n"


def manifest(**extra: object) -> str:
    """Describe the plugin to an agent."""
    facts = {"name": PLUGIN, "version": version("agenthub"), "description": DESCRIPTION}
    return as_json({**facts, **extra})


def tool_server(link: BoardLink, *arguments: str) -> dict[str, object]:
    """Describe the board's tools as a program for the agent to run."""
    command = [*TOOL_ARGUMENTS, *arguments]
    return {"command": link.python, "args": command, "env": dict(link.env)}


def hook_command(link: BoardLink, *, script: str, kind: str) -> str:
    """Build the shell command that reports an event.

    Args:
        link: The board to report to.
        script: The hook's path, already quoted for the shell.
        kind: What the board calls this sort of agent.
    """
    return f"{shlex.quote(link.python)} -I {script} {kind} {shlex.quote(str(link.db_path))}"


def skills() -> dict[str, str]:
    """Read the skill pack: next to backend/ in a checkout, bundled in a wheel."""
    package = Path(hook.__file__).resolve().parent
    checkout = package.parents[2] / "skills" if len(package.parents) > 2 else package
    root = checkout if (checkout / "agenthub" / "SKILL.md").is_file() else package / "_skills"
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.name.startswith(".")
    }


def shared_files() -> dict[str, str]:
    """Return the parts that are the same in every plugin: the hook and the skills."""
    return {
        f"{PLUGIN}/hooks/{HOOK_FILE}": Path(hook.__file__).read_text(encoding="utf-8"),
        **{f"{PLUGIN}/skills/{path}": text for path, text in skills().items()},
    }
