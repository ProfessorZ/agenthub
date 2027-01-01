"""Composite read models used by both the web board and the MCP tools."""

import sqlite3
from datetime import datetime

from pydantic import BaseModel

from agenthub.errors import InvalidError
from agenthub.models import (
    Agent,
    Event,
    Memory,
    Message,
    Note,
    Project,
    Question,
    QuestionStatus,
    Task,
    TaskStatus,
)
from agenthub.store import agents, comms, events, notes, projects, tasks, team

_OPEN_STATUSES = (TaskStatus.QUEUED, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED)


class TaskDetail(BaseModel):
    """A task with its conversation and history."""

    task: Task
    questions: list[Question]
    messages: list[Message]
    events: list[Event]


class ProjectOverview(BaseModel):
    """Everything a fresh session needs to get oriented in a project."""

    project: Project
    notes: list[Note]
    tasks: list[Task]
    open_questions: list[Question]
    agents: list[Agent]
    recent_events: list[Event]


class CheckIn(BaseModel):
    """What an agent should know at the start of a session."""

    agent: Agent
    your_tasks: list[Task]
    reserved_for_you: list[Task]
    unread_messages: int
    your_open_questions: list[Question]
    projects: list[Project]
    your_notes: list[Memory]


class SearchResults(BaseModel):
    """Cross-board matches across tasks, notes and messages."""

    query: str
    tasks: list[Task]
    notes: list[Note]
    messages: list[Message]


def task_detail(conn: sqlite3.Connection, task_id: int) -> TaskDetail:
    """Collect a task together with its questions, messages and timeline.

    Args:
        conn: Board database connection.
        task_id: Task number.

    Returns:
        The task detail.

    Raises:
        NotFoundError: If the task does not exist.
    """
    return TaskDetail(
        task=tasks.get_task(conn, task_id),
        questions=comms.list_questions(conn, task_id=task_id),
        messages=comms.list_messages(conn, task_id=task_id),
        events=events.list_events(conn, task_id=task_id),
    )


def project_overview(conn: sqlite3.Connection, project_id: str, now: datetime) -> ProjectOverview:
    """Collect a project's notes, open work, open questions and recent activity.

    Args:
        conn: Board database connection.
        project_id: Project id (slug).
        now: Reference time for agent presence.

    Returns:
        The project overview.

    Raises:
        NotFoundError: If the project does not exist.
    """
    project = projects.get_project(conn, project_id)
    return ProjectOverview(
        project=project,
        notes=notes.list_notes(conn, project_id=project_id),
        tasks=tasks.list_tasks(conn, project_id=project_id, statuses=_OPEN_STATUSES),
        open_questions=comms.list_questions(
            conn, project_id=project_id, status=QuestionStatus.OPEN
        ),
        agents=[
            agent
            for agent in agents.list_agents(conn, now=now)
            if (agent.current_project_id == project_id and agent.online)
            # Also the members of its team who are not here now: work can be
            # kept for them.
            or (agent.team is not None and agent.team.lower() in project.folders)
            # And whoever works in its folder without using the board.
            or (agent.session is not None and agent.session.folder.lower() in project.folders)
        ],
        recent_events=events.list_events(conn, project_id=project_id, limit=15),
    )


def check_in(conn: sqlite3.Connection, agent: Agent, now: datetime) -> CheckIn:
    """Summarise the board from one agent's point of view.

    Args:
        conn: Board database connection.
        agent: The agent checking in.
        now: Time of the check-in.

    Returns:
        The agent's own work, mail and questions, plus the active projects.
    """
    unread = comms.read_inbox(conn, agent=agent.id, now=now, mark_read=False)
    reserved = tasks.list_tasks(conn, statuses=[TaskStatus.QUEUED], assignee=agent.id)
    return CheckIn(
        agent=agent,
        your_tasks=tasks.list_tasks(conn, statuses=[TaskStatus.IN_PROGRESS], claimed_by=agent.id),
        reserved_for_you=reserved,
        unread_messages=len(unread),
        your_open_questions=comms.list_questions(
            conn, asked_by=agent.id, status=QuestionStatus.OPEN
        ),
        projects=projects.list_projects(conn),
        your_notes=team.memories(conn, agent.id),
    )


def search_board(
    conn: sqlite3.Connection,
    *,
    query: str,
    project_id: str | None = None,
    limit: int = 20,
) -> SearchResults:
    """Search tasks, notes and messages for matching text.

    Args:
        conn: Board database connection.
        query: Non-empty search phrase.
        project_id: Optional project filter.
        limit: Maximum matches returned per section.

    Returns:
        Matching tasks, notes and messages.

    Raises:
        InvalidError: If the query is blank.
    """
    cleaned = query.strip()
    if not cleaned:
        raise InvalidError("Search query must not be blank.")
    return SearchResults(
        query=cleaned,
        tasks=tasks.search_tasks(conn, query=cleaned, project_id=project_id, limit=limit),
        notes=notes.search_notes(conn, query=cleaned, project_id=project_id, limit=limit),
        messages=comms.search_messages(conn, query=cleaned, project_id=project_id, limit=limit),
    )
