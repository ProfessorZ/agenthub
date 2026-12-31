"""Tests for webhooks, MCP extensions (tools/prompts/resources), demo seeding and CLI connect."""

import json
import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agenthub import cli, db
from agenthub.app import _expire_leases, create_app
from agenthub.config import Settings, _default_ui_dir
from agenthub.connect import CLIENT_IDS, render_snippet
from agenthub.demo import seed_demo
from agenthub.models import AgentKind, QuestionStatus, TaskStatus
from agenthub.store import agent_tokens, agents, comms, projects, tasks
from agenthub.webhooks import Notifier, sign_payload, validate_webhook_url

OWNER_TOKEN = "owner-secret"
SHARED_TOKEN = "agent-secret"
OWNER = {"Authorization": f"Bearer {OWNER_TOKEN}"}
SHARED = {"Authorization": f"Bearer {SHARED_TOKEN}"}
MCP_ACCEPT = {"Accept": "application/json, text/event-stream"}


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values = {
        "data_dir": tmp_path,
        "token": OWNER_TOKEN,
        "agent_token": SHARED_TOKEN,
        "allowed_hosts": ("testserver",),
        **overrides,
    }
    return Settings(**values)  # type: ignore[arg-type]


def _rpc(
    client: TestClient,
    method: str,
    params: dict[str, object],
    headers: dict[str, str],
) -> dict:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = client.post("/mcp", json=body, headers={**MCP_ACCEPT, **headers})
    assert response.status_code == 200, response.text
    payload: dict = response.json()
    assert "result" in payload, payload
    result: dict = payload["result"]
    return result


def _call(
    client: TestClient,
    name: str,
    arguments: dict[str, object],
    headers: dict[str, str],
) -> dict:
    return _rpc(client, "tools/call", {"name": name, "arguments": arguments}, headers)


def _issue(client: TestClient, agent: str) -> str:
    response = client.post("/api/agent-tokens", json={"agent": agent}, headers=OWNER)
    assert response.status_code == 201, response.text
    token: str = response.json()["token"]
    return token


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class TestWebhooks:
    def test_rejects_non_http_webhook_url(self):
        with pytest.raises(ValueError, match="http:// or https://"):
            validate_webhook_url("file:///etc/passwd")

    def test_delivers_signed_slack_and_discord_compatible_payload(self, tmp_path: Path):
        # Arrange
        sent: list[tuple[str, bytes, dict[str, str], float]] = []
        notifier = Notifier(
            "https://hooks.example.test/agenthub",
            events=("question.asked", "task.completed"),
            secret="whsec-123",
            sender=lambda url, body, headers, timeout: sent.append((url, body, headers, timeout)),
            background=False,
        )
        with TestClient(create_app(_settings(tmp_path), notifier=notifier)) as client:
            client.post("/api/projects", json={"name": "Payments"}, headers=OWNER)
            tok = _issue(client, "claude@laptop")

            # Act
            res = _call(
                client,
                "ask_human",
                {
                    "project_id": "payments",
                    "question": "Approve schema migration?",
                    "kind": "approval",
                },
                _bearer(tok),
            )
            assert not res.get("isError"), res

        # Assert
        assert len(sent) == 1
        url, raw_body, headers, _ = sent[0]
        assert url == "https://hooks.example.test/agenthub"
        assert headers["X-Agenthub-Event"] == "question.asked"
        assert headers["X-Agenthub-Signature"] == sign_payload(raw_body, "whsec-123")
        payload = json.loads(raw_body)
        assert payload["event"] == "question.asked"
        assert payload["actor"] == "claude@laptop"
        assert payload["project_id"] == "payments"
        assert "Approve schema migration?" in payload["text"]
        assert payload["content"] == payload["text"]

    def test_respects_event_filter_and_swallows_delivery_failures(self):
        # Arrange
        calls: list[str] = []

        def flaky(url: str, body: bytes, headers: dict[str, str], timeout: float) -> None:
            calls.append(headers["X-Agenthub-Event"])
            raise OSError("network down")

        notifier = Notifier(
            "https://hooks.example.test/agenthub",
            events=("lease.expired",),
            sender=flaky,
            background=False,
        )

        # Act / Assert: unsubscribed event skipped, failing subscribed event never raises.
        assert notifier.emit("task.completed", summary="done", actor="alice") is False
        assert notifier.leases_expired([7, 8]) is True
        assert calls == ["lease.expired"]

    def test_lease_sweeper_emits_webhook_on_expiry(self, tmp_path: Path, now: datetime):
        # Arrange
        events_seen: list[dict] = []
        notifier = Notifier(
            "https://hooks.example.test/agenthub",
            events=("lease.expired",),
            sender=lambda _u, body, _h, _t: events_seen.append(json.loads(body)),
            background=False,
        )
        settings = _settings(tmp_path)
        db.make_private(settings.db_path)
        with db.connect(settings.db_path) as conn:
            db.migrate(conn)
            with db.transaction(conn):
                project = projects.create_project(
                    conn, name="Demo", description="", actor="owner", now=now
                )
                task = tasks.create_task(
                    conn,
                    project_id=project.id,
                    title="Long job",
                    description="",
                    actor="owner",
                    now=now,
                )
                tasks.claim_task(
                    conn,
                    agent="claude@laptop",
                    now=now - timedelta(hours=2),
                    lease=timedelta(minutes=5),
                    task_id=task.id,
                )

        # Act
        _expire_leases(settings, notifier)

        # Assert
        assert len(events_seen) == 1
        assert events_seen[0]["event"] == "lease.expired"
        assert events_seen[0]["data"]["task_ids"] == [task.id]


class TestMcpExtensions:
    @pytest.fixture
    def client(self, tmp_path: Path) -> Iterator[TestClient]:
        with TestClient(create_app(_settings(tmp_path))) as test_client:
            yield test_client

    def test_personal_token_infers_agent_when_omitted(self, client: TestClient):
        # Arrange
        client.post("/api/projects", json={"name": "API"}, headers=OWNER)
        token = _issue(client, "cursor@laptop")

        # Act: omit `agent` completely on check_in, create_task, and claim_task
        checkin = _call(client, "check_in", {"kind": AgentKind.CURSOR}, _bearer(token))
        created = _call(
            client, "create_task", {"project_id": "api", "title": "Fix retry"}, _bearer(token)
        )
        claimed = _call(client, "claim_task", {"project_id": "api"}, _bearer(token))

        # Assert
        assert not checkin.get("isError"), checkin
        assert checkin["structuredContent"]["agent"]["id"] == "cursor@laptop"
        assert checkin["structuredContent"]["agent"]["kind"] == "cursor"
        assert created["structuredContent"]["created_by"] == "cursor@laptop"
        assert claimed["structuredContent"]["task"]["claimed_by"] == "cursor@laptop"

    def test_shared_token_still_requires_agent_name(self, client: TestClient):
        # Act
        res = _call(client, "check_in", {}, SHARED)

        # Assert
        assert res.get("isError") is True
        assert "agent" in res["content"][0]["text"].lower()

    def test_update_note_allows_author_and_blocks_other_agents(self, client: TestClient):
        # Arrange
        client.post("/api/projects", json={"name": "API"}, headers=OWNER)
        alice = _bearer(_issue(client, "alice@laptop"))
        bob = _bearer(_issue(client, "bob@laptop"))
        created = _call(
            client,
            "add_note",
            {"project_id": "api", "title": "Auth flow", "body": "Initial notes"},
            alice,
        )
        note_id = created["structuredContent"]["id"]

        # Act
        updated = _call(client, "update_note", {"note_id": note_id, "body": "Updated notes"}, alice)
        denied = _call(client, "update_note", {"note_id": note_id, "body": "Tampered"}, bob)

        # Assert
        assert not updated.get("isError"), updated
        assert updated["structuredContent"]["body"] == "Updated notes"
        assert denied.get("isError") is True
        assert "only edit notes you authored" in denied["content"][0]["text"].lower()

    def test_withdraw_question_unblocks_parked_task_and_enforces_ownership(
        self, client: TestClient
    ):
        # Arrange
        client.post("/api/projects", json={"name": "API"}, headers=OWNER)
        alice = _bearer(_issue(client, "alice@laptop"))
        bob = _bearer(_issue(client, "bob@laptop"))
        task_id = _call(client, "create_task", {"project_id": "api", "title": "Deploy"}, alice)[
            "structuredContent"
        ]["id"]
        _call(client, "claim_task", {"task_id": task_id}, alice)
        question_id = _call(
            client,
            "ask_human",
            {
                "project_id": "api",
                "task_id": task_id,
                "question": "Use blue/green?",
                "blocking": True,
            },
            alice,
        )["structuredContent"]["id"]

        # Act
        denied = _call(client, "withdraw_question", {"question_id": question_id}, bob)
        withdrawn = _call(client, "withdraw_question", {"question_id": question_id}, alice)
        detail = _call(client, "get_task", {"task_id": task_id}, alice)["structuredContent"]

        # Assert
        assert denied.get("isError") is True
        assert withdrawn["structuredContent"]["status"] == QuestionStatus.WITHDRAWN
        assert detail["task"]["status"] == TaskStatus.QUEUED
        assert detail["task"]["assignee"] == "alice@laptop"

    def test_search_board_matches_tasks_notes_and_messages_and_escapes_wildcards(
        self, client: TestClient
    ):
        # Arrange
        client.post("/api/projects", json={"name": "API"}, headers=OWNER)
        alice = _bearer(_issue(client, "alice@laptop"))
        _call(
            client,
            "create_task",
            {"project_id": "api", "title": "Add 100% test coverage for stripe_webhook"},
            alice,
        )
        _call(
            client,
            "add_note",
            {"project_id": "api", "title": "Webhook policy", "body": "Verify stripe_webhook HMAC"},
            alice,
        )
        _call(
            client,
            "send_message",
            {"project_id": "api", "body": "Checking stripe_webhook retry headers"},
            alice,
        )

        # Act
        mcp_res = _call(client, "search_board", {"query": "stripe_webhook"}, alice)[
            "structuredContent"
        ]
        wildcard = _call(client, "search_board", {"query": "100%"}, alice)["structuredContent"]
        api_res = client.get("/api/search", params={"q": "stripe_webhook"}, headers=OWNER)

        # Assert
        assert len(mcp_res["tasks"]) == 1
        assert len(mcp_res["notes"]) == 1
        assert len(mcp_res["messages"]) == 1
        assert len(wildcard["tasks"]) == 1
        assert api_res.status_code == 200
        assert len(api_res.json()["tasks"]) == 1

    def test_exposes_mcp_prompts_and_resources(self, client: TestClient):
        # Arrange
        client.post("/api/projects", json={"name": "Payments"}, headers=OWNER)

        # Act
        prompts = _rpc(client, "prompts/list", {}, SHARED)["prompts"]
        prompt = _rpc(
            client,
            "prompts/get",
            {
                "name": "plan-project",
                "arguments": {"project_id": "payments", "goal": "Add refunds"},
            },
            SHARED,
        )
        resources = _rpc(client, "resources/list", {}, SHARED)["resources"]
        projects_doc = _rpc(client, "resources/read", {"uri": "agenthub://projects"}, SHARED)
        overview_doc = _rpc(
            client, "resources/read", {"uri": "agenthub://projects/payments/overview"}, SHARED
        )

        # Assert
        prompt_names = {entry["name"] for entry in prompts}
        assert {
            "start-session",
            "plan-project",
            "review-completed",
            "board-standup",
        } <= prompt_names
        assert "Add refunds" in prompt["messages"][0]["content"]["text"]
        assert any(r["uri"] == "agenthub://projects" for r in resources)
        assert json.loads(projects_doc["contents"][0]["text"])[0]["id"] == "payments"
        assert json.loads(overview_doc["contents"][0]["text"])["project"]["id"] == "payments"


class TestDemoAndConnect:
    def test_seed_demo_populates_all_lanes_and_needs_you(
        self, conn: sqlite3.Connection, now: datetime
    ):
        # Act
        with db.transaction(conn):
            seed_demo(conn, owner="owner", now=now, lease=timedelta(minutes=30))

        # Assert
        project_list = projects.list_projects(conn)
        assert {p.id for p in project_list} == {"payments-api", "web-dashboard"}
        all_tasks = tasks.list_tasks(conn, statuses=list(TaskStatus))
        statuses = {t.status for t in all_tasks}
        assert {
            TaskStatus.QUEUED,
            TaskStatus.IN_PROGRESS,
            TaskStatus.BLOCKED,
            TaskStatus.DONE,
        } <= statuses
        assert any(t.depends_on for t in all_tasks)
        open_questions = comms.list_questions(conn, status=QuestionStatus.OPEN)
        assert len(open_questions) == 2

    def test_seed_demo_registers_the_owner_as_a_person(
        self, conn: sqlite3.Connection, now: datetime
    ):
        # Act
        with db.transaction(conn):
            seed_demo(conn, owner="sam", now=now, lease=timedelta(minutes=30))

        # Assert: the board lists every other kind as a coding agent.
        kinds = {agent.id: agent.kind for agent in agents.list_agents(conn, now=now)}
        assert kinds["sam"] is AgentKind.HUMAN

    def test_connect_renders_every_client_and_issues_token(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        # Arrange
        monkeypatch.setenv("AGENTHUB_DATA_DIR", str(tmp_path))
        for client_id in CLIENT_IDS:
            snippet = render_snippet(
                client_id, url="http://127.0.0.1:8787", agent="cursor@laptop", token="tok-xyz"
            )
            assert "agenthub" in snippet.lower()

        # Act
        code = cli.main(["connect", "cursor", "cursor@laptop", "--issue-token"])
        out = capsys.readouterr().out

        # Assert
        assert code == 0
        parsed = json.loads(out)
        bearer = parsed["mcpServers"]["agenthub"]["headers"]["Authorization"]
        assert bearer.startswith("Bearer ")
        issued_secret = bearer.removeprefix("Bearer ")
        with db.connect(tmp_path / "board.db") as conn:
            assert agent_tokens.resolve(conn, issued_secret) == "cursor@laptop"

    def test_connect_t3code_prints_the_values_for_its_add_server_form(self):
        # Act
        snippet = render_snippet(
            "t3code", url="http://127.0.0.1:8787", agent="t3code@laptop", token="tok-xyz"
        )

        # Assert: every form field is there, plus where to find the form
        assert "Settings → Tools → Add server" in snippet
        assert "choose URL" in snippet
        fields = dict(
            line.split(":", 1) for line in snippet.splitlines() if not line.startswith("#")
        )
        assert {name: value.strip() for name, value in fields.items()} == {
            "Name": "agenthub",
            "URL": "http://127.0.0.1:8787/mcp",
            "Header": "Authorization",
            "Value": "Bearer tok-xyz",
        }

    def test_connect_t3code_warns_that_its_agents_share_one_name(self):
        # Act
        snippet = render_snippet("t3code", url="http://127.0.0.1:8787", agent="t3code@laptop")

        # Assert
        assert "share the board name 't3code@laptop'" in snippet

    def test_connect_refuses_reserved_owner_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        monkeypatch.setenv("AGENTHUB_DATA_DIR", str(tmp_path))
        assert cli.main(["connect", "claude-code", "owner"]) == 1
        assert "reserved" in capsys.readouterr().err.lower()

    def test_default_ui_dir_falls_back_to_bundled_package_ui(self, monkeypatch: pytest.MonkeyPatch):
        # Simulate an installed wheel where parents[3]/frontend/dist does not exist.
        real_is_dir = Path.is_dir

        def fake_is_dir(path: Path) -> bool:
            if path.name == "dist" and path.parent.name == "frontend":
                return False
            return real_is_dir(path)

        monkeypatch.setattr(Path, "is_dir", fake_is_dir)
        assert _default_ui_dir().name == "_ui"
