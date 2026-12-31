"""The task queue: creation, claiming with leases, dependencies and handoffs."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime, timedelta

from agenthub.db import from_iso, like_pattern, to_iso
from agenthub.errors import ConflictError, InvalidError, NotFoundError
from agenthub.models import (
    PRIORITY_RANK,
    RANK_PRIORITY,
    Priority,
    QuestionStatus,
    Task,
    TaskStatus,
)
from agenthub.store import agents, events, limits
from agenthub.store.projects import require_project

# A queued task is ready once every task it depends on is settled: done, or
# cancelled. A cancelled prerequisite will never be done, so treating it as
# blocking would strand everything behind it.
_SETTLED = (TaskStatus.DONE, TaskStatus.CANCELLED)
_OPEN = (TaskStatus.QUEUED, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED)
_READY = (
    "NOT EXISTS (SELECT 1 FROM task_dependencies d JOIN tasks dep ON dep.id = d.depends_on_id"
    " WHERE d.task_id = t.id AND dep.status NOT IN ('done', 'cancelled'))"
)
# A reservation holds for its agent only. One created by parking a task on a
# question also lapses some time after the answer (`reserved_until`), so a
# session that never returns cannot hold the task hostage.
_AVAILABLE_TO_AGENT = (
    "(t.assignee IS NULL OR t.assignee = ?"
    " OR (t.reserved_until IS NOT NULL AND t.reserved_until < ?))"
)

# A role in a permanent team outlives the subagent that fills it. So a task that
# somebody reserved for the role waits for the next one, however this one ended.
KEPT_FOR_ROLE = (
    "(assignee_chosen = 1 AND EXISTS"
    " (SELECT 1 FROM agents WHERE agents.id = assignee AND agents.team IS NOT NULL))"
)


def _hydrate(conn: sqlite3.Connection, rows: Sequence[sqlite3.Row]) -> list[Task]:
    if not rows:
        return []
    marks = ",".join("?" * len(rows))
    depends_on: dict[int, list[int]] = {}
    blocked_by: dict[int, list[int]] = {}
    for dep in conn.execute(
        "SELECT d.task_id, d.depends_on_id, dep.status FROM task_dependencies d"
        f" JOIN tasks dep ON dep.id = d.depends_on_id WHERE d.task_id IN ({marks})"
        " ORDER BY d.depends_on_id",
        [row["id"] for row in rows],
    ):
        depends_on.setdefault(dep["task_id"], []).append(dep["depends_on_id"])
        if dep["status"] not in _SETTLED:
            blocked_by.setdefault(dep["task_id"], []).append(dep["depends_on_id"])
    return [
        _task(row, depends_on.get(row["id"], []), blocked_by.get(row["id"], [])) for row in rows
    ]


def _task(row: sqlite3.Row, depends_on: list[int], blocked_by: list[int]) -> Task:
    status = TaskStatus(row["status"])
    created_at = from_iso(row["created_at"])
    updated_at = from_iso(row["updated_at"])
    assert created_at is not None and updated_at is not None
    return Task(
        id=row["id"],
        project_id=row["project_id"],
        title=row["title"],
        description=row["description"],
        status=status,
        priority=RANK_PRIORITY[row["priority"]],
        created_by=row["created_by"],
        assignee=row["assignee"],
        claimed_by=row["claimed_by"],
        lease_expires_at=from_iso(row["lease_expires_at"]),
        handoff=row["handoff"],
        branch=row["branch"],
        pr_url=row["pr_url"],
        commit_sha=row["commit_sha"],
        reserved_until=from_iso(row["reserved_until"]),
        depends_on=depends_on,
        blocked_by=blocked_by,
        ready=status is TaskStatus.QUEUED and not blocked_by,
        created_at=created_at,
        updated_at=updated_at,
        completed_at=from_iso(row["completed_at"]),
    )


def _require_row(conn: sqlite3.Connection, task_id: int) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM tasks WHERE id = ?", (task_id,)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Task #{task_id} does not exist.")
    return row


def _require_claimed_by(row: sqlite3.Row, actor: str) -> None:
    if row["status"] == TaskStatus.IN_PROGRESS and row["claimed_by"] == actor:
        return
    if row["status"] == TaskStatus.BLOCKED:
        raise ConflictError(
            f"Task #{row['id']} is parked, waiting for the owner to answer a question."
            " Claim it again once it is answered."
        )
    raise ConflictError(
        f"Task #{row['id']} is not claimed by '{actor}' (status: {row['status']})."
        " The lease may have expired; claim it again before continuing."
    )


def _set_dependencies(conn: sqlite3.Connection, task_id: int, depends_on: Sequence[int]) -> None:
    wanted = sorted(set(depends_on))
    for dependency_id in wanted:
        _require_row(conn, dependency_id)
        if dependency_id == task_id or _depends_on(conn, dependency_id, task_id):
            raise InvalidError(
                f"Task #{task_id} cannot depend on #{dependency_id}: that would create a cycle."
            )
    conn.execute("DELETE FROM task_dependencies WHERE task_id = ?", (task_id,))
    conn.executemany(
        "INSERT INTO task_dependencies (task_id, depends_on_id) VALUES (?, ?)",
        [(task_id, dependency_id) for dependency_id in wanted],
    )


def _depends_on(conn: sqlite3.Connection, task_id: int, target_id: int) -> bool:
    """Tell whether `task_id` depends on `target_id`, directly or transitively."""
    row = conn.execute(
        "WITH RECURSIVE chain(id) AS ("
        " SELECT depends_on_id FROM task_dependencies WHERE task_id = ?"
        " UNION SELECT d.depends_on_id FROM task_dependencies d JOIN chain ON d.task_id = chain.id"
        ") SELECT 1 FROM chain WHERE id = ? LIMIT 1",
        (task_id, target_id),
    ).fetchone()
    return row is not None


def _withdraw_questions(conn: sqlite3.Connection, task_id: int, now: datetime) -> None:
    """Close a task's open questions once nobody is waiting for the answers.

    Without this they would stay in the owner's needs-you list, asking for a
    decision about work that was cancelled, closed or handed back.
    """
    conn.execute(
        "UPDATE questions SET status = ?, answered_at = ? WHERE task_id = ? AND status = ?",
        (QuestionStatus.WITHDRAWN, to_iso(now), task_id, QuestionStatus.OPEN),
    )


def get_task(conn: sqlite3.Connection, task_id: int) -> Task:
    """Return one task.

    Args:
        conn: Board database connection.
        task_id: Task number.

    Returns:
        The task.

    Raises:
        NotFoundError: If no such task exists.
    """
    return _hydrate(conn, [_require_row(conn, task_id)])[0]


def list_tasks(
    conn: sqlite3.Connection,
    *,
    project_id: str | None = None,
    statuses: Sequence[TaskStatus] | None = None,
    claimed_by: str | None = None,
    assignee: str | None = None,
    recent_first: bool = False,
    limit: int = 500,
) -> list[Task]:
    """Return tasks, by default in queue order: highest priority first, then oldest.

    Args:
        conn: Board database connection.
        project_id: Only tasks of this project.
        statuses: Only tasks in one of these states.
        claimed_by: Only tasks currently claimed by this agent.
        assignee: Only tasks reserved for this agent.
        recent_first: Order by last change, newest first, instead of queue order.
            Used for finished work, where the queue order means nothing.
        limit: Maximum number of tasks.

    Returns:
        Matching tasks.
    """
    clauses: list[str] = []
    params: list[str | int] = []
    if project_id is not None:
        clauses.append("project_id = ?")
        params.append(project_id)
    if statuses:
        clauses.append(f"status IN ({','.join('?' * len(statuses))})")
        params.extend(statuses)
    if claimed_by is not None:
        clauses.append("claimed_by = ?")
        params.append(claimed_by)
    if assignee is not None:
        clauses.append("assignee = ?")
        params.append(assignee)
    order = "updated_at DESC, id DESC" if recent_first else "priority DESC, created_at, id"
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM tasks {where} ORDER BY {order} LIMIT ?",
        (*params, limit),
    ).fetchall()
    return _hydrate(conn, rows)


def create_task(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    title: str,
    actor: str,
    now: datetime,
    description: str = "",
    priority: Priority = Priority.NORMAL,
    assignee: str | None = None,
    depends_on: Sequence[int] = (),
) -> Task:
    """Add a task to a project's queue.

    Args:
        conn: Board database connection.
        project_id: Project the task belongs to.
        title: One-line summary.
        actor: Who creates the task, agent or human.
        now: Time of creation.
        description: Full brief; should stand on its own for a fresh agent.
        priority: Queue priority.
        assignee: Reserve the task for one agent; anyone may claim it otherwise.
        depends_on: Tasks that must be done before this one is ready.

    Returns:
        The new task.

    Raises:
        NotFoundError: If the project or a dependency does not exist.
        InvalidError: If the title is blank.
    """
    require_project(conn, project_id)
    if not title.strip():
        raise InvalidError("Task title must not be blank.")
    limits.check_length(title, "Task title", limits.TITLE_MAX)
    limits.check_length(description, "Task brief", limits.BODY_MAX)
    limits.check_length(assignee, "Assignee", limits.NAME_MAX)
    stamp = to_iso(now)
    cursor = conn.execute(
        "INSERT INTO tasks (project_id, title, description, priority, created_by, assignee,"
        " assignee_chosen, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            project_id,
            title.strip(),
            description,
            PRIORITY_RANK[priority],
            actor,
            assignee or None,
            int(bool(assignee)),
            stamp,
            stamp,
        ),
    )
    task_id = cursor.lastrowid
    assert task_id is not None
    _set_dependencies(conn, task_id, depends_on)
    agents.touch(conn, actor, now)
    events.record(
        conn,
        actor=actor,
        type="task.created",
        summary=f"queued “{title.strip()}”.",
        now=now,
        project_id=project_id,
        task_id=task_id,
    )
    return get_task(conn, task_id)


def update_task(
    conn: sqlite3.Connection,
    *,
    task_id: int,
    actor: str,
    now: datetime,
    title: str | None = None,
    description: str | None = None,
    priority: Priority | None = None,
    assignee: str | None = None,
    depends_on: Sequence[int] | None = None,
    branch: str | None = None,
    pr_url: str | None = None,
    commit_sha: str | None = None,
) -> Task:
    """Edit a task; omitted fields stay as they are.

    Args:
        conn: Board database connection.
        task_id: Task number.
        actor: Who makes the change.
        now: Time of the change.
        title: New one-line summary.
        description: New brief.
        priority: New queue priority.
        assignee: Reserve the task for this agent; an empty string unassigns it.
        depends_on: Replacement list of prerequisite tasks.
        branch: Git branch carrying the work.
        pr_url: Pull request for the work.
        commit_sha: Commit that contains the work.

    Returns:
        The updated task.

    Raises:
        NotFoundError: If the task or a dependency does not exist.
        InvalidError: If the title is blank or a dependency would form a cycle.
    """
    row = _require_row(conn, task_id)
    if title is not None and not title.strip():
        raise InvalidError("Task title must not be blank.")
    limits.check_length(title, "Task title", limits.TITLE_MAX)
    limits.check_length(description, "Task brief", limits.BODY_MAX)
    limits.check_length(assignee, "Assignee", limits.NAME_MAX)
    limits.check_length(branch, "Branch", limits.REFERENCE_MAX)
    limits.check_length(commit_sha, "Commit", limits.REFERENCE_MAX)
    limits.check_web_url(pr_url, "Pull request link")
    conn.execute(
        "UPDATE tasks SET title = COALESCE(?, title), description = COALESCE(?, description),"
        " priority = COALESCE(?, priority),"
        " assignee = CASE WHEN ? IS NULL THEN assignee ELSE NULLIF(?, '') END,"
        " assignee_chosen = CASE WHEN ? IS NULL THEN assignee_chosen ELSE ? != '' END,"
        " reserved_until = CASE WHEN ? IS NULL THEN reserved_until ELSE NULL END,"
        " branch = COALESCE(?, branch), pr_url = COALESCE(?, pr_url),"
        " commit_sha = COALESCE(?, commit_sha), updated_at = ? WHERE id = ?",
        (
            title.strip() if title else None,
            description,
            PRIORITY_RANK[priority] if priority else None,
            assignee,
            assignee,
            assignee,
            assignee,
            assignee,
            branch,
            pr_url,
            commit_sha,
            to_iso(now),
            task_id,
        ),
    )
    if depends_on is not None:
        _set_dependencies(conn, task_id, depends_on)
    agents.touch(conn, actor, now)
    events.record(
        conn,
        actor=actor,
        type="task.updated",
        summary=f"edited “{row['title']}”.",
        now=now,
        project_id=row["project_id"],
        task_id=task_id,
    )
    return get_task(conn, task_id)


def expire_leases(conn: sqlite3.Connection, *, now: datetime) -> list[int]:
    """Return tasks whose agent went silent to the queue.

    An agent that crashes or loses its session never releases its claim, so
    the lease is what keeps its task from being stuck forever.

    Args:
        conn: Board database connection.
        now: Reference time.

    Returns:
        Numbers of the tasks that were requeued.
    """
    stamp = to_iso(now)
    stale = conn.execute(
        "SELECT id, project_id, title, claimed_by FROM tasks"
        " WHERE status = ? AND lease_expires_at < ? ORDER BY id",
        (TaskStatus.IN_PROGRESS, stamp),
    ).fetchall()
    for row in stale:
        conn.execute(
            "UPDATE tasks SET status = ?, claimed_by = NULL, lease_expires_at = NULL,"
            " assignee = CASE WHEN assignee = claimed_by"
            f" AND NOT {KEPT_FOR_ROLE} THEN NULL ELSE assignee END,"
            " reserved_until = NULL, updated_at = ? WHERE id = ?",
            (TaskStatus.QUEUED, stamp, row["id"]),
        )
        events.record(
            conn,
            actor=events.SYSTEM_ACTOR,
            type="task.lease_expired",
            summary=f"requeued “{row['title']}” after {row['claimed_by']} went silent.",
            now=now,
            project_id=row["project_id"],
            task_id=row["id"],
        )
    return [row["id"] for row in stale]


def _explain_unclaimable(conn: sqlite3.Connection, task_id: int, agent: str) -> str:
    task = get_task(conn, task_id)
    if task.status is not TaskStatus.QUEUED:
        holder = f" by '{task.claimed_by}'" if task.claimed_by else ""
        return f"Task #{task_id} is {task.status.value}{holder}."
    if task.assignee and task.assignee != agent:
        return f"Task #{task_id} is reserved for '{task.assignee}'."
    waiting = ", ".join(f"#{dep}" for dep in task.blocked_by)
    return f"Task #{task_id} is waiting on unfinished tasks: {waiting}."


def claim_task(
    conn: sqlite3.Connection,
    *,
    agent: str,
    now: datetime,
    lease: timedelta,
    project_id: str | None = None,
    task_id: int | None = None,
) -> Task | None:
    """Claim the next ready task, or one specific task, for an agent.

    The claim is a single UPDATE, so two agents asking at the same moment can
    never both receive the same task.

    Args:
        conn: Board database connection.
        agent: Who claims.
        now: Time of the claim.
        lease: How long the claim holds without a heartbeat.
        project_id: Only consider this project's queue.
        task_id: Claim exactly this task instead of the next in line.

    Returns:
        The claimed task, or None when nothing is ready for this agent.

    Raises:
        NotFoundError: If `task_id` does not exist.
        ConflictError: If `task_id` exists but cannot be claimed right now.
    """
    agents.clean_id(agent)
    expire_leases(conn, now=now)
    if task_id is not None:
        _require_row(conn, task_id)

    stamp = to_iso(now)
    filters = ["t.status = 'queued'", _AVAILABLE_TO_AGENT, _READY]
    params: list[str | int] = [agent, stamp]
    if project_id is not None:
        filters.append("t.project_id = ?")
        params.append(project_id)
    if task_id is not None:
        filters.append("t.id = ?")
        params.append(task_id)
    # Tasks reserved for this agent come first: usually work it was already
    # doing before it had to stop and ask the human something.
    claimed = conn.execute(
        "UPDATE tasks SET status = 'in_progress', claimed_by = ?, lease_expires_at = ?,"
        " updated_at = ?, reserved_until = NULL,"
        # A lapsed reservation for someone else ends when the task is taken.
        " assignee = CASE WHEN assignee = ? THEN assignee ELSE NULL END,"
        " assignee_chosen = CASE WHEN assignee = ? THEN assignee_chosen ELSE 0 END"
        " WHERE id = ("
        f" SELECT t.id FROM tasks t WHERE {' AND '.join(filters)}"
        " ORDER BY (t.assignee = ?) DESC, t.priority DESC, t.created_at, t.id LIMIT 1"
        ") AND status = 'queued' RETURNING *",
        (agent, to_iso(now + lease), stamp, agent, agent, *params, agent),
    ).fetchone()

    if claimed is None:
        if task_id is not None:
            raise ConflictError(_explain_unclaimable(conn, task_id, agent))
        return None
    agents.touch(conn, agent, now, project_id=claimed["project_id"])
    events.record(
        conn,
        actor=agent,
        type="task.claimed",
        summary=f"started “{claimed['title']}”.",
        now=now,
        project_id=claimed["project_id"],
        task_id=claimed["id"],
    )
    return get_task(conn, claimed["id"])


def heartbeat_task(
    conn: sqlite3.Connection, *, task_id: int, actor: str, now: datetime, lease: timedelta
) -> Task:
    """Extend the lease on a task the agent is still working on.

    Args:
        conn: Board database connection.
        task_id: Task number.
        actor: The agent holding the claim.
        now: Time of the heartbeat.
        lease: New lease length, counted from now.

    Returns:
        The task with its extended lease.

    Raises:
        NotFoundError: If the task does not exist.
        ConflictError: If the agent no longer holds the claim.
    """
    _require_claimed_by(_require_row(conn, task_id), actor)
    conn.execute(
        "UPDATE tasks SET lease_expires_at = ? WHERE id = ?", (to_iso(now + lease), task_id)
    )
    agents.touch(conn, actor, now)
    return get_task(conn, task_id)


def complete_task(
    conn: sqlite3.Connection,
    *,
    task_id: int,
    actor: str,
    handoff: str,
    now: datetime,
    branch: str | None = None,
    pr_url: str | None = None,
    commit_sha: str | None = None,
    force: bool = False,
) -> Task:
    """Mark a task done and record what was delivered.

    Args:
        conn: Board database connection.
        task_id: Task number.
        actor: The agent holding the claim, or the owner when forcing.
        handoff: What was done, what was verified and what is left.
        now: Time of completion.
        branch: Git branch carrying the work.
        pr_url: Pull request for the work.
        commit_sha: Commit that contains the work.
        force: Let the owner close a task regardless of who holds it.

    Returns:
        The completed task.

    Raises:
        NotFoundError: If the task does not exist.
        InvalidError: If the handoff is blank.
        ConflictError: If the actor does not hold the claim, or a forced
            completion targets a task that is already done or cancelled.
    """
    row = _require_row(conn, task_id)
    if not handoff.strip():
        raise InvalidError("A handoff summary is required to complete a task.")
    if force and row["status"] in _SETTLED:
        raise ConflictError(f"Task #{task_id} is already {row['status']}. Reopen it first.")
    limits.check_length(handoff, "Handoff", limits.BODY_MAX)
    limits.check_length(branch, "Branch", limits.REFERENCE_MAX)
    limits.check_length(commit_sha, "Commit", limits.REFERENCE_MAX)
    limits.check_web_url(pr_url, "Pull request link")
    if not force:
        _require_claimed_by(row, actor)
    stamp = to_iso(now)
    conn.execute(
        "UPDATE tasks SET status = ?, handoff = ?, lease_expires_at = NULL, completed_at = ?,"
        " updated_at = ?, branch = COALESCE(?, branch), pr_url = COALESCE(?, pr_url),"
        " commit_sha = COALESCE(?, commit_sha), claimed_by = COALESCE(claimed_by, ?)"
        " WHERE id = ?",
        (
            TaskStatus.DONE,
            handoff.strip(),
            stamp,
            stamp,
            branch,
            pr_url,
            commit_sha,
            actor,
            task_id,
        ),
    )
    if force:
        _withdraw_questions(conn, task_id, now)
    agents.touch(conn, actor, now)
    events.record(
        conn,
        actor=actor,
        type="task.completed",
        summary=f"finished “{row['title']}”.",
        now=now,
        project_id=row["project_id"],
        task_id=task_id,
    )
    return get_task(conn, task_id)


def release_task(
    conn: sqlite3.Connection,
    *,
    task_id: int,
    actor: str,
    handoff: str,
    now: datetime,
    force: bool = False,
) -> Task:
    """Give an unfinished task back to the queue.

    Args:
        conn: Board database connection.
        task_id: Task number.
        actor: The agent holding the claim, or the owner when forcing.
        handoff: Where the work stands, so the next agent can continue.
        now: Time of the release.
        force: Let the owner take a task away from the agent holding it.

    Returns:
        The requeued task.

    Raises:
        NotFoundError: If the task does not exist.
        InvalidError: If the handoff is blank.
        ConflictError: If the actor does not hold the claim, or the task is not in progress.
    """
    row = _require_row(conn, task_id)
    if not handoff.strip():
        raise InvalidError("A handoff summary is required to release a task.")
    limits.check_length(handoff, "Handoff", limits.BODY_MAX)
    if not force:
        _require_claimed_by(row, actor)
    elif row["status"] != TaskStatus.IN_PROGRESS:
        raise ConflictError(f"Task #{task_id} is not in progress (status: {row['status']}).")
    conn.execute(
        "UPDATE tasks SET status = ?, handoff = ?, claimed_by = NULL, lease_expires_at = NULL,"
        # Whoever gives a task up should not keep it reserved for themselves. But
        # if it was meant for the role, the next one can go on with the handoff.
        " assignee = CASE WHEN assignee = claimed_by"
        f" AND (? OR NOT {KEPT_FOR_ROLE}) THEN NULL ELSE assignee END,"
        " reserved_until = NULL, updated_at = ? WHERE id = ?",
        (TaskStatus.QUEUED, handoff.strip(), force, to_iso(now), task_id),
    )
    agents.touch(conn, actor, now)
    events.record(
        conn,
        actor=actor,
        type="task.released",
        summary=f"put “{row['title']}” back in the queue.",
        now=now,
        project_id=row["project_id"],
        task_id=task_id,
    )
    return get_task(conn, task_id)


def cancel_task(conn: sqlite3.Connection, *, task_id: int, actor: str, now: datetime) -> Task:
    """Take a task off the board without doing it.

    Args:
        conn: Board database connection.
        task_id: Task number.
        actor: Who cancels.
        now: Time of the cancellation.

    Returns:
        The cancelled task.

    Raises:
        NotFoundError: If the task does not exist.
        ConflictError: If the task is already done.
    """
    row = _require_row(conn, task_id)
    if row["status"] == TaskStatus.DONE:
        raise ConflictError(f"Task #{task_id} is already done.")
    conn.execute(
        "UPDATE tasks SET status = ?, claimed_by = NULL, lease_expires_at = NULL, updated_at = ?"
        " WHERE id = ?",
        (TaskStatus.CANCELLED, to_iso(now), task_id),
    )
    _withdraw_questions(conn, task_id, now)
    agents.touch(conn, actor, now)
    marks = ",".join("?" * len(_OPEN))
    freed = [
        f"#{dependent['task_id']}"
        for dependent in conn.execute(
            "SELECT d.task_id FROM task_dependencies d JOIN tasks t ON t.id = d.task_id"
            f" WHERE d.depends_on_id = ? AND t.status IN ({marks}) ORDER BY d.task_id",
            (task_id, *_OPEN),
        )
    ]
    # Say so on the timeline: work that was held back can now start without
    # its prerequisite, and the owner should not have to discover that later.
    note = (
        f"; {', '.join(freed)} no longer wait{'s' if len(freed) == 1 else ''} for it"
        if freed
        else ""
    )
    events.record(
        conn,
        actor=actor,
        type="task.cancelled",
        summary=f"cancelled “{row['title']}”{note}.",
        now=now,
        project_id=row["project_id"],
        task_id=task_id,
    )
    return get_task(conn, task_id)


def requeue_task(conn: sqlite3.Connection, *, task_id: int, actor: str, now: datetime) -> Task:
    """Reopen a finished, cancelled or blocked task.

    Args:
        conn: Board database connection.
        task_id: Task number.
        actor: Who reopens it.
        now: Time of the change.

    Returns:
        The task, back in the queue.

    Raises:
        NotFoundError: If the task does not exist.
        ConflictError: If the task is queued or in progress already.
    """
    row = _require_row(conn, task_id)
    if row["status"] in (TaskStatus.QUEUED, TaskStatus.IN_PROGRESS):
        raise ConflictError(f"Task #{task_id} is already {row['status']}.")
    conn.execute(
        "UPDATE tasks SET status = ?, claimed_by = NULL, lease_expires_at = NULL,"
        " completed_at = NULL, reserved_until = NULL,"
        # A parked task was reserved for whoever asked; requeueing it without
        # an answer hands it to the pool instead.
        " assignee = CASE WHEN status = 'blocked' THEN NULL ELSE assignee END,"
        " updated_at = ? WHERE id = ?",
        (TaskStatus.QUEUED, to_iso(now), task_id),
    )
    _withdraw_questions(conn, task_id, now)
    agents.touch(conn, actor, now)
    events.record(
        conn,
        actor=actor,
        type="task.requeued",
        summary=f"reopened “{row['title']}”.",
        now=now,
        project_id=row["project_id"],
        task_id=task_id,
    )
    return get_task(conn, task_id)


def search_tasks(
    conn: sqlite3.Connection,
    *,
    query: str,
    project_id: str | None = None,
    limit: int = 20,
) -> list[Task]:
    """Search tasks across titles, briefs and handoffs, most recently updated first.

    Args:
        conn: Board database connection.
        query: Non-empty text to match.
        project_id: Optional project filter.
        limit: Maximum number of matches.

    Returns:
        Matching tasks.
    """
    pattern = like_pattern(query)
    clauses = [
        "(title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\'"
        " OR COALESCE(handoff, '') LIKE ? ESCAPE '\\')"
    ]
    params: list[str | int] = [pattern, pattern, pattern]
    if project_id is not None:
        clauses.append("project_id = ?")
        params.append(project_id)
    where = " AND ".join(clauses)
    rows = conn.execute(
        f"SELECT * FROM tasks WHERE {where} ORDER BY updated_at DESC, id DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return _hydrate(conn, rows)
