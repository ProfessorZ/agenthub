"""Assembles the web application: REST API, MCP endpoint, auth and the board UI."""

import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agenthub import db
from agenthub.api import router
from agenthub.auth import AgentResolver, require_token, validate_tokens
from agenthub.config import Settings
from agenthub.errors import BoardError, ConflictError, InvalidError, NotFoundError
from agenthub.mcp_server import build_server
from agenthub.store import agent_tokens, tasks
from agenthub.webhooks import Notifier

logger = logging.getLogger("agenthub")

# How often abandoned claims are swept back into the queue. Claiming also
# sweeps, so this only bounds how stale the web board can look.
SWEEP_SECONDS = 30
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
# Vite names bundles after their content, so a bundle never changes in place;
# the page that names them must be revalidated or it outlives its bundles.
_IMMUTABLE = (b"cache-control", b"public, max-age=31536000, immutable")
_REVALIDATE = (b"cache-control", b"no-cache")
_STATUS_BY_ERROR: dict[type[BoardError], int] = {
    NotFoundError: 404,
    ConflictError: 409,
    InvalidError: 422,
}


def _transport_security(settings: Settings) -> TransportSecuritySettings:
    """Limit which Host headers the MCP endpoint answers to.

    This blocks DNS-rebinding attacks from web pages against the local server.
    Hostnames of a tunnel or reverse proxy must be allowed explicitly.
    """
    hosts = [*_LOCAL_HOSTS, *settings.allowed_hosts]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[pattern for host in hosts for pattern in (host, f"{host}:*")],
        allowed_origins=[
            f"{scheme}://{pattern}"
            for host in hosts
            for pattern in (host, f"{host}:*")
            for scheme in ("http", "https")
        ],
    )


def _agent_resolver(settings: Settings) -> AgentResolver:
    def resolve(token: str) -> str | None:
        with db.connect(settings.db_path, settings.busy_timeout_ms) as conn:
            return agent_tokens.resolve(conn, token)

    return resolve


def _expire_leases(settings: Settings, notifier: Notifier | None = None) -> None:
    with (
        db.connect(settings.db_path, settings.busy_timeout_ms) as conn,
        db.transaction(conn),
    ):
        expired = tasks.expire_leases(conn, now=db.utc_now())
    if expired:
        logger.info("Requeued tasks with expired leases: %s", expired)
        if notifier is not None:
            notifier.leases_expired(expired)


async def _sweep_forever(settings: Settings, notifier: Notifier) -> None:
    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        try:
            await asyncio.to_thread(_expire_leases, settings, notifier)
        except Exception:
            # A failed sweep must not end the loop; the next pass retries.
            logger.exception("Lease sweep failed")


def _database_error(_: Request, error: Exception) -> JSONResponse:
    if isinstance(error, sqlite3.OperationalError) and db.is_busy(error):
        return JSONResponse(
            status_code=503,
            content={"detail": "The board is busy with another write. Try again in a moment."},
            headers={"Retry-After": "1"},
        )
    logger.exception("Database error", exc_info=error)
    return JSONResponse(status_code=500, content={"detail": "The board hit a database error."})


def _board_error(_: Request, error: Exception) -> JSONResponse:
    status = next((code for kind, code in _STATUS_BY_ERROR.items() if isinstance(error, kind)), 400)
    return JSONResponse(status_code=status, content={"detail": str(error)})


def _board_files(directory: Path) -> ASGIApp:
    """Serve the built board with a cache policy that survives rebuilds.

    Without one, browsers guess how long to keep `index.html`. After an
    upgrade a stale copy points at bundles that no longer exist and the board
    loads blank until a hard refresh.

    Args:
        directory: The built board (Vite's `dist`).

    Returns:
        An ASGI app serving the files with explicit cache headers.
    """
    files = StaticFiles(directory=directory, html=True)

    async def serve(scope: Scope, receive: Receive, send: Send) -> None:
        policy = _IMMUTABLE if str(scope.get("path", "")).startswith("/assets/") else _REVALIDATE

        async def send_with_policy(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), policy]}
            await send(message)

        await files(scope, receive, send_with_policy)

    return serve


def create_app(settings: Settings, *, notifier: Notifier | None = None) -> FastAPI:
    """Build the server application.

    Args:
        settings: Runtime settings.
        notifier: Optional webhook notifier; defaults to ``Notifier.from_settings(settings)``.

    Returns:
        The ASGI application serving ``/api``, ``/mcp`` and the web board.
    """
    # Checked here because Starlette builds middleware lazily: a bad token
    # pair must stop the server from starting, not fail the first request.
    validate_tokens(settings.token, settings.agent_token)
    active_notifier = notifier if notifier is not None else Notifier.from_settings(settings)
    db.make_private(settings.db_path)
    with db.connect(settings.db_path) as conn:
        db.migrate(conn)
        db.save_owner(conn, settings.owner)

    mcp_server = build_server(settings, notifier=active_notifier)
    # Stateless JSON responses keep the endpoint usable behind plain reverse
    # proxies and tunnels: no sticky sessions, no long-lived event streams.
    mcp_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=_transport_security(settings),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        sweeper = asyncio.create_task(_sweep_forever(settings, active_notifier))
        try:
            async with mcp_server.session_manager.run():
                yield
        finally:
            sweeper.cancel()
            with suppress(asyncio.CancelledError):
                await sweeper

    # The interactive API docs would sit outside the token check and describe
    # every endpoint to anyone who can reach the server, so they are off.
    app = FastAPI(
        title="Agenthub",
        version="0.2.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.notifier = active_notifier
    app.add_exception_handler(BoardError, _board_error)
    app.add_exception_handler(sqlite3.OperationalError, _database_error)
    app.include_router(router)
    # The MCP route is added directly instead of mounting the sub-application:
    # a mount would redirect POST /mcp to /mcp/, which MCP clients do not follow.
    app.router.routes.extend(mcp_app.routes)
    if settings.ui_dir is not None:
        app.mount("/", _board_files(settings.ui_dir), name="board")
    app.add_middleware(
        require_token,
        owner_token=settings.token,
        agent_token=settings.agent_token,
        url_key_auth=settings.url_key_auth,
        resolve_agent=_agent_resolver(settings),
        require_agent_tokens=settings.require_agent_tokens,
    )
    return app
