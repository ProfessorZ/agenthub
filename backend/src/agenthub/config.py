"""Runtime settings, read once from the environment."""

import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

DEFAULT_PORT = 8787
DEFAULT_WEBHOOK_EVENTS: tuple[str, ...] = ("question.asked", "task.completed", "lease.expired")
_OWNER_TOKEN_FILE = "token"
_AGENT_TOKEN_FILE = "agent-token"


@dataclass(frozen=True)
class Settings:
    """Everything the server needs to know about where and how it runs.

    Attributes:
        data_dir: Directory holding the database and the access tokens.
        token: Owner secret; opens the REST API, the web board and MCP.
        agent_token: Shared agent secret; opens only the MCP endpoint.
        host: Interface to listen on.
        port: Port to listen on.
        lease: How long a task claim holds without a heartbeat.
        owner: Name used for the human acting through the web board.
        url_key_auth: Also accept agent tokens as a URL path segment.
        require_agent_tokens: Refuse the shared agent token; every agent then
            needs a personal token.
        allowed_hosts: Extra hostnames the MCP endpoint answers to.
        ui_dir: Built web board to serve, if present.
        busy_timeout_ms: How long a request waits for another writer before failing.
        webhook_url: Optional HTTP(S) URL receiving outgoing event notifications.
        webhook_events: Event types forwarded to `webhook_url` (`*` for all).
        webhook_secret: Optional shared secret for HMAC-SHA256 webhook signatures.
    """

    data_dir: Path
    token: str
    agent_token: str
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    lease: timedelta = timedelta(minutes=30)
    owner: str = "owner"
    url_key_auth: bool = False
    require_agent_tokens: bool = False
    allowed_hosts: tuple[str, ...] = ()
    ui_dir: Path | None = None
    busy_timeout_ms: int = 10_000
    webhook_url: str | None = None
    webhook_events: tuple[str, ...] = DEFAULT_WEBHOOK_EVENTS
    webhook_secret: str | None = None

    @property
    def db_path(self) -> Path:
        """Location of the board database."""
        return self.data_dir / "board.db"


def _default_data_dir(env: Mapping[str, str]) -> Path:
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "agenthub"


def _default_ui_dir() -> Path:
    resolved = Path(__file__).resolve()
    # When run from a source checkout the built board sits next to backend/.
    if len(resolved.parents) > 3:
        checkout = resolved.parents[3] / "frontend" / "dist"
        if checkout.is_dir():
            return checkout
    # When installed from a wheel the built board is bundled inside the package.
    return resolved.parent / "_ui"


def load_or_create_token(path: Path) -> str:
    """Return the token stored in a file, generating one on first run.

    Args:
        path: Location of the token file.

    Returns:
        The access token.
    """
    if path.exists():
        # Tighten a file that was created or copied with looser permissions.
        path.chmod(0o600)
        stored = path.read_text(encoding="utf-8").strip()
        if stored:
            return stored
        # Left empty by an interrupted first run. Trusting it would mean an
        # empty token, which matches requests that send no token at all.
        path.unlink()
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
    # Owner-only: the directory holds the tokens and everything on the board.
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    ui_dir = Path(source.get("AGENTHUB_UI_DIR") or _default_ui_dir())
    hosts = tuple(
        host.strip() for host in source.get("AGENTHUB_ALLOWED_HOSTS", "").split(",") if host.strip()
    )
    raw_webhook_url = (source.get("AGENTHUB_WEBHOOK_URL") or "").strip() or None
    raw_webhook_events = source.get("AGENTHUB_WEBHOOK_EVENTS")
    webhook_events = (
        tuple(event.strip() for event in raw_webhook_events.split(",") if event.strip())
        if raw_webhook_events is not None and raw_webhook_events.strip()
        else DEFAULT_WEBHOOK_EVENTS
    )
    webhook_secret = (source.get("AGENTHUB_WEBHOOK_SECRET") or "").strip() or None
    return Settings(
        data_dir=data_dir,
        token=source.get("AGENTHUB_TOKEN") or load_or_create_token(data_dir / _OWNER_TOKEN_FILE),
        agent_token=source.get("AGENTHUB_AGENT_TOKEN")
        or load_or_create_token(data_dir / _AGENT_TOKEN_FILE),
        host=source.get("AGENTHUB_HOST", "127.0.0.1"),
        port=int(source.get("AGENTHUB_PORT", DEFAULT_PORT)),
        lease=timedelta(minutes=int(source.get("AGENTHUB_LEASE_MINUTES", "30"))),
        owner=source.get("AGENTHUB_OWNER", "owner"),
        url_key_auth=_flag(source.get("AGENTHUB_URL_KEY_AUTH")),
        require_agent_tokens=_flag(source.get("AGENTHUB_REQUIRE_AGENT_TOKENS")),
        allowed_hosts=hosts,
        ui_dir=ui_dir if ui_dir.is_dir() else None,
        webhook_url=raw_webhook_url,
        webhook_events=webhook_events,
        webhook_secret=webhook_secret,
    )
