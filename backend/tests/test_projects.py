"""Which project the agents working in a folder belong to."""

import sqlite3
from datetime import datetime

import pytest

from agenthub import hook, views
from agenthub.store import projects


@pytest.mark.parametrize(
    "repo_url",
    [
        "https://github.com/me/StoreFront",
        "https://github.com/me/storefront.git",
        "https://github.com/me/storefront/",
        " https://github.com/me/storefront ",
        "git@github.com:me/storefront.git",
        "nas:storefront.git",
        "/home/me/work/storefront",
        "~/work/storefront/",
    ],
)
def test_a_project_goes_by_its_id_and_its_repository(
    conn: sqlite3.Connection, now: datetime, repo_url: str
):
    project = projects.create_project(
        conn, name="Corner Shop", description="", actor="owner", now=now, repo_url=repo_url
    )

    assert project.folders == ["corner-shop", "storefront"]


@pytest.mark.parametrize("repo_url", [None, "", "/", "https://github.com/me/corner-shop"])
def test_a_repository_without_a_name_of_its_own_adds_nothing(
    conn: sqlite3.Connection, now: datetime, repo_url: str | None
):
    project = projects.create_project(
        conn, name="Corner Shop", description="", actor="owner", now=now, repo_url=repo_url
    )

    assert project.folders == ["corner-shop"]


def test_a_local_repository_is_named_the_way_its_sessions_name_it(
    conn: sqlite3.Connection, now: datetime
):
    """The hooks tidy a folder's name up, so the project has to do the same."""
    # Arrange
    project = projects.create_project(
        conn, name="Shop", description="", actor="owner", now=now, repo_url="/work/My Web Shop"
    )

    # Act
    hook.record(
        conn,
        kind="claude",
        payload={"session_id": "s1", "hook_event_name": "SessionStart", "cwd": "/work/My Web Shop"},
        now=now,
    )

    # Assert
    folder = conn.execute("SELECT folder FROM sessions").fetchone()[0]
    assert folder.lower() in project.folders


def test_a_very_long_name_still_finds_its_folder(conn: sqlite3.Connection, now: datetime):
    # Arrange: the hooks cut folder names short, but an id can be longer
    name = "the-shop-with-the-longest-name-in-the-whole-wide-world"
    project = projects.create_project(conn, name=name, description="", actor="owner", now=now)

    # Act and assert
    assert project.folders == [name, hook.plain_name(f"/work/{name}")]


def test_the_overview_lists_who_works_in_the_folder(conn: sqlite3.Connection, now: datetime):
    # Arrange: known from its hooks only, because it never used the board
    projects.create_project(
        conn,
        name="Corner Shop",
        description="",
        actor="owner",
        now=now,
        repo_url="https://github.com/me/shop",
    )
    for session, folder in (("s1", "Shop"), ("s2", "elsewhere")):
        payload = {"session_id": session, "hook_event_name": "SessionStart", "cwd": f"/w/{folder}"}
        hook.record(conn, kind="claude", payload=payload, now=now)

    # Act
    overview = views.project_overview(conn, "corner-shop", now)

    # Assert
    assert [agent.id for agent in overview.agents] == ["claude@Shop"]


def test_a_changed_repository_counts_at_once(
    conn: sqlite3.Connection, project_id: str, now: datetime
):
    changed = projects.update_project(
        conn, project_id=project_id, actor="owner", now=now, repo_url="https://example.com/me/shop"
    )

    assert changed.folders == [project_id, "shop"]


def test_the_overview_lists_the_team_of_the_repository(conn: sqlite3.Connection, now: datetime):
    # Arrange: the folder is called after the repository, not after the project
    for name, repo in (("Corner Shop", "Shop"), ("Lighthouse", "harbor-map")):
        projects.create_project(
            conn,
            name=name,
            description="",
            actor="owner",
            now=now,
            repo_url=f"https://github.com/me/{repo}",
        )
    conn.execute(
        "INSERT INTO agents (id, kind, description, first_seen_at, last_seen_at, team)"
        " VALUES ('shop/qa-tester', 'claude', '', ?, ?, 'shop')",
        (now.isoformat(), now.isoformat()),
    )

    # Act
    corner = views.project_overview(conn, "corner-shop", now)
    light = views.project_overview(conn, "lighthouse", now)

    # Assert
    assert [agent.id for agent in corner.agents] == ["shop/qa-tester"]
    assert light.agents == []
