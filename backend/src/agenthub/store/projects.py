"""Projects and the counters shown on their board cards."""

import re
import sqlite3
from datetime import datetime

from agenthub import hook
from agenthub.db import from_iso, to_iso
from agenthub.errors import ConflictError, InvalidError, NotFoundError
from agenthub.models import Project, ProjectStatus, QuestionStatus, TaskStatus
from agenthub.store import agents, events, limits


def slugify(name: str) -> str:
    """Turn a display name into a URL- and prompt-friendly project id.

    Args:
        name: Human-readable project name.

    Returns:
        Lowercase text with runs of other characters collapsed to hyphens.
    """
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _folders(project_id: str, repo_url: str | None) -> list[str]:
    """Name the folders whose sessions and teams belong to a project.

    A project is often called something else than its code, so the name of its
    repository counts as well as its id.
    """
    # The last part of a URL, of a path, or of the short form "host:shop.git".
    last = re.split(r"[/:\\]", (repo_url or "").strip().rstrip("/\\"))[-1].removesuffix(".git")
    # Tidied up like the hooks do it, or the two would not compare equal. They
    # also cut long names short, and an id can be longer than that.
    names = [hook.plain_name(name).lower() for name in (project_id, last) if name]
    return list(dict.fromkeys([project_id, *names]))


def _project(conn: sqlite3.Connection, row: sqlite3.Row) -> Project:
    counts = dict.fromkeys(TaskStatus, 0)
    for count_row in conn.execute(
        "SELECT status, COUNT(*) AS total FROM tasks WHERE project_id = ? GROUP BY status",
        (row["id"],),
    ):
        counts[TaskStatus(count_row["status"])] = count_row["total"]
    open_questions = conn.execute(
        "SELECT COUNT(*) FROM questions WHERE project_id = ? AND status = ?",
        (row["id"], QuestionStatus.OPEN),
    ).fetchone()[0]
    created_at = from_iso(row["created_at"])
    assert created_at is not None
    return Project(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        repo_url=row["repo_url"],
        status=ProjectStatus(row["status"]),
        created_at=created_at,
        task_counts=counts,
        open_questions=open_questions,
        folders=_folders(row["id"], row["repo_url"]),
    )


def require_project(conn: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    """Fetch a project row or fail.

    Args:
        conn: Board database connection.
        project_id: Project id (slug).

    Returns:
        The raw project row.

    Raises:
        NotFoundError: If no such project exists.
    """
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Project '{project_id}' does not exist.")
    return row


def create_project(
    conn: sqlite3.Connection,
    *,
    name: str,
    description: str,
    actor: str,
    now: datetime,
    repo_url: str | None = None,
    project_id: str | None = None,
) -> Project:
    """Create a project.

    Args:
        conn: Board database connection.
        name: Display name.
        description: What the project is about.
        actor: Who creates it.
        now: Time of creation.
        repo_url: Repository location, if any.
        project_id: Explicit id; derived from the name when omitted.

    Returns:
        The new project.

    Raises:
        InvalidError: If the name yields no usable id.
        ConflictError: If a project with that id already exists.
    """
    slug = slugify(project_id or name)
    if not name.strip() or not slug:
        raise InvalidError("Project name must contain letters or digits.")
    limits.check_length(name, "Project name", limits.TITLE_MAX)
    limits.check_length(description, "Project description", limits.BODY_MAX)
    limits.check_length(repo_url, "Repository", limits.URL_MAX)
    exists = conn.execute("SELECT 1 FROM projects WHERE id = ?", (slug,)).fetchone()
    if exists is not None:
        raise ConflictError(f"Project '{slug}' already exists.")
    conn.execute(
        "INSERT INTO projects (id, name, description, repo_url, created_at) VALUES (?, ?, ?, ?, ?)",
        (slug, name.strip(), description, repo_url or None, to_iso(now)),
    )
    agents.touch(conn, actor, now)
    events.record(
        conn,
        actor=actor,
        type="project.created",
        summary=f"created project “{name.strip()}”.",
        now=now,
        project_id=slug,
    )
    return get_project(conn, slug)


def get_project(conn: sqlite3.Connection, project_id: str) -> Project:
    """Return one project with its counters.

    Args:
        conn: Board database connection.
        project_id: Project id (slug).

    Returns:
        The project.

    Raises:
        NotFoundError: If no such project exists.
    """
    return _project(conn, require_project(conn, project_id))


def list_projects(conn: sqlite3.Connection, *, include_archived: bool = False) -> list[Project]:
    """Return projects ordered by name.

    Args:
        conn: Board database connection.
        include_archived: Whether to include archived projects.

    Returns:
        Matching projects with their counters.
    """
    query = "SELECT * FROM projects"
    params: tuple[str, ...] = ()
    if not include_archived:
        query += " WHERE status = ?"
        params = (ProjectStatus.ACTIVE,)
    rows = conn.execute(f"{query} ORDER BY name COLLATE NOCASE", params).fetchall()
    return [_project(conn, row) for row in rows]


def update_project(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    actor: str,
    now: datetime,
    name: str | None = None,
    description: str | None = None,
    repo_url: str | None = None,
    status: ProjectStatus | None = None,
) -> Project:
    """Change a project's details; omitted fields stay as they are.

    Args:
        conn: Board database connection.
        project_id: Project id (slug).
        actor: Who makes the change.
        now: Time of the change.
        name: New display name.
        description: New description.
        repo_url: New repository location; an empty string clears it.
        status: Archive or reactivate the project.

    Returns:
        The updated project.

    Raises:
        NotFoundError: If no such project exists.
        InvalidError: If the new name is blank.
    """
    require_project(conn, project_id)
    if name is not None and not name.strip():
        raise InvalidError("Project name must not be blank.")
    limits.check_length(name, "Project name", limits.TITLE_MAX)
    limits.check_length(description, "Project description", limits.BODY_MAX)
    limits.check_length(repo_url, "Repository", limits.URL_MAX)
    conn.execute(
        "UPDATE projects SET name = COALESCE(?, name), description = COALESCE(?, description),"
        " repo_url = CASE WHEN ? IS NULL THEN repo_url ELSE NULLIF(?, '') END,"
        " status = COALESCE(?, status) WHERE id = ?",
        (name.strip() if name else None, description, repo_url, repo_url, status, project_id),
    )
    agents.touch(conn, actor, now)
    events.record(
        conn,
        actor=actor,
        type="project.updated",
        summary="updated the project details.",
        now=now,
        project_id=project_id,
    )
    return get_project(conn, project_id)
