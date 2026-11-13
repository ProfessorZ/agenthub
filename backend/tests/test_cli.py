"""The command line: which secret it prints, and what it keeps out of logs."""

from pathlib import Path

import pytest

from agenthub import cli
from agenthub.config import Settings


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values = {
        "data_dir": tmp_path,
        "token": "owner-secret",
        "agent_token": "agent-secret",
        "ui_dir": tmp_path,
        **overrides,
    }
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AGENTHUB_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGENTHUB_TOKEN", raising=False)
    monkeypatch.delenv("AGENTHUB_AGENT_TOKEN", raising=False)
    return tmp_path


class TestTokenCommand:
    def test_prints_the_owner_token_by_default(self, data_dir, capsys):
        # Act
        exit_code = cli.main(["token"])

        # Assert
        assert exit_code == 0
        assert capsys.readouterr().out.strip() == (data_dir / "token").read_text().strip()

    def test_prints_the_agent_token_on_request(self, data_dir, capsys):
        # Act
        cli.main(["token", "--agent"])

        # Assert
        assert capsys.readouterr().out.strip() == (data_dir / "agent-token").read_text().strip()


class TestBanner:
    def test_secrets_stay_out_of_non_interactive_output(self, tmp_path):
        # Service managers and CI capture stderr into logs that others can read.
        banner = cli.banner(_settings(tmp_path), interactive=False)

        assert "owner-secret" not in banner
        assert "agent-secret" not in banner

    def test_interactive_terminal_gets_a_sign_in_link(self, tmp_path):
        banner = cli.banner(_settings(tmp_path), interactive=True)

        assert "#token=owner-secret" in banner
        assert "agent-secret" not in banner

    def test_warns_when_listening_beyond_this_machine(self, tmp_path):
        banner = cli.banner(_settings(tmp_path, host="0.0.0.0"), interactive=False)

        assert "unencrypted" in banner

    def test_no_warning_on_loopback(self, tmp_path):
        banner = cli.banner(_settings(tmp_path), interactive=False)

        assert "unencrypted" not in banner
