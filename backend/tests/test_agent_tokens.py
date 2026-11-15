"""Personal agent tokens: a token names its agent, so agents cannot pose as each other."""

import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agenthub import cli, db
from agenthub.app import create_app
from agenthub.config import Settings
from agenthub.errors import InvalidError, NotFoundError
from agenthub.store import agent_tokens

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


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(_settings(tmp_path))) as test_client:
        yield test_client


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _issue(client: TestClient, agent: str) -> str:
    response = client.post("/api/agent-tokens", json={"agent": agent}, headers=OWNER)
    assert response.status_code == 201, response.text
    token: str = response.json()["token"]
    return token


def _call(
    client: TestClient,
    name: str,
    arguments: dict[str, object],
    headers: dict[str, str],
    path: str = "/mcp",
) -> dict:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    response = client.post(path, json=body, headers={**MCP_ACCEPT, **headers})
    assert response.status_code == 200, response.text
    result: dict = response.json()["result"]
    return result


def _error_text(result: dict) -> str:
    assert result.get("isError") is True, result
    text: str = result["content"][0]["text"]
    return text


class TestStore:
    def test_issued_token_resolves_to_its_agent(self, conn: sqlite3.Connection, now: datetime):
        # Act
        token = agent_tokens.issue(conn, "alice", now=now)

        # Assert
        assert agent_tokens.resolve(conn, token) == "alice"

    def test_unknown_token_resolves_to_nobody(self, conn: sqlite3.Connection, now: datetime):
        # Arrange
        agent_tokens.issue(conn, "alice", now=now)

        # Act / Assert
        assert agent_tokens.resolve(conn, "not-a-token") is None
        assert agent_tokens.resolve(conn, "") is None

    def test_only_a_hash_is_stored(self, conn: sqlite3.Connection, now: datetime):
        # Act
        token = agent_tokens.issue(conn, "alice", now=now)

        # Assert: someone who reads the database file cannot use what is in it.
        stored = "\n".join(conn.iterdump())
        assert token not in stored

    def test_issuing_again_replaces_the_old_token(self, conn: sqlite3.Connection, now: datetime):
        # Arrange
        old = agent_tokens.issue(conn, "alice", now=now)

        # Act
        new = agent_tokens.issue(conn, "alice", now=now)

        # Assert
        assert new != old
        assert agent_tokens.resolve(conn, old) is None
        assert agent_tokens.resolve(conn, new) == "alice"

    def test_revoked_token_stops_working(self, conn: sqlite3.Connection, now: datetime):
        # Arrange
        token = agent_tokens.issue(conn, "alice", now=now)

        # Act
        agent_tokens.revoke(conn, "alice")

        # Assert
        assert agent_tokens.resolve(conn, token) is None
        assert agent_tokens.list_tokens(conn) == []

    def test_revoking_an_agent_without_a_token_is_an_error(self, conn: sqlite3.Connection):
        with pytest.raises(NotFoundError):
            agent_tokens.revoke(conn, "nobody")

    def test_listing_names_agents_but_not_secrets(self, conn: sqlite3.Connection, now: datetime):
        # Arrange
        token = agent_tokens.issue(conn, "alice", now=now)

        # Act
        listed = agent_tokens.list_tokens(conn)

        # Assert
        assert [(entry.agent, entry.created_at) for entry in listed] == [("alice", now)]
        assert token not in listed[0].model_dump_json()

    @pytest.mark.parametrize("name", ["", " alice", "a\nb", "x" * 81])
    def test_bad_agent_names_are_refused(self, conn: sqlite3.Connection, now: datetime, name: str):
        with pytest.raises(InvalidError):
            agent_tokens.issue(conn, name, now=now)


class TestIdentityBinding:
    """A personal token decides who the caller is; the `agent` argument cannot."""

    def test_personal_token_reaches_mcp_but_not_the_owner_api(self, client: TestClient):
        # Arrange
        alice = _bearer(_issue(client, "alice"))

        # Act
        mcp = _call(client, "check_in", {"agent": "alice"}, alice)
        api = client.get("/api/projects", headers=alice)

        # Assert
        assert mcp.get("isError") is not True
        assert api.status_code == 403

    def test_personal_token_cannot_act_as_another_agent(self, client: TestClient):
        # Arrange
        alice = _bearer(_issue(client, "alice"))

        # Act
        result = _call(client, "read_inbox", {"agent": "bob"}, alice)

        # Assert: the reply tells the agent which name is its own.
        assert "alice" in _error_text(result)

    def test_shared_token_cannot_act_as_an_agent_with_a_personal_token(self, client: TestClient):
        # Arrange
        _issue(client, "alice")

        # Act
        as_alice = _call(client, "check_in", {"agent": "alice"}, SHARED)
        as_carol = _call(client, "check_in", {"agent": "carol"}, SHARED)

        # Assert: otherwise holding the shared token would undo the binding.
        assert "personal token" in _error_text(as_alice)
        assert as_carol.get("isError") is not True

    def test_owner_token_is_not_bound(self, client: TestClient):
        # Arrange
        _issue(client, "alice")

        # Act: the owner already controls everything alice could do.
        result = _call(client, "check_in", {"agent": "alice"}, OWNER)

        # Assert
        assert result.get("isError") is not True

    def test_binding_does_not_leak_into_the_next_request(self, client: TestClient):
        # Arrange
        alice = _bearer(_issue(client, "alice"))
        _call(client, "check_in", {"agent": "alice"}, alice)

        # Act
        result = _call(client, "check_in", {"agent": "carol"}, SHARED)

        # Assert
        assert result.get("isError") is not True

    def test_revoked_token_is_refused(self, client: TestClient):
        # Arrange
        alice = _bearer(_issue(client, "alice"))

        # Act
        revoked = client.delete("/api/agent-tokens/alice", headers=OWNER)
        response = client.post("/mcp", json={}, headers={**MCP_ACCEPT, **alice})

        # Assert
        assert revoked.status_code == 204
        assert response.status_code == 401

    def test_url_key_accepts_a_personal_token_and_binds_it(self, tmp_path: Path):
        # Arrange
        app = create_app(_settings(tmp_path, url_key_auth=True))

        # Act
        with TestClient(app) as keyed:
            token = _issue(keyed, "alice")
            own = _call(keyed, "check_in", {"agent": "alice"}, {}, path=f"/k/{token}/mcp")
            other = _call(keyed, "check_in", {"agent": "bob"}, {}, path=f"/k/{token}/mcp")

        # Assert
        assert own.get("isError") is not True
        assert "alice" in _error_text(other)


class TestSharedTokenSwitch:
    def test_shared_token_is_refused_when_personal_tokens_are_required(self, tmp_path: Path):
        # Arrange
        app = create_app(_settings(tmp_path, require_agent_tokens=True, url_key_auth=True))

        # Act
        with TestClient(app) as strict:
            token = _issue(strict, "alice")
            shared = strict.post("/mcp", json={}, headers={**MCP_ACCEPT, **SHARED})
            shared_key = strict.post(f"/k/{SHARED_TOKEN}/mcp", json={}, headers=MCP_ACCEPT)
            personal = _call(strict, "check_in", {"agent": "alice"}, _bearer(token))

        # Assert
        assert shared.status_code == 403
        assert "personal token" in shared.json()["detail"]
        assert shared_key.status_code == 403
        assert personal.get("isError") is not True


class TestOwnerApi:
    def test_token_is_shown_once_and_never_listed(self, client: TestClient):
        # Act
        token = _issue(client, "alice")
        listed = client.get("/api/agent-tokens", headers=OWNER)

        # Assert
        assert listed.status_code == 200
        assert [entry["agent"] for entry in listed.json()] == ["alice"]
        assert token not in listed.text

    def test_agents_cannot_manage_tokens(self, client: TestClient):
        # Arrange
        alice = _bearer(_issue(client, "alice"))

        # Act
        issued = client.post("/api/agent-tokens", json={"agent": "bob"}, headers=alice)
        listed = client.get("/api/agent-tokens", headers=SHARED)

        # Assert
        assert issued.status_code == 403
        assert listed.status_code == 403

    @pytest.mark.parametrize("name", ["owner", "Owner", "system"])
    def test_reserved_names_get_no_token(self, client: TestClient, name: str):
        # Act
        response = client.post("/api/agent-tokens", json={"agent": name}, headers=OWNER)

        # Assert
        assert response.status_code == 422

    def test_revoking_an_unknown_agent_is_not_found(self, client: TestClient):
        # Act
        response = client.delete("/api/agent-tokens/nobody", headers=OWNER)

        # Assert
        assert response.status_code == 404


class TestCli:
    @pytest.fixture
    def data_dir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        monkeypatch.setenv("AGENTHUB_DATA_DIR", str(tmp_path))
        for name in ("AGENTHUB_TOKEN", "AGENTHUB_AGENT_TOKEN", "AGENTHUB_OWNER"):
            monkeypatch.delenv(name, raising=False)
        return tmp_path

    def _resolve(self, data_dir: Path, token: str) -> str | None:
        with db.connect(data_dir / "board.db") as conn:
            return agent_tokens.resolve(conn, token)

    def test_issue_prints_a_working_token(self, data_dir: Path, capsys: pytest.CaptureFixture[str]):
        # Act
        exit_code = cli.main(["agent-token", "issue", "alice"])

        # Assert
        assert exit_code == 0
        assert self._resolve(data_dir, capsys.readouterr().out.strip()) == "alice"

    def test_list_shows_agents_without_secrets(
        self, data_dir: Path, capsys: pytest.CaptureFixture[str]
    ):
        # Arrange
        cli.main(["agent-token", "issue", "alice"])
        token = capsys.readouterr().out.strip()

        # Act
        exit_code = cli.main(["agent-token", "list"])

        # Assert
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "alice" in out
        assert token not in out

    def test_revoke_disables_the_token(self, data_dir: Path, capsys: pytest.CaptureFixture[str]):
        # Arrange
        cli.main(["agent-token", "issue", "alice"])
        token = capsys.readouterr().out.strip()

        # Act
        exit_code = cli.main(["agent-token", "revoke", "alice"])

        # Assert
        assert exit_code == 0
        assert self._resolve(data_dir, token) is None

    def test_revoking_an_unknown_agent_fails_with_a_message(
        self, data_dir: Path, capsys: pytest.CaptureFixture[str]
    ):
        # Act
        exit_code = cli.main(["agent-token", "revoke", "nobody"])

        # Assert
        assert exit_code == 1
        assert "nobody" in capsys.readouterr().err

    def test_reserved_name_is_refused(self, data_dir: Path, capsys: pytest.CaptureFixture[str]):
        # Act
        exit_code = cli.main(["agent-token", "issue", "owner"])

        # Assert
        assert exit_code == 1
        assert "reserved" in capsys.readouterr().err
