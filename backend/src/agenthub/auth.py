"""Token authentication and response hardening for the whole application.

Two secrets exist on purpose. The *owner* token opens everything, including
the REST API behind the web board. The *agent* token opens only the MCP
endpoint. Agents must not be able to call the owner's API, or they could
answer their own questions and the needs-human gate would mean nothing.
"""

import json
import secrets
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


class _Access(StrEnum):
    """What a path requires before the application may see the request."""

    PUBLIC = "public"
    AGENT = "agent"
    OWNER = "owner"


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
    app: ASGIApp, *, owner_token: str, agent_token: str, url_key_auth: bool = False
) -> ASGIApp:
    """Wrap an ASGI app so that the API and MCP paths need a valid token.

    Tokens are sent as ``Authorization: Bearer``. Some clients, such as
    ChatGPT connectors, cannot send custom headers; for those the *agent*
    token may instead be part of the URL (``/k/<token>/mcp``) when
    `url_key_auth` is on. That mode is opt-in because URLs end up in proxy
    logs, and it never accepts the owner token or reaches the owner's API.

    Args:
        app: The application to protect.
        owner_token: Secret that opens the REST API and the MCP endpoint.
        agent_token: Secret that opens only the MCP endpoint.
        url_key_auth: Whether to accept the agent token as a path segment.

    Returns:
        The wrapped application.

    Raises:
        ValueError: If a token is empty or the two tokens are identical.
    """
    validate_tokens(owner_token, agent_token)

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await app(scope, receive, send)
            return

        path: str = scope["path"]
        if url_key_auth and path.startswith(_URL_KEY_PREFIX):
            key, _, rest = path[len(_URL_KEY_PREFIX) :].partition("/")
            if not _matches(key, agent_token):
                await _refuse(scope, send, 401, "Missing or invalid access token.")
                return
            if f"/{rest}" != _MCP_PATH:
                await _refuse(scope, send, 404, "Not found.")
                return
            rewritten = {**scope, "path": _MCP_PATH, "raw_path": _MCP_PATH.encode()}
            await app(rewritten, receive, _with_headers(send, sensitive=True))
            return

        access = _required_access(path)
        if access is _Access.PUBLIC:
            await app(scope, receive, _with_headers(send, sensitive=path in _PUBLIC_PATHS))
            return

        credential = _bearer_token(scope)
        is_owner = _matches(credential, owner_token)
        is_agent = _matches(credential, agent_token)
        if not (is_owner or is_agent):
            await _refuse(scope, send, 401, "Missing or invalid access token.")
            return
        if access is _Access.OWNER and not is_owner:
            await _refuse(
                scope, send, 403, "The agent token only opens the MCP endpoint, not the board API."
            )
            return
        if scope["type"] == "websocket":
            # Nothing here is served over websockets; do not let one through
            # to a route that was never written with them in mind.
            await _refuse(scope, send, 404, "Not found.")
            return
        await app(scope, receive, _with_headers(send, sensitive=True))

    return middleware
