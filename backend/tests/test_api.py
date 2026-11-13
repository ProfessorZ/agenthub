"""The HTTP surface: token auth, the REST API used by the board, and the MCP endpoint."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agenthub.app import create_app
from agenthub.config import Settings

TOKEN = "test-token"
AGENT_TOKEN = "agent-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MCP_HEADERS = {**AUTH, "Accept": "application/json, text/event-stream"}


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    # TestClient sends "Host: testserver", which the MCP endpoint only accepts
    # when that host is explicitly allowed.
    values = {
        "data_dir": tmp_path,
        "token": TOKEN,
        "agent_token": AGENT_TOKEN,
        "allowed_hosts": ("testserver",),
        **overrides,
    }
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(_settings(tmp_path))) as test_client:
        yield test_client


def _project(client: TestClient, name: str = "Demo") -> str:
    response = client.post("/api/projects", json={"name": name}, headers=AUTH)
    assert response.status_code == 201
    return response.json()["id"]


def _task(client: TestClient, project_id: str, **fields: object) -> dict:
    body = {"project_id": project_id, "title": "Do the thing", **fields}
    response = client.post("/api/tasks", json=body, headers=AUTH)
    assert response.status_code == 201
    return response.json()


def _rpc(client: TestClient, method: str, params: dict, path: str = "/mcp", headers=MCP_HEADERS):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return client.post(path, json=body, headers=headers)


class TestAuth:
    def test_health_is_public(self, client):
        # Act
        response = client.get("/api/health")

        # Assert
        assert response.status_code == 200

    def test_api_rejects_missing_token(self, client):
        # Act
        response = client.get("/api/projects")

        # Assert
        assert response.status_code == 401

    def test_api_rejects_wrong_token(self, client):
        # Act
        response = client.get("/api/projects", headers={"Authorization": "Bearer nope"})

        # Assert
        assert response.status_code == 401

    def test_mcp_rejects_missing_token(self, client):
        # Act
        response = _rpc(client, "tools/list", {}, headers={"Accept": MCP_HEADERS["Accept"]})

        # Assert
        assert response.status_code == 401

    def test_url_key_is_refused_unless_enabled(self, client):
        # Act
        response = _rpc(client, "tools/list", {}, path=f"/k/{AGENT_TOKEN}/mcp", headers={})

        # Assert
        assert response.status_code in (401, 404)


class TestRestApi:
    def test_owner_can_queue_a_task_and_see_it_on_the_board(self, client):
        # Arrange
        project_id = _project(client)

        # Act
        created = _task(client, project_id, priority="high")
        listed = client.get("/api/tasks", params={"project_id": project_id}, headers=AUTH).json()

        # Assert
        assert created["status"] == "queued"
        assert created["created_by"] == "owner"
        assert [task["id"] for task in listed] == [created["id"]]

    def test_status_filter_accepts_several_values(self, client):
        # Arrange
        project_id = _project(client)
        _task(client, project_id)

        # Act
        response = client.get("/api/tasks", params={"status": ["done", "cancelled"]}, headers=AUTH)

        # Assert
        assert response.json() == []

    def test_unknown_task_is_404(self, client):
        # Act
        response = client.get("/api/tasks/999", headers=AUTH)

        # Assert
        assert response.status_code == 404
        assert "999" in response.json()["detail"]

    def test_duplicate_project_is_409(self, client):
        # Arrange
        _project(client, "Same")

        # Act
        response = client.post("/api/projects", json={"name": "Same"}, headers=AUTH)

        # Assert
        assert response.status_code == 409

    def test_failed_write_leaves_nothing_behind(self, client):
        # Arrange
        project_id = _project(client)

        # Act: the task row is inserted before the bad dependency is noticed.
        response = client.post(
            "/api/tasks",
            json={"project_id": project_id, "title": "x", "depends_on": [12345]},
            headers=AUTH,
        )
        listed = client.get("/api/tasks", headers=AUTH).json()

        # Assert
        assert response.status_code == 404
        assert listed == []

    def test_owner_answers_a_question_and_the_task_unblocks(self, client):
        # Arrange
        project_id = _project(client)
        task = _task(client, project_id)
        agent = {"X-Agenthub-Actor": "claude-1", **AUTH}
        client.post(f"/api/tasks/{task['id']}/claim", headers=agent)
        question = client.post(
            "/api/questions",
            json={"project_id": project_id, "task_id": task["id"], "body": "Which DB?"},
            headers=agent,
        ).json()

        # Act
        answered = client.post(
            f"/api/questions/{question['id']}/answer", json={"answer": "SQLite"}, headers=AUTH
        )
        detail = client.get(f"/api/tasks/{task['id']}", headers=AUTH).json()

        # Assert
        assert answered.status_code == 200
        assert answered.json()["answered_by"] == "owner"
        assert detail["task"]["status"] == "queued"
        assert detail["task"]["assignee"] == "claude-1"
        assert [q["answer"] for q in detail["questions"]] == ["SQLite"]

    def test_project_overview_bundles_what_a_fresh_session_needs(self, client):
        # Arrange
        project_id = _project(client)
        _task(client, project_id)
        client.post(
            "/api/notes",
            json={"project_id": project_id, "title": "Stack", "body": "Python", "kind": "decision"},
            headers=AUTH,
        )

        # Act
        overview = client.get(f"/api/projects/{project_id}/overview", headers=AUTH).json()

        # Assert
        assert overview["project"]["id"] == project_id
        assert len(overview["tasks"]) == 1
        assert [note["title"] for note in overview["notes"]] == ["Stack"]
        assert overview["recent_events"]


class TestMcpEndpoint:
    def test_lists_the_board_tools(self, client):
        # Act
        response = _rpc(client, "tools/list", {})

        # Assert
        assert response.status_code == 200
        names = {tool["name"] for tool in response.json()["result"]["tools"]}
        assert {"check_in", "claim_task", "complete_task", "ask_human", "send_message"} <= names

    def test_agent_claims_and_completes_a_task_over_mcp(self, client):
        # Arrange
        project_id = _project(client)
        task = _task(client, project_id)

        # Act
        claim = _rpc(
            client, "tools/call", {"name": "claim_task", "arguments": {"agent": "codex-1"}}
        ).json()["result"]
        complete = _rpc(
            client,
            "tools/call",
            {
                "name": "complete_task",
                "arguments": {"agent": "codex-1", "task_id": task["id"], "handoff": "Shipped."},
            },
        ).json()["result"]
        final = client.get(f"/api/tasks/{task['id']}", headers=AUTH).json()["task"]

        # Assert
        assert claim["structuredContent"]["task"]["id"] == task["id"]
        assert complete.get("isError") is not True
        assert final["status"] == "done"
        assert final["claimed_by"] == "codex-1"

    def test_board_rule_violations_come_back_as_tool_errors(self, client):
        # Act
        result = _rpc(
            client,
            "tools/call",
            {
                "name": "complete_task",
                "arguments": {"agent": "codex-1", "task_id": 404, "handoff": "x"},
            },
        ).json()["result"]

        # Assert
        assert result["isError"] is True
        assert "does not exist" in result["content"][0]["text"]

    def test_url_key_reaches_mcp_when_enabled(self, tmp_path):
        # Arrange
        app = create_app(_settings(tmp_path, url_key_auth=True))

        # Act
        with TestClient(app) as keyed_client:
            response = _rpc(
                keyed_client,
                "tools/list",
                {},
                path=f"/k/{AGENT_TOKEN}/mcp",
                headers={"Accept": MCP_HEADERS["Accept"]},
            )

        # Assert
        assert response.status_code == 200


class TestTaskListing:
    def test_board_can_ask_for_the_most_recent_finished_tasks(self, client):
        # Arrange
        project_id = _project(client)
        ids = [_task(client, project_id, title=f"task {n}")["id"] for n in range(3)]
        for task_id in ids:
            client.post(f"/api/tasks/{task_id}/complete", json={"handoff": "done"}, headers=AUTH)

        # Act
        response = client.get(
            "/api/tasks", params={"status": "done", "recent": True, "limit": 2}, headers=AUTH
        )

        # Assert
        assert [task["id"] for task in response.json()] == [ids[2], ids[1]]
