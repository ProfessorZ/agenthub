"""REST API consumed by the web board and by scripts."""

import sqlite3
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response
from pydantic import BaseModel

from agenthub import db, views
from agenthub.config import Settings
from agenthub.models import (
    Agent,
    AgentKind,
    AgentToken,
    Event,
    Memory,
    Message,
    Note,
    NoteKind,
    Priority,
    Project,
    ProjectStatus,
    Question,
    QuestionKind,
    QuestionStatus,
    Task,
    TaskStatus,
)
from agenthub.store import agent_tokens, agents, comms, events, notes, projects, tasks, team
from agenthub.webhooks import Notifier

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _notifier(request: Request) -> Notifier:
    notifier: Notifier = request.app.state.notifier
    return notifier


def _conn(
    request: Request, settings: Annotated[Settings, Depends(_settings)]
) -> Iterator[sqlite3.Connection]:
    """Give each request its own connection; writes run as one transaction.

    An error raised by the endpoint propagates through this generator, so a
    half-applied change is rolled back instead of being left on the board.
    Reads run against one snapshot so a page built from several queries is
    consistent.
    """
    with db.connect(settings.db_path, settings.busy_timeout_ms) as conn:
        if request.method in _SAFE_METHODS:
            with db.snapshot(conn):
                yield conn
            return
        with db.transaction(conn):
            yield conn


def _actor(
    settings: Annotated[Settings, Depends(_settings)],
    x_agenthub_actor: Annotated[str | None, Header()] = None,
) -> str:
    """Name of whoever makes the request; the board's owner unless stated otherwise."""
    return x_agenthub_actor or settings.owner


def _now() -> datetime:
    return db.utc_now()


# "function" scope ends the dependency, and so commits, before the response is
# sent. With the default scope the commit would land after the client already
# has its answer: the board's immediate refetch could read the old state, and
# a failed commit would be reported as a success.
Conn = Annotated[sqlite3.Connection, Depends(_conn, scope="function")]
Actor = Annotated[str, Depends(_actor)]
Now = Annotated[datetime, Depends(_now)]
Config = Annotated[Settings, Depends(_settings)]
Notify = Annotated[Notifier, Depends(_notifier)]
# A negative LIMIT means "no limit" to SQLite, so the lower bound matters too.
Limit = Annotated[int, Query(ge=1, le=500)]

router = APIRouter(prefix="/api")


class ProjectIn(BaseModel):
    """Fields for creating a project."""

    name: str
    description: str = ""
    repo_url: str | None = None


class ProjectPatch(BaseModel):
    """Editable project fields; omitted ones are left alone."""

    name: str | None = None
    description: str | None = None
    repo_url: str | None = None
    status: ProjectStatus | None = None


class TeamMemberPatch(BaseModel):
    """What the owner can change about a team member."""

    description: str


class TaskIn(BaseModel):
    """Fields for queueing a task."""

    project_id: str
    title: str
    description: str = ""
    priority: Priority = Priority.NORMAL
    assignee: str | None = None
    depends_on: list[int] = []


class TaskPatch(BaseModel):
    """Editable task fields; omitted ones are left alone."""

    title: str | None = None
    description: str | None = None
    priority: Priority | None = None
    assignee: str | None = None
    depends_on: list[int] | None = None
    branch: str | None = None
    pr_url: str | None = None
    commit_sha: str | None = None


class CompleteIn(BaseModel):
    """Handoff recorded when a task is finished."""

    handoff: str
    branch: str | None = None
    pr_url: str | None = None
    commit_sha: str | None = None


class ReleaseIn(BaseModel):
    """Handoff recorded when a task goes back to the queue."""

    handoff: str


class QuestionIn(BaseModel):
    """Fields for asking the human something."""

    project_id: str
    body: str
    task_id: int | None = None
    kind: QuestionKind = QuestionKind.QUESTION
    blocking: bool = True


class AnswerIn(BaseModel):
    """The human's answer to a question."""

    answer: str


class MessageIn(BaseModel):
    """Fields for sending a message."""

    body: str
    recipient: str | None = None
    project_id: str | None = None
    task_id: int | None = None


class NoteIn(BaseModel):
    """Fields for recording a note or decision."""

    project_id: str
    title: str
    body: str = ""
    kind: NoteKind = NoteKind.NOTE


class NotePatch(BaseModel):
    """Editable note fields; omitted ones are left alone."""

    title: str | None = None
    body: str | None = None


class AgentTokenIn(BaseModel):
    """Request for a personal token."""

    agent: str


class IssuedToken(BaseModel):
    """A freshly issued token; the only time the secret is ever sent."""

    agent: str
    token: str


def _is_owner(actor: str, settings: Settings) -> bool:
    return actor == settings.owner


def _touch_owner(conn: sqlite3.Connection, actor: str, settings: Settings, now: datetime) -> None:
    # The owner never checks in like an agent does, so writes through the web
    # board are what mark them as the human participant.
    if _is_owner(actor, settings):
        agents.touch(conn, actor, now, kind=AgentKind.HUMAN)


@router.get("/health")
def health(settings: Config) -> dict[str, str]:
    """Liveness probe; the only endpoint that needs no token."""
    return {"status": "ok", "board": db.board_id(settings.db_path) or ""}


@router.get("/me")
def me(settings: Config) -> dict[str, str | int]:
    """Tell the web board who it acts as and how long leases last."""
    return {"owner": settings.owner, "lease_minutes": int(settings.lease.total_seconds() // 60)}


@router.get("/projects")
def list_projects(conn: Conn, include_archived: bool = False) -> list[Project]:
    """List projects with their task counters."""
    return projects.list_projects(conn, include_archived=include_archived)


@router.post("/projects", status_code=201)
def create_project(
    body: ProjectIn, conn: Conn, actor: Actor, now: Now, settings: Config
) -> Project:
    """Create a project."""
    _touch_owner(conn, actor, settings, now)
    return projects.create_project(
        conn,
        name=body.name,
        description=body.description,
        repo_url=body.repo_url,
        actor=actor,
        now=now,
    )


@router.get("/projects/{project_id}")
def get_project(project_id: str, conn: Conn) -> Project:
    """Return one project."""
    return projects.get_project(conn, project_id)


@router.get("/projects/{project_id}/overview")
def get_project_overview(project_id: str, conn: Conn, now: Now) -> views.ProjectOverview:
    """Return a project with its notes, open work, open questions and activity."""
    return views.project_overview(conn, project_id, now)


@router.patch("/projects/{project_id}")
def update_project(
    project_id: str, body: ProjectPatch, conn: Conn, actor: Actor, now: Now
) -> Project:
    """Edit or archive a project."""
    return projects.update_project(
        conn, project_id=project_id, actor=actor, now=now, **body.model_dump()
    )


@router.get("/tasks")
def list_tasks(
    conn: Conn,
    project_id: str | None = None,
    status: Annotated[list[TaskStatus] | None, Query()] = None,
    recent: bool = False,
    limit: Limit = 500,
) -> list[Task]:
    """List tasks in queue order, or most recently changed first with `recent`."""
    return tasks.list_tasks(
        conn, project_id=project_id, statuses=status, recent_first=recent, limit=limit
    )


@router.post("/tasks", status_code=201)
def create_task(body: TaskIn, conn: Conn, actor: Actor, now: Now, settings: Config) -> Task:
    """Queue a task."""
    _touch_owner(conn, actor, settings, now)
    return tasks.create_task(conn, actor=actor, now=now, **body.model_dump())


@router.get("/tasks/{task_id}")
def get_task(task_id: int, conn: Conn) -> views.TaskDetail:
    """Return a task with its questions, messages and history."""
    return views.task_detail(conn, task_id)


@router.patch("/tasks/{task_id}")
def update_task(task_id: int, body: TaskPatch, conn: Conn, actor: Actor, now: Now) -> Task:
    """Edit a task."""
    return tasks.update_task(conn, task_id=task_id, actor=actor, now=now, **body.model_dump())


@router.post("/tasks/{task_id}/claim")
def claim_task(task_id: int, conn: Conn, actor: Actor, now: Now, settings: Config) -> Task:
    """Claim one specific task for the acting participant."""
    claimed = tasks.claim_task(conn, agent=actor, now=now, lease=settings.lease, task_id=task_id)
    assert claimed is not None  # A specific task either is claimed or raises.
    return claimed


@router.post("/tasks/{task_id}/heartbeat")
def heartbeat_task(task_id: int, conn: Conn, actor: Actor, now: Now, settings: Config) -> Task:
    """Extend the lease on a task."""
    return tasks.heartbeat_task(conn, task_id=task_id, actor=actor, now=now, lease=settings.lease)


@router.post("/tasks/{task_id}/complete")
def complete_task(
    task_id: int,
    body: CompleteIn,
    conn: Conn,
    actor: Actor,
    now: Now,
    settings: Config,
    notifier: Notify,
    background: BackgroundTasks,
) -> Task:
    """Mark a task done; the owner may close a task held by anyone."""
    task = tasks.complete_task(
        conn,
        task_id=task_id,
        actor=actor,
        now=now,
        force=_is_owner(actor, settings),
        **body.model_dump(),
    )
    background.add_task(notifier.task_completed, task, actor=actor)
    return task


@router.post("/tasks/{task_id}/release")
def release_task(
    task_id: int, body: ReleaseIn, conn: Conn, actor: Actor, now: Now, settings: Config
) -> Task:
    """Return a task to the queue; the owner may take it from anyone."""
    return tasks.release_task(
        conn,
        task_id=task_id,
        actor=actor,
        handoff=body.handoff,
        now=now,
        force=_is_owner(actor, settings),
    )


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: int, conn: Conn, actor: Actor, now: Now) -> Task:
    """Cancel a task."""
    return tasks.cancel_task(conn, task_id=task_id, actor=actor, now=now)


@router.post("/tasks/{task_id}/requeue")
def requeue_task(task_id: int, conn: Conn, actor: Actor, now: Now) -> Task:
    """Reopen a finished, cancelled or blocked task."""
    return tasks.requeue_task(conn, task_id=task_id, actor=actor, now=now)


@router.get("/questions")
def list_questions(
    conn: Conn, status: QuestionStatus | None = None, project_id: str | None = None
) -> list[Question]:
    """List questions, longest-waiting first."""
    return comms.list_questions(conn, status=status, project_id=project_id)


@router.post("/questions", status_code=201)
def ask_question(
    body: QuestionIn,
    conn: Conn,
    actor: Actor,
    now: Now,
    notifier: Notify,
    background: BackgroundTasks,
) -> Question:
    """Ask the human owner a question or for approval."""
    asked = comms.ask_question(conn, asked_by=actor, now=now, **body.model_dump())
    background.add_task(notifier.question_asked, asked)
    return asked


@router.post("/questions/{question_id}/answer")
def answer_question(
    question_id: int,
    body: AnswerIn,
    conn: Conn,
    actor: Actor,
    now: Now,
    settings: Config,
    notifier: Notify,
    background: BackgroundTasks,
) -> Question:
    """Answer a question and unblock the task that waited on it."""
    _touch_owner(conn, actor, settings, now)
    answered = comms.answer_question(
        conn, question_id=question_id, answered_by=actor, answer=body.answer, now=now
    )
    background.add_task(notifier.question_answered, answered)
    return answered


@router.get("/messages")
def list_messages(
    conn: Conn, project_id: str | None = None, task_id: int | None = None, limit: Limit = 100
) -> list[Message]:
    """List recent messages of a project or task in chronological order."""
    return comms.list_messages(conn, project_id=project_id, task_id=task_id, limit=limit)


@router.post("/messages", status_code=201)
def send_message(body: MessageIn, conn: Conn, actor: Actor, now: Now, settings: Config) -> Message:
    """Send a message to one participant, or broadcast it."""
    _touch_owner(conn, actor, settings, now)
    return comms.send_message(conn, sender=actor, now=now, **body.model_dump())


@router.get("/notes")
def list_notes(project_id: str, conn: Conn) -> list[Note]:
    """List a project's notes and decisions."""
    return notes.list_notes(conn, project_id=project_id)


@router.post("/notes", status_code=201)
def add_note(body: NoteIn, conn: Conn, actor: Actor, now: Now) -> Note:
    """Record a note or decision."""
    return notes.add_note(conn, author=actor, now=now, **body.model_dump())


@router.patch("/notes/{note_id}")
def update_note(note_id: int, body: NotePatch, conn: Conn, actor: Actor, now: Now) -> Note:
    """Edit a note."""
    return notes.update_note(conn, note_id=note_id, actor=actor, now=now, **body.model_dump())


@router.delete("/notes/{note_id}", status_code=204)
def delete_note(note_id: int, conn: Conn, actor: Actor, now: Now) -> Response:
    """Delete a note."""
    notes.delete_note(conn, note_id=note_id, actor=actor, now=now)
    return Response(status_code=204)


@router.get("/agents")
def list_agents(conn: Conn, now: Now) -> list[Agent]:
    """List known agents with their presence and current tasks."""
    return agents.list_agents(conn, now=now)


@router.patch("/agents/{agent_id:path}")
def update_team_member(agent_id: str, body: TeamMemberPatch, conn: Conn, now: Now) -> Agent:
    """Change what a member of a project's permanent team is for."""
    team.set_purpose(conn, agent_id, body.description)
    return next(agent for agent in agents.list_agents(conn, now=now) if agent.id == agent_id)


@router.delete("/agents/{agent_id:path}", status_code=204)
def remove_team_member(agent_id: str, conn: Conn, now: Now) -> Response:
    """Take a member off its team and delete its notes; tasks and handoffs stay."""
    team.remove(conn, agent_id, now=now)
    return Response(status_code=204)


@router.get("/agents/{agent_id:path}/memories")
def list_memories(agent_id: str, conn: Conn) -> list[Memory]:
    """List the notes an agent left for itself, newest first."""
    return team.memories(conn, agent_id)


@router.delete("/memories/{memory_id}", status_code=204)
def delete_memory(memory_id: int, conn: Conn) -> Response:
    """Delete any agent's note."""
    team.forget(conn, memory_id)
    return Response(status_code=204)


@router.get("/agent-tokens")
def list_agent_tokens(conn: Conn) -> list[AgentToken]:
    """List which agents hold a personal token. The tokens are not recoverable."""
    return agent_tokens.list_tokens(conn)


@router.post("/agent-tokens", status_code=201)
def issue_agent_token(body: AgentTokenIn, conn: Conn, now: Now, settings: Config) -> IssuedToken:
    """Issue a personal token for an agent, replacing any earlier one."""
    agents.check_not_reserved(body.agent, settings.owner)
    token = agent_tokens.issue(conn, body.agent, now=now)
    return IssuedToken(agent=body.agent, token=token)


@router.delete("/agent-tokens/{agent}", status_code=204)
def revoke_agent_token(agent: str, conn: Conn) -> Response:
    """Delete an agent's personal token."""
    agent_tokens.revoke(conn, agent)
    return Response(status_code=204)


@router.get("/events")
def list_events(
    conn: Conn, project_id: str | None = None, task_id: int | None = None, limit: Limit = 100
) -> list[Event]:
    """Return the activity timeline, newest first."""
    return events.list_events(conn, project_id=project_id, task_id=task_id, limit=limit)


@router.get("/search")
def search_board(
    conn: Conn,
    q: str,
    project_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> views.SearchResults:
    """Search tasks, notes and messages matching ``q``."""
    return views.search_board(conn, query=q, project_id=project_id, limit=limit)
