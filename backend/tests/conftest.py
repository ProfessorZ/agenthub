"""Shared fixtures: a throwaway board database and a fixed clock."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agenthub import db
from agenthub.store import projects

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Path of a migrated, empty board database."""
    path = tmp_path / "board.db"
    with db.connect(path) as conn:
        db.migrate(conn)
    return path


@pytest.fixture
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open connection to the empty board database."""
    with db.connect(db_path) as connection:
        yield connection


@pytest.fixture
def now() -> datetime:
    """Fixed reference time so lease arithmetic is deterministic."""
    return T0


@pytest.fixture
def project_id(conn: sqlite3.Connection, now: datetime) -> str:
    """Id of a project that tests can attach tasks and messages to."""
    project = projects.create_project(
        conn, name="Demo Project", description="", actor="owner", now=now
    )
    return project.id
