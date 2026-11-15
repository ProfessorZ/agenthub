"""Personal access tokens that tie a credential to one agent name.

With only the shared agent token, the `agent` argument of a tool call is a
claim nobody can check: any agent could read another's inbox or complete its
tasks. A personal token makes the server, not the caller, decide who is
speaking.
"""

import hashlib
import secrets
import sqlite3
from datetime import datetime

from agenthub.db import from_iso, to_iso
from agenthub.errors import NotFoundError
from agenthub.models import AgentToken
from agenthub.store.agents import clean_id


def _digest(token: str) -> str:
    # A plain hash is enough: the tokens are 256 bits of randomness, so there
    # is nothing to brute-force and no need for a slow password hash.
    return hashlib.sha256(token.encode()).hexdigest()


def issue(conn: sqlite3.Connection, agent: str, *, now: datetime) -> str:
    """Create a personal token for an agent, replacing any earlier one.

    Replacing rather than adding keeps one token per agent, so issuing again
    is also how a leaked token is rotated.

    Args:
        conn: Board database connection.
        agent: Name the token will act as.
        now: Time of issue.

    Returns:
        The token. It is not stored and cannot be shown again.

    Raises:
        InvalidError: If the agent name is not acceptable.
    """
    cleaned = clean_id(agent)
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO agent_tokens (agent, token_hash, created_at) VALUES (?, ?, ?)"
        " ON CONFLICT(agent) DO UPDATE SET token_hash = excluded.token_hash,"
        " created_at = excluded.created_at",
        (cleaned, _digest(token), to_iso(now)),
    )
    return token


def resolve(conn: sqlite3.Connection, token: str) -> str | None:
    """Find the agent a token belongs to.

    Args:
        conn: Board database connection.
        token: Credential presented by a caller.

    Returns:
        The agent name, or None if the token is unknown or revoked.
    """
    if not token:
        return None
    # Looking up by hash is safe against timing attacks in a way a lookup by
    # the token itself would not be: the attacker cannot steer the hash.
    row = conn.execute(
        "SELECT agent FROM agent_tokens WHERE token_hash = ?", (_digest(token),)
    ).fetchone()
    if row is None:
        return None
    agent: str = row["agent"]
    return agent


def has_token(conn: sqlite3.Connection, agent: str) -> bool:
    """Tell whether an agent name is protected by a personal token.

    Args:
        conn: Board database connection.
        agent: Agent name to check.

    Returns:
        True if a personal token exists for exactly this name.
    """
    row = conn.execute("SELECT 1 FROM agent_tokens WHERE agent = ?", (agent,)).fetchone()
    return row is not None


def revoke(conn: sqlite3.Connection, agent: str) -> None:
    """Delete an agent's personal token.

    The name becomes usable with the shared token again, unless the server
    requires personal tokens.

    Args:
        conn: Board database connection.
        agent: Agent whose token to delete.

    Raises:
        NotFoundError: If the agent has no personal token.
    """
    deleted = conn.execute("DELETE FROM agent_tokens WHERE agent = ?", (agent,)).rowcount
    if deleted == 0:
        raise NotFoundError(f"Agent '{agent}' has no personal token.")


def list_tokens(conn: sqlite3.Connection) -> list[AgentToken]:
    """List which agents hold a personal token.

    Args:
        conn: Board database connection.

    Returns:
        One entry per agent, by name. The tokens themselves are not recoverable.
    """
    rows = conn.execute("SELECT agent, created_at FROM agent_tokens ORDER BY agent").fetchall()
    listed: list[AgentToken] = []
    for row in rows:
        created_at = from_iso(row["created_at"])
        assert created_at is not None
        listed.append(AgentToken(agent=row["agent"], created_at=created_at))
    return listed
