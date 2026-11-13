"""Behaviour of the task queue: claiming, leases, dependencies and handoffs."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agenthub import db
from agenthub.errors import ConflictError, InvalidError, NotFoundError
from agenthub.models import Priority, TaskStatus
from agenthub.store import events, tasks

LEASE = timedelta(minutes=30)


def _task(conn: sqlite3.Connection, project_id: str, now: datetime, title: str = "t", **kwargs):
    return tasks.create_task(
        conn, project_id=project_id, title=title, actor="owner", now=now, **kwargs
    )


class TestCreate:
    def test_new_task_is_queued_and_ready(self, conn, project_id, now):
        # Act
        task = _task(conn, project_id, now, title="Write docs")

        # Assert
        assert task.status is TaskStatus.QUEUED
        assert task.priority is Priority.NORMAL
        assert task.ready is True
        assert task.created_by == "owner"

    def test_unknown_project_is_rejected(self, conn, now):
        # Act / Assert
        with pytest.raises(NotFoundError):
            _task(conn, "nope", now)

    def test_blank_title_is_rejected(self, conn, project_id, now):
        # Act / Assert
        with pytest.raises(InvalidError):
            _task(conn, project_id, now, title="   ")


class TestClaim:
    def test_claims_highest_priority_then_oldest(self, conn, project_id, now):
        # Arrange
        _task(conn, project_id, now, title="old normal")
        urgent = _task(
            conn, project_id, now + timedelta(seconds=1), title="urgent", priority=Priority.URGENT
        )

        # Act
        claimed = tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Assert
        assert claimed is not None
        assert claimed.id == urgent.id
        assert claimed.status is TaskStatus.IN_PROGRESS
        assert claimed.claimed_by == "a1"
        assert claimed.lease_expires_at == now + LEASE

    def test_returns_none_when_queue_is_empty(self, conn, project_id, now):
        # Act
        claimed = tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Assert
        assert claimed is None

    def test_task_assigned_to_someone_else_is_skipped(self, conn, project_id, now):
        # Arrange
        _task(conn, project_id, now, assignee="a2")

        # Act
        for_a1 = tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)
        for_a2 = tasks.claim_task(conn, agent="a2", now=now, lease=LEASE)

        # Assert
        assert for_a1 is None
        assert for_a2 is not None

    def test_claiming_a_specific_taken_task_conflicts(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE, task_id=task.id)

        # Act / Assert
        with pytest.raises(ConflictError):
            tasks.claim_task(conn, agent="a2", now=now, lease=LEASE, task_id=task.id)

    def test_claim_can_be_limited_to_one_project(self, conn, project_id, now):
        # Arrange
        _task(conn, project_id, now)

        # Act
        claimed = tasks.claim_task(
            conn, agent="a1", now=now, lease=LEASE, project_id="other-project"
        )

        # Assert
        assert claimed is None

    def test_concurrent_agents_never_share_a_task(self, db_path: Path, project_id, now):
        # Arrange
        with db.connect(db_path) as setup:
            for index in range(5):
                _task(setup, project_id, now, title=f"task {index}")

        def claim(agent: str) -> int | None:
            with db.connect(db_path) as own_conn, db.transaction(own_conn):
                claimed = tasks.claim_task(own_conn, agent=agent, now=now, lease=LEASE)
                return claimed.id if claimed else None

        # Act
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(claim, [f"agent-{n}" for n in range(12)]))

        # Assert
        claimed_ids = [task_id for task_id in results if task_id is not None]
        assert len(claimed_ids) == 5
        assert len(set(claimed_ids)) == 5


class TestDependencies:
    def test_task_waits_until_its_dependency_is_done(self, conn, project_id, now):
        # Arrange
        first = _task(conn, project_id, now, title="first", priority=Priority.LOW)
        second = _task(
            conn, project_id, now, title="second", priority=Priority.URGENT, depends_on=[first.id]
        )

        # Act
        claimed_first = tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)
        nothing_ready = tasks.claim_task(conn, agent="a2", now=now, lease=LEASE)
        tasks.complete_task(conn, task_id=first.id, actor="a1", handoff="done", now=now)
        claimed_second = tasks.claim_task(conn, agent="a2", now=now, lease=LEASE)

        # Assert
        assert second.ready is False
        assert second.blocked_by == [first.id]
        assert claimed_first is not None and claimed_first.id == first.id
        assert nothing_ready is None
        assert claimed_second is not None and claimed_second.id == second.id

    def test_dependency_cycle_is_rejected(self, conn, project_id, now):
        # Arrange
        first = _task(conn, project_id, now)
        second = _task(conn, project_id, now, depends_on=[first.id])

        # Act / Assert
        with pytest.raises(InvalidError):
            tasks.update_task(
                conn, task_id=first.id, actor="owner", now=now, depends_on=[second.id]
            )

    def test_unknown_dependency_is_rejected(self, conn, project_id, now):
        # Act / Assert
        with pytest.raises(NotFoundError):
            _task(conn, project_id, now, depends_on=[999])


class TestLeases:
    def test_expired_lease_returns_task_to_the_queue(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        expired = tasks.expire_leases(conn, now=now + LEASE + timedelta(seconds=1))

        # Assert
        requeued = tasks.get_task(conn, task.id)
        assert expired == [task.id]
        assert requeued.status is TaskStatus.QUEUED
        assert requeued.claimed_by is None
        assert "task.lease_expired" in [e.type for e in events.list_events(conn, task_id=task.id)]

    def test_heartbeat_extends_the_lease(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)
        later = now + timedelta(minutes=20)

        # Act
        beaten = tasks.heartbeat_task(conn, task_id=task.id, actor="a1", now=later, lease=LEASE)
        expired = tasks.expire_leases(conn, now=now + LEASE + timedelta(seconds=1))

        # Assert
        assert beaten.lease_expires_at == later + LEASE
        assert expired == []

    def test_only_the_claimer_can_heartbeat(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act / Assert
        with pytest.raises(ConflictError):
            tasks.heartbeat_task(conn, task_id=task.id, actor="a2", now=now, lease=LEASE)


class TestFinishing:
    def test_complete_records_handoff_and_git_links(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        done = tasks.complete_task(
            conn,
            task_id=task.id,
            actor="a1",
            handoff="Implemented and tested.",
            branch="feat/x",
            pr_url="https://example.test/pr/1",
            now=now,
        )

        # Assert
        assert done.status is TaskStatus.DONE
        assert done.handoff == "Implemented and tested."
        assert done.branch == "feat/x"
        assert done.pr_url == "https://example.test/pr/1"
        assert done.completed_at == now
        assert done.lease_expires_at is None

    def test_complete_requires_a_handoff(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act / Assert
        with pytest.raises(InvalidError):
            tasks.complete_task(conn, task_id=task.id, actor="a1", handoff=" ", now=now)

    def test_only_the_claimer_can_complete(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act / Assert
        with pytest.raises(ConflictError):
            tasks.complete_task(conn, task_id=task.id, actor="a2", handoff="x", now=now)

    def test_release_requeues_with_handoff_for_the_next_agent(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        released = tasks.release_task(
            conn, task_id=task.id, actor="a1", handoff="Half done, see branch.", now=now
        )

        # Assert
        assert released.status is TaskStatus.QUEUED
        assert released.claimed_by is None
        assert released.handoff == "Half done, see branch."

    def test_owner_can_force_release_someone_elses_claim(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        released = tasks.release_task(
            conn, task_id=task.id, actor="owner", handoff="Taking this back.", now=now, force=True
        )

        # Assert
        assert released.status is TaskStatus.QUEUED

    def test_cancelled_task_cannot_be_claimed(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)

        # Act
        cancelled = tasks.cancel_task(conn, task_id=task.id, actor="owner", now=now)
        claimed = tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Assert
        assert cancelled.status is TaskStatus.CANCELLED
        assert claimed is None

    def test_done_task_can_be_requeued_by_the_owner(self, conn, project_id, now):
        # Arrange
        task = _task(conn, project_id, now)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)
        tasks.complete_task(conn, task_id=task.id, actor="a1", handoff="done", now=now)

        # Act
        requeued = tasks.requeue_task(conn, task_id=task.id, actor="owner", now=now)

        # Assert
        assert requeued.status is TaskStatus.QUEUED
        assert requeued.completed_at is None


class TestListing:
    def test_list_filters_by_project_and_status(self, conn, project_id, now):
        # Arrange
        _task(conn, project_id, now, title="queued one")
        _task(conn, project_id, now, title="claimed one", priority=Priority.HIGH)
        tasks.claim_task(conn, agent="a1", now=now, lease=LEASE)

        # Act
        queued = tasks.list_tasks(conn, project_id=project_id, statuses=[TaskStatus.QUEUED])
        everything = tasks.list_tasks(conn, project_id=project_id)

        # Assert
        assert [t.title for t in queued] == ["queued one"]
        assert len(everything) == 2

    def test_recent_first_returns_the_latest_finished_work(self, conn, project_id, now):
        # Arrange: three finished tasks; the board only asks for the newest two.
        for index in range(3):
            task = _task(conn, project_id, now, title=f"task {index}")
            tasks.claim_task(conn, agent="a1", now=now, lease=LEASE, task_id=task.id)
            tasks.complete_task(
                conn,
                task_id=task.id,
                actor="a1",
                handoff="done",
                now=now + timedelta(minutes=index),
            )

        # Act
        latest = tasks.list_tasks(conn, statuses=[TaskStatus.DONE], recent_first=True, limit=2)

        # Assert
        assert [t.title for t in latest] == ["task 2", "task 1"]

    def test_list_filters_by_assignee(self, conn, project_id, now):
        # Arrange
        _task(conn, project_id, now, title="for a1", assignee="a1")
        _task(conn, project_id, now, title="for anyone")

        # Act
        mine = tasks.list_tasks(conn, assignee="a1")

        # Assert
        assert [t.title for t in mine] == ["for a1"]
