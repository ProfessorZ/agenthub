"""Sessions that agents' hooks report, as the board uses them.

The other half is `agenthub.hook`, which records the events. It runs inside the
agents' plugins and therefore cannot import this package.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from agenthub import hook
from agenthub.db import from_iso, to_iso
from agenthub.models import Activity, AgentSession, Helper, SessionState


@dataclass(frozen=True)
class LiveSession:
    """An open session, and which agent's hooks reported it."""

    kind: str
    shown: AgentSession


def live_sessions(conn: sqlite3.Connection, *, now: datetime) -> dict[str, LiveSession]:
    """Return the sessions that are open right now, with the helpers in them.

    Args:
        conn: Board database connection.
        now: Reference time for deciding which sessions have faded.

    Returns:
        The latest open session per agent name.
    """
    rows = [
        row
        for row in conn.execute(
            "SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY last_event_at"
        ).fetchall()
        if row["last_event_at"] >= to_iso(now - hook.FADES_AFTER[row["state"]])
        and not hook.program_is_gone(row)
    ]
    helpers: dict[str, list[Helper]] = {}
    for row in sorted(rows, key=lambda row: (row["started_at"], row["id"])):
        if row["role"] is not None:
            helpers.setdefault(row["parent"], []).append(_helper(row))
    return {
        row["agent"]: LiveSession(row["kind"], _describe(row, helpers.get(row["id"], [])))
        for row in rows
        if row["role"] is None
    }


def name_of(conn: sqlite3.Connection, *, kind: str, session_id: str) -> str | None:
    """Return the name an open session has on the board, if it has reported itself."""
    row = conn.execute(
        "SELECT agent FROM sessions WHERE id = ? AND ended_at IS NULL AND role IS NULL",
        (f"{kind}:{session_id}",),
    ).fetchone()
    return None if row is None else str(row["agent"])


def end_all(conn: sqlite3.Connection, *, kind: str, now: datetime) -> None:
    """Take every session of one sort of agent off the board.

    One that can still report comes back with its next prompt.
    """
    stamp = to_iso(now)
    conn.execute(
        "UPDATE sessions SET ended_at = ? WHERE kind = ? AND ended_at IS NULL", (stamp, kind)
    )


def last_goodbyes(conn: sqlite3.Connection) -> dict[str, datetime]:
    """Return when each agent last ended a session, by agent name."""
    rows = conn.execute(
        "SELECT agent, MAX(ended_at) AS ended_at FROM sessions"
        " WHERE ended_at IS NOT NULL AND role IS NULL GROUP BY agent"
    ).fetchall()
    ended = ((row["agent"], from_iso(row["ended_at"])) for row in rows)
    return {agent: moment for agent, moment in ended if moment is not None}


def _activity(row: sqlite3.Row) -> Activity | None:
    # A newer plugin may know a sort of tool that this board does not.
    try:
        return Activity(row["activity"])
    except ValueError:
        return None


def _times(row: sqlite3.Row) -> tuple[datetime, datetime]:
    started_at = from_iso(row["started_at"])
    last_event_at = from_iso(row["last_event_at"])
    assert started_at is not None and last_event_at is not None
    return started_at, last_event_at


def _helper(row: sqlite3.Row) -> Helper:
    started_at, last_event_at = _times(row)
    return Helper(
        id=row["id"],
        role=row["role"],
        state=SessionState(row["state"]),
        started_at=started_at,
        last_event_at=last_event_at,
        activity=_activity(row),
    )


def _describe(row: sqlite3.Row, helpers: list[Helper]) -> AgentSession:
    started_at, last_event_at = _times(row)
    return AgentSession(
        state=SessionState(row["state"]),
        folder=row["folder"],
        started_at=started_at,
        last_event_at=last_event_at,
        activity=_activity(row),
        helpers=helpers,
    )
