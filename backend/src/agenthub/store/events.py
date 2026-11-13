"""The append-only activity timeline."""

import sqlite3
from datetime import datetime

from agenthub.db import from_iso, to_iso
from agenthub.models import Event

# Actor recorded for changes the board makes on its own, such as lease expiry.
SYSTEM_ACTOR = "system"


def _event(row: sqlite3.Row) -> Event:
    created_at = from_iso(row["created_at"])
    assert created_at is not None
    return Event(
        id=row["id"],
        project_id=row["project_id"],
        task_id=row["task_id"],
        actor=row["actor"],
        type=row["type"],
        summary=row["summary"],
        created_at=created_at,
    )


def record(
    conn: sqlite3.Connection,
    *,
    actor: str,
    type: str,
    summary: str,
    now: datetime,
    project_id: str | None = None,
    task_id: int | None = None,
) -> None:
    """Append one entry to the timeline.

    Args:
        conn: Board database connection.
        actor: Who caused the change.
        type: Machine-readable kind, for example ``task.claimed``.
        summary: What the actor did, as a lowercase verb phrase; the board shows it
            right after the actor's name ("<actor> started “X”.").
        now: Time of the change.
        project_id: Project the change belongs to, if any.
        task_id: Task the change belongs to, if any.
    """
    conn.execute(
        "INSERT INTO events (project_id, task_id, actor, type, summary, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (project_id, task_id, actor, type, summary, to_iso(now)),
    )


def list_events(
    conn: sqlite3.Connection,
    *,
    project_id: str | None = None,
    task_id: int | None = None,
    limit: int = 100,
) -> list[Event]:
    """Return the most recent timeline entries, newest first.

    Args:
        conn: Board database connection.
        project_id: Only entries of this project.
        task_id: Only entries of this task.
        limit: Maximum number of entries.

    Returns:
        Matching entries, newest first.
    """
    clauses: list[str] = []
    params: list[str | int] = []
    if project_id is not None:
        clauses.append("project_id = ?")
        params.append(project_id)
    if task_id is not None:
        clauses.append("task_id = ?")
        params.append(task_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM events {where} ORDER BY id DESC LIMIT ?", (*params, limit)
    ).fetchall()
    return [_event(row) for row in rows]
