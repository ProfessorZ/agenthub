"""Agent registry and presence."""

import sqlite3
from datetime import datetime, timedelta

from agenthub.db import from_iso, to_iso
from agenthub.errors import InvalidError
from agenthub.models import Agent, AgentKind, LastResult, TaskStatus
from agenthub.store import sessions
from agenthub.store.events import SYSTEM_ACTOR

# An agent counts as online if it touched the board this recently. Coding
# agents can think for minutes between tool calls, so the window is generous.
PRESENCE_WINDOW = timedelta(minutes=5)
MAX_AGENT_ID_LENGTH = 80


def clean_id(agent_id: str) -> str:
    """Validate an agent name.

    Args:
        agent_id: The name an agent gave for itself.

    Returns:
        The name, unchanged.

    Raises:
        InvalidError: If the name is empty, too long, padded or contains line breaks.
    """
    cleaned = agent_id.strip()
    if not cleaned:
        raise InvalidError("Agent name must not be empty.")
    # Claims and inboxes match names exactly, so " a1" and "a1" would be two
    # agents that look the same on the board.
    if cleaned != agent_id or any(char.isspace() and char != " " for char in agent_id):
        raise InvalidError("Agent name must not start or end with spaces or contain line breaks.")
    if len(cleaned) > MAX_AGENT_ID_LENGTH:
        raise InvalidError(f"Agent name must be at most {MAX_AGENT_ID_LENGTH} characters.")
    return cleaned


def check_not_reserved(agent_id: str, owner: str) -> None:
    """Refuse the names that other agents trust without question.

    Messages from the owner and from the board itself carry authority, so no
    agent may speak, or hold a token, under either name.

    Args:
        agent_id: Name an agent wants to use.
        owner: Name of the human owner.

    Raises:
        InvalidError: If the name is the owner's or the board's own.
    """
    name = agent_id.strip()
    if name.casefold() in {owner.casefold(), SYSTEM_ACTOR}:
        raise InvalidError(f"The name '{name}' is reserved. Use your own agent name.")


def _agent(row: sqlite3.Row, task_ids: list[int], now: datetime, window: timedelta) -> Agent:
    first_seen_at = from_iso(row["first_seen_at"])
    last_seen_at = from_iso(row["last_seen_at"])
    assert first_seen_at is not None and last_seen_at is not None
    return Agent(
        id=row["id"],
        kind=AgentKind(row["kind"]),
        description=row["description"],
        current_project_id=row["current_project_id"],
        first_seen_at=first_seen_at,
        last_seen_at=last_seen_at,
        online=now - last_seen_at <= window,
        current_task_ids=task_ids,
        team=row["team"],
    )


def _held_tasks(conn: sqlite3.Connection) -> dict[str, list[int]]:
    rows = conn.execute(
        "SELECT claimed_by, id FROM tasks WHERE status = ? ORDER BY id",
        (TaskStatus.IN_PROGRESS,),
    ).fetchall()
    held: dict[str, list[int]] = {}
    for row in rows:
        held.setdefault(row["claimed_by"], []).append(row["id"])
    return held


def touch(
    conn: sqlite3.Connection,
    agent_id: str,
    now: datetime,
    *,
    kind: AgentKind | None = None,
    description: str | None = None,
    project_id: str | None = None,
) -> Agent:
    """Register an agent on first contact and refresh its presence afterwards.

    Args:
        conn: Board database connection.
        agent_id: Stable name the agent uses for itself.
        now: Time of the contact.
        kind: What sort of participant this is; unchanged when omitted.
        description: Short self-description; unchanged when omitted.
        project_id: Project the agent is working in; unchanged when omitted.

    Returns:
        The stored agent.

    Raises:
        InvalidError: If the name is empty or too long.
    """
    cleaned = clean_id(agent_id)
    stamp = to_iso(now)
    conn.execute(
        "INSERT INTO agents (id, kind, description, current_project_id, first_seen_at,"
        " last_seen_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET"
        " last_seen_at = excluded.last_seen_at,"
        " kind = COALESCE(?, kind),"
        # A team member keeps its purpose, whatever a session says it is up to.
        " description = CASE WHEN team IS NULL THEN COALESCE(?, description)"
        " ELSE description END,"
        " current_project_id = COALESCE(?, current_project_id)",
        (
            cleaned,
            kind or AgentKind.OTHER,
            description or "",
            project_id,
            stamp,
            stamp,
            kind,
            description,
            project_id,
        ),
    )
    row = conn.execute("SELECT * FROM agents WHERE id = ?", (cleaned,)).fetchone()
    return _agent(row, _held_tasks(conn).get(cleaned, []), now, PRESENCE_WINDOW)


def _last_results(conn: sqlite3.Connection) -> dict[str, LastResult]:
    # SQLite takes the other columns from the row that has the maximum.
    rows = conn.execute(
        "SELECT claimed_by, id, title, MAX(completed_at) AS completed_at FROM tasks"
        " WHERE status = ? AND claimed_by IS NOT NULL AND completed_at IS NOT NULL"
        " GROUP BY claimed_by",
        (TaskStatus.DONE,),
    ).fetchall()
    return {
        row["claimed_by"]: LastResult(
            task_id=row["id"], title=row["title"], finished_at=row["completed_at"]
        )
        for row in rows
    }


def _with_session(
    agent: Agent, session: sessions.LiveSession | None, heard: datetime | None
) -> Agent:
    """Combine what an agent did on the board with what its hooks reported."""
    if session is None:
        if heard is None or heard < agent.last_seen_at:
            return agent
        # Its session is over, so it is gone, however recently it used the board.
        return agent.model_copy(update={"online": False, "last_seen_at": heard})
    reported = session.shown
    return agent.model_copy(
        update={
            "online": True,
            "session": reported,
            "first_seen_at": min(agent.first_seen_at, reported.started_at),
            "last_seen_at": max(agent.last_seen_at, reported.last_event_at),
        }
    )


def _kind(name: str) -> AgentKind:
    # Hooks write to the database themselves, and a newer plugin may know an
    # agent that this board does not.
    try:
        return AgentKind(name)
    except ValueError:
        return AgentKind.OTHER


def _from_session(name: str, session: sessions.LiveSession, task_ids: list[int]) -> Agent:
    """Describe an agent that has a session open but never used the board."""
    reported = session.shown
    return Agent(
        id=name,
        kind=_kind(session.kind),
        description="",
        current_project_id=None,
        first_seen_at=reported.started_at,
        last_seen_at=reported.last_event_at,
        online=True,
        current_task_ids=task_ids,
        session=reported,
    )


def list_agents(
    conn: sqlite3.Connection, *, now: datetime, window: timedelta = PRESENCE_WINDOW
) -> list[Agent]:
    """Return every known agent and open session, most recently seen first.

    Args:
        conn: Board database connection.
        now: Reference time for deciding who is online.
        window: How recently an agent must have been seen to count as online.

    Returns:
        All agents with their presence and the tasks they currently hold.
    """
    held = _held_tasks(conn)
    live = sessions.live_sessions(conn, now=now)
    heard = sessions.last_heard(conn)
    rows = conn.execute("SELECT * FROM agents").fetchall()
    known = [
        _with_session(
            _agent(row, held.get(row["id"], []), now, window),
            live.get(row["id"]),
            heard.get(row["id"]),
        )
        for row in rows
    ]
    ids = {agent.id for agent in known}
    visiting = [
        _from_session(name, session, held.get(name, []))
        for name, session in live.items()
        if name not in ids
    ]
    results = _last_results(conn)
    everyone = [
        agent.model_copy(update={"last_result": results.get(agent.id)})
        for agent in (*known, *visiting)
    ]
    by_id = sorted(everyone, key=lambda agent: agent.id)
    return sorted(by_id, key=lambda agent: agent.last_seen_at, reverse=True)
