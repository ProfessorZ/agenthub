"""Agents that word their hook events in their own way: Grok Build and Antigravity.

The payloads follow what grok 1.0.121 and agy 1.6.7 really sent.
"""

import io
import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from agenthub import db, hook


@pytest.fixture
def send(db_path: Path, tmp_path: Path, monkeypatch, capsys):
    """Run the hook the way an agent does and return what it printed."""
    folder = tmp_path / "shop"
    folder.mkdir()

    def run(kind: str, **event: object) -> str:
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(folder), **event})))
        assert hook.main([kind, str(db_path)]) == 0
        return capsys.readouterr().out

    return run


def _rows(db_path: Path) -> list[tuple[str, str]]:
    with db.connect(db_path) as conn:
        return [
            (row["agent"], row["state"])
            for row in conn.execute("SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY agent")
        ]


def _grok(name: str, camel: str, session: str = "g1", **extra: object) -> dict[str, object]:
    return {"hook_event_name": name, "hookEventName": camel, "session_id": session, **extra}


def _agy(name: str, conversation: str = "c1", **extra: object) -> dict[str, object]:
    return {
        "hookEventName": name,
        "conversationId": conversation,
        "rootConversationId": "c1",
        "lastUserInput": "a secret plan",
        **extra,
    }


class TestGrok:
    def test_is_recognised_when_it_runs_the_plugin_of_claude_code(self, send, db_path):
        # Grok also loads the plugins installed in Claude Code.
        send("claude", **_grok("SessionStart", "session_start", source="new"))

        assert _rows(db_path) == [("grok@shop", "idle")]

    def test_a_helper_is_not_a_session_of_its_own(self, send, db_path):
        send("grok", **_grok("SessionStart", "session_start", source="new"))

        send("grok", **_grok("UserPromptSubmit", "x", session="g2", subagentType="explore"))

        assert _rows(db_path) == [("grok@shop", "idle")]

    @pytest.mark.parametrize("reason", ["user_interrupt", "permission_rejected"])
    def test_an_interrupted_turn_is_over(self, send, db_path, reason):
        send("grok", **_grok("UserPromptSubmit", "user_prompt_submit"))

        send("grok", **_grok("StopCancelled", "stop_cancelled", reason=reason))

        assert _rows(db_path) == [("grok@shop", "idle")]

    def test_a_start_that_is_overtaken_by_the_first_prompt_does_not_look_idle(self, send, db_path):
        # Grok runs both hooks side by side, and either may finish first.
        send("grok", **_grok("UserPromptSubmit", "user_prompt_submit"))

        send("grok", **_grok("SessionStart", "session_start", source="new"))

        assert _rows(db_path) == [("grok@shop", "working")]


class TestAntigravity:
    def test_the_first_prompt_opens_the_session_and_tells_the_model_its_name(self, send, db_path):
        # Act
        printed = json.loads(send("antigravity", **_agy("PreInvocation")))

        # Assert
        message = printed["injectSteps"][0]["systemMessage"]["systemMessage"]
        assert "`antigravity@shop`" in message
        assert _rows(db_path) == [("antigravity@shop", "working")]

    def test_the_name_is_told_once(self, send):
        send("antigravity", **_agy("PreInvocation"))

        assert json.loads(send("antigravity", **_agy("PreInvocation"))) == {}

    def test_a_conversation_that_lost_its_name_learns_the_new_one(self, send, db_path, monkeypatch):
        # Arrange: c1 fell silent for hours and another conversation took over
        send("antigravity", **_agy("PreInvocation"))
        send("antigravity", **_agy("Stop"))
        with db.connect(db_path) as conn:
            long_ago = db.to_iso(db.utc_now() - timedelta(hours=3))
            conn.execute("UPDATE sessions SET last_event_at = ?", (long_ago,))
        send("antigravity", **_agy("PreInvocation", "c2", rootConversationId="c2"))

        # Act
        printed = send("antigravity", **_agy("PreInvocation"))

        # Assert
        assert "`antigravity@shop-2`" in printed

    @pytest.mark.parametrize("reason", ["NO_TOOL_CALL", "USER_CANCELED", "ERROR"])
    def test_a_turn_ends(self, send, db_path, reason):
        send("antigravity", **_agy("PreInvocation"))

        send("antigravity", **_agy("Stop", terminationReason=reason))

        assert _rows(db_path) == [("antigravity@shop", "idle")]

    def test_a_question_needs_you_until_the_agent_goes_on(self, send, db_path):
        # Arrange
        send("antigravity", **_agy("PreInvocation"))

        # Act
        asked = send("antigravity", **_agy("PreToolUse", toolCall={"name": "ask_question"}))
        waiting = _rows(db_path)
        send("antigravity", **_agy("PreInvocation"))

        # Assert: "allow" means "on to the usual checks"; older versions took
        # an answer without a decision for a no
        assert json.loads(asked) == {"decision": "allow"}
        assert waiting == [("antigravity@shop", "needs_you")]
        assert _rows(db_path) == [("antigravity@shop", "working")]

    def test_a_helper_counts_for_the_session_it_works_for(self, send, db_path):
        send("antigravity", **_agy("PreInvocation"))
        send("antigravity", **_agy("PreInvocation", "helper"))
        send("antigravity", **_agy("Stop", "helper"))

        assert _rows(db_path) == [("antigravity@shop", "working")]

    def test_uses_the_workspace_when_there_is_no_working_directory(self, send, db_path, tmp_path):
        send("antigravity", **_agy("PreInvocation", cwd="", workspacePaths=[str(tmp_path / "bar")]))

        assert _rows(db_path) == [("antigravity@bar", "working")]

    def test_is_answered_even_without_a_board(self, tmp_path, monkeypatch, capsys):
        # A question must never be refused because the board is missing.
        event = _agy("PreToolUse", toolCall={"name": "ask_question"})
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))

        assert hook.main(["antigravity", str(tmp_path / "none.db")]) == 0
        assert json.loads(capsys.readouterr().out) == {"decision": "allow"}

    def test_stores_nothing_that_was_said(self, send, db_path):
        send("antigravity", **_agy("PreInvocation"))

        with sqlite3.connect(db_path) as conn:
            assert "secret" not in "\n".join(conn.iterdump())
