"""`agenthub setup`: what it writes, what it runs, and what it leaves alone."""

import io
import json
import subprocess
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agenthub import cli, db, hook, setup
from agenthub.app import create_app
from agenthub.config import load_settings
from agenthub.hosts import BoardLink

PYTHON = "/opt/agent hub/bin/python"


class FakeRunner:
    """Stands in for the agents' own command lines, so no test touches a real one."""

    def __init__(self, failing: Sequence[str] = ()) -> None:
        self.commands: list[list[str]] = []
        self.marketplaces = ""
        self._failing = tuple(failing)

    def __call__(self, command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(list(command))
        line = " ".join(command)
        failed = any(part in line for part in self._failing)
        return subprocess.CompletedProcess(
            command,
            1 if failed else 0,
            stdout=self.marketplaces if line.endswith("marketplace list") else "",
            stderr="it broke" if failed else "",
        )

    def lines(self) -> list[str]:
        return [" ".join(command) for command in self.commands]


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> FakeRunner:
    fake = FakeRunner()
    monkeypatch.setattr(setup, "run_command", fake)
    return fake


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: FakeRunner) -> Path:
    """A home folder of its own, with both agents installed."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("AGENTHUB_DATA_DIR", str(tmp_path / "data"))
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "AGENTHUB_OWNER", "AGENTHUB_LEASE_MINUTES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(setup, "is_installed", lambda host: True)
    monkeypatch.setattr(setup, "running_board", lambda settings: None)
    return tmp_path


def _files(host_id: str, **overrides: object) -> dict[str, str]:
    link = BoardLink(
        python=PYTHON,
        db_path=Path("/data/it's here/board.db"),
        env={"AGENTHUB_DATA_DIR": "/data/it's here"},
    )
    return setup.HOSTS[host_id].files(replace(link, **overrides))


class TestPluginFiles:
    @pytest.mark.parametrize(
        ("host_id", "marketplace", "manifest"),
        [
            ("claude-code", ".claude-plugin/marketplace.json", ".claude-plugin/plugin.json"),
            ("codex", ".agents/plugins/marketplace.json", ".codex-plugin/plugin.json"),
        ],
    )
    def test_uses_the_layout_the_agent_expects(self, host_id, marketplace, manifest):
        files = _files(host_id)

        assert json.loads(files[marketplace])["name"] == "agenthub-local"
        assert json.loads(files[f"agenthub/{manifest}"])["name"] == "agenthub"

    @pytest.mark.parametrize("host_id", ["claude-code", "codex"])
    def test_ships_the_skills_and_the_hook_itself(self, host_id):
        files = _files(host_id)

        assert "agenthub/skills/agenthub/SKILL.md" in files
        assert "agenthub/skills/agenthub/references/setup.md" in files
        # Inside the plugin, so that Codex notices when the script changes.
        assert files["agenthub/hooks/agenthub_hook.py"] == Path(hook.__file__).read_text("utf-8")

    @pytest.mark.parametrize("host_id", ["claude-code", "codex"])
    def test_only_the_first_and_last_hook_make_the_agent_wait(self, host_id):
        hooks = json.loads(_files(host_id)["agenthub/hooks/hooks.json"])["hooks"]

        waiting = {
            event for event, groups in hooks.items() if not groups[0]["hooks"][0].get("async")
        }
        # The first ones, for sessions and subagents, also tell them their name.
        assert waiting - {"SubagentStart"} == {"SessionStart", "SessionEnd"}

    @pytest.mark.parametrize("host_id", ["claude-code", "codex"])
    def test_every_hook_is_one_the_script_understands(self, host_id):
        hooks = json.loads(_files(host_id)["agenthub/hooks/hooks.json"])["hooks"]

        assert set(hooks) <= hook.EVENTS

    def test_claude_code_reports_its_subagents(self):
        hooks = json.loads(_files("claude-code")["agenthub/hooks/hooks.json"])["hooks"]

        assert {"SubagentStart", "SubagentStop"} <= set(hooks)

    def test_hook_command_survives_awkward_paths(self, tmp_path):
        # Arrange: run the command line for real, with a stand-in for Python
        python = tmp_path / "my python"
        python.write_text('#!/bin/sh\nfor each in "$@"; do echo "$each"; done\n')
        python.chmod(0o755)
        hooks = json.loads(_files("claude-code", python=str(python))["agenthub/hooks/hooks.json"])
        command = hooks["hooks"]["Stop"][0]["hooks"][0]["command"]

        # Act
        shown = subprocess.run(
            ["sh", "-c", command],
            env={"CLAUDE_PLUGIN_ROOT": "/plugins/agent hub", "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()

        # Assert
        assert shown == [
            "-I",
            "/plugins/agent hub/hooks/agenthub_hook.py",
            "claude",
            "/data/it's here/board.db",
        ]

    @pytest.mark.parametrize("host_id", ["claude-code", "codex"])
    def test_board_tools_run_locally_without_a_token(self, host_id):
        text = _files(host_id)["agenthub/.mcp.json"]
        server = json.loads(text)["mcpServers"]["agenthub"]

        assert server["command"] == PYTHON
        # -I: a project that contains its own "agenthub" must not be run instead.
        assert server["args"] == ["-I", "-m", "agenthub.cli", "mcp"]
        assert server["env"] == {"AGENTHUB_DATA_DIR": "/data/it's here"}
        assert "Bearer" not in text


class TestConnecting:
    def test_installs_through_the_agents_own_commands(self, home, runner):
        # Act
        code = cli.main(["setup", "--yes"])

        # Assert
        assert code == 0
        root = home / "data" / "plugins"
        lines = runner.lines()
        assert f"claude plugin marketplace add {root / 'claude-code'}" in lines
        assert "claude plugin install agenthub@agenthub-local" in lines
        assert f"codex plugin marketplace add {root / 'codex'}" in lines
        assert "codex plugin add agenthub@agenthub-local" in lines
        assert (root / "codex" / "agenthub" / "hooks" / "hooks.json").is_file()

    def test_connects_only_the_agents_you_name(self, home, runner):
        cli.main(["setup", "codex", "--yes"])

        assert not any(line.startswith("claude ") for line in runner.lines())
        assert not (home / "data" / "plugins" / "claude-code").exists()

    def test_leaves_the_board_ready_for_the_hooks(self, home, runner):
        # The hooks never create anything, so the table has to be there already.
        cli.main(["setup", "--yes"])

        payload = {"session_id": "s1", "hook_event_name": "SessionStart", "cwd": str(home)}
        with db.connect(load_settings().db_path) as conn:
            assert hook.record(conn, kind="claude", payload=payload, now=db.utc_now())

    def test_changes_nothing_without_a_yes(self, home, runner, monkeypatch, capsys):
        monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
        monkeypatch.setattr("builtins.input", lambda _: "")

        code = cli.main(["setup"])

        assert code == 1
        assert runner.commands == []
        assert not (home / "data" / "plugins").exists()
        assert "Claude Code" in capsys.readouterr().out

    def test_does_not_wait_for_an_answer_nobody_can_give(self, home, runner, monkeypatch, capsys):
        monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)

        assert cli.main(["setup"]) == 2
        assert runner.commands == []
        assert "--yes" in capsys.readouterr().err

    def test_tells_codex_users_to_approve_the_hooks(self, home, runner, capsys):
        cli.main(["setup", "codex", "--yes"])

        assert "/hooks" in capsys.readouterr().out

    def test_says_so_when_no_agent_is_installed(self, home, runner, monkeypatch, capsys):
        monkeypatch.setattr(setup, "is_installed", lambda host: False)

        assert cli.main(["setup", "--yes"]) == 1
        assert "Claude Code" in capsys.readouterr().err

    def test_one_failing_agent_does_not_stop_the_other(self, home, monkeypatch, capsys):
        # Arrange
        fake = FakeRunner(failing=["claude plugin install"])
        monkeypatch.setattr(setup, "run_command", fake)

        # Act
        code = cli.main(["setup", "--yes"])

        # Assert
        assert code == 1
        assert "it broke" in capsys.readouterr().err
        assert "codex plugin add agenthub@agenthub-local" in fake.lines()

    @pytest.mark.parametrize("known", [True, False])
    def test_replaces_a_plugin_left_from_another_data_folder(self, home, monkeypatch, known):
        # Arrange: agents refuse a second marketplace of the same name, and
        # complain when asked to remove one they do not know
        fake = FakeRunner(failing=() if known else ("uninstall", "remove"))
        monkeypatch.setattr(setup, "run_command", fake)

        # Act
        code = cli.main(["setup", "claude-code", "--yes"])

        # Assert
        assert code == 0
        lines = [line for line in fake.lines() if line.startswith("claude ")]
        assert lines[-3].startswith("claude plugin marketplace remove")
        assert lines[-2].startswith("claude plugin marketplace add")

    def test_passes_on_settings_that_change_how_the_board_behaves(self, home, runner, monkeypatch):
        monkeypatch.setenv("AGENTHUB_OWNER", "sam")
        monkeypatch.setenv("AGENTHUB_LEASE_MINUTES", "45")

        cli.main(["setup", "codex", "--yes"])

        config = home / "data" / "plugins" / "codex" / "agenthub" / ".mcp.json"
        env = json.loads(config.read_text())["mcpServers"]["agenthub"]["env"]
        assert env["AGENTHUB_OWNER"] == "sam"
        assert env["AGENTHUB_LEASE_MINUTES"] == "45"

    def test_refuses_a_python_that_will_not_last(self, home, runner, monkeypatch, capsys):
        # uvx runs from a cache that uv may empty at any time.
        monkeypatch.setattr("sys.executable", "/home/me/.cache/uv/archive-v0/abc/bin/python")

        assert cli.main(["setup", "--yes"]) == 1
        assert "uv tool install" in capsys.readouterr().err
        assert runner.commands == []


class TestWhoOwnsTheBoard:
    """Agents may not use the owner's name, so the plugin has to know the right one."""

    @pytest.fixture
    def board(self, home, monkeypatch):
        """A board whose server was started with a name that setup does not get."""
        monkeypatch.setenv("AGENTHUB_OWNER", "sam")
        create_app(load_settings())
        monkeypatch.delenv("AGENTHUB_OWNER")

    def test_setup_asks_the_board(self, home, runner, board):
        cli.main(["setup", "codex", "--yes"])

        config = home / "data" / "plugins" / "codex" / "agenthub" / ".mcp.json"
        env = json.loads(config.read_text())["mcpServers"]["agenthub"]["env"]
        assert env["AGENTHUB_OWNER"] == "sam"

    def test_the_tools_ask_it_again_each_time(self, home, board, monkeypatch):
        # The owner can have changed since the plugin was installed.
        seen = {}

        class Server:
            async def run_stdio_async(self) -> None:
                pass

        def build(settings, **_):
            seen["owner"] = settings.owner
            return Server()

        monkeypatch.setattr(cli, "build_server", build)
        monkeypatch.setenv("AGENTHUB_OWNER", "somebody-else")

        cli.main(["mcp"])

        assert seen["owner"] == "sam"


class TestFindingTheRunningBoard:
    @pytest.mark.parametrize(
        ("listens_on", "asked_at"),
        [
            ("127.0.0.1", "127.0.0.1"),
            ("0.0.0.0", "127.0.0.1"),
            ("::1", "[::1]"),
            ("::", "[::1]"),
            ("board.local", "board.local"),
        ],
    )
    def test_asks_at_an_address_that_works(self, tmp_path, monkeypatch, listens_on, asked_at):
        # Arrange
        asked = []

        def answer(url: str, timeout: float) -> io.BytesIO:
            asked.append(url)
            return io.BytesIO(b'{"status": "ok", "board": "b1"}')

        monkeypatch.setattr("urllib.request.urlopen", answer)
        env = {"AGENTHUB_DATA_DIR": str(tmp_path), "AGENTHUB_HOST": listens_on}

        # Act
        board = setup.running_board(load_settings(env))

        # Assert
        assert (board, asked) == ("b1", [f"http://{asked_at}:8787/api/health"])


class TestWhichBoard:
    def test_shows_which_board_the_agents_get(self, home, runner, capsys):
        cli.main(["setup", "--yes"])

        assert str(home / "data") in capsys.readouterr().out

    def test_a_relative_data_folder_becomes_absolute(self, home, runner, monkeypatch):
        # Agents run elsewhere, and could take data/plugins for a GitHub name.
        monkeypatch.chdir(home)
        monkeypatch.setenv("AGENTHUB_DATA_DIR", "data")

        cli.main(["setup", "--yes"])

        root = home / "data" / "plugins"
        assert f"claude plugin marketplace add {root / 'claude-code'}" in runner.lines()
        hooks = (root / "codex" / "agenthub" / "hooks" / "hooks.json").read_text()
        assert str(home / "data" / "board.db") in hooks

    def test_refuses_to_connect_to_another_board_than_the_running_one(
        self, home, runner, monkeypatch, capsys
    ):
        # Otherwise sessions would go to a board that nobody is looking at.
        monkeypatch.setattr(setup, "running_board", lambda settings: "someone-elses")

        assert cli.main(["setup", "--yes"]) == 1
        assert "AGENTHUB_DATA_DIR" in capsys.readouterr().err
        assert runner.commands == []

    def test_goes_ahead_when_the_running_board_is_this_one(self, home, runner, monkeypatch):
        # Arrange: the board made the database, perhaps under another path
        path = load_settings().db_path
        path.parent.mkdir(exist_ok=True)
        with db.connect(path) as conn:
            db.migrate(conn)
        monkeypatch.setattr(setup, "running_board", lambda settings: db.board_id(path))

        # Act and assert
        assert cli.main(["setup", "--yes"]) == 0

    def test_waits_for_an_older_board_to_be_restarted(self, home, runner, monkeypatch, capsys):
        # It can neither say which board it is nor show sessions.
        monkeypatch.setattr(setup, "running_board", lambda settings: "")

        assert cli.main(["setup", "--yes"]) == 1
        assert "Restart it" in capsys.readouterr().err
        assert runner.commands == []

    def test_the_board_identifies_itself_without_a_token(self, home):
        settings = load_settings()

        with TestClient(create_app(settings)) as client:
            answer = client.get("/api/health").json()

        assert answer == {"status": "ok", "board": db.board_id(settings.db_path)}

    def test_a_board_is_the_same_wherever_its_folder_is_mounted(self, tmp_path):
        # Arrange
        first, moved, other = (tmp_path / name for name in ("a.db", "moved.db", "other.db"))
        for path in (first, other):
            with db.connect(path) as conn:
                db.migrate(conn)
                db.migrate(conn)
        known = db.board_id(first)

        # Act
        first.rename(moved)

        # Assert
        assert known is not None
        assert db.board_id(moved) == known
        assert db.board_id(other) != known
        assert db.board_id(tmp_path / "none.db") is None
        assert not (tmp_path / "none.db").exists()

    def test_explains_what_to_do_about_a_board_in_docker(self, home, runner, monkeypatch, capsys):
        monkeypatch.setattr(setup, "running_board", lambda settings: "someone-elses")

        cli.main(["setup", "--yes"])

        assert "AGENTHUB_DATA=" in capsys.readouterr().err


class TestEntriesMadeByHand:
    def test_points_out_a_claude_entry_that_would_double_the_tools(self, home, runner, capsys):
        # Arrange
        servers = {"mcpServers": {"agenthub": {"type": "http", "url": "http://x/mcp"}}}
        (home / ".claude.json").write_text(json.dumps({"projects": {"/work/shop": servers}}))

        # Act
        cli.main(["setup", "claude-code", "--yes"])

        # Assert
        out = capsys.readouterr().out
        assert "/work/shop" in out
        assert "claude mcp remove agenthub" in out

    def test_points_out_a_codex_entry(self, home, runner, capsys):
        (home / ".codex").mkdir()
        (home / ".codex" / "config.toml").write_text('[mcp_servers.agenthub]\nurl = "http://x"\n')

        cli.main(["setup", "codex", "--yes"])

        assert "codex mcp remove agenthub" in capsys.readouterr().out

    def test_an_unreadable_config_is_not_our_problem(self, home, runner):
        (home / ".claude.json").write_text("{ broken")

        assert cli.main(["setup", "claude-code", "--yes"]) == 0


class TestRemoving:
    def test_undoes_it_through_the_agents_own_commands(self, home, runner):
        # Arrange
        cli.main(["setup", "--yes"])
        runner.commands.clear()

        # Act
        code = cli.main(["setup", "--remove", "--yes"])

        # Assert
        assert code == 0
        lines = runner.lines()
        assert "claude plugin uninstall agenthub@agenthub-local" in lines
        assert "claude plugin marketplace remove agenthub-local" in lines
        assert "codex plugin remove agenthub@agenthub-local" in lines
        assert "codex plugin marketplace remove agenthub-local" in lines
        assert not (home / "data" / "plugins" / "codex").exists()

    def test_keeps_the_board_itself(self, home, runner):
        cli.main(["setup", "--yes"])

        cli.main(["setup", "--remove", "--yes"])

        assert load_settings().db_path.is_file()

    def test_works_without_the_data_folder_it_was_set_up_with(self, home, runner, monkeypatch):
        # Otherwise the hooks would keep running while setup claims all is gone.
        cli.main(["setup", "codex", "--yes"])
        runner.commands.clear()
        runner.marketplaces = "agenthub-local  /somewhere/data/plugins/codex"
        monkeypatch.setenv("AGENTHUB_DATA_DIR", str(home / "other"))

        code = cli.main(["setup", "codex", "--remove", "--yes"])

        assert code == 0
        assert "codex plugin marketplace remove agenthub-local" in runner.lines()

    def test_nothing_to_remove(self, home, runner, capsys):
        assert cli.main(["setup", "--remove", "--yes"]) == 0
        assert all("plugin" in line and " list" in line for line in runner.lines())
        assert "nothing to remove" in capsys.readouterr().out.lower()
