"""OpenCode: a folder in its settings, and a plugin that runs inside it."""

import json
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from agenthub import cli, db, hook, setup
from agenthub.config import load_settings
from agenthub.hosts import HOSTS, BoardLink


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AGENTHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(setup, "is_installed", lambda host: host.id == "opencode")
    monkeypatch.setattr(setup, "running_board", lambda settings: None)
    _opencode_is(monkeypatch, "opencode v2.7.0")
    return tmp_path


def _opencode_is(monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    def run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        said = version if list(command) == ["opencode", "--version"] else ""
        return subprocess.CompletedProcess(command, 0, stdout=said, stderr="")

    monkeypatch.setattr(setup, "run_command", run)


@pytest.fixture
def plugin(home: Path) -> Path:
    return home / ".config" / "opencode" / "plugins" / "agenthub"


class TestSetup:
    def test_puts_the_plugin_where_opencode_looks(self, home, plugin):
        # Act
        code = cli.main(["setup", "opencode", "--yes"])

        # Assert
        assert code == 0
        config = json.loads((plugin / "config.json").read_text())
        assert config["database"] == str(home / "data" / "board.db")
        assert config["server"]["environment"]["AGENTHUB_DATA_DIR"] == str(home / "data")
        assert {skill["id"] for skill in config["skills"]} >= {"agenthub", "agenthub-worker"}
        assert all(skill["description"] for skill in config["skills"])
        for name in ("index.js", "tui.js", "closing.js", "hooks/agenthub_hook.py"):
            assert (plugin / name).is_file()

    def test_follows_a_moved_settings_folder(self, home, monkeypatch):
        monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "elsewhere"))

        cli.main(["setup", "opencode", "--yes"])

        assert (home / "elsewhere" / "opencode" / "plugins" / "agenthub" / "index.js").is_file()

    def test_replaces_an_older_copy_completely(self, home, plugin):
        cli.main(["setup", "opencode", "--yes"])
        (plugin / "old.js").touch()

        assert cli.main(["setup", "opencode", "--yes"]) == 0

        assert not (plugin / "old.js").exists()
        assert [path.name for path in plugin.parent.iterdir()] == ["agenthub"]

    @pytest.mark.parametrize("command", [["setup", "opencode"], ["setup", "--remove", "opencode"]])
    def test_leaves_a_folder_alone_that_is_not_ours(self, home, plugin, command):
        plugin.mkdir(parents=True)
        (plugin / "index.js").write_text("mine")

        cli.main([*command, "--yes"])

        assert (plugin / "index.js").read_text() == "mine"
        assert [path.name for path in plugin.iterdir()] == ["index.js"]

    def test_says_why_it_cannot_use_a_folder_that_is_not_ours(self, home, plugin, capsys):
        plugin.mkdir(parents=True)

        assert cli.main(["setup", "opencode", "--yes"]) == 1

        assert str(plugin) in capsys.readouterr().err

    def test_refuses_a_version_without_this_kind_of_plugin(self, home, plugin, monkeypatch, capsys):
        _opencode_is(monkeypatch, "1.14.2")

        assert cli.main(["setup", "opencode", "--yes"]) == 1

        assert "opencode upgrade" in capsys.readouterr().err
        assert not plugin.exists()

    def test_removing_it_also_takes_its_sessions_off_the_board(self, home, plugin):
        # Arrange: OpenCode's server goes on, but has nothing left to report with
        other = plugin.parent / "someone-elses.js"
        cli.main(["setup", "opencode", "--yes"])
        other.touch()
        with db.connect(load_settings().db_path) as conn:
            for kind in ("opencode", "claude"):
                start = {"hook_event_name": "SessionStart", "session_id": "s", "cwd": str(home)}
                hook.record(conn, kind=kind, payload=start, now=db.utc_now())

        # Act
        code = cli.main(["setup", "--remove", "opencode", "--yes"])

        # Assert
        assert code == 0
        assert not plugin.exists()
        assert other.exists()
        with db.connect(load_settings().db_path) as conn:
            still_there = conn.execute("SELECT kind FROM sessions WHERE ended_at IS NULL")
            assert [row["kind"] for row in still_there] == ["claude"]


# Plays OpenCode: loads the plugin, feeds it the events on standard input one by
# one, and prints after each what the board says and what the model would hear.
_DRIVER = """
import { execFileSync } from "node:child_process"
import { readFileSync } from "node:fs"
const [entry, python, database, folder] = process.argv.slice(2)
const script = JSON.parse(readFileSync(0, "utf8"))
const plugin = (await import(entry)).default
const rows = () => JSON.parse(execFileSync(python, ["-c", `
import json, sqlite3, sys
rows = sqlite3.connect(sys.argv[1]).execute(
    "SELECT agent, state, ended_at IS NOT NULL FROM sessions ORDER BY rowid")
print(json.dumps([list(row) for row in rows]))`, database], { encoding: "utf8" }))
let push, context, closed
const queue = []
async function* subscribe() {
  while (true) {
    while (queue.length) yield queue.shift()
    await new Promise((resolve) => { push = resolve })
  }
}
const parents = { child: "main" }
const added = { skills: [], servers: [] }
const stop = await plugin.setup({
  location: { directory: folder },
  event: { subscribe },
  session: {
    get: async ({ sessionID: id }) => {
      if (id === "broken") throw new Error("no such session")
      const directory = id === "foreign" ? "/somewhere/else" : folder
      return { id, parentID: parents[id], location: { directory } }
    },
    hook: async (name, run) => { context = run },
  },
  mcp: { transform: async (edit) => edit({ set: (name) => added.servers.push(name) }) },
  skill: { transform: async (edit) => edit({ add: ({ id }) => added.skills.push(id) }) },
  rpc: { register: async (_, methods) => { closed = methods.closed } },
})
const heard = []
const seen = []
for (const step of script) {
  if (step.ask) {
    const request = { sessionID: step.ask, system: [] }
    await context(request)
    heard.push(request.system.map(({ text }) => text).join())
  } else if (step.close) await closed({ sessionID: step.close })
  else { queue.push(step); push?.() }
  await new Promise((resolve) => setTimeout(resolve, 350))
  seen.push(rows())
}
await stop()
console.log(JSON.stringify({ added, heard, seen, last: rows() }))
process.exit(0)
"""


def _event(name: str, session: str = "main", **data: object) -> dict[str, object]:
    return {"type": name, "data": {"sessionID": session, **data}}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the plugin")
class TestInsideOpenCode:
    @pytest.fixture
    def play(self, tmp_path: Path):
        """Run a list of events through the real plugin, hook and board."""
        folder = tmp_path / "shop"
        folder.mkdir()
        database = tmp_path / "board.db"
        with db.connect(database) as conn:
            db.migrate(conn)
        for path, text in (
            HOSTS["opencode"].files(BoardLink(python=sys.executable, db_path=database)).items()
        ):
            target = tmp_path / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        (tmp_path / "package.json").write_text('{"type": "module"}')
        driver = tmp_path / "driver.js"
        driver.write_text(_DRIVER)

        def run(*script: dict[str, object]) -> dict[str, list[list[object]]]:
            entry = tmp_path / "agenthub" / "index.js"
            result = subprocess.run(
                ["node", str(driver), str(entry), sys.executable, str(database), str(folder)],
                input=json.dumps(script),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert result.returncode == 0, result.stderr
            played: dict[str, list[list[object]]] = json.loads(result.stdout)
            return played

        return run

    def test_follows_a_session_from_start_to_finish(self, play):
        # Act
        played = play(
            _event("session.execution.started"),
            _event("permission.asked", id="p1"),
            _event("permission.replied", requestID="p1"),
            _event("session.execution.succeeded"),
            _event("session.deleted"),
        )

        # Assert
        assert [[row[1:] for row in rows] for rows in played["seen"]] == [
            [["working", 0]],
            [["needs_you", 0]],
            [["working", 0]],
            [["idle", 0]],
            [["idle", 1]],
        ]
        assert played["seen"][0][0][0] == "opencode@shop"

    def test_tells_the_model_its_name_but_not_that_of_a_helper(self, play):
        played = play(
            _event("session.execution.started"),
            {"ask": "main"},
            _event("session.execution.started", "child"),
            {"ask": "child"},
        )

        assert "`opencode@shop`" in played["heard"][0]
        assert played["heard"][1] == ""
        assert len(played["last"]) == 1

    def test_a_session_works_as_long_as_its_helper_does(self, play):
        played = play(
            _event("session.execution.started"),
            _event("session.execution.started", "child"),
            _event("session.execution.succeeded"),
            _event("session.execution.succeeded", "child"),
        )

        assert [rows[0][1] for rows in played["seen"][-2:]] == ["working", "idle"]

    def test_does_not_wait_for_a_helper_that_was_deleted(self, play):
        # Arrange / Act: once it was busy, once it had asked something
        played = play(
            _event("session.execution.started"),
            _event("session.execution.started", "child"),
            _event("permission.asked", "child", id="p1"),
            _event("session.deleted", "child"),
            _event("session.execution.succeeded"),
        )

        # Assert
        assert [rows[0][1] for rows in played["seen"][-3:]] == ["needs_you", "working", "idle"]

    def test_leaves_the_old_folder_when_it_moves(self, play):
        played = play(_event("session.execution.started"), _event("session.moved"))

        assert [rows[0][2] for rows in played["seen"]] == [0, 1]

    def test_leaves_the_board_when_its_terminal_closes(self, play):
        played = play(
            _event("session.execution.started"),
            _event("session.execution.succeeded"),
            {"close": "main"},
        )

        assert [rows[0][2] for rows in played["seen"]] == [0, 0, 1]

    def test_ends_everything_when_opencode_stops(self, play):
        played = play(_event("session.execution.started"))

        assert [row[2] for row in played["last"]] == [1]

    def test_ignores_other_folders_and_survives_unknown_sessions(self, play):
        played = play(
            _event("session.execution.started", "foreign"),
            _event("session.execution.started", "broken"),
            _event("session.execution.started"),
        )

        assert [len(rows) for rows in played["seen"]] == [0, 0, 1]
        assert played["added"]["servers"] == ["agenthub"]
        assert "agenthub" in played["added"]["skills"]


def test_the_wheel_would_contain_the_plugin():
    folder = Path(setup.__file__).parent / "hosts" / "opencode_plugin"

    assert {path.name for path in folder.glob("*.js")} == {"index.js", "tui.js", "closing.js"}
