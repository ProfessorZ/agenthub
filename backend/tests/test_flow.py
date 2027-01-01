"""Edge cases in how tasks, questions and reservations interact."""

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agenthub import db
from agenthub.app import create_app
from agenthub.config import Settings
from agenthub.errors import ConflictError, InvalidError, NotFoundError
from agenthub.models import QuestionStatus
from agenthub.store import agents, comms, events, tasks

LEASE = timedelta(minutes=30)
OWNER = {"Authorization": "Bearer owner-secret"}
AGENT = {
    "Authorization": "Bearer agent-secret",
    "Accept": "application/json, text/event-stream",
}


def _task(conn, project_id, now, **kwargs):
    return tasks.create_task(
        conn, project_id=project_id, title="t", actor="owner", now=now, **kwargs
    )


def _parked(conn, project_id, now, asker="a1"):
    """A task that `asker` claimed and then parked on a blocking question."""
    task = _task(conn, project_id, now)
    tasks.claim_task(conn, agent=asker, now=now, lease=LEASE, task_id=task.id)
    question = comms.ask_question(
        conn, project_id=project_id, task_id=task.id, asked_by=asker, body="?", now=now
    )
    return task, question


class TestReservations:
    def test_blocking_question_on_a_queued_task_reserves_it_for_the_asker(
        self, conn, project_id, now
    ):
        # Arrange
        task = _task(conn, project_id, now)
        question = comms.ask_question(
            conn, project_id=project_id, task_id=task.id, asked_by="a1", body="?", now=now
        )

        # Act
        comms.answer_question(
            conn, question_id=question.id, answered_by="owner", answer="y", now=now
        )
        for_other = tasks.claim_task(conn, agent="a2", now=now, lease=LEASE)
        for_asker = tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Assert
        assert for_other is None
        assert for_asker is not None and for_asker.id == task.id

    def test_reservation_from_an_answer_lapses_if_the_asker_never_returns(
        self, conn, project_id, now
    ):
        # Arrange
        task, question = _parked(conn, project_id, now)
        comms.answer_question(
            conn, question_id=question.id, answered_by="owner", answer="y", now=now
        )
        later = now + comms.RESERVATION_GRACE + timedelta(minutes=1)

        # Act
        too_early = tasks.claim_task(conn, agent="a2", now=now + timedelta(minutes=5), lease=LEASE)
        after_grace = tasks.claim_task(conn, agent="a2", now=later, lease=LEASE)

        # Assert: without this the task would wait forever for a dead session.
        assert too_early is None
        assert after_grace is not None and after_grace.id == task.id
        assert after_grace.assignee is None

    def test_reservation_set_by_the_owner_never_lapses(self, conn, project_id, now):
        # Arrange
        _task(conn, project_id, now, assignee="night-shift")

        # Act
        claimed = tasks.claim_task(conn, agent="a2", now=now + timedelta(days=30), lease=LEASE)

        # Assert
        assert claimed is None

    def test_releasing_a_task_drops_the_holders_own_reservation(self, conn, project_id, now):
        # Arrange: a1 got the task back after an answer, then gives up on it.
        task, question = _parked(conn, project_id, now)
        comms.answer_question(
            conn, question_id=question.id, answered_by="owner", answer="y", now=now
        )
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        released = tasks.release_task(conn, task_id=task.id, actor="a1", handoff="stuck", now=now)
        claimed = tasks.claim_task(conn, agent="a2", now=now, lease=LEASE)

        # Assert
        assert released.assignee is None
        assert claimed is not None

    def test_expired_lease_drops_the_silent_holders_reservation(self, conn, project_id, now):
        # Arrange
        task, question = _parked(conn, project_id, now)
        comms.answer_question(
            conn, question_id=question.id, answered_by="owner", answer="y", now=now
        )
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        tasks.expire_leases(conn, now=now + LEASE + timedelta(seconds=1))

        # Assert
        assert tasks.get_task(conn, task.id).assignee is None

    def _member(self, conn, now, name: str = "shop/qa") -> str:
        agents.touch(conn, name, now)
        conn.execute("UPDATE agents SET team = 'shop' WHERE id = ?", (name,))
        return name

    @pytest.mark.parametrize("ending", ["silence", "release", "question"])
    def test_a_task_reserved_for_a_role_waits_for_the_next_one_in_it(
        self, conn, project_id, now, ending
    ):
        # Arrange
        role = self._member(conn, now)
        task = _task(conn, project_id, now, assignee=role)
        tasks.claim_task(conn, agent=role, now=now, lease=LEASE, task_id=task.id)
        later = now + timedelta(days=1)

        # Act: the subagent stops before it is done
        if ending == "silence":
            tasks.expire_leases(conn, now=later)
        elif ending == "release":
            tasks.release_task(conn, task_id=task.id, actor=role, handoff="Half way.", now=now)
        else:
            question = comms.ask_question(
                conn, project_id=project_id, task_id=task.id, asked_by=role, body="?", now=now
            )
            comms.answer_question(
                conn, question_id=question.id, answered_by="owner", answer="y", now=now
            )

        # Assert
        assert tasks.claim_task(conn, agent="a2", now=later, lease=LEASE) is None
        claimed = tasks.claim_task(conn, agent=role, now=later, lease=LEASE)
        assert claimed is not None and claimed.id == task.id

    def test_a_role_does_not_keep_a_task_that_nobody_reserved_for_it(self, conn, project_id, now):
        # Arrange: taken from the queue, and only held for it because of a question
        role = self._member(conn, now)
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent=role, now=now, lease=LEASE)
        question = comms.ask_question(
            conn, project_id=project_id, task_id=task.id, asked_by=role, body="?", now=now
        )
        comms.answer_question(
            conn, question_id=question.id, answered_by="owner", answer="y", now=now
        )
        tasks.claim_task(conn, agent=role, now=now, lease=LEASE)

        # Act
        tasks.expire_leases(conn, now=now + LEASE + timedelta(seconds=1))

        # Assert
        assert tasks.get_task(conn, task.id).assignee is None

    def test_the_owner_can_take_a_task_away_from_a_role(self, conn, project_id, now):
        role = self._member(conn, now)
        task = _task(conn, project_id, now, assignee=role)
        tasks.claim_task(conn, agent=role, now=now, lease=LEASE)

        freed = tasks.release_task(
            conn, task_id=task.id, actor="owner", handoff="For anyone.", now=now, force=True
        )

        assert freed.assignee is None

    def test_requeue_without_answering_frees_the_task_for_anyone(self, conn, project_id, now):
        # Arrange
        task, _ = _parked(conn, project_id, now)

        # Act
        requeued = tasks.requeue_task(conn, task_id=task.id, actor="owner", now=now)

        # Assert
        assert requeued.assignee is None
        assert tasks.claim_task(conn, agent="a2", now=now, lease=LEASE) is not None

    def test_releasing_a_parked_task_explains_why_it_cannot(self, conn, project_id, now):
        # Arrange
        task, _ = _parked(conn, project_id, now)

        # Act / Assert
        with pytest.raises(ConflictError, match="waiting for the owner"):
            tasks.release_task(conn, task_id=task.id, actor="a1", handoff="x", now=now)


class TestQuestionsFollowTheirTask:
    @pytest.mark.parametrize("leave", ["cancel", "requeue", "force_complete"])
    def test_leaving_a_parked_task_withdraws_its_open_questions(self, conn, project_id, now, leave):
        # Arrange
        task, question = _parked(conn, project_id, now)

        # Act
        if leave == "cancel":
            tasks.cancel_task(conn, task_id=task.id, actor="owner", now=now)
        elif leave == "requeue":
            tasks.requeue_task(conn, task_id=task.id, actor="owner", now=now)
        else:
            tasks.complete_task(
                conn, task_id=task.id, actor="owner", handoff="done by hand", now=now, force=True
            )

        # Assert: the owner must not be asked to settle a question nobody waits on.
        assert comms.get_question(conn, question.id).status is QuestionStatus.WITHDRAWN
        assert comms.list_questions(conn, status=QuestionStatus.OPEN) == []

    def test_withdrawn_question_cannot_be_answered(self, conn, project_id, now):
        # Arrange
        task, question = _parked(conn, project_id, now)
        tasks.cancel_task(conn, task_id=task.id, actor="owner", now=now)

        # Act / Assert
        with pytest.raises(ConflictError, match="withdrawn"):
            comms.answer_question(
                conn, question_id=question.id, answered_by="owner", answer="y", now=now
            )

    @pytest.mark.parametrize("finish", ["cancel", "complete"])
    def test_finished_task_cannot_be_force_completed_again(self, conn, project_id, now, finish):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)
        if finish == "cancel":
            tasks.cancel_task(conn, task_id=task.id, actor="owner", now=now)
        else:
            tasks.complete_task(conn, task_id=task.id, actor="a1", handoff="original", now=now)

        # Act / Assert: forcing must not overwrite a handoff or revive cancelled work.
        with pytest.raises(ConflictError):
            tasks.complete_task(
                conn, task_id=task.id, actor="owner", handoff="overwrite", now=now, force=True
            )


class TestCancelledDependencies:
    def test_cancelling_a_prerequisite_releases_the_tasks_waiting_on_it(
        self, conn, project_id, now
    ):
        # Arrange
        first = _task(conn, project_id, now)
        second = _task(conn, project_id, now, depends_on=[first.id])

        # Act
        tasks.cancel_task(conn, task_id=first.id, actor="owner", now=now)

        # Assert: otherwise the dependent would wait forever on work that will not happen.
        waiting = tasks.get_task(conn, second.id)
        assert waiting.ready is True
        assert waiting.blocked_by == []
        logged = [e.summary for e in events.list_events(conn, task_id=first.id)]
        assert any(f"#{second.id}" in summary for summary in logged)


class TestMessages:
    def test_message_about_an_unknown_task_is_a_readable_error(self, conn, now):
        # Without the check this surfaced as a foreign-key crash.
        with pytest.raises(NotFoundError, match="#999"):
            comms.send_message(conn, sender="a1", body="hi", task_id=999, now=now)

    def test_message_about_a_task_inherits_its_project(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)

        # Act
        message = comms.send_message(conn, sender="a1", body="hi", task_id=task.id, now=now)

        # Assert
        assert message.project_id == project_id

    def test_message_cannot_pair_a_task_with_another_project(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)

        # Act / Assert
        with pytest.raises((InvalidError, NotFoundError)):
            comms.send_message(
                conn, sender="a1", body="hi", task_id=task.id, project_id="elsewhere", now=now
            )

    def test_inbox_can_be_limited_to_one_project(self, conn, project_id, now):
        # Arrange
        agents.touch(conn, "a2", now)
        comms.send_message(
            conn, sender="a1", recipient="a2", body="in", project_id=project_id, now=now
        )
        comms.send_message(conn, sender="a1", recipient="a2", body="global", now=now)

        # Act
        scoped = comms.read_inbox(conn, agent="a2", project_id=project_id, now=now)
        rest = comms.read_inbox(conn, agent="a2", now=now)

        # Assert: reading one project's mail must not mark the rest as read.
        assert [m.body for m in scoped] == ["in"]
        assert [m.body for m in rest] == ["global"]


class TestNames:
    @pytest.mark.parametrize("name", [" a1", "a1 ", "a\n1"])
    def test_agent_name_with_stray_whitespace_is_rejected(self, conn, project_id, now, name):
        # " a1" and "a1" would otherwise be two agents that look identical on the board.
        _task(conn, project_id, now)

        with pytest.raises(InvalidError):
            tasks.claim_task(conn, agent=name, now=now, lease=LEASE)


class TestUpdates:
    def test_assignee_can_be_set_and_cleared(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)

        # Act
        reserved = tasks.update_task(conn, task_id=task.id, actor="owner", now=now, assignee="a1")
        untouched = tasks.update_task(conn, task_id=task.id, actor="owner", now=now, title="new")
        cleared = tasks.update_task(conn, task_id=task.id, actor="owner", now=now, assignee="")

        # Assert
        assert reserved.assignee == "a1"
        assert untouched.assignee == "a1"
        assert cleared.assignee is None

    def test_dependencies_can_be_replaced(self, conn, project_id, now):
        # Arrange
        first = _task(conn, project_id, now)
        second = _task(conn, project_id, now)
        third = _task(conn, project_id, now, depends_on=[first.id])

        # Act
        updated = tasks.update_task(
            conn, task_id=third.id, actor="owner", now=now, depends_on=[second.id]
        )

        # Assert
        assert updated.depends_on == [second.id]


class TestSchemaUpgrade:
    def test_database_from_the_first_release_gains_new_columns(self, tmp_path: Path, now):
        # Arrange: a tasks table as the first release created it.
        path = tmp_path / "board.db"
        raw = sqlite3.connect(path)
        raw.executescript(db.SCHEMA.replace("    reserved_until TEXT,\n", ""))
        raw.execute(
            "INSERT INTO projects (id, name, created_at) VALUES ('demo', 'Demo', ?)",
            (db.to_iso(now),),
        )
        raw.commit()
        raw.close()

        # Act
        with db.connect(path) as conn:
            db.migrate(conn)
            task = tasks.create_task(conn, project_id="demo", title="t", actor="owner", now=now)

        # Assert
        assert task.reserved_until is None


class TestCommitTiming:
    def test_a_write_is_visible_as_soon_as_its_response_arrives(self, tmp_path: Path):
        # Arrange: observe the database at the moment the response starts.
        settings = Settings(
            data_dir=tmp_path,
            token="owner-secret",
            agent_token="agent-secret",
            allowed_hosts=("testserver",),
        )
        app = create_app(settings)
        seen_at_response: list[int] = []

        async def spy(scope, receive, send):
            async def watching_send(message):
                if message["type"] == "http.response.start" and scope["method"] == "POST":
                    with db.connect(settings.db_path) as other:
                        count = other.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
                    seen_at_response.append(count)
                await send(message)

            await app(scope, receive, watching_send)

        # Act
        with TestClient(spy) as client:
            response = client.post("/api/projects", json={"name": "Demo"}, headers=OWNER)

        # Assert: the board refetches immediately and must not read stale data.
        assert response.status_code == 201
        assert seen_at_response == [1]


class TestBusyDatabase:
    def test_locked_database_is_reported_as_temporarily_unavailable(self, tmp_path: Path):
        # Arrange: another connection holds the write lock.
        settings = Settings(
            data_dir=tmp_path,
            token="owner-secret",
            agent_token="agent-secret",
            allowed_hosts=("testserver",),
            busy_timeout_ms=50,
        )
        app = create_app(settings)

        with (
            TestClient(app, raise_server_exceptions=False) as client,
            db.connect(settings.db_path) as blocker,
        ):
            blocker.execute("BEGIN IMMEDIATE")

            # Act
            rest = client.post("/api/projects", json={"name": "Demo"}, headers=OWNER)
            mcp = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "check_in", "arguments": {"agent": "a1"}},
                },
                headers=AGENT,
            ).json()["result"]
            reads_still_work = client.get("/api/projects", headers=OWNER)
            blocker.execute("ROLLBACK")

        # Assert
        assert rest.status_code == 503
        assert "busy" in rest.json()["detail"]
        assert mcp["isError"] is True
        assert "busy" in mcp["content"][0]["text"]
        assert reads_still_work.status_code == 200
