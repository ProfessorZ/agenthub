"""Assembles the web application: REST API, MCP endpoint, auth and the board UI."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings

from agenthub import db
from agenthub.api import router
from agenthub.auth import require_token
from agenthub.config import Settings
from agenthub.errors import BoardError, ConflictError, InvalidError, NotFoundError
from agenthub.mcp_server import build_server
from agenthub.store import tasks

logger = logging.getLogger("agenthub")

# How often abandoned claims are swept back into the queue. Claiming also
# sweeps, so this only bounds how stale the web board can look.
SWEEP_SECONDS = 30
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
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


def _expire_leases(settings: Settings) -> None:
    with db.connect(settings.db_path) as conn, db.transaction(conn):
        expired = tasks.expire_leases(conn, now=db.utc_now())
    if expired:
        logger.info("Requeued tasks with expired leases: %s", expired)


async def _sweep_forever(settings: Settings) -> None:
    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        try:
            await asyncio.to_thread(_expire_leases, settings)
        except Exception:
            # A failed sweep must not end the loop; the next pass retries.
            logger.exception("Lease sweep failed")


def _board_error(_: Request, error: Exception) -> JSONResponse:
    status = next((code for kind, code in _STATUS_BY_ERROR.items() if isinstance(error, kind)), 400)
    return JSONResponse(status_code=status, content={"detail": str(error)})


def create_app(settings: Settings) -> FastAPI:
    """Build the server application.

    Args:
        settings: Runtime settings.

    Returns:
        The ASGI application serving ``/api``, ``/mcp`` and the web board.
    """
    with db.connect(settings.db_path) as conn:
        db.migrate(conn)

    mcp_server = build_server(settings)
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
        sweeper = asyncio.create_task(_sweep_forever(settings))
        try:
            async with mcp_server.session_manager.run():
                yield
        finally:
            sweeper.cancel()
            with suppress(asyncio.CancelledError):
                await sweeper

    app = FastAPI(title="Agenthub", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.add_exception_handler(BoardError, _board_error)
    app.include_router(router)
    # The MCP route is added directly instead of mounting the sub-application:
    # a mount would redirect POST /mcp to /mcp/, which MCP clients do not follow.
    app.router.routes.extend(mcp_app.routes)
    if settings.ui_dir is not None:
        app.mount("/", StaticFiles(directory=settings.ui_dir, html=True), name="board")
    app.add_middleware(require_token, token=settings.token, url_key_auth=settings.url_key_auth)
    return app
