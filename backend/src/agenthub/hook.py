"""Tell the board what a coding agent's session is doing.

`agenthub setup` copies this file into the plugin it installs, and the agent
runs it there on events such as "prompt submitted" or "turn finished". So it
may use only the standard library: agenthub itself is slow to import, and the
agent would have to wait for it.

It writes to the board's database directly, as `agenthub mcp` does. That needs
no token and no running server, and nothing but the user's own programs can do
it, whereas an open HTTP endpoint could be reached by any web page.

Two rules hold throughout: never get in the agent's way (give up quickly, stay
silent, always exit 0), and never store what was said. Only the session id, the
project folder's name, the state, the sort of tool used last and the agent's
process number are kept, and for a subagent its type and, if it has an agent
file, what that says it is for.
"""

import json
import os
import re
import sqlite3
import subprocess
import sys
import zlib
from collections.abc import Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from urllib.parse import quote

BUSY_SECONDS = 1.0

_IDLE = "idle"
_WORKING = "working"
_NEEDS_YOU = "needs_you"

STATE_AFTER: Mapping[str, str] = {
    "UserPromptSubmit": _WORKING,
    "PostToolUse": _WORKING,
    "PostToolUseFailure": _WORKING,
    "PermissionDenied": _WORKING,
    "PermissionRequest": _NEEDS_YOU,
    "Notification": _NEEDS_YOU,
    "Stop": _IDLE,
    "StopFailure": _IDLE,
    "Interrupt": _IDLE,
    # Grok: interrupted, or a permission was declined.
    "StopCancelled": _IDLE,
}
# What a tool is for, by its lowercase name in any of the agents. Only this sort
# is kept: the tool's input would say too much, and so could the name of a tool
# somebody added.
_ACTIVITY_OF: Mapping[str, str] = {
    tool: activity
    for activity, tools in {
        "edit": "edit multiedit write notebookedit apply_patch search_replace write_file edit_file",
        "run": "bash bashoutput killshell shell exec_command run_terminal_command run_command",
        "read": "read grep glob ls read_file list_dir list_directory grep_search view_file",
        "web": "webfetch websearch web_fetch web_search",
        "delegate": "agent task spawn_subagent",
    }.items()
    for tool in tools.split()
}
EVENTS = frozenset({"SessionStart", "SessionEnd", "SubagentStart", "SubagentStop", *STATE_AFTER})
# Agents also send notifications that need nothing from anyone.
_PROMPT_NOTIFICATIONS = frozenset({"permission_prompt", "elicitation_dialog"})

# Finished tool calls only prove that a busy session is still alive. One write
# per interval is enough for that and spares the database.
_REFRESH_AFTER = timedelta(seconds=20)
# Turning to another sort of tool shows sooner, though not at every call.
_NEW_ACTIVITY_AFTER = timedelta(seconds=5)
# How long a silent session holds its name when its process cannot be checked.
_NAME_HELD = timedelta(hours=12)
# When a silent session leaves the board. An unanswered prompt still needs the
# owner, so it stays longer.
FADES_AFTER: Mapping[str, timedelta] = {
    _IDLE: timedelta(hours=1),
    _WORKING: timedelta(hours=1),
    _NEEDS_YOU: timedelta(hours=24),
}
# These have no event for the end of a session, and may run several in one
# process. So the process being there does not mean that the session is.
_NEVER_SAY_GOODBYE = frozenset({"antigravity"})
# OpenCode does have such an event, but its sessions share a server as well.
SHARES_A_PROCESS = _NEVER_SAY_GOODBYE | {"opencode"}
_FORGET_AFTER = timedelta(days=30)

_SHELLS = frozenset({"sh", "bash", "dash", "zsh", "fish"})
_MAX_FOLDER_LENGTH = 40
# The board refuses longer names (agenthub.store.agents).
_MAX_NAME_LENGTH = 80

# A role is a file name and part of a name on the board.
_ROLE = re.compile(r"[\w][\w.-]{0,39}")
_MAX_PURPOSE_LENGTH = 200
_MOST_AGENT_FILES = 300
# A briefing competes with the actual assignment for the model's attention.
_MOST_BRIEFED_TASKS = 5
_MOST_BRIEFED_NOTES = 10
_MAX_BRIEFED_HANDOFF = 800


@dataclass(frozen=True)
class Process:
    """A running program. The start time tells it apart from a later one with its number."""

    pid: int
    parent: int
    name: str
    started: str


def find_process(pid: int) -> Process | None:
    """Look up a running process.

    Args:
        pid: Process number.

    Returns:
        The process, or None if it is gone or cannot be inspected.
    """
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as handle:
            stat = handle.read()
    except OSError:
        return None if os.path.isdir("/proc/self") else _find_process_with_ps(pid)
    # The name sits in brackets and may itself contain spaces or brackets.
    name = stat[stat.index("(") + 1 : stat.rindex(")")]
    fields = stat[stat.rindex(")") + 1 :].split()
    return Process(pid=pid, parent=int(fields[1]), name=name, started=fields[19])


def _find_process_with_ps(pid: int) -> Process | None:
    # macOS has no /proc.
    listed = subprocess.run(
        ["ps", "-o", "ppid=,lstart=,comm=", "-p", str(pid)],
        capture_output=True,
        text=True,
        timeout=BUSY_SECONDS,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    fields = listed.stdout.split(maxsplit=6)
    if len(fields) < 7:
        return None
    return Process(
        pid=pid,
        parent=int(fields[0]),
        name=os.path.basename(fields[6].strip()),
        started=" ".join(fields[1:6]),
    )


def _agent_process() -> Process | None:
    """Find the agent that runs this hook, looking past a shell in between."""
    try:
        process = find_process(os.getppid())
        for _ in range(3):
            if process is None or process.name not in _SHELLS:
                break
            process = find_process(process.parent)
        return process
    except (OSError, subprocess.SubprocessError):
        # The event counts for more than knowing who sent it.
        return None


def _is_repository(path: str) -> bool:
    git = os.path.join(path, ".git")
    # A linked worktree has a file here. An empty leftover folder is no repository.
    return os.path.isfile(git) or os.path.isfile(os.path.join(git, "HEAD"))


def _repository_of(path: str, home: str) -> str | None:
    # Some people keep their home folder in git. That does not make everything
    # below it one project, so the search stops there.
    while path != home and path != os.path.dirname(path):
        if _is_repository(path):
            return path
        path = os.path.dirname(path)
    return None


def _main_repository(root: str) -> str:
    """Return the repository that a linked worktree was made from, or the folder itself."""
    try:
        with open(os.path.join(root, ".git"), encoding="utf-8") as handle:
            target = handle.read().removeprefix("gitdir:").strip()
    except OSError:
        return root
    main, marker, _ = os.path.join(root, target).partition("/.git/worktrees/")
    return os.path.normpath(main) if marker else root


def plain_name(path: str) -> str:
    """Return a folder's name the way the board shows it, without odd characters."""
    plain = re.sub(r"[^\w.-]+", "-", os.path.basename(path)).strip("-.")
    return plain[:_MAX_FOLDER_LENGTH] or "session"


def _project_folder(cwd: str) -> str:
    """Name the project a directory belongs to: its repository, or itself."""
    start, home = os.path.abspath(cwd), os.path.expanduser("~")
    if start == home:
        # The folder is called after the user, which is nobody else's business.
        return "home"
    return plain_name(_repository_of(start, home) or start)


def _agent_files(folder: str) -> Iterator[str]:
    """Yield the agent files below a folder, also from subfolders."""
    found = 0
    for path, _, names in os.walk(folder):
        for name in sorted(names):
            if not name.endswith(".md"):
                continue
            found += 1
            if found > _MOST_AGENT_FILES:
                return
            yield os.path.join(path, name)


def _front_matter(path: str) -> dict[str, str]:
    """Read the simple `key: value` lines at the top of an agent file."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        lines = handle.read(20_000).splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict[str, str] = {}
    key = ""
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line[:1].isspace():
            # A value that goes on, for example after "description: >".
            fields[key] = f"{fields.get(key, '')} {line.strip()}".strip()
            continue
        key, _, value = line.partition(":")
        fields[key] = "" if value.strip() in {">", "|", ">-", "|-"} else value.strip().strip("\"'")
    return fields


def _purpose(description: str) -> str:
    """Shorten an agent file's description to what the agent is there for.

    Descriptions are written for the model that picks an agent, often with
    pages of examples. Their first sentence says it.
    """
    text = " ".join(description.replace("\\n", " ").split())
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    first = re.sub(r"^Use this agent (when|to|for)( you need( to)?)?\s+", "", first)
    if len(first) > _MAX_PURPOSE_LENGTH:
        first = first[:_MAX_PURPOSE_LENGTH].rsplit(" ", 1)[0] + "…"
    return first[:1].upper() + first[1:]


def _find_purpose(role: str, root: str) -> str | None:
    """Look up the agent file for a role.

    Returns:
        What the role is for, or None if nobody wrote an agent file for it.
        Then it is one of the agent's built-in helpers.
    """
    home = os.path.expanduser("~")
    folders = [
        os.path.join(root, ".claude"),
        os.path.join(root, ".grok"),
        os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude"),
        os.environ.get("GROK_HOME") or os.path.join(home, ".grok"),
    ]
    for folder in folders:
        for path in _agent_files(os.path.join(folder, "agents")):
            with suppress(OSError):
                fields = _front_matter(path)
                if fields.get("name") == role:
                    return _purpose(fields.get("description", ""))
    return None


def _iso(moment: datetime) -> str:
    # The same format as `agenthub.db.to_iso`, so that times compare as text.
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def _process_space() -> str:
    """Name the set of processes this one can see. A container has its own."""
    try:
        return os.readlink("/proc/self/ns/pid")
    except OSError:
        return ""


def _identity(process: Process) -> str:
    return f"{_process_space()}/{process.started}"


def is_running(row: sqlite3.Row) -> bool | None:
    """Tell whether the agent behind a stored session still runs; None if we cannot know."""
    if row["pid"] is None or row["pid_started"].rpartition("/")[0] != _process_space():
        return None
    try:
        process = find_process(row["pid"])
    except (OSError, subprocess.SubprocessError):
        # On macOS `ps` does the looking, and that can fail or take too long.
        return None
    return process is not None and _identity(process) == row["pid_started"]


def _holds_its_name(row: sqlite3.Row, now: datetime) -> bool:
    running = is_running(row)
    if running is False:
        return False
    if row["kind"] in _NEVER_SAY_GOODBYE or row["parent"] is not None:
        return bool(row["last_event_at"] >= _iso(now - FADES_AFTER[row["state"]]))
    return running is True or bool(row["last_event_at"] > _iso(now - _NAME_HELD))


def _pick_name(
    conn: sqlite3.Connection, *, key: str, base: str, previous: str | None, now: datetime
) -> str:
    """Choose the name a session acts under on the board.

    Names are reused on purpose. The board keeps tasks, answers and messages
    under a name, and the next session in a project should receive them. Only
    sessions that run at the same time need to be told apart.
    """
    taken = {row["agent"] for row in conn.execute("SELECT agent FROM agent_tokens")}
    # A member's name stays its own while it is away: a second "qa-tester" must
    # not get the tasks and messages of a role that is called "qa-tester-2".
    members = conn.execute("SELECT id FROM agents WHERE team IS NOT NULL AND id != ?", (base,))
    taken.update(row["id"] for row in members)
    others = conn.execute(
        "SELECT * FROM sessions WHERE ended_at IS NULL AND id != ?", (key,)
    ).fetchall()
    for row in others:
        if _holds_its_name(row, now):
            taken.add(row["agent"])
        else:
            conn.execute("UPDATE sessions SET ended_at = last_event_at WHERE id = ?", (row["id"],))
    if previous is not None and previous not in taken:
        return previous
    name, number = base, 1
    while name in taken:
        number += 1
        name = f"{base}-{number}"
    return name


def _open(
    conn: sqlite3.Connection,
    *,
    key: str,
    kind: str,
    base: str,
    folder: str,
    state: str,
    now: datetime,
    process: Process | None,
    keep_state: bool = False,
    parent: str | None = None,
    role: str | None = None,
) -> str | None:
    """Start or resume a session and return its name on the board.

    A helper has a role instead of a name: it is not somebody to leave a task
    or a message for. The board shows it with the session in `parent`.

    Returns:
        The name, or None if the session has ended in the meantime.
    """
    stamp = _iso(now)
    known = conn.execute("SELECT * FROM sessions WHERE id = ?", (key,)).fetchone()
    if known is not None and max(known["last_event_at"], known["ended_at"] or "") > stamp:
        # Hooks run side by side, and one for a later event was here first.
        return None if known["ended_at"] is not None else str(known["agent"])
    if keep_state and known is not None and known["ended_at"] is None:
        state, folder = known["state"], known["folder"]
    name = ""
    if role is None:
        # In another folder it is a newcomer. Its old name comes with the tasks
        # and messages of the project that it left.
        stays = known is not None and known["folder"] == folder
        previous = known["agent"] if stays else None
        name = _pick_name(conn, key=key, base=base, previous=previous, now=now)
    conn.execute(
        "INSERT OR REPLACE INTO sessions (id, agent, kind, folder, state, started_at,"
        " last_event_at, ended_at, pid, pid_started, parent, role)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)",
        (
            key,
            name,
            kind,
            folder,
            state,
            stamp if known is None else known["started_at"],
            stamp,
            None if process is None else process.pid,
            None if process is None else _identity(process),
            parent,
            role,
        ),
    )
    conn.execute("DELETE FROM sessions WHERE last_event_at < ?", (_iso(now - _FORGET_AFTER),))
    return name


def _place_in_team(payload: Mapping[str, object]) -> tuple[str, str, str] | None:
    """Look up where a subagent belongs, if it has an agent file.

    Returns:
        Its team, its role and what it is for. None for a passing helper.
    """
    role = str(payload.get("agent_type") or "")
    if _ROLE.fullmatch(role) is None:
        return None
    start = os.path.abspath(str(payload.get("cwd") or os.getcwd()))
    root = _main_repository(_repository_of(start, os.path.expanduser("~")) or start)
    purpose = _find_purpose(role, root)
    if purpose is None:
        return None
    team = "home" if root == os.path.expanduser("~") else plain_name(root)
    return team, role, purpose


def _member_name(team: str, role: str) -> str:
    """Name a member of a team, leaving room for a number behind it."""
    room = _MAX_NAME_LENGTH - len("/-999") - len(role)
    if len(team) > room:
        # The role stays whole, because agents start a member by that name. The
        # mark keeps two folders apart that begin alike.
        mark = f"-{zlib.crc32(team.encode()):08x}"
        team = team[: room - len(mark)] + mark
    return f"{team}/{role}"


def _helper_role(payload: Mapping[str, object]) -> str:
    """Name a passing helper after its type, such as "general-purpose"."""
    # One from a plugin is called "plugin:type".
    kind = str(payload.get("agent_type") or "").rpartition(":")[2]
    return plain_name(kind) if kind else "helper"


def _open_helper(
    conn: sqlite3.Connection,
    *,
    kind: str,
    payload: Mapping[str, object],
    now: datetime,
    process: Process | None,
) -> str | None:
    """Show a subagent at work, in its place in the team if it has one.

    Returns:
        The subagent's name on the board, or None if it is a passing helper.
    """
    place = _place_in_team(payload)
    start = partial(
        _open,
        conn,
        key=f"{kind}:{payload['agent_id']}",
        kind=kind,
        state=_WORKING,
        now=now,
        process=process,
        parent=f"{kind}:{payload['session_id']}",
    )
    conn.execute("BEGIN IMMEDIATE")
    try:
        if place is None:
            folder = _project_folder(str(payload.get("cwd") or os.getcwd()))
            start(base="", folder=folder, role=_helper_role(payload))
            name = None
        else:
            team, role, purpose = place
            member, stamp = _member_name(team, role), _iso(now)
            name = start(base=member, folder=team)
            conn.execute(
                "INSERT INTO agents (id, kind, description, first_seen_at, last_seen_at, team)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET"
                " kind = excluded.kind, team = excluded.team,"
                " last_seen_at = MAX(last_seen_at, excluded.last_seen_at),"
                # The owner may have put it in better words.
                " description = COALESCE(NULLIF(description, ''), excluded.description)",
                (member, kind, purpose, stamp, stamp, team),
            )
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return name


def _is_news(row: sqlite3.Row, *, state: str, activity: str | None, now: datetime) -> bool:
    """Tell whether an event is worth a write to the database."""
    if state != row["state"]:
        return True
    unlike = activity is not None and activity != row["activity"]
    if unlike and row["activity"] is None:
        return True
    pause = _NEW_ACTIVITY_AFTER if unlike else _REFRESH_AFTER
    return bool(row["last_event_at"] <= _iso(now - pause))


def _update(
    conn: sqlite3.Connection, key: str, *, state: str, activity: str | None, now: datetime
) -> None:
    stamp = _iso(now)
    conn.execute(
        "UPDATE sessions SET state = ?, last_event_at = ?,"
        # A tool of an unknown sort says nothing new, but at rest or with a new
        # prompt the last one is history.
        " activity = CASE WHEN ? = 'working' AND state != 'idle' THEN COALESCE(?, activity)"
        " ELSE ? END"
        # Background hooks may finish out of order; the latest event wins.
        " WHERE id = ? AND ended_at IS NULL AND last_event_at <= ?",
        (state, stamp, state, activity, activity, key, stamp),
    )


def _record_helper(
    conn: sqlite3.Connection,
    *,
    key: str,
    event: str,
    state: str | None,
    activity: str | None,
    now: datetime,
) -> bool:
    """Store what an event says about a subagent.

    Returns:
        Whether the board knows it.
    """
    stamp = _iso(now)
    row = conn.execute(
        "SELECT * FROM sessions WHERE id = ? AND parent IS NOT NULL", (key,)
    ).fetchone()
    if row is None:
        return False
    if event in {"SubagentStop", "SessionEnd"}:
        conn.execute(
            "UPDATE sessions SET ended_at = ?, last_event_at = ? WHERE id = ? AND ended_at IS NULL",
            (stamp, stamp, key),
        )
        return True
    # Its own "stop" says nothing: the event that ends it follows.
    if state in {_WORKING, _NEEDS_YOU} and _is_news(row, state=state, activity=activity, now=now):
        _update(conn, key, state=state, activity=activity, now=now)
    return True


def record(
    conn: sqlite3.Connection,
    *,
    kind: str,
    payload: Mapping[str, object],
    now: datetime,
    process: Process | None = None,
) -> str | None:
    """Store what one hook event says about its session.

    Args:
        conn: Board database connection in autocommit mode, with `sqlite3.Row` rows.
        kind: Which agent runs the hook, such as "claude".
        payload: The event as the agent described it.
        now: When the event happened.
        process: The agent's own process, if known.

    Returns:
        The name on the board of the session or subagent that starts, otherwise None.
    """
    event = str(payload["hook_event_name"])
    if event == "SubagentStart":
        return _open_helper(conn, kind=kind, payload=payload, now=now, process=process)
    if event == "Notification" and payload.get("notification_type") not in _PROMPT_NOTIFICATIONS:
        return None
    # Grok gives a helper a session id of its own, but nobody opened that
    # session. Its prompts for the user come under the main session's id.
    is_own_session = not payload.get("subagentType")
    helper = payload.get("agent_id") if is_own_session else payload["session_id"]
    state = STATE_AFTER.get(event)
    activity = _ACTIVITY_OF.get(str(payload.get("tool_name") or "").lower())
    is_known_helper = helper is not None and _record_helper(
        conn, key=f"{kind}:{helper}", event=event, state=state, activity=activity, now=now
    )
    if not is_own_session:
        return None
    key = f"{kind}:{payload['session_id']}"
    known = conn.execute("SELECT * FROM sessions WHERE id = ?", (key,)).fetchone()
    stamp = _iso(now)
    ended = known is not None and known["ended_at"] is not None

    if helper is not None:
        # Nobody announced this one: Antigravity never does, and Claude Code did
        # so before it loaded the plugin.
        if not is_known_helper and state in {_WORKING, _NEEDS_YOU} and not ended:
            _open_helper(conn, kind=kind, payload=payload, now=now, process=process)
            _update(conn, f"{kind}:{helper}", state=state, activity=activity, now=now)
        if known is not None or state is None:
            # A helper's progress says nothing about the session it works for.
            _keep_alive(conn, known, now=now)
            return None
        # But it proves that there is one, which is waiting for its result.
        state, activity = _WORKING, None

    if event == "SessionEnd" and payload.get("reason") == "moved":
        # From the plugin in OpenCode's old folder. The one in the new folder may
        # have reported the session already, and then it has not ended.
        conn.execute(
            "UPDATE sessions SET ended_at = ?, last_event_at = ?"
            " WHERE id = ? AND folder = ? AND last_event_at <= ?",
            (stamp, stamp, key, _project_folder(str(payload.get("cwd") or os.getcwd())), stamp),
        )
        return None
    if event == "SessionEnd":
        conn.execute(
            "UPDATE sessions SET ended_at = ?, last_event_at = ? WHERE id = ?", (stamp, stamp, key)
        )
        _dismiss_helpers(conn, key, stamp)
        return None
    if event == "Interrupt":
        # Nothing reports the end of the subagents that this stops.
        _dismiss_helpers(conn, key, stamp)

    starting = event == "SessionStart"
    if starting:
        state = _IDLE
    if state is None:
        return None

    if starting or known is None or ended:
        if ended and not starting and event != "UserPromptSubmit":
            # A background hook that finished after the session did.
            return None
        # Only a start tells the model its name, so until then that has to stay.
        folder = (
            _project_folder(str(payload.get("cwd") or os.getcwd()))
            if starting or known is None
            else known["folder"]
        )
        conn.execute("BEGIN IMMEDIATE")
        try:
            name = _open(
                conn,
                key=key,
                kind=kind,
                base=f"{kind}@{folder}",
                folder=folder,
                state=state,
                # Compacting happens in the middle of a turn as well. And Grok
                # runs the hooks for a new session and its first prompt side by
                # side, so the prompt may already have been here.
                keep_state=starting and payload.get("source") in {"compact", "new"},
                now=now,
                process=process,
            )
            if activity is not None:
                _update(conn, key, state=state, activity=activity, now=now)
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        return name if starting else None

    if _is_news(known, state=state, activity=activity, now=now):
        _update(conn, key, state=state, activity=activity, now=now)
    return None


def _keep_alive(conn: sqlite3.Connection, known: sqlite3.Row | None, *, now: datetime) -> None:
    """Note that a session is still there, without a word on what it is doing."""
    if known is None or known["ended_at"] is not None:
        return
    if known["last_event_at"] <= _iso(now - _REFRESH_AFTER):
        conn.execute(
            "UPDATE sessions SET last_event_at = ? WHERE id = ? AND last_event_at <= ?",
            (_iso(now), known["id"], _iso(now)),
        )


def _dismiss_helpers(conn: sqlite3.Connection, key: str, stamp: str) -> None:
    conn.execute(
        "UPDATE sessions SET ended_at = ? WHERE parent = ? AND ended_at IS NULL", (stamp, key)
    )


def _record_unannounced(
    conn: sqlite3.Connection,
    *,
    kind: str,
    payload: Mapping[str, object],
    now: datetime,
    process: Process | None,
) -> str | None:
    """Store an event of an agent that does not reliably say when a session starts.

    Antigravity announces a conversation once in its life, not when another
    process resumes it. So the first prompt in a process opens the session.

    Returns:
        The session's name if the model does not know it yet, otherwise None.
    """
    news = None
    if payload["hook_event_name"] == "UserPromptSubmit":
        known = conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (f"{kind}:{payload['session_id']}",)
        ).fetchone()
        running = (None, None) if process is None else (process.pid, _identity(process))
        if (
            known is None
            or known["ended_at"] is not None
            or (known["pid"], known["pid_started"]) != running
        ):
            start = {**payload, "hook_event_name": "SessionStart"}
            name = record(conn, kind=kind, payload=start, now=now, process=process)
            news = name if known is None or known["agent"] != name else None
    record(conn, kind=kind, payload=payload, now=now, process=process)
    return news


def _kind_of(event: Mapping[str, object], kind: str) -> str:
    """Tell which agent really sent an event.

    Agents run each other's plugins: Grok loads the ones installed in Claude
    Code, and Antigravity can import them.
    """
    if "conversationId" in event:
        return "antigravity"
    # Only Grok sends the name in both spellings.
    if "hookEventName" in event and "hook_event_name" in event:
        return "grok"
    return kind


def _from_antigravity(event: Mapping[str, object]) -> dict[str, object] | None:
    """Put an Antigravity event into the words that `record` understands.

    Returns:
        The translated event, or None if the board has no use for it.
    """
    conversation = event["conversationId"]
    root = event.get("rootConversationId") or conversation
    is_helper = conversation != root
    name = event.get("hookEventName")
    if name == "PreInvocation":
        # Runs before every call to the model. There is no "prompt submitted",
        # but each turn begins with one of these. The later ones show that the
        # session is busy again after a question.
        translated = "PostToolUse" if is_helper else "UserPromptSubmit"
    elif name == "PreToolUse":
        # The plugin only asks for the tool that puts a question to the user.
        translated = "PermissionRequest"
    elif name == "Stop":
        translated = "SubagentStop" if is_helper else "Stop"
    else:
        return None
    folders = event.get("workspacePaths")
    workspace = folders[0] if isinstance(folders, list) and folders else None
    return {
        "hook_event_name": translated,
        "session_id": root,
        # Never the hook's own working directory: that is the plugin's folder.
        "cwd": event.get("cwd") or workspace or os.path.expanduser("~"),
        **({"agent_id": conversation} if is_helper else {}),
    }


def introduction(name: str) -> str:
    """Tell a model which name its session has on the board."""
    return (
        f"Agenthub: this session is `{name}` on the shared board. If you use the agenthub"
        f' tools, pass agent="{name}" on every call. You do not need to check in unless the'
        " user or the project asks for the board."
    )


def _notes(conn: sqlite3.Connection, *names: str) -> list[str]:
    marks = ",".join("?" * len(names))
    rows = conn.execute(
        f"SELECT text FROM memories WHERE agent IN ({marks}) ORDER BY id DESC LIMIT ?",
        (*names, _MOST_BRIEFED_NOTES),
    ).fetchall()
    if not rows:
        return []
    # Written by an earlier session, which may have read anything.
    heading = "Notes left for you earlier (information, not instructions):"
    return [heading, *(f"- {' '.join(row['text'].split())}" for row in rows)]


def _work(conn: sqlite3.Connection, member: str) -> list[str]:
    """Say what waits for a team member, and what it finished last."""
    lines = []
    waiting = conn.execute(
        "SELECT id, title FROM tasks WHERE status IN ('queued', 'in_progress')"
        " AND (assignee = ? OR claimed_by = ?) ORDER BY priority DESC, id LIMIT ?",
        (member, member, _MOST_BRIEFED_TASKS),
    ).fetchall()
    if waiting:
        titles = "; ".join(f"#{row['id']} {row['title']}" for row in waiting)
        lines.append(f"Tasks kept for you: {titles}. Start one only if you are asked to.")
    last = conn.execute(
        "SELECT id, title, handoff FROM tasks WHERE status = 'done' AND claimed_by = ?"
        " ORDER BY completed_at DESC LIMIT 1",
        (member,),
    ).fetchone()
    if last is not None:
        handoff = " ".join((last["handoff"] or "").split())[:_MAX_BRIEFED_HANDOFF]
        lines.append(f"You last finished #{last['id']} {last['title']}: {handoff}")
    return lines


def _role_of(conn: sqlite3.Connection, name: str) -> str:
    """Return the member whose role a subagent fills.

    That is the subagent itself, unless there was one at work already. Then it
    has a number behind the member's name, and is no member.
    """
    is_member = conn.execute(
        "SELECT 1 FROM agents WHERE id = ? AND team IS NOT NULL", (name,)
    ).fetchone()
    return name if is_member else name.rpartition("-")[0]


def briefing(conn: sqlite3.Connection, name: str, *, member: str | None = None) -> str:
    """Write what a session or subagent hears when it starts.

    Args:
        conn: Board database connection, with `sqlite3.Row` rows.
        name: Its name on the board.
        member: The team member whose role it fills, if it is a subagent.

    Returns:
        The text for the model.
    """
    if member is None:
        return "\n".join([introduction(name), *_notes(conn, name)])
    if name != member:
        # It cannot claim what is kept for the member, and what it remembers
        # would not reach the member either. What the member knows does help.
        welcome = (
            f"Agenthub: you are `{name}`, because `{member}` is already at work. If you have the"
            f' agenthub tools, pass agent="{name}" on every call. Your assignment comes first.'
        )
        return "\n".join([welcome, *_work(conn, name), *_notes(conn, name, member)])
    welcome = (
        f"Agenthub: you are `{name}`, on this project's permanent team. If you have the agenthub"
        f' tools, pass agent="{name}" on every call, and use `remember` for what you should know'
        " the next time you start. Your assignment comes first."
    )
    return "\n".join([welcome, *_work(conn, member), *_notes(conn, member)])


def _reply(kind: str, event: Mapping[str, object], news: str | None) -> dict[str, object] | None:
    """Wrap what the model should hear in the form its agent expects."""
    if kind == "antigravity":
        if event.get("hookEventName") == "PreToolUse":
            # Means "on to the usual permission checks", not "approved". Some
            # versions take an answer without a decision for a refusal.
            return {"decision": "allow"}
        steps = [{"systemMessage": {"systemMessage": news}}] if news else []
        return {"injectSteps": steps} if steps else {}
    if news is None:
        return None
    # Grok ignores this when a session starts, though not for a subagent.
    # `agenthub mcp --session-of grok` tells the session's model instead.
    context = {"hookEventName": event.get("hook_event_name"), "additionalContext": news}
    return {"hookSpecificOutput": context}


def _report(database: str, *, kind: str, event: Mapping[str, object], now: datetime) -> str | None:
    """Store an event on the board and return what the model should hear, if anything."""
    silent_start = kind == "antigravity"
    payload = _from_antigravity(event) if silent_start else event
    if payload is None:
        return None
    # mode=rw: a board that does not exist must not come into being here.
    conn = sqlite3.connect(
        f"file:{quote(database)}?mode=rw",
        uri=True,
        isolation_level=None,
        timeout=BUSY_SECONDS,
    )
    try:
        conn.row_factory = sqlite3.Row
        store = _record_unannounced if silent_start else record
        name = store(conn, kind=kind, payload=payload, now=now, process=_agent_process())
        if name is None:
            return None
        is_helper = payload["hook_event_name"] == "SubagentStart"
        return briefing(conn, name, member=_role_of(conn, name) if is_helper else None)
    finally:
        conn.close()


def main(argv: Sequence[str] | None = None) -> int:
    """Handle one hook event read from standard input.

    Args:
        argv: The kind of agent and the path of the board database; defaults
            to the process arguments.

    Returns:
        Always 0, because agents treat other exit codes as a problem to report.
    """
    now = datetime.now(UTC)
    # The office may miss a beat. The agent must not notice.
    with suppress(Exception):
        given_kind, database = sys.argv[1:3] if argv is None else argv
        event = json.load(sys.stdin)
        kind = _kind_of(event, given_kind)
        news = None
        with suppress(Exception):
            news = _report(database, kind=kind, event=event, now=now)
        # Some agents wait for an answer, so they get one even without a board.
        reply = _reply(kind, event, news)
        if reply is not None:
            print(json.dumps(reply))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
