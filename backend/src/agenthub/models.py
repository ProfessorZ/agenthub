"""Typed records shared by the store, the REST API and the MCP tools."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel


class TaskStatus(StrEnum):
    """Lifecycle of a task on the board."""

    QUEUED = "queued"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    DONE = "done"
    CANCELLED = "cancelled"


class Priority(StrEnum):
    """How urgently a task should be picked up."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


# Stored as an integer so the queue can be ordered in SQL.
PRIORITY_RANK: dict[Priority, int] = {
    Priority.LOW: 0,
    Priority.NORMAL: 1,
    Priority.HIGH: 2,
    Priority.URGENT: 3,
}
RANK_PRIORITY: dict[int, Priority] = {rank: priority for priority, rank in PRIORITY_RANK.items()}


class ProjectStatus(StrEnum):
    """Whether a project is shown on the board by default."""

    ACTIVE = "active"
    ARCHIVED = "archived"


class AgentKind(StrEnum):
    """What sort of participant an agent record describes."""

    CLAUDE = "claude"
    CODEX = "codex"
    CHATGPT = "chatgpt"
    CURSOR = "cursor"
    COPILOT = "copilot"
    GEMINI = "gemini"
    OPENCODE = "opencode"
    ANTIGRAVITY = "antigravity"
    GROK = "grok"
    HUMAN = "human"
    OTHER = "other"


class QuestionKind(StrEnum):
    """Whether the human is asked for information or for a go-ahead."""

    QUESTION = "question"
    APPROVAL = "approval"


class QuestionStatus(StrEnum):
    """Whether a question still waits for the human.

    A question is withdrawn when its task is cancelled, closed or requeued by
    the owner before it was answered: nobody is waiting on it any more.
    """

    OPEN = "open"
    ANSWERED = "answered"
    WITHDRAWN = "withdrawn"


class NoteKind(StrEnum):
    """Free-form context versus a recorded decision."""

    NOTE = "note"
    DECISION = "decision"


class Project(BaseModel):
    """A project with the counters the board shows on its card."""

    id: str
    name: str
    description: str
    repo_url: str | None
    status: ProjectStatus
    created_at: datetime
    task_counts: dict[TaskStatus, int]
    open_questions: int
    # Lowercase names that a folder with this project in it may have. Sessions and
    # teams only know their folder, and that is how they find their project.
    folders: list[str]


class SessionState(StrEnum):
    """What an agent's session is doing, as its hooks report it."""

    WORKING = "working"
    IDLE = "idle"
    NEEDS_YOU = "needs_you"


class Activity(StrEnum):
    """What the tool that an agent used last is for."""

    EDIT = "edit"
    RUN = "run"
    READ = "read"
    WEB = "web"
    DELEGATE = "delegate"


class Helper(BaseModel):
    """A subagent without a place in the team, there for one assignment."""

    id: str
    role: str
    state: SessionState
    started_at: datetime
    last_event_at: datetime
    activity: Activity | None = None


class AgentSession(BaseModel):
    """An open session of an agent that `agenthub setup` connected."""

    state: SessionState
    folder: str
    started_at: datetime
    last_event_at: datetime
    activity: Activity | None = None
    helpers: list[Helper] = []


class LastResult(BaseModel):
    """The task an agent finished most recently."""

    task_id: int
    title: str
    finished_at: datetime


class Memory(BaseModel):
    """A note an agent left for the next time it starts."""

    id: int
    agent: str
    text: str
    created_at: datetime


class Agent(BaseModel):
    """A participant that has acted on the board, or has a session open."""

    id: str
    kind: AgentKind
    description: str
    current_project_id: str | None
    first_seen_at: datetime
    last_seen_at: datetime
    online: bool
    current_task_ids: list[int]
    session: AgentSession | None = None
    team: str | None = None
    last_result: LastResult | None = None


class AgentToken(BaseModel):
    """Record that an agent holds a personal token; never the token itself."""

    agent: str
    created_at: datetime


class Task(BaseModel):
    """A unit of work in a project's queue."""

    id: int
    project_id: str
    title: str
    description: str
    status: TaskStatus
    priority: Priority
    created_by: str
    assignee: str | None
    reserved_until: datetime | None
    claimed_by: str | None
    lease_expires_at: datetime | None
    handoff: str | None
    branch: str | None
    pr_url: str | None
    commit_sha: str | None
    depends_on: list[int]
    blocked_by: list[int]
    ready: bool
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class Message(BaseModel):
    """A message between participants; no recipient means a broadcast."""

    id: int
    project_id: str | None
    task_id: int | None
    sender: str
    recipient: str | None
    body: str
    created_at: datetime


class Question(BaseModel):
    """Something an agent needs from the human owner."""

    id: int
    project_id: str
    task_id: int | None
    asked_by: str
    kind: QuestionKind
    body: str
    blocking: bool
    status: QuestionStatus
    answer: str | None
    answered_by: str | None
    created_at: datetime
    answered_at: datetime | None


class Note(BaseModel):
    """Shared project memory: context or a decision worth keeping."""

    id: int
    project_id: str
    kind: NoteKind
    title: str
    body: str
    author: str
    created_at: datetime
    updated_at: datetime


class Event(BaseModel):
    """One entry in the append-only activity timeline."""

    id: int
    project_id: str | None
    task_id: int | None
    actor: str
    type: str
    summary: str
    created_at: datetime
