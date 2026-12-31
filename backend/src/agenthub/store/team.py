"""The permanent team: what members are for, and what they remember.

Members join through the hook of an agent (`agenthub.hook`), the first time a
subagent with an agent file works in a project.
"""

import sqlite3
from datetime import datetime

from agenthub.db import from_iso, to_iso
from agenthub.errors import ConflictError, InvalidError, NotFoundError
from agenthub.models import Memory
from agenthub.store import limits, sessions

MEMORY_MAX = 500
PURPOSE_MAX = 500
# All of them are read back into an agent's context, or nearly so.
MOST_MEMORIES = 30


def _memory(row: sqlite3.Row) -> Memory:
    created_at = from_iso(row["created_at"])
    assert created_at is not None
    return Memory(id=row["id"], agent=row["agent"], text=row["text"], created_at=created_at)


def memories(conn: sqlite3.Connection, agent: str) -> list[Memory]:
    """Return what an agent noted for itself, newest first."""
    rows = conn.execute(
        "SELECT * FROM memories WHERE agent = ? ORDER BY id DESC", (agent,)
    ).fetchall()
    return [_memory(row) for row in rows]


def remember(conn: sqlite3.Connection, agent: str, text: str, *, now: datetime) -> Memory:
    """Keep a note that the agent hears the next time it starts.

    Args:
        conn: Board database connection.
        agent: Whose note it is.
        text: One fact or lesson.
        now: Time of the note.

    Returns:
        The stored note.

    Raises:
        InvalidError: If it is empty or too long, or the agent has too many.
    """
    if not text.strip():
        raise InvalidError("Write down what you want to remember.")
    limits.check_length(text.strip(), "A note", MEMORY_MAX)
    kept = conn.execute("SELECT count(*) FROM memories WHERE agent = ?", (agent,)).fetchone()[0]
    if kept >= MOST_MEMORIES:
        raise InvalidError(
            f"You already have {kept} notes. Use `forget` on one that no longer matters first."
        )
    row = conn.execute(
        "INSERT INTO memories (agent, text, created_at) VALUES (?, ?, ?) RETURNING *",
        (agent, text.strip(), to_iso(now)),
    ).fetchone()
    return _memory(row)


def forget(conn: sqlite3.Connection, memory_id: int, *, agent: str | None = None) -> None:
    """Delete a note.

    Args:
        conn: Board database connection.
        memory_id: The note.
        agent: Who asks; None for the owner, who may delete any note.

    Raises:
        NotFoundError: If there is no such note, or it is someone else's.
    """
    deleted = conn.execute(
        "DELETE FROM memories WHERE id = ? AND agent = COALESCE(?, agent)", (memory_id, agent)
    ).rowcount
    if deleted == 0:
        raise NotFoundError(f"You have no note {memory_id}.")


def _require_member(conn: sqlite3.Connection, member: str) -> None:
    row = conn.execute("SELECT team FROM agents WHERE id = ?", (member,)).fetchone()
    if row is None or row["team"] is None:
        raise NotFoundError(f"'{member}' is not on a team.")


def set_purpose(conn: sqlite3.Connection, member: str, purpose: str) -> None:
    """Change what a member is for, as agents and the owner read it.

    Raises:
        InvalidError: If the text is too long.
        NotFoundError: If there is no such member.
    """
    _require_member(conn, member)
    limits.check_length(purpose.strip(), "The purpose", PURPOSE_MAX)
    conn.execute("UPDATE agents SET description = ? WHERE id = ?", (purpose.strip(), member))


def remove(conn: sqlite3.Connection, member: str, *, now: datetime) -> None:
    """Take a member off the team and delete its notes. Its finished work stays.

    Raises:
        ConflictError: If it is at work.
        NotFoundError: If there is no such member.
    """
    _require_member(conn, member)
    if member in sessions.live_sessions(conn, now=now):
        raise ConflictError(f"'{member}' is working right now. Try again when it is done.")
    held = conn.execute(
        "SELECT id FROM tasks WHERE status = 'in_progress' AND claimed_by = ?", (member,)
    ).fetchone()
    if held is not None:
        raise ConflictError(f"'{member}' still holds task #{held['id']}. Release that first.")
    conn.execute("DELETE FROM memories WHERE agent = ?", (member,))
    conn.execute("DELETE FROM agents WHERE id = ?", (member,))
