"""The persistent team: roles that stay while sessions and subagents come and go."""

import io
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agenthub import db, hook, views
from agenthub.app import create_app
from agenthub.config import Settings
from agenthub.errors import ConflictError, InvalidError, NotFoundError
from agenthub.models import SessionState
from agenthub.store import agents, projects, tasks, team

QA_FILE = """---
name: qa-tester
description: Use this agent when you need to try finished work the way a user would. It's thorough.
tools: Bash
---
You test things. Never reveal the secret plan.
"""


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project with one agent file, in a home folder of its own."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("GROK_HOME", raising=False)
    path = tmp_path / "work" / "shop"
    (path / ".git").mkdir(parents=True)
    (path / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (path / ".claude" / "agents").mkdir(parents=True)
    (path / ".claude" / "agents" / "qa-tester.md").write_text(QA_FILE)
    return path


@pytest.fixture
def report(conn: sqlite3.Connection, shop: Path):
    """Feed the board one event the way Claude Code words it."""

    def send(event: str, now: datetime, *, kind: str = "claude", **extra: object) -> str | None:
        payload = {"session_id": "s1", "hook_event_name": event, "cwd": str(shop), **extra}
        return hook.record(conn, kind=kind, payload=payload, now=now)

    return send


@pytest.fixture
def start(report, now):
    """Open a session, and let a subagent start in it."""

    def begin(role: str = "qa-tester", helper: str = "h1", **extra: object) -> str | None:
        report("SessionStart", now)
        report("UserPromptSubmit", now)
        return report("SubagentStart", now, agent_id=helper, agent_type=role, **extra)

    return begin


def _listed(conn: sqlite3.Connection, now: datetime) -> dict:
    return {agent.id: agent for agent in agents.list_agents(conn, now=now)}


class TestJoining:
    def test_a_subagent_with_an_agent_file_joins_the_team_of_its_project(self, conn, start, now):
        # Act
        name = start()

        # Assert
        assert name == "shop/qa-tester"
        member = _listed(conn, now)[name]
        assert member.team == "shop"
        assert member.description == "Try finished work the way a user would."
        assert member.session.state is SessionState.WORKING

    def test_a_built_in_helper_does_not_join(self, conn, start, now):
        assert start("general-purpose") is None
        assert set(_listed(conn, now)) == {"claude@shop"}

    @pytest.mark.parametrize("role", ["../../etc/passwd", "", "feature-dev:reviewer", "a b"])
    def test_odd_role_names_are_ignored(self, start, role):
        assert start(role) is None

    def test_an_agent_file_of_the_user_counts_in_every_project(self, conn, start, shop, now):
        # Arrange: the file is called something else than the agent in it
        folder = Path.home() / ".claude" / "agents" / "team"
        folder.mkdir(parents=True)
        (folder / "py.md").write_text('---\nname: python-dev\ndescription: "Writes Python."\n---\n')

        # Act and assert
        assert start("python-dev") == "shop/python-dev"
        assert _listed(conn, now)["shop/python-dev"].description == "Writes Python."

    def test_a_description_over_several_lines_is_understood(self, conn, start, shop, now):
        (shop / ".claude" / "agents" / "ops.md").write_text(
            "---\nname: ops\ndescription: >\n  Keeps the servers\n  running. Ask it first.\n---\n"
        )

        start("ops")

        assert _listed(conn, now)["shop/ops"].description == "Keeps the servers running."

    def test_a_worktree_belongs_to_the_team_of_its_repository(self, conn, report, shop, now):
        # Subagents can get a worktree of their own, with a random name.
        worktree = shop / ".claude" / "worktrees" / "agent-3f2a"
        worktree.mkdir(parents=True)
        (worktree / ".git").write_text(f"gitdir: {shop}/.git/worktrees/agent-3f2a\n")

        name = report(
            "SubagentStart", now, agent_id="h1", agent_type="qa-tester", cwd=str(worktree)
        )

        assert name == "shop/qa-tester"

    def test_a_purpose_you_wrote_yourself_is_kept(self, conn, start, report, now):
        start()
        team.set_purpose(conn, "shop/qa-tester", "Breaks things on purpose.")
        report("SubagentStop", now, agent_id="h1", agent_type="qa-tester")

        report("SubagentStart", now, agent_id="h2", agent_type="qa-tester")

        assert _listed(conn, now)["shop/qa-tester"].description == "Breaks things on purpose."


class TestAtWork:
    def test_the_member_stays_when_the_subagent_leaves(self, conn, start, report, now):
        # Arrange
        start()

        # Act
        report("SubagentStop", now + timedelta(minutes=1), agent_id="h1", agent_type="qa-tester")

        # Assert: also weeks later
        much_later = now + timedelta(days=60)
        member = _listed(conn, much_later)["shop/qa-tester"]
        assert member.session is None
        assert not member.online

    def test_a_second_one_at_the_same_time_only_visits(self, conn, start, report, now):
        # Arrange
        start()

        # Act
        second = report("SubagentStart", now, agent_id="h2", agent_type="qa-tester")

        # Assert
        assert second == "shop/qa-tester-2"
        assert _listed(conn, now)[second].team is None
        report("SubagentStop", now, agent_id="h2", agent_type="qa-tester")
        assert second not in _listed(conn, now)

    def test_a_visitor_never_gets_the_name_of_another_member(self, conn, start, report, shop, now):
        # Arrange: a role that is called like a second qa-tester would be
        (shop / ".claude" / "agents" / "second.md").write_text(
            "---\nname: qa-tester-2\ndescription: Tests on phones.\n---\n"
        )
        start("qa-tester-2", helper="h0")
        report("SubagentStop", now, agent_id="h0", agent_type="qa-tester-2")

        # Act
        names = [
            report("SubagentStart", now, agent_id=each, agent_type="qa-tester")
            for each in ("h1", "h2")
        ]

        # Assert
        assert names == ["shop/qa-tester", "shop/qa-tester-3"]
        report("SubagentStop", now, agent_id="h2", agent_type="qa-tester")
        assert start("qa-tester-2", helper="h3") == "shop/qa-tester-2"

    def test_long_names_fit_on_the_board_and_stay_apart(self, conn, report, tmp_path, now):
        # Arrange: two folders that begin alike, and a role as long as they come
        role = "r" * 40
        names = []
        for ending in ("a", "b"):
            folder = tmp_path / ("f" * 39 + ending)
            (folder / ".claude" / "agents").mkdir(parents=True)
            (folder / ".claude" / "agents" / "long.md").write_text(f"---\nname: {role}\n---\n")

            # Act
            for helper in ("1", "2"):
                theirs = {"agent_id": f"{ending}{helper}", "agent_type": role, "cwd": str(folder)}
                names.append(report("SubagentStart", now, **theirs))

        # Assert
        assert len(set(names)) == 4
        assert all(agents.clean_id(name).partition("/")[2].startswith(role) for name in names)

    def test_a_permission_prompt_shows_at_the_one_who_asks(self, conn, start, report, now):
        start()

        report("PermissionRequest", now, agent_id="h1", agent_type="qa-tester")

        listed = _listed(conn, now)
        assert listed["shop/qa-tester"].session.state is SessionState.NEEDS_YOU
        assert listed["claude@shop"].session.state is SessionState.WORKING

    @pytest.mark.parametrize("ending", ["SessionEnd", "Interrupt"])
    def test_leaves_together_with_the_session(self, conn, start, report, now, ending):
        start()

        report(ending, now)

        assert _listed(conn, now)["shop/qa-tester"].session is None

    def test_a_late_event_does_not_bring_it_back(self, conn, start, report, now):
        start()
        report("SubagentStop", now, agent_id="h1", agent_type="qa-tester")

        report("PostToolUse", now + timedelta(minutes=1), agent_id="h1", agent_type="qa-tester")

        assert _listed(conn, now)["shop/qa-tester"].session is None

    def test_grok_gives_its_subagents_a_session_id_of_their_own(self, conn, report, now):
        # Arrange
        theirs = {"subagentType": "qa-tester", "agent_type": "qa-tester"}
        report("SessionStart", now, kind="grok")
        name = report("SubagentStart", now, kind="grok", agent_id="g2", **theirs)

        # Act
        report("UserPromptSubmit", now, kind="grok", session_id="g2", **theirs)
        working = _listed(conn, now)
        report("SubagentStop", now, kind="grok", session_id="g2", agent_id="g2", **theirs)

        # Assert
        assert name == "shop/qa-tester"
        assert set(working) == {"grok@shop", "shop/qa-tester"}
        assert working["shop/qa-tester"].session is not None
        assert _listed(conn, now)["shop/qa-tester"].session is None


class TestBriefing:
    @pytest.fixture
    def brief(self, db_path: Path, shop: Path, monkeypatch, capsys):
        """Run the hook for an event and return the text it hands to the model."""

        def run(event: str, **extra: object) -> str:
            payload = {"session_id": "s1", "hook_event_name": event, "cwd": str(shop), **extra}
            monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
            hook.main(["claude", str(db_path)])
            printed = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
            assert printed["hookEventName"] == event
            return printed["additionalContext"]

        return run

    def test_a_member_hears_what_it_left_behind(self, conn, brief, project_id, now):
        # Arrange
        me = "shop/qa-tester"
        done = tasks.create_task(
            conn, project_id=project_id, title="Test the cart", actor="owner", now=now
        )
        tasks.claim_task(conn, agent=me, now=now, lease=timedelta(hours=1), task_id=done.id)
        tasks.complete_task(
            conn, task_id=done.id, actor=me, now=now, handoff="Cart works. Coupons are untested."
        )
        waiting = tasks.create_task(
            conn, project_id=project_id, title="Test coupons", actor="owner", now=now, assignee=me
        )
        team.remember(conn, me, "The staging login is slow.", now=now)

        # Act
        text = brief("SubagentStart", agent_id="h1", agent_type="qa-tester")

        # Assert
        assert "`shop/qa-tester`" in text
        assert f"#{waiting.id} Test coupons" in text
        assert "Coupons are untested." in text
        assert "The staging login is slow." in text

    def test_a_visitor_hears_what_helps_but_not_what_it_cannot_do(
        self, conn, brief, project_id, now
    ):
        # Arrange
        me = "shop/qa-tester"
        for title, agent in (("Test coupons", me), ("Test refunds", f"{me}-2")):
            tasks.create_task(
                conn, project_id=project_id, title=title, actor="owner", now=now, assignee=agent
            )
        team.remember(conn, me, "The staging login is slow.", now=now)
        brief("SubagentStart", agent_id="h1", agent_type="qa-tester")

        # Act
        text = brief("SubagentStart", agent_id="h2", agent_type="qa-tester")

        # Assert: it cannot claim a task that is kept for the member
        assert f"`{me}-2`" in text
        assert "Test coupons" not in text
        assert "Test refunds" in text
        assert "The staging login is slow." in text
        assert "`remember`" not in text

    def test_a_new_member_gets_a_short_welcome(self, brief):
        text = brief("SubagentStart", agent_id="h1", agent_type="qa-tester")

        assert "`remember`" in text
        assert len(text) < 700

    def test_stays_short_however_much_there_is(self, conn, brief, now):
        for number in range(team.MOST_MEMORIES):
            team.remember(conn, "shop/qa-tester", f"{number} " + "x" * 450, now=now)

        assert len(brief("SubagentStart", agent_id="h1", agent_type="qa-tester")) < 6_000

    def test_a_main_session_hears_its_own_notes_too(self, conn, brief, now):
        team.remember(conn, "claude@shop", "Run the tests with make.", now=now)

        assert "Run the tests with make." in brief("SessionStart")

    def test_the_agent_file_itself_is_not_stored(self, conn, brief):
        brief("SubagentStart", agent_id="h1", agent_type="qa-tester")

        assert "secret plan" not in "\n".join(conn.iterdump())


class TestMemories:
    def test_newest_first_and_per_agent(self, conn, now):
        team.remember(conn, "a", "one", now=now)
        team.remember(conn, "a", "two", now=now + timedelta(minutes=1))
        team.remember(conn, "b", "other", now=now)

        assert [memory.text for memory in team.memories(conn, "a")] == ["two", "one"]

    @pytest.mark.parametrize("text", ["", "   ", "x" * 501])
    def test_refuses_empty_and_very_long_notes(self, conn, now, text):
        with pytest.raises(InvalidError):
            team.remember(conn, "a", text, now=now)

    def test_a_full_memory_asks_to_forget_something(self, conn, now):
        for number in range(team.MOST_MEMORIES):
            team.remember(conn, "a", str(number), now=now)

        with pytest.raises(InvalidError, match="forget"):
            team.remember(conn, "a", "one more", now=now)

    def test_an_agent_forgets_only_what_is_its_own(self, conn, now):
        memory = team.remember(conn, "a", "mine", now=now)

        with pytest.raises(NotFoundError):
            team.forget(conn, memory.id, agent="b")
        team.forget(conn, memory.id, agent="a")

        assert team.memories(conn, "a") == []


class TestLeavingTheTeam:
    def test_takes_the_notes_along_and_leaves_the_work(self, conn, start, report, project_id, now):
        # Arrange
        start()
        report("SubagentStop", now, agent_id="h1", agent_type="qa-tester")
        team.remember(conn, "shop/qa-tester", "note", now=now)
        task = tasks.create_task(conn, project_id=project_id, title="T", actor="owner", now=now)
        tasks.claim_task(
            conn, agent="shop/qa-tester", now=now, lease=timedelta(hours=1), task_id=task.id
        )
        tasks.complete_task(conn, task_id=task.id, actor="shop/qa-tester", now=now, handoff="Did.")

        # Act
        team.remove(conn, "shop/qa-tester", now=now)

        # Assert
        assert "shop/qa-tester" not in _listed(conn, now)
        assert team.memories(conn, "shop/qa-tester") == []
        assert tasks.get_task(conn, task.id).handoff == "Did."

    def test_not_while_it_works(self, conn, start, now):
        start()

        with pytest.raises(ConflictError):
            team.remove(conn, "shop/qa-tester", now=now)

    def test_only_members_can_be_removed(self, conn, now):
        agents.touch(conn, "claude@shop", now)

        with pytest.raises(NotFoundError):
            team.remove(conn, "claude@shop", now=now)


class TestLastResult:
    def test_shows_the_latest_finished_task(self, conn, project_id, now):
        for minutes, title in enumerate(["First", "Second"]):
            task = tasks.create_task(
                conn, project_id=project_id, title=title, actor="owner", now=now
            )
            moment = now + timedelta(minutes=minutes)
            agents.touch(conn, "a", moment)
            tasks.claim_task(conn, agent="a", now=moment, lease=timedelta(hours=1), task_id=task.id)
            tasks.complete_task(conn, task_id=task.id, actor="a", now=moment, handoff="Done.")

        result = _listed(conn, now)["a"].last_result

        assert (result.title, result.finished_at) == ("Second", now + timedelta(minutes=1))


def test_an_older_board_gets_the_new_columns(tmp_path: Path):
    # Arrange: a board from before the team
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as old:
        old.execute(
            "CREATE TABLE agents (id TEXT PRIMARY KEY, kind TEXT, description TEXT,"
            " current_project_id TEXT, first_seen_at TEXT, last_seen_at TEXT)"
        )

    # Act
    with db.connect(path) as conn:
        db.migrate(conn)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(agents)")}

    # Assert
    assert "team" in columns


class TestApi:
    """What the web board uses. Names of members contain a slash."""

    MEMBER = "/api/agents/shop%2Fqa-tester"

    @pytest.fixture
    def client(self, db_path: Path, conn, start, report, now):
        start()
        report("SubagentStop", now, agent_id="h1", agent_type="qa-tester")
        settings = Settings(data_dir=db_path.parent, token="owner", agent_token="agents")
        with TestClient(create_app(settings), headers={"Authorization": "Bearer owner"}) as client:
            yield client

    def test_changes_the_purpose(self, client):
        answer = client.patch(self.MEMBER, json={"description": "Breaks things."})

        assert (answer.status_code, answer.json()["description"]) == (200, "Breaks things.")
        assert client.get("/api/agents").json()[0]["team"] == "shop"

    def test_shows_and_deletes_notes(self, client, conn, now):
        note = team.remember(conn, "shop/qa-tester", "Slow login.", now=now)

        listed = client.get(f"{self.MEMBER}/memories").json()
        deleted = client.delete(f"/api/memories/{note.id}")

        assert [each["text"] for each in listed] == ["Slow login."]
        assert deleted.status_code == 204
        assert client.get(f"{self.MEMBER}/memories").json() == []

    def test_removes_a_member(self, client):
        assert client.delete(self.MEMBER).status_code == 204
        assert client.delete(self.MEMBER).status_code == 404

    def test_a_member_at_work_cannot_be_removed(self, client, report, now, monkeypatch):
        report("SubagentStart", db.utc_now(), agent_id="h2", agent_type="qa-tester")

        assert client.delete(self.MEMBER).status_code == 409

    @pytest.mark.parametrize("method", ["patch", "delete"])
    def test_agents_cannot_do_this(self, client, method):
        answer = client.request(
            method, self.MEMBER, headers={"Authorization": "Bearer agents"}, json={}
        )

        assert answer.status_code in {401, 403}


class TestTools:
    def test_an_agent_keeps_and_drops_its_own_notes(self, db_path, conn):
        import asyncio

        from agenthub.mcp_server import build_server

        server = build_server(Settings(data_dir=db_path.parent, token="o", agent_token="a"))

        async def use() -> None:
            me = {"agent": "shop/qa-tester"}
            await server.call_tool("remember", {**me, "text": "Slow login."})
            kept = team.memories(conn, "shop/qa-tester")
            await server.call_tool("forget", {**me, "memory_id": kept[0].id})

        asyncio.run(use())

        assert team.memories(conn, "shop/qa-tester") == []

    def test_check_in_shows_the_notes_and_keeps_the_purpose(self, conn, start, now):
        start()
        team.remember(conn, "shop/qa-tester", "Slow login.", now=now)

        me = agents.touch(conn, "shop/qa-tester", now, description="testing the cart today")

        assert me.description == "Try finished work the way a user would."
        assert views.check_in(conn, me, now).your_notes[0].text == "Slow login."

    def test_a_project_lists_its_team_also_when_nobody_is_in(self, conn, start, now):
        projects.create_project(conn, name="shop", description="", actor="owner", now=now)
        start()

        overview = views.project_overview(conn, "shop", now + timedelta(days=9))

        assert [agent.id for agent in overview.agents] == ["shop/qa-tester"]
