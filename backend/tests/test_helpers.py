"""Subagents without a place in the team, and what everyone is busy with."""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agenthub import db, hook
from agenthub.models import Activity, Agent, SessionState
from agenthub.store import agents


@pytest.fixture
def report(conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Feed the board one event the way Claude Code words it."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("GROK_HOME", raising=False)
    shop = tmp_path / "shop"
    (shop / ".claude" / "agents").mkdir(parents=True)
    (shop / ".claude" / "agents" / "qa.md").write_text("---\nname: qa\ndescription: Tests.\n---\n")

    def send(event: str, now: datetime, *, kind: str = "claude", **extra: object) -> str | None:
        payload = {"session_id": "s1", "hook_event_name": event, "cwd": str(shop), **extra}
        return hook.record(conn, kind=kind, payload=payload, now=now)

    return send


@pytest.fixture
def helper(report):
    """Let a helper of the session say something."""

    def send(event: str, now: datetime, name: str = "h1", role: str = "general-purpose", **extra):
        return report(event, now, agent_id=name, agent_type=role, **extra)

    return send


def _session_agent(conn: sqlite3.Connection, now: datetime) -> Agent:
    (agent,) = [each for each in agents.list_agents(conn, now=now) if each.team is None]
    return agent


def _roles(conn: sqlite3.Connection, now: datetime) -> list[str]:
    session = _session_agent(conn, now).session
    assert session is not None
    return [each.role for each in session.helpers]


class TestHelpers:
    def test_show_up_with_the_session_they_work_for(self, conn, report, helper, now):
        # Arrange
        report("UserPromptSubmit", now)

        # Act: it gets no name to use on the board
        told = helper("SubagentStart", now)

        # Assert
        session = _session_agent(conn, now).session
        assert told is None
        assert [(each.role, each.state) for each in session.helpers] == [
            ("general-purpose", SessionState.WORKING)
        ]

    def test_are_no_agents_of_their_own(self, conn, report, helper, now):
        report("UserPromptSubmit", now)
        for number in range(13):
            helper("SubagentStart", now + timedelta(seconds=number), f"h{number}")

        listed = agents.list_agents(conn, now=now)

        assert [agent.id for agent in listed] == ["claude@shop"]
        assert len({each.id for each in listed[0].session.helpers}) == 13

    def test_keep_the_order_they_came_in(self, conn, report, helper, now):
        report("UserPromptSubmit", now)
        helper("SubagentStart", now, "z", "first")
        helper("SubagentStart", now + timedelta(seconds=1), "a", "second")
        helper("PostToolUse", now + timedelta(minutes=1), "z", "first")

        assert _roles(conn, now + timedelta(minutes=1)) == ["first", "second"]

    def test_leave_when_they_are_done_and_the_session_stays(self, conn, report, helper, now):
        report("UserPromptSubmit", now)
        helper("SubagentStart", now)

        helper("SubagentStop", now + timedelta(seconds=5))

        agent = _session_agent(conn, now + timedelta(seconds=6))
        assert agent.online
        assert agent.session.helpers == []

    @pytest.mark.parametrize("ending", ["Interrupt", "SessionEnd"])
    def test_leave_together_with_the_session(self, conn, report, helper, now, ending):
        report("UserPromptSubmit", now)
        helper("SubagentStart", now)

        report(ending, now + timedelta(seconds=5))
        report("UserPromptSubmit", now + timedelta(seconds=9))

        assert _roles(conn, now + timedelta(seconds=9)) == []

    def test_are_noticed_when_the_plugin_came_later_than_they_did(self, conn, helper, now):
        """After `/reload-plugins` in the middle of the work, nobody announces them again."""
        helper("PostToolUse", now, "h1", tool_name="Read")
        helper("PostToolUse", now, "h2", "qa", tool_name="Read")

        listed = {agent.id: agent for agent in agents.list_agents(conn, now=now)}

        assert set(listed) == {"claude@shop", "shop/qa"}
        assert [each.role for each in listed["claude@shop"].session.helpers] == ["general-purpose"]
        assert listed["claude@shop"].session.state is SessionState.WORKING

    def test_a_late_event_does_not_bring_one_back(self, conn, report, helper, now):
        report("UserPromptSubmit", now)
        helper("SubagentStart", now)
        helper("SubagentStop", now + timedelta(seconds=5))

        helper("PostToolUse", now + timedelta(seconds=6), tool_name="Bash")

        assert _roles(conn, now + timedelta(seconds=6)) == []

    def test_an_event_after_the_end_of_the_session_opens_nothing(self, conn, report, helper, now):
        report("UserPromptSubmit", now)
        report("SessionEnd", now + timedelta(seconds=5))

        helper("PostToolUse", now + timedelta(seconds=6), tool_name="Bash")

        assert agents.list_agents(conn, now=now + timedelta(seconds=6)) == []

    def test_a_prompt_shows_at_the_one_who_asks(self, conn, report, helper, now):
        report("UserPromptSubmit", now)
        helper("SubagentStart", now)

        helper("PermissionRequest", now + timedelta(seconds=1))

        session = _session_agent(conn, now + timedelta(seconds=1)).session
        assert session.state is SessionState.WORKING
        assert session.helpers[0].state is SessionState.NEEDS_YOU

    def test_one_that_fell_silent_fades(self, conn, report, helper, now):
        report("UserPromptSubmit", now)
        helper("SubagentStart", now)
        later = now + timedelta(hours=2)
        report("PostToolUse", later)

        assert _roles(conn, later) == []

    @pytest.mark.parametrize(
        ("given", "shown"),
        [
            ("feature-dev:code-explorer", "code-explorer"),
            ("../../etc/passwd", "passwd"),
            ("say hello to my boss", "say-hello-to-my-boss"),
            ("", "helper"),
            (None, "helper"),
            ("x" * 200, "x" * 40),
        ],
    )
    def test_are_named_after_their_type(self, conn, report, helper, now, given, shown):
        report("UserPromptSubmit", now)
        helper("SubagentStart", now, role=given)

        assert _roles(conn, now) == [shown]

    def test_antigravity_does_not_announce_them_but_says_when_they_stop(self, conn, tmp_path, now):
        # Arrange
        def send(name: str, conversation: str, seconds: int) -> None:
            event = {"hookEventName": name, "conversationId": conversation}
            payload = hook._from_antigravity(
                {**event, "rootConversationId": "c1", "cwd": str(tmp_path / "shop")}
            )
            moment = now + timedelta(seconds=seconds)
            hook._record_unannounced(
                conn, kind="antigravity", payload=payload, now=moment, process=None
            )

        # Act
        send("PreInvocation", "c1", 0)
        send("PreInvocation", "c2", 1)
        during = _roles(conn, now + timedelta(seconds=1))
        send("Stop", "c2", 2)

        # Assert
        assert during == ["helper"]
        assert _roles(conn, now + timedelta(seconds=2)) == []
        assert _session_agent(conn, now).session.state is SessionState.WORKING


class TestActivity:
    @pytest.mark.parametrize(
        ("tool", "activity"),
        [
            ("Edit", Activity.EDIT),
            ("apply_patch", Activity.EDIT),
            ("search_replace", Activity.EDIT),
            ("Bash", Activity.RUN),
            ("run_terminal_command", Activity.RUN),
            ("Grep", Activity.READ),
            ("read_file", Activity.READ),
            ("WebSearch", Activity.WEB),
            ("Task", Activity.DELEGATE),
            ("mcp__shop__refund_everyone", None),
            (None, None),
        ],
    )
    def test_says_what_sort_of_tool_was_used_last(self, conn, report, now, tool, activity):
        report("UserPromptSubmit", now)

        report("PostToolUse", now + timedelta(seconds=30), tool_name=tool)

        assert _session_agent(conn, now).session.activity is activity

    def test_a_change_shows_soon_but_not_with_every_call(self, conn, report, now):
        # Arrange
        report("UserPromptSubmit", now)

        def after(seconds: int, tool: str) -> Activity | None:
            report("PostToolUse", now + timedelta(seconds=seconds), tool_name=tool)
            return _session_agent(conn, now).session.activity

        # Act / Assert: an agent can read twenty files in a second
        assert after(6, "Read") is Activity.READ
        assert after(7, "Edit") is Activity.READ
        assert after(12, "Edit") is Activity.EDIT

    def test_the_first_tool_shows_at_once(self, conn, report, now):
        report("UserPromptSubmit", now)
        report("PostToolUse", now + timedelta(seconds=1), tool_name="Read")

        assert _session_agent(conn, now).session.activity is Activity.READ

    def test_a_new_prompt_starts_with_a_clean_screen(self, conn, report, now):
        report("PostToolUse", now, tool_name="Edit")
        report("Stop", now + timedelta(seconds=1))
        idle = _session_agent(conn, now).session.activity
        report("UserPromptSubmit", now + timedelta(seconds=2))

        assert idle is None
        assert _session_agent(conn, now).session.activity is None

    def test_a_helper_has_its_own(self, conn, report, helper, now):
        report("UserPromptSubmit", now)
        helper("SubagentStart", now)

        helper("PostToolUse", now + timedelta(seconds=30), tool_name="Bash")

        session = _session_agent(conn, now).session
        assert (session.activity, session.helpers[0].activity) == (None, Activity.RUN)

    def test_nothing_else_of_the_tool_is_kept(self, conn, report, helper, now):
        secret = {"tool_name": "Bash", "tool_input": {"command": "cat secret.txt"}}
        report("PostToolUse", now, **secret)
        helper("PostToolUse", now, **secret, description="the secret plan")

        assert "secret" not in "\n".join(conn.iterdump())


def test_an_older_board_learns_about_helpers(tmp_path: Path):
    # Arrange: a board as the first version with sessions made it
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as old:
        old.execute(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, agent TEXT NOT NULL, kind TEXT NOT NULL,"
            " folder TEXT NOT NULL, state TEXT NOT NULL, started_at TEXT NOT NULL,"
            " last_event_at TEXT NOT NULL, ended_at TEXT, pid INTEGER, pid_started TEXT,"
            " parent TEXT)"
        )

    # Act
    with db.connect(path) as conn:
        db.migrate(conn)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}

    # Assert
    assert {"role", "activity"} <= columns
