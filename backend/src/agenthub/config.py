"""Runtime settings, read once from the environment."""

import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

DEFAULT_PORT = 8787
_TOKEN_FILE = "token"


@dataclass(frozen=True)
class Settings:
    """Everything the server needs to know about where and how it runs.

    Attributes:
        data_dir: Directory holding the database and the access token.
        token: Shared secret every API and MCP client must present.
        host: Interface to listen on.
        port: Port to listen on.
        lease: How long a task claim holds without a heartbeat.
        owner: Name used for the human acting through the web board.
        url_key_auth: Also accept the token as a URL path segment.
        allowed_hosts: Extra hostnames the MCP endpoint answers to.
        ui_dir: Built web board to serve, if present.
    """

    data_dir: Path
    token: str
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    lease: timedelta = timedelta(minutes=30)
    owner: str = "owner"
    url_key_auth: bool = False
    allowed_hosts: tuple[str, ...] = ()
    ui_dir: Path | None = None

    @property
    def db_path(self) -> Path:
        """Location of the board database."""
        return self.data_dir / "board.db"


def _default_data_dir(env: Mapping[str, str]) -> Path:
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "agenthub"


def _default_ui_dir() -> Path:
    # When run from a source checkout the built board sits next to backend/.
    return Path(__file__).resolve().parents[3] / "frontend" / "dist"


def load_or_create_token(data_dir: Path) -> str:
    """Return the stored access token, generating one on first run.

    Args:
        data_dir: Directory holding the token file.

    Returns:
        The access token.
    """
    path = data_dir / _TOKEN_FILE
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    token = secrets.token_urlsafe(32)
    # Created owner-only from the start so the secret is never world-readable.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(f"{token}\n")
    return token


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build settings from ``AGENTHUB_*`` environment variables.

    Args:
        env: Environment to read; defaults to the process environment.

    Returns:
        The resolved settings. The data directory is created if missing.
    """
    source = os.environ if env is None else env
    data_dir = Path(source.get("AGENTHUB_DATA_DIR") or _default_data_dir(source)).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    ui_dir = Path(source.get("AGENTHUB_UI_DIR") or _default_ui_dir())
    hosts = tuple(
        host.strip() for host in source.get("AGENTHUB_ALLOWED_HOSTS", "").split(",") if host.strip()
    )
    return Settings(
        data_dir=data_dir,
        token=source.get("AGENTHUB_TOKEN") or load_or_create_token(data_dir),
        host=source.get("AGENTHUB_HOST", "127.0.0.1"),
        port=int(source.get("AGENTHUB_PORT", DEFAULT_PORT)),
        lease=timedelta(minutes=int(source.get("AGENTHUB_LEASE_MINUTES", "30"))),
        owner=source.get("AGENTHUB_OWNER", "owner"),
        url_key_auth=_flag(source.get("AGENTHUB_URL_KEY_AUTH")),
        allowed_hosts=hosts,
        ui_dir=ui_dir if ui_dir.is_dir() else None,
    )
