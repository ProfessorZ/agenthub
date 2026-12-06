"""Shared project memory: notes and decisions."""

import sqlite3
from datetime import datetime

from agenthub.db import from_iso, like_pattern, to_iso
from agenthub.errors import InvalidError, NotFoundError
from agenthub.models import Note, NoteKind
from agenthub.store import agents, events, limits
from agenthub.store.projects import require_project


def _note(row: sqlite3.Row) -> Note:
    created_at = from_iso(row["created_at"])
    updated_at = from_iso(row["updated_at"])
    assert created_at is not None and updated_at is not None
    return Note(
        id=row["id"],
        project_id=row["project_id"],
        kind=NoteKind(row["kind"]),
        title=row["title"],
        body=row["body"],
        author=row["author"],
        created_at=created_at,
        updated_at=updated_at,
    )


def _require_row(conn: sqlite3.Connection, note_id: int) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM notes WHERE id = ?", (note_id,)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Note #{note_id} does not exist.")
    return row


def add_note(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    title: str,
    body: str,
    author: str,
    now: datetime,
    kind: NoteKind = NoteKind.NOTE,
) -> Note:
    """Record context or a decision that later sessions should know about.

    Args:
        conn: Board database connection.
        project_id: Project the note belongs to.
        title: Short label.
        body: The content.
        author: Who writes it.
        now: Time of writing.
        kind: Plain note or a decision.

    Returns:
        The stored note.

    Raises:
        NotFoundError: If the project does not exist.
        InvalidError: If the title is blank.
    """
    require_project(conn, project_id)
    if not title.strip():
        raise InvalidError("Note title must not be blank.")
    limits.check_length(title, "Note title", limits.TITLE_MAX)
    limits.check_length(body, "Note", limits.BODY_MAX)
    stamp = to_iso(now)
    cursor = conn.execute(
        "INSERT INTO notes (project_id, kind, title, body, author, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (project_id, kind, title.strip(), body, author, stamp, stamp),
    )
    agents.touch(conn, author, now)
    label = "decision" if kind is NoteKind.DECISION else "note"
    events.record(
        conn,
        actor=author,
        type="note.added",
        summary=f"recorded {label} “{title.strip()}”.",
        now=now,
        project_id=project_id,
    )
    return _note(_require_row(conn, cursor.lastrowid or 0))


def update_note(
    conn: sqlite3.Connection,
    *,
    note_id: int,
    actor: str,
    now: datetime,
    title: str | None = None,
    body: str | None = None,
) -> Note:
    """Edit a note; omitted fields stay as they are.

    Args:
        conn: Board database connection.
        note_id: Note number.
        actor: Who edits.
        now: Time of the edit.
        title: New label.
        body: New content.

    Returns:
        The updated note.

    Raises:
        NotFoundError: If the note does not exist.
        InvalidError: If the new title is blank.
    """
    row = _require_row(conn, note_id)
    if title is not None and not title.strip():
        raise InvalidError("Note title must not be blank.")
    limits.check_length(title, "Note title", limits.TITLE_MAX)
    limits.check_length(body, "Note", limits.BODY_MAX)
    conn.execute(
        "UPDATE notes SET title = COALESCE(?, title), body = COALESCE(?, body), updated_at = ?"
        " WHERE id = ?",
        (title.strip() if title else None, body, to_iso(now), note_id),
    )
    agents.touch(conn, actor, now)
    events.record(
        conn,
        actor=actor,
        type="note.updated",
        summary=f"edited note “{row['title']}”.",
        now=now,
        project_id=row["project_id"],
    )
    return _note(_require_row(conn, note_id))


def delete_note(conn: sqlite3.Connection, *, note_id: int, actor: str, now: datetime) -> None:
    """Remove a note.

    Args:
        conn: Board database connection.
        note_id: Note number.
        actor: Who removes it.
        now: Time of removal.

    Raises:
        NotFoundError: If the note does not exist.
    """
    row = _require_row(conn, note_id)
    conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    events.record(
        conn,
        actor=actor,
        type="note.deleted",
        summary=f"deleted note “{row['title']}”.",
        now=now,
        project_id=row["project_id"],
    )


def get_note(conn: sqlite3.Connection, note_id: int) -> Note:
    """Return one note.

    Args:
        conn: Board database connection.
        note_id: Note number.

    Returns:
        The note.

    Raises:
        NotFoundError: If the note does not exist.
    """
    return _note(_require_row(conn, note_id))


def list_notes(conn: sqlite3.Connection, *, project_id: str) -> list[Note]:
    """Return a project's notes, decisions first, then most recently edited.

    Args:
        conn: Board database connection.
        project_id: Project id (slug).

    Returns:
        The project's notes.
    """
    rows = conn.execute(
        "SELECT * FROM notes WHERE project_id = ? ORDER BY (kind = 'decision') DESC,"
        " updated_at DESC, id DESC",
        (project_id,),
    ).fetchall()
    return [_note(row) for row in rows]


def search_notes(
    conn: sqlite3.Connection,
    *,
    query: str,
    project_id: str | None = None,
    limit: int = 20,
) -> list[Note]:
    """Search notes and decisions by title or body.

    Args:
        conn: Board database connection.
        query: Non-empty text to match.
        project_id: Optional project filter.
        limit: Maximum number of matches.

    Returns:
        Matching notes, decisions first, then most recently updated.
    """
    pattern = like_pattern(query)
    clauses = ["(title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\')"]
    params: list[str | int] = [pattern, pattern]
    if project_id is not None:
        clauses.append("project_id = ?")
        params.append(project_id)
    where = " AND ".join(clauses)
    rows = conn.execute(
        f"SELECT * FROM notes WHERE {where}"
        " ORDER BY (kind = 'decision') DESC, updated_at DESC, id DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return [_note(row) for row in rows]
