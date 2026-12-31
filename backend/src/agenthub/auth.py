"""Token authentication and response hardening for the whole application.

Three kinds of secret exist on purpose. The *owner* token opens everything,
including the REST API behind the web board. Agent tokens open only the MCP
endpoint: agents must not be able to call the owner's API, or they could
answer their own questions and the needs-human gate would mean nothing.
An agent token is either the *shared* one, which says nothing about who is
calling, or a *personal* one, which fixes the caller's agent name.
"""

import asyncio
import json
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_PUBLIC_PATHS = frozenset({"/api/health"})
_URL_KEY_PREFIX = "/k/"
_MCP_PATH = "/mcp"

# The board is a same-origin single-page app: nothing needs to frame it, load
# code from elsewhere, or learn where the owner navigated from. Inline style
# attributes are allowed because the lease bars are sized that way.
_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (
        b"content-security-policy",
        b"default-src 'self'; img-src 'self' data:; style-src 'self'; "
        b"style-src-attr 'unsafe-inline'; object-src 'none'; base-uri 'none'; "
        b"form-action 'self'; frame-ancestors 'none'",
    ),
)
_NO_STORE = (b"cache-control", b"no-store")
_SHARED_REFUSED = (
    "The shared agent token is disabled on this board. Ask the owner for a personal token."
)


class _Access(StrEnum):
    """What a path requires before the application may see the request."""

    PUBLIC = "public"
    AGENT = "agent"
    OWNER = "owner"


class Role(StrEnum):
    """Which kind of secret a caller presented."""

    OWNER = "owner"
    SHARED = "shared"
    AGENT = "agent"


@dataclass(frozen=True)
class Caller:
    """Who is behind the current request, as established by their token.

    Attributes:
        role: Kind of token presented.
        agent: For an agent, the name its personal token is bound to. For a
            shared caller, the name to assume when a call gives none.
    """

    role: Role
    agent: str | None = None


# Without a verified caller the least trusted role applies, so a request that
# somehow bypassed the middleware gains nothing by it.
_UNVERIFIED = Caller(Role.SHARED)
_caller: ContextVar[Caller] = ContextVar("agenthub_caller", default=_UNVERIFIED)

AgentResolver = Callable[[str], str | None]


def current_caller() -> Caller:
    """Return who the request being handled was authenticated as."""
    return _caller.get()


@contextmanager
def as_caller(caller: Caller) -> Iterator[None]:
    """Bind ``caller`` as the active identity for the enclosed block.

    Args:
        caller: Verified caller identity (used by HTTP middleware and stdio MCP).
    """
    marker = _caller.set(caller)
    try:
        yield
    finally:
        _caller.reset(marker)


def _required_access(path: str) -> _Access:
    if path in _PUBLIC_PATHS:
        return _Access.PUBLIC
    if path == _MCP_PATH or path.startswith(f"{_MCP_PATH}/"):
        return _Access.AGENT
    if path == "/api" or path.startswith("/api/"):
        return _Access.OWNER
    return _Access.PUBLIC


def _bearer_token(scope: Scope) -> str:
    for name, value in scope["headers"]:
        if name == b"authorization":
            scheme, _, credential = value.decode("latin-1").partition(" ")
            return credential.strip() if scheme.lower() == "bearer" else ""
    return ""


def _matches(candidate: str, token: str) -> bool:
    # Constant-time comparison: response timing must not leak the token.
    return secrets.compare_digest(candidate.encode(), token.encode())


async def _refuse(scope: Scope, send: Send, status: int, detail: str) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return
    body = json.dumps({"detail": detail}).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
        _NO_STORE,
        *_SECURITY_HEADERS,
    ]
    if status == 401:
        headers.append((b"www-authenticate", b"Bearer"))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _with_headers(send: Send, *, sensitive: bool) -> Send:
    """Add the hardening headers to whatever response the application sends."""
    extra = (*_SECURITY_HEADERS, _NO_STORE) if sensitive else _SECURITY_HEADERS

    async def wrapped(message: Message) -> None:
        if message["type"] == "http.response.start":
            present = {name.lower() for name, _ in message.get("headers", [])}
            additions = [header for header in extra if header[0] not in present]
            message = {**message, "headers": [*message.get("headers", []), *additions]}
        await send(message)

    return wrapped


def validate_tokens(owner_token: str, agent_token: str) -> None:
    """Refuse token pairs that would weaken or disable authentication.

    Args:
        owner_token: Secret for the owner.
        agent_token: Secret for agents.

    Raises:
        ValueError: If a token is empty or the two tokens are identical.
    """
    # An empty token would equal the "no credential sent" case and let
    # everyone in; equal tokens would silently undo the privilege split.
    if not owner_token.strip() or not agent_token.strip():
        raise ValueError("Both the owner token and the agent token must be non-empty.")
    if owner_token == agent_token:
        raise ValueError("The owner token and the agent token must differ.")


def require_token(
    app: ASGIApp,
    *,
    owner_token: str,
    agent_token: str,
    url_key_auth: bool = False,
    resolve_agent: AgentResolver | None = None,
    require_agent_tokens: bool = False,
) -> ASGIApp:
    """Wrap an ASGI app so that the API and MCP paths need a valid token.

    Tokens are sent as ``Authorization: Bearer``. Some clients, such as
    ChatGPT connectors, cannot send custom headers; for those an *agent*
    token may instead be part of the URL (``/k/<token>/mcp``) when
    `url_key_auth` is on. That mode is opt-in because URLs end up in proxy
    logs, and it never accepts the owner token or reaches the owner's API.

    The caller that was recognised is available to the application through
    `current_caller` while the request is handled.

    Args:
        app: The application to protect.
        owner_token: Secret that opens the REST API and the MCP endpoint.
        agent_token: Shared secret that opens only the MCP endpoint.
        url_key_auth: Whether to accept agent tokens as a path segment.
        resolve_agent: Looks up the agent a personal token belongs to. Without
            it only the owner and shared tokens are accepted.
        require_agent_tokens: Refuse the shared token, so that every agent
            must present a personal one.

    Returns:
        The wrapped application.

    Raises:
        ValueError: If a token is empty or the two tokens are identical.
    """
    validate_tokens(owner_token, agent_token)

    async def identify(credential: str, *, allow_owner: bool) -> Caller | None:
        if allow_owner and _matches(credential, owner_token):
            return Caller(Role.OWNER)
        if _matches(credential, agent_token):
            return Caller(Role.SHARED)
        if resolve_agent is None or not credential:
            return None
        # The lookup reads the database, so it runs off the event loop.
        agent = await asyncio.to_thread(resolve_agent, credential)
        return None if agent is None else Caller(Role.AGENT, agent)

    async def run_as(caller: Caller, scope: Scope, receive: Receive, send: Send) -> None:
        marker = _caller.set(caller)
        try:
            await app(scope, receive, _with_headers(send, sensitive=True))
        finally:
            _caller.reset(marker)

    def shared_token_refused(caller: Caller) -> bool:
        return require_agent_tokens and caller.role is Role.SHARED

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await app(scope, receive, send)
            return

        path: str = scope["path"]
        if url_key_auth and path.startswith(_URL_KEY_PREFIX):
            key, _, rest = path[len(_URL_KEY_PREFIX) :].partition("/")
            caller = await identify(key, allow_owner=False)
            if caller is None:
                await _refuse(scope, send, 401, "Missing or invalid access token.")
                return
            if shared_token_refused(caller):
                await _refuse(scope, send, 403, _SHARED_REFUSED)
                return
            if f"/{rest}" != _MCP_PATH:
                await _refuse(scope, send, 404, "Not found.")
                return
            rewritten = {**scope, "path": _MCP_PATH, "raw_path": _MCP_PATH.encode()}
            await run_as(caller, rewritten, receive, send)
            return

        access = _required_access(path)
        if access is _Access.PUBLIC:
            await app(scope, receive, _with_headers(send, sensitive=path in _PUBLIC_PATHS))
            return

        caller = await identify(_bearer_token(scope), allow_owner=True)
        if caller is None:
            await _refuse(scope, send, 401, "Missing or invalid access token.")
            return
        if access is _Access.OWNER and caller.role is not Role.OWNER:
            await _refuse(
                scope, send, 403, "Agent tokens only open the MCP endpoint, not the board API."
            )
            return
        if shared_token_refused(caller):
            await _refuse(scope, send, 403, _SHARED_REFUSED)
            return
        if scope["type"] == "websocket":
            # Nothing here is served over websockets; do not let one through
            # to a route that was never written with them in mind.
            await _refuse(scope, send, 404, "Not found.")
            return
        await run_as(caller, scope, receive, send)

    return middleware
