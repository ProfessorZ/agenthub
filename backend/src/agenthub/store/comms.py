"""Agent-to-agent messages and the needs-human inbox."""

import sqlite3
from datetime import datetime, timedelta

from agenthub.db import from_iso, like_pattern, to_iso
from agenthub.errors import ConflictError, InvalidError, NotFoundError
from agenthub.models import Message, Question, QuestionKind, QuestionStatus, TaskStatus
from agenthub.store import agents, events, limits, tasks
from agenthub.store.projects import require_project

_PREVIEW_LENGTH = 80
# How long a task stays reserved for the agent that asked, counted from the
# answer. Long enough for a session that is polling to come back for it; short
# enough that a session which ended does not hold the task forever.
RESERVATION_GRACE = timedelta(hours=1)


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= _PREVIEW_LENGTH else f"{flat[: _PREVIEW_LENGTH - 1]}…"


def _message(row: sqlite3.Row) -> Message:
    created_at = from_iso(row["created_at"])
    assert created_at is not None
    return Message(
        id=row["id"],
        project_id=row["project_id"],
        task_id=row["task_id"],
        sender=row["sender"],
        recipient=row["recipient"],
        body=row["body"],
        created_at=created_at,
    )


def _question(row: sqlite3.Row) -> Question:
    created_at = from_iso(row["created_at"])
    assert created_at is not None
    return Question(
        id=row["id"],
        project_id=row["project_id"],
        task_id=row["task_id"],
        asked_by=row["asked_by"],
        kind=QuestionKind(row["kind"]),
        body=row["body"],
        blocking=bool(row["blocking"]),
        status=QuestionStatus(row["status"]),
        answer=row["answer"],
        answered_by=row["answered_by"],
        created_at=created_at,
        answered_at=from_iso(row["answered_at"]),
    )


def send_message(
    conn: sqlite3.Connection,
    *,
    sender: str,
    body: str,
    now: datetime,
    recipient: str | None = None,
    project_id: str | None = None,
    task_id: int | None = None,
) -> Message:
    """Leave a message for one participant, or for everyone.

    Args:
        conn: Board database connection.
        sender: Who writes.
        body: Message text.
        now: Time of sending.
        recipient: Addressee; omit to broadcast.
        project_id: Project the message is about.
        task_id: Task the message is about.

    Returns:
        The stored message.

    Raises:
        InvalidError: If the body is blank.
        NotFoundError: If the project does not exist.
    """
    if not body.strip():
        raise InvalidError("Message body must not be blank.")
    limits.check_length(body, "Message", limits.BODY_MAX)
    limits.check_length(recipient, "Recipient", limits.NAME_MAX)
    if task_id is not None:
        task = conn.execute("SELECT project_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise NotFoundError(f"Task #{task_id} does not exist.")
        if project_id is not None and project_id != task["project_id"]:
            raise InvalidError(
                f"Task #{task_id} belongs to project '{task['project_id']}', not '{project_id}'."
            )
        project_id = task["project_id"]
    if project_id is not None:
        require_project(conn, project_id)
    agents.touch(conn, sender, now)
    cursor = conn.execute(
        "INSERT INTO messages (project_id, task_id, sender, recipient, body, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (project_id, task_id, sender, recipient or None, body.strip(), to_iso(now)),
    )
    row = conn.execute("SELECT * FROM messages WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return _message(row)


def read_inbox(
    conn: sqlite3.Connection,
    *,
    agent: str,
    now: datetime,
    project_id: str | None = None,
    mark_read: bool = True,
) -> list[Message]:
    """Return an agent's unread messages, oldest first.

    Broadcasts sent before the agent first appeared are left out, so a new
    agent is not handed the entire history as "unread".

    Args:
        conn: Board database connection.
        agent: Whose inbox to read.
        now: Time of reading.
        project_id: Only messages about this project.
        mark_read: Whether returned messages stop being unread.

    Returns:
        Unread direct messages and broadcasts.
    """
    agents.touch(conn, agent, now)
    query = (
        "SELECT m.* FROM messages m JOIN agents a ON a.id = ?"
        " WHERE m.sender != a.id"
        " AND (m.recipient = a.id OR (m.recipient IS NULL AND m.created_at >= a.first_seen_at))"
        " AND NOT EXISTS (SELECT 1 FROM message_reads r"
        "                 WHERE r.message_id = m.id AND r.reader = a.id)"
    )
    params: list[str] = [agent]
    if project_id is not None:
        query += " AND m.project_id = ?"
        params.append(project_id)
    rows = conn.execute(f"{query} ORDER BY m.id", params).fetchall()
    if mark_read:
        conn.executemany(
            "INSERT OR IGNORE INTO message_reads (message_id, reader, read_at) VALUES (?, ?, ?)",
            [(row["id"], agent, to_iso(now)) for row in rows],
        )
    return [_message(row) for row in rows]


def list_messages(
    conn: sqlite3.Connection,
    *,
    project_id: str | None = None,
    task_id: int | None = None,
    limit: int = 100,
) -> list[Message]:
    """Return the latest messages of a project or task, oldest first.

    Args:
        conn: Board database connection.
        project_id: Only messages about this project.
        task_id: Only messages about this task.
        limit: Maximum number of messages.

    Returns:
        The most recent matching messages in chronological order.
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
        f"SELECT * FROM messages {where} ORDER BY id DESC LIMIT ?", (*params, limit)
    ).fetchall()
    return [_message(row) for row in reversed(rows)]


def search_messages(
    conn: sqlite3.Connection,
    *,
    query: str,
    project_id: str | None = None,
    limit: int = 20,
) -> list[Message]:
    """Search messages by body text, newest first.

    Args:
        conn: Board database connection.
        query: Non-empty text to match.
        project_id: Optional project filter.
        limit: Maximum number of matches.

    Returns:
        Matching messages, newest first.
    """
    pattern = like_pattern(query)
    clauses = ["body LIKE ? ESCAPE '\\'"]
    params: list[str | int] = [pattern]
    if project_id is not None:
        clauses.append("project_id = ?")
        params.append(project_id)
    where = " AND ".join(clauses)
    rows = conn.execute(
        f"SELECT * FROM messages WHERE {where} ORDER BY id DESC LIMIT ?", (*params, limit)
    ).fetchall()
    return [_message(row) for row in rows]


def ask_question(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    asked_by: str,
    body: str,
    now: datetime,
    task_id: int | None = None,
    kind: QuestionKind = QuestionKind.QUESTION,
    blocking: bool = True,
) -> Question:
    """Put a question or approval request in front of the human owner.

    A blocking question on a task parks that task: the claim is dropped so the
    lease cannot expire while the human is away, and the task is reserved for
    the asker so it returns to them once answered.

    Args:
        conn: Board database connection.
        project_id: Project the question is about.
        asked_by: Who asks.
        body: The question, with enough context to answer it cold.
        now: Time of asking.
        task_id: Task the question is about.
        kind: Whether information or a go-ahead is needed.
        blocking: Whether the task must wait for the answer.

    Returns:
        The open question.

    Raises:
        InvalidError: If the body is blank or the task is in another project.
        NotFoundError: If the project or task does not exist.
        ConflictError: If a blocking question targets a task another agent holds.
    """
    require_project(conn, project_id)
    if not body.strip():
        raise InvalidError("Question body must not be blank.")
    limits.check_length(body, "Question", limits.BODY_MAX)
    task = None
    if task_id is not None:
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise NotFoundError(f"Task #{task_id} does not exist.")
        if task["project_id"] != project_id:
            raise InvalidError(
                f"Task #{task_id} belongs to project '{task['project_id']}', not '{project_id}'."
            )
        holder = task["claimed_by"]
        if blocking and task["status"] == TaskStatus.IN_PROGRESS and holder != asked_by:
            # Parking drops the claim, so only the agent doing the work may do it.
            raise ConflictError(
                f"Task #{task_id} is held by '{holder}'. Ask with blocking=false, or message them."
            )
    stamp = to_iso(now)
    cursor = conn.execute(
        "INSERT INTO questions (project_id, task_id, asked_by, kind, body, blocking, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (project_id, task_id, asked_by, kind, body.strip(), int(blocking), stamp),
    )
    question_id = cursor.lastrowid
    assert question_id is not None
    agents.touch(conn, asked_by, now)
    events.record(
        conn,
        actor=asked_by,
        type="question.asked",
        summary=f"asked you: “{_preview(body)}”",
        now=now,
        project_id=project_id,
        task_id=task_id,
    )
    parkable = (TaskStatus.QUEUED, TaskStatus.IN_PROGRESS)
    if task is not None and blocking and task["status"] in parkable:
        was_holder = task["claimed_by"] == asked_by
        conn.execute(
            "UPDATE tasks SET status = ?, claimed_by = NULL, lease_expires_at = NULL,"
            " assignee = CASE WHEN ? THEN ? ELSE COALESCE(assignee, ?) END,"
            # Still somebody's choice only if this does not change the assignee.
            " assignee_chosen = CASE WHEN assignee IS NULL OR (? AND assignee != ?) THEN 0"
            " ELSE assignee_chosen END,"
            " reserved_until = NULL, updated_at = ? WHERE id = ?",
            (
                TaskStatus.BLOCKED,
                was_holder,
                asked_by,
                asked_by,
                was_holder,
                asked_by,
                stamp,
                task_id,
            ),
        )
        events.record(
            conn,
            actor=asked_by,
            type="task.blocked",
            summary=f"parked “{task['title']}” until you answer.",
            now=now,
            project_id=project_id,
            task_id=task_id,
        )
    return get_question(conn, question_id)


def get_question(conn: sqlite3.Connection, question_id: int) -> Question:
    """Return one question.

    Args:
        conn: Board database connection.
        question_id: Question number.

    Returns:
        The question, including its answer once given.

    Raises:
        NotFoundError: If no such question exists.
    """
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"Question #{question_id} does not exist.")
    return _question(row)


def list_questions(
    conn: sqlite3.Connection,
    *,
    status: QuestionStatus | None = None,
    project_id: str | None = None,
    task_id: int | None = None,
    asked_by: str | None = None,
    limit: int = 200,
) -> list[Question]:
    """Return questions, oldest first so the longest-waiting one is on top.

    Args:
        conn: Board database connection.
        status: Only open or only answered questions.
        project_id: Only questions about this project.
        task_id: Only questions about this task.
        asked_by: Only questions from this agent.
        limit: Maximum number of questions.

    Returns:
        Matching questions.
    """
    filters = {
        "status": status,
        "project_id": project_id,
        "task_id": task_id,
        "asked_by": asked_by,
    }
    active = {column: value for column, value in filters.items() if value is not None}
    where = f"WHERE {' AND '.join(f'{column} = ?' for column in active)}" if active else ""
    rows = conn.execute(
        f"SELECT * FROM questions {where} ORDER BY id LIMIT ?", (*active.values(), limit)
    ).fetchall()
    return [_question(row) for row in rows]


def answer_question(
    conn: sqlite3.Connection, *, question_id: int, answered_by: str, answer: str, now: datetime
) -> Question:
    """Answer a question, unblock its task and tell the asker.

    Args:
        conn: Board database connection.
        question_id: Question number.
        answered_by: Who answers, normally the human owner.
        answer: The answer text.
        now: Time of answering.

    Returns:
        The answered question.

    Raises:
        NotFoundError: If no such question exists.
        InvalidError: If the answer is blank.
        ConflictError: If the question was answered before.
    """
    question = get_question(conn, question_id)
    if not answer.strip():
        raise InvalidError("Answer must not be blank.")
    limits.check_length(answer, "Answer", limits.BODY_MAX)
    if question.status is QuestionStatus.ANSWERED:
        raise ConflictError(f"Question #{question_id} was already answered.")
    if question.status is QuestionStatus.WITHDRAWN:
        raise ConflictError(
            f"Question #{question_id} was withdrawn: its task was cancelled, closed or requeued."
        )
    stamp = to_iso(now)
    conn.execute(
        "UPDATE questions SET status = ?, answer = ?, answered_by = ?, answered_at = ?"
        " WHERE id = ?",
        (QuestionStatus.ANSWERED, answer.strip(), answered_by, stamp, question_id),
    )
    events.record(
        conn,
        actor=answered_by,
        type="question.answered",
        summary=f"answered {question.asked_by}: “{_preview(answer)}”",
        now=now,
        project_id=question.project_id,
        task_id=question.task_id,
    )
    if question.task_id is not None and question.blocking:
        _unblock_if_clear(conn, question.task_id, answered_by, question.asked_by, now)
    # The asker may be mid-session and polling its inbox rather than the question.
    send_message(
        conn,
        sender=answered_by,
        recipient=question.asked_by,
        body=f"Answer to question #{question_id} (“{_preview(question.body)}”): {answer.strip()}",
        now=now,
        project_id=question.project_id,
        task_id=question.task_id,
    )
    return get_question(conn, question_id)


def _unblock_if_clear(
    conn: sqlite3.Connection, task_id: int, actor: str, asker: str, now: datetime
) -> None:
    still_open = conn.execute(
        "SELECT COUNT(*) FROM questions WHERE task_id = ? AND blocking = 1 AND status = ?",
        (task_id, QuestionStatus.OPEN),
    ).fetchone()[0]
    if still_open:
        return
    unblocked = conn.execute(
        "UPDATE tasks SET status = ?, updated_at = ?,"
        " reserved_until = CASE WHEN assignee = ?"
        f" AND NOT {tasks.KEPT_FOR_ROLE} THEN ? ELSE reserved_until END"
        " WHERE id = ? AND status = ? RETURNING title, project_id",
        (
            TaskStatus.QUEUED,
            to_iso(now),
            asker,
            to_iso(now + RESERVATION_GRACE),
            task_id,
            TaskStatus.BLOCKED,
        ),
    ).fetchone()
    if unblocked is None:
        return
    events.record(
        conn,
        actor=actor,
        type="task.unblocked",
        summary=f"unblocked “{unblocked['title']}”; it is back in the queue.",
        now=now,
        project_id=unblocked["project_id"],
        task_id=task_id,
    )


def withdraw_question(
    conn: sqlite3.Connection,
    *,
    question_id: int,
    actor: str,
    now: datetime,
    force: bool = False,
) -> Question:
    """Withdraw an open question that no longer needs an answer.

    If the question was blocking a task and no other blocking questions remain
    open on that task, the task returns to the queue reserved for its asker.

    Args:
        conn: Board database connection.
        question_id: Question number.
        actor: Who withdraws the question.
        now: Time of withdrawal.
        force: Whether the owner may withdraw someone else's question.

    Returns:
        The withdrawn question.

    Raises:
        NotFoundError: If no such question exists.
        ConflictError: If already closed or asked by another agent.
    """
    question = get_question(conn, question_id)
    if question.status is not QuestionStatus.OPEN:
        raise ConflictError(f"Question #{question_id} is already {question.status}.")
    if not force and question.asked_by != actor:
        raise ConflictError(f"Only '{question.asked_by}' can withdraw question #{question_id}.")
    conn.execute(
        "UPDATE questions SET status = ?, answered_at = ? WHERE id = ?",
        (QuestionStatus.WITHDRAWN, to_iso(now), question_id),
    )
    agents.touch(conn, actor, now)
    events.record(
        conn,
        actor=actor,
        type="question.withdrawn",
        summary=f"withdrew question “{_preview(question.body)}”.",
        now=now,
        project_id=question.project_id,
        task_id=question.task_id,
    )
    if question.task_id is not None and question.blocking:
        _unblock_if_clear(conn, question.task_id, actor, question.asked_by, now)
    return get_question(conn, question_id)
