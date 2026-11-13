"""Behaviour of messaging, the needs-human inbox, notes, agents and projects."""

from datetime import timedelta

import pytest

from agenthub.errors import ConflictError, InvalidError, NotFoundError
from agenthub.models import AgentKind, NoteKind, QuestionKind, QuestionStatus, TaskStatus
from agenthub.store import agents, comms, events, notes, projects, tasks

LEASE = timedelta(minutes=30)


class TestMessages:
    def test_direct_message_lands_in_recipient_inbox_only(self, conn, project_id, now):
        # Arrange
        agents.touch(conn, "a1", now)
        agents.touch(conn, "a2", now)
        agents.touch(conn, "a3", now)

        # Act
        comms.send_message(
            conn, sender="a1", recipient="a2", body="ping", project_id=project_id, now=now
        )

        # Assert
        assert [m.body for m in comms.read_inbox(conn, agent="a2", now=now)] == ["ping"]
        assert comms.read_inbox(conn, agent="a3", now=now) == []
        assert comms.read_inbox(conn, agent="a1", now=now) == []

    def test_broadcast_reaches_everyone_but_the_sender(self, conn, project_id, now):
        # Arrange
        agents.touch(conn, "a1", now)
        agents.touch(conn, "a2", now)

        # Act
        comms.send_message(conn, sender="a1", body="heads up", project_id=project_id, now=now)

        # Assert
        assert len(comms.read_inbox(conn, agent="a2", now=now)) == 1
        assert comms.read_inbox(conn, agent="a1", now=now) == []

    def test_reading_the_inbox_marks_messages_read(self, conn, project_id, now):
        # Arrange
        agents.touch(conn, "a2", now)
        comms.send_message(conn, sender="a1", recipient="a2", body="once", now=now)

        # Act
        first = comms.read_inbox(conn, agent="a2", now=now)
        second = comms.read_inbox(conn, agent="a2", now=now)

        # Assert
        assert len(first) == 1
        assert second == []

    def test_peeking_does_not_mark_read(self, conn, now):
        # Arrange
        agents.touch(conn, "a2", now)
        comms.send_message(conn, sender="a1", recipient="a2", body="still here", now=now)

        # Act
        comms.read_inbox(conn, agent="a2", now=now, mark_read=False)
        again = comms.read_inbox(conn, agent="a2", now=now)

        # Assert
        assert len(again) == 1

    def test_new_agent_does_not_inherit_old_broadcasts(self, conn, project_id, now):
        # Arrange
        comms.send_message(
            conn, sender="a1", body="ancient history", project_id=project_id, now=now
        )

        # Act
        later = now + timedelta(hours=1)
        agents.touch(conn, "newcomer", later)
        inbox = comms.read_inbox(conn, agent="newcomer", now=later)

        # Assert
        assert inbox == []

    def test_empty_message_is_rejected(self, conn, now):
        # Act / Assert
        with pytest.raises(InvalidError):
            comms.send_message(conn, sender="a1", body="", now=now)

    def test_thread_lists_messages_oldest_first(self, conn, project_id, now):
        # Arrange
        comms.send_message(conn, sender="a1", body="one", project_id=project_id, now=now)
        comms.send_message(
            conn, sender="a2", body="two", project_id=project_id, now=now + timedelta(seconds=1)
        )

        # Act
        thread = comms.list_messages(conn, project_id=project_id)

        # Assert
        assert [m.body for m in thread] == ["one", "two"]


class TestQuestions:
    def test_blocking_question_blocks_the_task(self, conn, project_id, now):
        # Arrange
        task = tasks.create_task(conn, project_id=project_id, title="t", actor="owner", now=now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        question = comms.ask_question(
            conn,
            project_id=project_id,
            task_id=task.id,
            asked_by="a1",
            body="Postgres or SQLite?",
            now=now,
        )

        # Assert
        blocked = tasks.get_task(conn, task.id)
        assert question.status is QuestionStatus.OPEN
        assert question.kind is QuestionKind.QUESTION
        assert blocked.status is TaskStatus.BLOCKED
        assert blocked.claimed_by is None

    def test_blocked_task_is_not_claimable_and_never_lease_expires(self, conn, project_id, now):
        # Arrange
        task = tasks.create_task(conn, project_id=project_id, title="t", actor="owner", now=now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)
        comms.ask_question(
            conn, project_id=project_id, task_id=task.id, asked_by="a1", body="?", now=now
        )

        # Act
        expired = tasks.expire_leases(conn, now=now + timedelta(days=1))
        claimed = tasks.claim_task(conn, agent="a2", now=now, lease=LEASE)

        # Assert
        assert expired == []
        assert claimed is None

    def test_answer_requeues_task_for_the_asker_and_notifies_them(self, conn, project_id, now):
        # Arrange
        agents.touch(conn, "a1", now)
        task = tasks.create_task(conn, project_id=project_id, title="t", actor="owner", now=now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)
        question = comms.ask_question(
            conn, project_id=project_id, task_id=task.id, asked_by="a1", body="?", now=now
        )

        # Act
        answered = comms.answer_question(
            conn, question_id=question.id, answered_by="owner", answer="SQLite.", now=now
        )

        # Assert
        requeued = tasks.get_task(conn, task.id)
        inbox = comms.read_inbox(conn, agent="a1", now=now)
        assert answered.status is QuestionStatus.ANSWERED
        assert answered.answer == "SQLite."
        assert requeued.status is TaskStatus.QUEUED
        assert requeued.assignee == "a1"
        assert len(inbox) == 1
        assert "SQLite." in inbox[0].body

    def test_task_stays_blocked_until_every_question_is_answered(self, conn, project_id, now):
        # Arrange
        task = tasks.create_task(conn, project_id=project_id, title="t", actor="owner", now=now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)
        first = comms.ask_question(
            conn, project_id=project_id, task_id=task.id, asked_by="a1", body="one?", now=now
        )
        comms.ask_question(
            conn, project_id=project_id, task_id=task.id, asked_by="a1", body="two?", now=now
        )

        # Act
        comms.answer_question(conn, question_id=first.id, answered_by="owner", answer="y", now=now)

        # Assert
        assert tasks.get_task(conn, task.id).status is TaskStatus.BLOCKED

    def test_non_blocking_question_leaves_the_task_running(self, conn, project_id, now):
        # Arrange
        task = tasks.create_task(conn, project_id=project_id, title="t", actor="owner", now=now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        comms.ask_question(
            conn,
            project_id=project_id,
            task_id=task.id,
            asked_by="a1",
            body="FYI, ok to rename later?",
            blocking=False,
            now=now,
        )

        # Assert
        assert tasks.get_task(conn, task.id).status is TaskStatus.IN_PROGRESS

    def test_question_cannot_be_answered_twice(self, conn, project_id, now):
        # Arrange
        question = comms.ask_question(conn, project_id=project_id, asked_by="a1", body="?", now=now)
        comms.answer_question(
            conn, question_id=question.id, answered_by="owner", answer="a", now=now
        )

        # Act / Assert
        with pytest.raises(ConflictError):
            comms.answer_question(
                conn, question_id=question.id, answered_by="owner", answer="b", now=now
            )

    def test_open_questions_can_be_listed(self, conn, project_id, now):
        # Arrange
        comms.ask_question(
            conn,
            project_id=project_id,
            asked_by="a1",
            body="Deploy?",
            kind=QuestionKind.APPROVAL,
            now=now,
        )

        # Act
        open_questions = comms.list_questions(conn, status=QuestionStatus.OPEN)

        # Assert
        assert [q.body for q in open_questions] == ["Deploy?"]
        assert open_questions[0].kind is QuestionKind.APPROVAL


class TestNotes:
    def test_notes_are_listed_per_project(self, conn, project_id, now):
        # Arrange
        notes.add_note(
            conn,
            project_id=project_id,
            title="Use SQLite",
            body="Single-file, no server.",
            kind=NoteKind.DECISION,
            author="owner",
            now=now,
        )

        # Act
        listed = notes.list_notes(conn, project_id=project_id)

        # Assert
        assert [n.title for n in listed] == ["Use SQLite"]
        assert listed[0].kind is NoteKind.DECISION

    def test_note_can_be_updated_and_deleted(self, conn, project_id, now):
        # Arrange
        note = notes.add_note(
            conn, project_id=project_id, title="Draft", body="v1", author="a1", now=now
        )

        # Act
        updated = notes.update_note(conn, note_id=note.id, body="v2", actor="a1", now=now)
        notes.delete_note(conn, note_id=note.id, actor="owner", now=now)

        # Assert
        assert updated.body == "v2"
        assert notes.list_notes(conn, project_id=project_id) == []


class TestAgents:
    def test_touch_registers_then_refreshes_an_agent(self, conn, now):
        # Act
        first = agents.touch(conn, "a1", now, kind=AgentKind.CLAUDE)
        second = agents.touch(conn, "a1", now + timedelta(minutes=1))

        # Assert
        assert first.first_seen_at == now
        assert second.first_seen_at == now
        assert second.last_seen_at == now + timedelta(minutes=1)
        assert second.kind is AgentKind.CLAUDE

    def test_agent_goes_offline_after_the_presence_window(self, conn, now):
        # Arrange
        agents.touch(conn, "a1", now)

        # Act
        fresh = agents.list_agents(conn, now=now + timedelta(minutes=1))
        stale = agents.list_agents(conn, now=now + timedelta(hours=1))

        # Assert
        assert fresh[0].online is True
        assert stale[0].online is False

    def test_agent_lists_the_tasks_it_holds(self, conn, project_id, now):
        # Arrange
        task = tasks.create_task(conn, project_id=project_id, title="t", actor="owner", now=now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        listed = agents.list_agents(conn, now=now)

        # Assert
        holder = next(a for a in listed if a.id == "a1")
        assert holder.current_task_ids == [task.id]


class TestProjects:
    def test_project_id_is_a_slug_of_the_name(self, conn, now):
        # Act
        project = projects.create_project(
            conn, name="My Cool App!", description="d", actor="owner", now=now
        )

        # Assert
        assert project.id == "my-cool-app"

    def test_duplicate_project_conflicts(self, conn, project_id, now):
        # Act / Assert
        with pytest.raises(ConflictError):
            projects.create_project(
                conn, name="Demo Project", description="", actor="owner", now=now
            )

    def test_missing_project_is_not_found(self, conn):
        # Act / Assert
        with pytest.raises(NotFoundError):
            projects.get_project(conn, "ghost")

    def test_summary_counts_tasks_and_open_questions(self, conn, project_id, now):
        # Arrange
        tasks.create_task(conn, project_id=project_id, title="a", actor="owner", now=now)
        tasks.create_task(conn, project_id=project_id, title="b", actor="owner", now=now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)
        comms.ask_question(conn, project_id=project_id, asked_by="a1", body="?", now=now)

        # Act
        summary = projects.get_project(conn, project_id)

        # Assert
        assert summary.task_counts[TaskStatus.QUEUED] == 1
        assert summary.task_counts[TaskStatus.IN_PROGRESS] == 1
        assert summary.open_questions == 1

    def test_creating_a_project_is_logged(self, conn, project_id):
        # Act
        logged = events.list_events(conn, project_id=project_id)

        # Assert
        assert [e.type for e in logged] == ["project.created"]
