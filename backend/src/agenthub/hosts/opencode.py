"""OpenCode, which loads every plugin folder it finds among its settings."""

import os
import shutil
from pathlib import Path

from agenthub.hosts.base import (
    HOOK_FILE,
    PLUGIN,
    TOOL_ARGUMENTS,
    BoardLink,
    Host,
    Run,
    SetupError,
    as_json,
    require_version,
    shared_files,
    skills,
)

# The first version this was tested with. Version 1 had other plugins.
_OLDEST = (2, 7, 0)
# Its hooks are JavaScript, so this one brings a program of its own.
_PROGRAM = Path(__file__).parent / "opencode_plugin"


def _described(path: str, text: str) -> dict[str, str]:
    """Summarise a skill the way OpenCode wants to be told about it."""
    _, header, _ = text.split("---\n", 2)
    facts = dict(line.split(": ", 1) for line in header.splitlines() if ": " in line)
    folder = path.partition("/")[0]
    return {"id": folder, "name": facts["name"], "description": facts["description"]}


def _files(link: BoardLink) -> dict[str, str]:
    config = {
        "python": link.python,
        "database": str(link.db_path),
        "server": {
            "type": "local",
            "command": [link.python, *TOOL_ARGUMENTS],
            "environment": dict(link.env),
            # Otherwise the model only sees the tools through a code runner.
            "codemode": False,
        },
        "skills": [
            _described(path, text) for path, text in skills().items() if path.endswith("/SKILL.md")
        ],
    }
    program = {path.name: path.read_text(encoding="utf-8") for path in _PROGRAM.glob("*.js")}
    return {
        **{f"{PLUGIN}/{name}": text for name, text in program.items()},
        f"{PLUGIN}/config.json": as_json(config),
        **shared_files(),
    }


def _settings() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"


def _folder() -> Path:
    return _settings() / "plugins" / PLUGIN


def _is_ours() -> bool:
    return not _folder().is_symlink() and (_folder() / "hooks" / HOOK_FILE).is_file()


def _install(run: Run, root: Path) -> None:
    require_version(run, "opencode", _OLDEST, update="opencode upgrade")
    folder = _folder()
    if folder.is_symlink() or folder.exists():
        raise SetupError(f"There is something else in {folder}. Move it away and try again.")
    # Copied next to it first: a running OpenCode loads the folder as soon as
    # it appears, and must not find half of it.
    staged = _settings() / f".{PLUGIN}-new"
    try:
        shutil.rmtree(staged, ignore_errors=True)
        shutil.copytree(root / PLUGIN, staged)
        folder.parent.mkdir(exist_ok=True)
        staged.rename(folder)
    except OSError as error:
        raise SetupError(f"Could not write {folder}: {error}") from error


def _remove(run: Run) -> None:
    if not _is_ours():
        raise SetupError(f"There is no agenthub plugin in {_folder()}.")
    try:
        shutil.rmtree(_folder())
    except OSError as error:
        raise SetupError(f"Could not delete {_folder()}: {error}") from error


OPENCODE = Host(
    id="opencode",
    kind="opencode",
    label="OpenCode",
    command="opencode",
    next_step=(
        "Sessions show up at their first prompt. One that is idle for 15 minutes leaves the"
        " board until its next prompt."
    ),
    files=_files,
    install=_install,
    remove=_remove,
    is_connected=lambda run: _is_ours(),
    # An entry of the same name gives way to the plugin's, so nothing doubles.
    entries_made_by_hand=list,
)
