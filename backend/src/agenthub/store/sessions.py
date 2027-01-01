"""Sessions that agents' hooks report, as the board uses them.

The other half is `agenthub.hook`, which records the events. It runs inside the
agents' plugins and therefore cannot import this package.
"""

import sqlite3
from collections import Counter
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


_Program = tuple[int | None, str | None]


def _program(row: sqlite3.Row) -> _Program:
    return row["pid"], row["pid_started"]


def _is_here(row: sqlite3.Row, *, now: datetime, hosted: Counter[_Program]) -> bool:
    """Tell whether an open session is still there, as far as we can know."""
    running = hook.is_running(row)
    if running is False:
        return False
    if row["last_event_at"] >= to_iso(now - hook.FADES_AFTER[row["state"]]):
        return True
    # A terminal may be left open for days. But a program that serves several
    # sessions says nothing about any one of them.
    return (
        running is True
        and row["parent"] is None
        and row["kind"] not in hook.SHARES_A_PROCESS
        and hosted[_program(row)] == 1
    )


def live_sessions(conn: sqlite3.Connection, *, now: datetime) -> dict[str, LiveSession]:
    """Return the sessions that are open right now, with the helpers in them.

    Args:
        conn: Board database connection.
        now: Reference time for deciding which sessions have faded.

    Returns:
        The latest open session per agent name.
    """
    unfinished = conn.execute(
        "SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY last_event_at"
    ).fetchall()
    hosted = Counter(_program(row) for row in unfinished if row["parent"] is None)
    rows = [row for row in unfinished if _is_here(row, now=now, hosted=hosted)]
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


def last_heard(conn: sqlite3.Connection) -> dict[str, datetime]:
    """Return when each agent's sessions last gave a sign of life, by agent name.

    That is the end of a session, or the last event of one that never ended.
    """
    rows = conn.execute(
        "SELECT agent, MAX(COALESCE(ended_at, last_event_at)) AS heard_at FROM sessions"
        " WHERE role IS NULL GROUP BY agent"
    ).fetchall()
    heard = ((row["agent"], from_iso(row["heard_at"])) for row in rows)
    return {agent: moment for agent, moment in heard if moment is not None}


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
