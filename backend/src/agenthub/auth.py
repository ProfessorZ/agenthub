"""Shared-secret authentication for the API and the MCP endpoint."""

import json
import secrets

from starlette.types import ASGIApp, Receive, Scope, Send

_PUBLIC_PATHS = frozenset({"/api/health"})
_URL_KEY_PREFIX = "/k/"


def _is_protected(path: str) -> bool:
    if path in _PUBLIC_PATHS:
        return False
    return path == "/mcp" or path.startswith(("/mcp/", "/api/"))


def _bearer_token(scope: Scope) -> str:
    for name, value in scope["headers"]:
        if name == b"authorization":
            scheme, _, credential = value.decode("latin-1").partition(" ")
            return credential.strip() if scheme.lower() == "bearer" else ""
    return ""


def _matches(candidate: str, token: str) -> bool:
    # Constant-time comparison: response timing must not leak the token.
    return secrets.compare_digest(candidate.encode(), token.encode())


async def _reject(send: Send) -> None:
    body = json.dumps({"detail": "Missing or invalid access token."}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"www-authenticate", b"Bearer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def require_token(app: ASGIApp, *, token: str, url_key_auth: bool = False) -> ASGIApp:
    """Wrap an ASGI app so that the API and MCP paths need the access token.

    The token is normally sent as ``Authorization: Bearer``. Some clients, such
    as ChatGPT connectors, cannot send custom headers; for those the token may
    instead be part of the URL (``/k/<token>/mcp``) when `url_key_auth` is on.
    That mode is opt-in because URLs end up in proxy logs and browser history.

    Args:
        app: The application to protect.
        token: The shared secret.
        url_key_auth: Whether to accept the token as a path segment.

    Returns:
        The wrapped application.
    """

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return

        path: str = scope["path"]
        if url_key_auth and path.startswith(_URL_KEY_PREFIX):
            key, _, rest = path[len(_URL_KEY_PREFIX) :].partition("/")
            if not _matches(key, token):
                await _reject(send)
                return
            rewritten = f"/{rest}"
            await app({**scope, "path": rewritten, "raw_path": rewritten.encode()}, receive, send)
            return

        if _is_protected(path) and not _matches(_bearer_token(scope), token):
            await _reject(send)
            return
        await app(scope, receive, send)

    return middleware
