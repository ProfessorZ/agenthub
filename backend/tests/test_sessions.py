"""Sessions that report themselves through hooks, and how the board shows them."""

import io
import json
import os
import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agenthub import db, hook
from agenthub.models import AgentKind, SessionState
from agenthub.store import agent_tokens, agents, tasks


def _make_repository(path: Path) -> None:
    (path / ".git").mkdir(parents=True)
    (path / ".git" / "HEAD").write_text("ref: refs/heads/main\n")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A project folder, recognisable by its .git."""
    path = tmp_path / "shop"
    _make_repository(path)
    return path


@pytest.fixture
def report(conn: sqlite3.Connection, repo: Path):
    """Feed one hook event to the board the way an agent's hook would."""

    def send(
        event: str,
        now: datetime,
        *,
        session: str = "s1",
        kind: str = "claude",
        process: hook.Process | None = None,
        **extra: object,
    ) -> str | None:
        payload = {"session_id": session, "hook_event_name": event, "cwd": str(repo), **extra}
        return hook.record(conn, kind=kind, payload=payload, now=now, process=process)

    return send


def _only_agent(conn: sqlite3.Connection, now: datetime):
    listed = agents.list_agents(conn, now=now)
    assert len(listed) == 1
    return listed[0]


class TestNames:
    def test_a_session_is_named_after_its_agent_and_project(self, report, now):
        assert report("SessionStart", now) == "claude@shop"

    def test_a_subfolder_counts_as_its_project(self, report, repo, now):
        (repo / "src" / "api").mkdir(parents=True)

        assert report("SessionStart", now, cwd=str(repo / "src" / "api")) == "claude@shop"

    def test_odd_folder_names_become_plain_ones(self, report, tmp_path, now):
        odd = tmp_path / "My shop\n(v2)"
        odd.mkdir()

        assert report("SessionStart", now, cwd=str(odd)) == "claude@My-shop-v2"

    def test_a_dotfiles_repository_in_the_home_folder_is_not_every_project(
        self, report, tmp_path, monkeypatch, now
    ):
        monkeypatch.setenv("HOME", str(tmp_path))
        _make_repository(tmp_path)
        (tmp_path / "notes").mkdir()

        assert report("SessionStart", now, cwd=str(tmp_path / "notes")) == "claude@notes"

    def test_a_linked_worktree_is_a_project_of_its_own(self, report, tmp_path, now):
        # A worktree has a .git file that points at the main repository.
        worktree = tmp_path / "fix-login"
        (worktree / "src").mkdir(parents=True)
        (worktree / ".git").write_text("gitdir: /elsewhere\n")

        assert report("SessionStart", now, cwd=str(worktree / "src")) == "claude@fix-login"

    def test_the_home_folder_does_not_reveal_the_user_name(
        self, report, tmp_path, monkeypatch, now
    ):
        monkeypatch.setenv("HOME", str(tmp_path))

        assert report("SessionStart", now, cwd=str(tmp_path)) == "claude@home"

    def test_a_second_session_at_the_same_time_gets_its_own_name(self, report, now):
        report("SessionStart", now, session="s1")

        assert report("SessionStart", now, session="s2") == "claude@shop-2"
        assert report("SessionStart", now, session="s3", kind="codex") == "codex@shop"

    def test_the_next_session_takes_over_the_name(self, report, now):
        # So that it also takes over the tasks, answers and mail kept for it.
        report("SessionStart", now, session="s1")
        report("SessionEnd", now + timedelta(minutes=1), session="s1")

        assert report("SessionStart", now + timedelta(minutes=2), session="s2") == "claude@shop"

    def test_a_session_keeps_its_name_when_it_resumes_or_compacts(self, report, now):
        report("SessionStart", now, session="s1")
        report("SessionStart", now, session="s2")
        report("SessionEnd", now + timedelta(minutes=1), session="s1")

        name = report("SessionStart", now + timedelta(minutes=2), session="s2", source="compact")

        assert name == "claude@shop-2"

    def test_a_crashed_session_gives_its_name_back(self, report, monkeypatch, now):
        # Arrange: a session that never said goodbye
        gone = hook.Process(pid=4242, parent=1, name="claude", started="100")
        report("SessionStart", now, session="s1", process=gone)

        # Act
        monkeypatch.setattr(hook, "find_process", lambda pid: None)
        name = report("SessionStart", now + timedelta(minutes=1), session="s2")

        # Assert
        assert name == "claude@shop"

    def test_a_reused_process_number_is_not_the_old_session(self, report, monkeypatch, now):
        old = hook.Process(pid=4242, parent=1, name="claude", started="100")
        report("SessionStart", now, session="s1", process=old)

        monkeypatch.setattr(
            hook, "find_process", lambda pid: hook.Process(pid, 1, "claude", started="999")
        )

        assert report("SessionStart", now + timedelta(minutes=1), session="s2") == "claude@shop"

    def test_a_running_session_keeps_its_name_overnight(self, report, monkeypatch, now):
        running = hook.Process(pid=4242, parent=1, name="claude", started="100")
        report("SessionStart", now, session="s1", process=running)

        monkeypatch.setattr(hook, "find_process", lambda pid: running)

        assert report("SessionStart", now + timedelta(hours=20), session="s2") == "claude@shop-2"

    def test_agents_that_never_say_goodbye_give_up_the_name_once_they_fade(
        self, report, monkeypatch, now
    ):
        # Arrange: T3 Code runs many Antigravity conversations in one process,
        # so that process says nothing about any one of them.
        shared = hook.Process(pid=4242, parent=1, name="agy", started="100")
        monkeypatch.setattr(hook, "find_process", lambda pid: shared)
        report("SessionStart", now, session="s1", kind="antigravity", process=shared)

        # Act
        soon = report("SessionStart", now + timedelta(minutes=50), session="s2", kind="antigravity")
        later = report("SessionStart", now + timedelta(hours=3), session="s3", kind="antigravity")

        # Assert
        assert soon == "antigravity@shop-2"
        assert later == "antigravity@shop"

    def test_a_faded_session_that_wakes_up_does_not_share_its_old_name(
        self, conn, report, monkeypatch, now
    ):
        # Arrange
        shared = hook.Process(pid=4242, parent=1, name="agy", started="100")
        monkeypatch.setattr(hook, "find_process", lambda pid: shared)
        later = now + timedelta(hours=3)
        report("SessionStart", now, session="s1", kind="antigravity", process=shared)
        report("SessionStart", later, session="s2", kind="antigravity", process=shared)

        # Act
        report(
            "UserPromptSubmit",
            later + timedelta(minutes=1),
            session="s1",
            kind="antigravity",
            process=shared,
        )

        # Assert
        listed = agents.list_agents(conn, now=later + timedelta(minutes=1))
        assert {agent.id for agent in listed} == {"antigravity@shop", "antigravity@shop-2"}

    def test_a_session_that_moved_to_another_folder_gets_a_name_there(self, conn, report, now):
        # Arrange: its old name comes with the tasks and messages of the old project
        report("SessionStart", now)

        # Act
        name = report("SessionStart", now + timedelta(minutes=1), cwd="/work/bakery")

        # Assert
        assert name == "claude@bakery"
        assert _only_agent(conn, now + timedelta(minutes=1)).session.folder == "bakery"

    def test_working_elsewhere_for_a_while_changes_nothing(self, conn, report, now):
        # Its model goes by the name it heard at the start, and may hold tasks under it.
        report("SessionStart", now)
        report("UserPromptSubmit", now, cwd="/work/bakery")

        name = report(
            "SessionStart", now + timedelta(minutes=1), cwd="/work/bakery", source="compact"
        )

        assert name == "claude@shop"
        assert _only_agent(conn, now + timedelta(minutes=1)).session.folder == "shop"

    def test_never_takes_a_name_protected_by_a_personal_token(self, conn, report, now):
        agent_tokens.issue(conn, "claude@shop", now=now)

        assert report("SessionStart", now) == "claude@shop-2"


class TestState:
    @pytest.mark.parametrize(
        ("events", "expected"),
        [
            (["SessionStart"], SessionState.IDLE),
            (["SessionStart", "UserPromptSubmit"], SessionState.WORKING),
            (["UserPromptSubmit", "PermissionRequest"], SessionState.NEEDS_YOU),
            (["UserPromptSubmit", "PermissionRequest", "PostToolUse"], SessionState.WORKING),
            (["UserPromptSubmit", "Stop"], SessionState.IDLE),
            (["UserPromptSubmit", "Interrupt"], SessionState.IDLE),
        ],
    )
    def test_follows_the_session(self, conn, report, now, events, expected):
        # Act
        for step, event in enumerate(events):
            report(event, now + timedelta(seconds=step))

        # Assert
        agent = _only_agent(conn, now + timedelta(seconds=10))
        assert agent.session is not None
        assert agent.session.state is expected
        assert agent.online

    def test_compacting_in_the_middle_of_a_turn_does_not_look_idle(self, conn, report, now):
        report("UserPromptSubmit", now)
        report("SessionStart", now + timedelta(seconds=5), source="compact")

        assert _only_agent(conn, now + timedelta(seconds=6)).session.state is SessionState.WORKING

    def test_only_notifications_about_a_prompt_need_you(self, conn, report, now):
        report("UserPromptSubmit", now)
        report("Notification", now + timedelta(seconds=1), notification_type="auth_success")
        assert _only_agent(conn, now + timedelta(seconds=2)).session.state is SessionState.WORKING

        report("Notification", now + timedelta(seconds=3), notification_type="permission_prompt")
        assert _only_agent(conn, now + timedelta(seconds=4)).session.state is SessionState.NEEDS_YOU

    def test_background_events_that_arrive_late_change_nothing(self, conn, report, now):
        # Background hooks run side by side and may finish out of order.
        report("UserPromptSubmit", now)
        report("Stop", now + timedelta(seconds=5))
        report("PostToolUse", now + timedelta(seconds=4))

        assert _only_agent(conn, now + timedelta(seconds=6)).session.state is SessionState.IDLE

    def test_a_late_event_does_not_reopen_an_ended_session(self, conn, report, now):
        report("UserPromptSubmit", now)
        report("SessionEnd", now + timedelta(seconds=5))
        report("PostToolUse", now + timedelta(seconds=6))

        assert agents.list_agents(conn, now=now + timedelta(seconds=7)) == []

    @pytest.mark.parametrize("late", ["UserPromptSubmit", "SessionStart"])
    def test_a_late_prompt_or_start_does_not_reopen_one_either(self, conn, report, now, late):
        report("SessionStart", now)
        report("SessionEnd", now + timedelta(seconds=5))

        assert report(late, now + timedelta(seconds=4)) is None

        assert agents.list_agents(conn, now=now + timedelta(seconds=7)) == []

    def test_a_late_start_does_not_turn_back_the_clock(self, conn, report, now):
        # Arrange: the turn is over by the time the start gets through
        report("UserPromptSubmit", now + timedelta(seconds=1))
        report("Stop", now + timedelta(seconds=5))

        # Act: it still has to tell the model its name
        name = report("SessionStart", now)
        report("PostToolUse", now + timedelta(seconds=4))

        # Assert
        assert name == "claude@shop"
        assert _only_agent(conn, now + timedelta(seconds=6)).session.state is SessionState.IDLE

    def test_moving_away_ends_the_session_only_in_the_old_folder(self, conn, report, now):
        # Arrange
        old = {"reason": "moved"}
        report("SessionStart", now, kind="opencode")

        # Act: once the plugin in the old folder is first, once the one in the new
        report("SessionEnd", now + timedelta(seconds=1), kind="opencode", **old)
        between = agents.list_agents(conn, now=now + timedelta(seconds=1))
        report("SessionStart", now + timedelta(seconds=2), kind="opencode", cwd="/work/bakery")
        report("SessionEnd", now + timedelta(seconds=3), kind="opencode", **old)

        # Assert
        assert between == []
        assert _only_agent(conn, now + timedelta(seconds=3)).id == "opencode@bakery"

    def test_a_helper_finishing_a_tool_does_not_wake_its_session(self, conn, report, now):
        report("UserPromptSubmit", now)
        report("Stop", now + timedelta(seconds=1))
        report("PostToolUse", now + timedelta(seconds=30), agent_id="helper")

        assert _only_agent(conn, now + timedelta(seconds=31)).session.state is SessionState.IDLE


class TestOnTheBoard:
    def test_shows_folder_and_kind_without_touching_the_timeline(self, conn, report, now):
        report("SessionStart", now)

        agent = _only_agent(conn, now)

        assert (agent.id, agent.kind) == ("claude@shop", AgentKind.CLAUDE)
        assert agent.session.folder == "shop"
        assert conn.execute("SELECT count(*) FROM events").fetchone()[0] == 0

    @pytest.mark.parametrize(
        ("reported", "shown"),
        [
            ("opencode", "opencode"),
            ("antigravity", "antigravity"),
            ("grok", "grok"),
            # From a plugin that is newer than the board: one unknown agent
            # must not take down the whole list.
            ("brand-new", "other"),
        ],
    )
    def test_shows_agents_of_every_kind(self, conn, now, reported, shown):
        payload = {"hook_event_name": "SessionStart", "session_id": "s1", "cwd": "/work/shop"}
        hook.record(conn, kind=reported, payload=payload, now=now)

        assert _only_agent(conn, now).kind == shown

    def test_a_session_that_never_used_the_board_leaves_no_trace_in_the_list(
        self, conn, report, now
    ):
        report("SessionStart", now)
        report("SessionEnd", now + timedelta(minutes=1))

        assert agents.list_agents(conn, now=now + timedelta(minutes=1)) == []

    def test_an_agent_that_used_the_board_stays_listed_as_gone(self, conn, report, now):
        # Arrange
        report("SessionStart", now)
        agents.touch(conn, "claude@shop", now + timedelta(minutes=1), kind=AgentKind.CLAUDE)

        # Act
        report("SessionEnd", now + timedelta(minutes=2))

        # Assert: gone at once, not after the usual presence window
        agent = _only_agent(conn, now + timedelta(minutes=2))
        assert not agent.online
        assert agent.session is None

    def test_an_agent_that_left_was_last_seen_when_its_session_ended(self, conn, report, now):
        # Arrange: it used the board only at the beginning of a long day
        report("SessionStart", now)
        agents.touch(conn, "claude@shop", now)
        ended = now + timedelta(hours=8)

        # Act
        report("SessionEnd", ended)

        # Assert
        assert _only_agent(conn, ended + timedelta(hours=1)).last_seen_at == ended

    def test_an_agent_that_fell_silent_was_last_seen_at_its_last_event(self, conn, report, now):
        report("SessionStart", now)
        agents.touch(conn, "claude@shop", now)
        report("UserPromptSubmit", now + timedelta(hours=2))

        agent = _only_agent(conn, now + timedelta(hours=9))

        assert (agent.session, agent.last_seen_at) == (None, now + timedelta(hours=2))

    def test_checking_in_does_not_move_an_agent_to_a_later_desk(self, conn, report, now):
        # Desks are ordered by first_seen_at.
        report("SessionStart", now)
        before = _only_agent(conn, now).first_seen_at

        agents.touch(conn, "claude@shop", now + timedelta(minutes=5))

        assert _only_agent(conn, now + timedelta(minutes=5)).first_seen_at == before

    def test_an_abandoned_idle_session_fades_after_an_hour(self, conn, report, now):
        report("SessionStart", now)

        assert _only_agent(conn, now + timedelta(minutes=59)).session is not None
        assert agents.list_agents(conn, now=now + timedelta(minutes=61)) == []

    def test_a_session_whose_program_is_gone_leaves_at_once(self, conn, report, monkeypatch, now):
        running = hook.Process(pid=4242, parent=1, name="agy", started="100")
        monkeypatch.setattr(hook, "find_process", lambda pid: running)
        report("SessionStart", now, process=running)
        assert _only_agent(conn, now).online

        monkeypatch.setattr(hook, "find_process", lambda pid: None)

        assert agents.list_agents(conn, now=now + timedelta(seconds=5)) == []

    def test_a_terminal_left_open_stays_as_long_as_its_program_runs(
        self, conn, report, monkeypatch, now
    ):
        running = hook.Process(pid=4242, parent=1, name="claude", started="100")
        monkeypatch.setattr(hook, "find_process", lambda pid: running)

        report("SessionStart", now, process=running)

        assert _only_agent(conn, now + timedelta(days=2)).session is not None

    @pytest.mark.parametrize(("kind", "sessions"), [("codex", 2), ("opencode", 1)])
    def test_a_program_that_serves_several_sessions_keeps_none_of_them(
        self, conn, report, monkeypatch, now, kind, sessions
    ):
        # Whether any one of them is still open is more than the program can tell.
        server = hook.Process(pid=4242, parent=1, name="server", started="100")
        monkeypatch.setattr(hook, "find_process", lambda pid: server)

        for number in range(sessions):
            report("SessionStart", now, session=f"s{number}", kind=kind, process=server)

        assert len(agents.list_agents(conn, now=now)) == sessions
        assert agents.list_agents(conn, now=now + timedelta(hours=2)) == []

    @pytest.mark.parametrize("error", [subprocess.TimeoutExpired("ps", 1), OSError("no ps")])
    def test_a_program_that_cannot_be_looked_up_is_not_gone(
        self, conn, report, monkeypatch, now, error
    ):
        # Arrange
        report("SessionStart", now, process=hook.Process(4242, 1, "claude", "100"))

        def fail(pid: int) -> None:
            raise error

        # Act
        monkeypatch.setattr(hook, "find_process", fail)

        # Assert
        assert _only_agent(conn, now).online
        assert hook._agent_process() is None

    def test_a_board_in_a_container_does_not_declare_programs_outside_it_gone(
        self, conn, report, monkeypatch, now
    ):
        # Arrange: a real process, reported from outside
        report("SessionStart", now, process=hook.find_process(os.getpid()))
        assert _only_agent(conn, now).online

        # Act: the board looks from a container, where that number means nothing
        monkeypatch.setattr(hook, "_process_space", lambda: "pid:[container]")
        monkeypatch.setattr(hook, "find_process", lambda pid: None)

        # Assert
        assert _only_agent(conn, now).online

    def test_an_unanswered_permission_prompt_stays_for_a_day(self, conn, report, now):
        report("PermissionRequest", now)

        assert _only_agent(conn, now + timedelta(hours=23)).session is not None

    def test_held_tasks_show_with_the_session(self, conn, report, project_id, now):
        # Arrange
        name = report("SessionStart", now)
        task = tasks.create_task(conn, project_id=project_id, title="Fix", actor="owner", now=now)

        # Act
        tasks.claim_task(conn, agent=name, now=now, lease=timedelta(minutes=30))

        # Assert
        shown = {agent.id: agent for agent in agents.list_agents(conn, now=now)}[name]
        assert shown.current_task_ids == [task.id]
        assert shown.session is not None


class TestScript:
    """The hook as an agent runs it: it must never get in the agent's way."""

    def _run(self, monkeypatch, capsys, stdin: str, *args: str) -> str:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        assert hook.main(list(args)) == 0
        return capsys.readouterr().out

    def test_session_start_tells_the_agent_its_name(self, db_path, repo, monkeypatch, capsys):
        payload = json.dumps(
            {"session_id": "s1", "hook_event_name": "SessionStart", "cwd": str(repo)}
        )

        out = self._run(monkeypatch, capsys, payload, "claude", str(db_path))

        context = json.loads(out)["hookSpecificOutput"]
        assert context["hookEventName"] == "SessionStart"
        assert "claude@shop" in context["additionalContext"]

    def test_other_events_print_nothing(self, db_path, repo, monkeypatch, capsys):
        # Anything a prompt hook prints would end up in the conversation.
        payload = json.dumps(
            {"session_id": "s1", "hook_event_name": "UserPromptSubmit", "cwd": str(repo)}
        )

        assert self._run(monkeypatch, capsys, payload, "claude", str(db_path)) == ""

    def test_stores_neither_prompts_nor_paths(self, db_path, repo, monkeypatch, capsys):
        payload = json.dumps(
            {
                "session_id": "s1",
                "hook_event_name": "UserPromptSubmit",
                "cwd": str(repo),
                "prompt": "my secret prompt",
                "transcript_path": "/somewhere/private.jsonl",
            }
        )

        self._run(monkeypatch, capsys, payload, "claude", str(db_path))

        with db.connect(db_path) as conn:
            stored = [tuple(row) for row in conn.execute("SELECT * FROM sessions")]
        assert len(stored) == 1
        assert "secret" not in repr(stored)
        assert str(repo) not in repr(stored)
        assert "private" not in repr(stored)

    @pytest.mark.parametrize("stdin", ["", "not json", "[]", '{"hook_event_name": "Stop"}'])
    def test_ignores_input_it_does_not_understand(self, db_path, monkeypatch, capsys, stdin):
        assert self._run(monkeypatch, capsys, stdin, "claude", str(db_path)) == ""

    def test_stays_silent_without_a_board(self, tmp_path, monkeypatch, capsys):
        missing = tmp_path / "nowhere" / "board.db"
        payload = json.dumps({"session_id": "s1", "hook_event_name": "SessionStart", "cwd": "/"})

        assert self._run(monkeypatch, capsys, payload, "claude", str(missing)) == ""
        assert not missing.exists()

    def test_gives_up_quickly_when_the_board_is_busy(self, db_path, repo, monkeypatch, capsys):
        # Arrange: another writer holds the lock
        monkeypatch.setattr(hook, "BUSY_SECONDS", 0.05)
        payload = json.dumps(
            {"session_id": "s1", "hook_event_name": "SessionStart", "cwd": str(repo)}
        )
        with db.connect(db_path) as conn, db.transaction(conn):
            # Act and assert
            assert self._run(monkeypatch, capsys, payload, "claude", str(db_path)) == ""

    def test_needs_only_the_standard_library(self):
        # It is copied into the plugin and runs there without agenthub installed.
        source = Path(hook.__file__).read_text(encoding="utf-8")

        assert "import agenthub" not in source
        assert "from agenthub" not in source
