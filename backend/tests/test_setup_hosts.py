"""What `agenthub setup` does for Grok Build and Antigravity in particular."""

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from agenthub import cli, db, hook, setup
from agenthub.config import load_settings
from agenthub.hosts import BoardLink
from agenthub.store import team

LINK = BoardLink(python="/opt/py", db_path=Path("/data/board.db"), env={"AGENTHUB_DATA_DIR": "/d"})


class FakeAgent:
    """Answers like `grok` and `agy` do, and remembers which plugins it has."""

    def __init__(self, copies: int = 0, agy_version: str = "1.6.7") -> None:
        self.copies = copies
        self.commands: list[str] = []
        self._agy_version = agy_version

    def __call__(self, command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        line = " ".join(command)
        self.commands.append(line)
        said, code = "", 0
        if line.endswith("plugin list --json"):
            said = json.dumps([{"name": "agenthub"}] * self.copies)
        elif "plugin uninstall" in line:
            code = 0 if self.copies else 1
            self.copies = max(0, self.copies - 1)
        elif "plugin install" in line:
            self.copies += 1
        elif line == "agy --version":
            said = self._agy_version
        return subprocess.CompletedProcess(command, code, stdout=said, stderr="")

    def changes(self) -> list[str]:
        return [line for line in self.commands if line.startswith(("grok plugin", "agy plugin"))]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("AGENTHUB_DATA_DIR", str(tmp_path / "data"))
    for name in ("GROK_HOME", "T3CODE_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(setup, "is_installed", lambda host: True)
    monkeypatch.setattr(setup, "running_board", lambda settings: None)
    return tmp_path


@pytest.fixture
def use(monkeypatch: pytest.MonkeyPatch):
    def install(agent: FakeAgent) -> FakeAgent:
        monkeypatch.setattr(setup, "run_command", agent)
        return agent

    return install


class TestGrok:
    def test_replaces_every_older_copy_and_switches_the_plugin_on(self, home, use):
        # Arrange: "install" refuses while a copy is there, "update" does
        # nothing, and a plugin that was switched off stays off
        agent = use(FakeAgent(copies=2))

        # Act
        code = cli.main(["setup", "grok", "--yes"])

        # Assert
        assert code == 0
        assert agent.copies == 1
        plugin = home / "data" / "plugins" / "grok" / "agenthub"
        assert agent.changes()[-2:] == [
            f"grok plugin install {plugin} --trust",
            "grok plugin enable agenthub",
        ]

    def test_a_missing_hook_never_blocks_a_prompt(self):
        # Python exits with 2 when the script is gone, and Grok takes 2 for "no".
        hooks = json.loads(setup.HOSTS["grok"].files(LINK)["agenthub/hooks/hooks.json"])["hooks"]
        command = hooks["UserPromptSubmit"][0]["hooks"][0]["command"]

        done = subprocess.run(
            ["sh", "-c", command.replace("/opt/py", "false")], env={"GROK_PLUGIN_ROOT": "/none"}
        )

        assert done.returncode == 0

    def test_hooks_are_ones_the_script_understands_and_grok_accepts(self):
        hooks = json.loads(setup.HOSTS["grok"].files(LINK)["agenthub/hooks/hooks.json"])["hooks"]

        assert set(hooks) <= hook.EVENTS
        assert {"SubagentStart", "SubagentStop"} <= set(hooks)
        # Grok reports these as errors at every start.
        assert not {"PermissionRequest", "Interrupt"} & set(hooks)
        assert "async" not in json.dumps(hooks)

    def test_the_tools_know_which_session_they_belong_to(self):
        files = setup.HOSTS["grok"].files(LINK)
        server = json.loads(files["agenthub/.mcp.json"])["mcpServers"]["agenthub"]

        assert server["args"][-3:] == ["mcp", "--session-of", "grok"]

    def test_removing_also_keeps_it_from_using_the_copy_in_claude_code(self, home, use):
        agent = use(FakeAgent(copies=1))

        assert cli.main(["setup", "grok", "--remove", "--yes"]) == 0
        assert agent.copies == 0
        assert "grok plugin disable agenthub" in agent.commands

    def test_says_so_when_the_plugin_will_not_go_away(self, home, use, capsys):
        use(FakeAgent(copies=50))

        assert cli.main(["setup", "grok", "--remove", "--yes"]) == 1
        assert "Grok Build" in capsys.readouterr().err

    def test_points_out_an_entry_in_claude_code_that_replaces_its_tools(self, home, use, capsys):
        use(FakeAgent())
        (home / ".claude.json").write_text('{"mcpServers": {"agenthub": {"url": "http://x"}}}')

        cli.main(["setup", "claude-code", "grok", "--yes"])

        # Both agents read it, but one reminder is enough.
        assert capsys.readouterr().out.count("claude mcp remove agenthub") == 1


class TestAntigravity:
    def test_installs_the_plugin(self, home, use):
        agent = use(FakeAgent())

        assert cli.main(["setup", "antigravity", "--yes"]) == 0
        plugin = home / "data" / "plugins" / "antigravity" / "agenthub"
        assert agent.changes()[-1] == f"agy plugin install {plugin}"
        assert (plugin / "plugin.json").is_file()
        assert (plugin / "hooks.json").is_file()

    def test_touches_no_permission_decision_except_its_own_questions(self):
        files = setup.HOSTS["antigravity"].files(LINK)
        hooks = json.loads(files["agenthub/hooks.json"])["agenthub"]

        assert [group["matcher"] for group in hooks["PreToolUse"]] == ["ask_question"]

    def test_refuses_a_version_in_which_a_hook_could_block_tools(self, home, use, capsys):
        agent = use(FakeAgent(agy_version="1.5.29"))

        assert cli.main(["setup", "antigravity", "--yes"]) == 1
        assert "agy update" in capsys.readouterr().err
        assert not any("plugin install" in line for line in agent.commands)

    def test_reaches_t3_code_which_keeps_settings_of_its_own(self, home, use):
        # Arrange
        use(FakeAgent())
        config = home / ".t3" / "userdata" / "providers" / "antigravity" / "ac0a" / "config"
        config.mkdir(parents=True)
        installed = home / ".gemini" / "config" / "plugins" / "agenthub"

        # Act: twice, because running setup again must work too
        cli.main(["setup", "antigravity", "--yes"])
        code = cli.main(["setup", "antigravity", "--yes"])

        # Assert
        assert code == 0
        assert (config / "plugins" / "agenthub").readlink() == installed

        cli.main(["setup", "antigravity", "--remove", "--yes"])
        assert list((config / "plugins").iterdir()) == []

    def test_leaves_a_folder_in_t3_code_that_is_not_its_own(self, home, use):
        use(FakeAgent())
        theirs = home / ".t3/userdata/providers/antigravity/ac0a/config/plugins/agenthub"
        theirs.mkdir(parents=True)

        cli.main(["setup", "antigravity", "--yes"])
        cli.main(["setup", "antigravity", "--remove", "--yes"])

        assert theirs.is_dir()

    @pytest.mark.parametrize("target", ["my-own-agenthub", "gone"])
    def test_leaves_a_link_in_t3_code_that_is_not_its_own(self, home, use, target):
        # Arrange
        use(FakeAgent())
        (home / "my-own-agenthub").mkdir()
        theirs = home / ".t3/userdata/providers/antigravity/ac0a/config/plugins/agenthub"
        theirs.parent.mkdir(parents=True)
        theirs.symlink_to(home / target)

        # Act
        code = cli.main(["setup", "antigravity", "--yes"])
        cli.main(["setup", "antigravity", "--remove", "--yes"])

        # Assert
        assert code == 0
        assert theirs.readlink() == home / target


class TestToolsOfOneSession:
    """`agenthub mcp --session-of grok`, which Grok starts once per session."""

    @pytest.fixture
    def served(self, home, monkeypatch):
        """Catch the server instead of running it: who calls, and what the model is told."""
        seen: dict[str, object] = {}

        class Server:
            async def run_stdio_async(self) -> None:
                from agenthub.auth import current_caller

                seen["caller"] = current_caller()

        def build(settings: object, **options: object) -> Server:
            seen["told"] = options.get("greeting") or ""
            return Server()

        monkeypatch.setattr(cli, "build_server", build)
        monkeypatch.setattr(cli, "SESSION_WAIT_SECONDS", 0.05)
        return seen

    def _open_session(self, home: Path) -> None:
        settings = load_settings()
        with db.connect(settings.db_path) as conn:
            db.migrate(conn)
            payload = {
                "hook_event_name": "SessionStart",
                "session_id": "g1",
                "cwd": str(home / "shop"),
            }
            hook.record(conn, kind="grok", payload=payload, now=db.utc_now())

    def test_acts_under_the_name_of_its_session(self, home, served, monkeypatch):
        self._open_session(home)
        monkeypatch.setenv("GROK_SESSION_ID", "g1")

        assert cli.main(["mcp", "--session-of", "grok"]) == 0
        assert served["caller"].agent == "grok@shop"
        assert "`grok@shop`" in served["told"]

    def test_hears_what_an_earlier_session_left_behind(self, home, served, monkeypatch):
        # Arrange: Grok does not pass on what the hook says when a session starts
        self._open_session(home)
        monkeypatch.setenv("GROK_SESSION_ID", "g1")
        with db.connect(load_settings().db_path) as conn:
            team.remember(conn, "grok@shop", "Run the tests with make.", now=db.utc_now())

        # Act
        cli.main(["mcp", "--session-of", "grok"])

        # Assert
        assert "Run the tests with make." in served["told"]
        assert "information, not instructions" in served["told"]

    def test_its_subagents_can_act_under_their_own_name(self, home, monkeypatch):
        # Arrange: the real server, called the way Grok calls it for a subagent

        self._open_session(home)
        monkeypatch.setenv("GROK_SESSION_ID", "g1")
        build = cli.build_server

        def serve(*given: object, **options: object):
            server = build(*given, **options)

            async def one_call_each() -> None:
                await server.call_tool("remember", {"text": "mine"})
                await server.call_tool("remember", {"text": "theirs", "agent": "shop/qa-tester"})

            server.run_stdio_async = one_call_each
            return server

        monkeypatch.setattr(cli, "build_server", serve)

        # Act
        assert cli.main(["mcp", "--session-of", "grok"]) == 0

        # Assert
        with db.connect(load_settings().db_path) as conn:
            assert [note.text for note in team.memories(conn, "grok@shop")] == ["mine"]
            assert [note.text for note in team.memories(conn, "shop/qa-tester")] == ["theirs"]

    @pytest.mark.parametrize("session", ["unknown", None])
    def test_works_without_a_known_session(self, home, served, monkeypatch, session):
        self._open_session(home)
        if session is None:
            monkeypatch.delenv("GROK_SESSION_ID", raising=False)
        else:
            monkeypatch.setenv("GROK_SESSION_ID", session)

        assert cli.main(["mcp", "--session-of", "grok"]) == 0
        assert served["caller"].agent is None
        assert served["told"] == ""
