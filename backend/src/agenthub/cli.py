"""Command line entry point for Agenthub."""

import argparse
import asyncio
import secrets
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import uvicorn

from agenthub import db
from agenthub.app import create_app
from agenthub.auth import Caller, Role, as_caller
from agenthub.config import Settings, load_settings
from agenthub.connect import CLIENT_IDS, render_snippet
from agenthub.demo import seed_demo
from agenthub.errors import BoardError
from agenthub.mcp_server import build_server
from agenthub.store import agent_tokens, agents
from agenthub.webhooks import Notifier

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agenthub", description="A board for coding agents.")
    commands = parser.add_subparsers(dest="command")

    serve = commands.add_parser("serve", help="Run the board server (default).")
    serve.add_argument("--host", help="Interface to listen on (default 127.0.0.1).")
    serve.add_argument("--port", type=int, help="Port to listen on (default 8787).")

    demo = commands.add_parser(
        "demo", help="Run a temporary board pre-filled with sample projects, tasks and questions."
    )
    demo.add_argument("--host", help="Interface to listen on (default 127.0.0.1).")
    demo.add_argument("--port", type=int, help="Port to listen on (default 8787).")

    mcp_cmd = commands.add_parser(
        "mcp", help="Run the MCP server over stdio against the local board database."
    )
    mcp_cmd.add_argument(
        "--agent",
        help="Pin this stdio session to one agent name (same protection as a personal token).",
    )

    connect = commands.add_parser(
        "connect", help="Print a copy-ready MCP config snippet for a coding agent client."
    )
    connect.add_argument("client", choices=CLIENT_IDS, help="Target MCP client.")
    connect.add_argument("agent", help="Agent name (for example claude-code@laptop).")
    connect.add_argument(
        "--url",
        help="Board base URL or /mcp URL (defaults to http://<host>:<port>).",
    )
    connect.add_argument(
        "--issue-token",
        action="store_true",
        help="Issue a fresh personal agent token and embed it in the snippet.",
    )

    token = commands.add_parser("token", help="Print an access token.")
    token.add_argument(
        "--agent",
        action="store_true",
        help="Print the shared agent token (MCP only) instead of the owner token.",
    )

    personal = commands.add_parser(
        "agent-token", help="Manage personal tokens that tie an agent to its name."
    )
    actions = personal.add_subparsers(dest="action", required=True)
    issue = actions.add_parser(
        "issue", help="Print a new token for an agent, replacing its old one."
    )
    issue.add_argument("agent", help="Agent name the token will act as.")
    revoke = actions.add_parser("revoke", help="Delete an agent's token.")
    revoke.add_argument("agent", help="Agent whose token to delete.")
    actions.add_parser("list", help="List the agents that hold a token.")
    return parser


def _agent_token_command(args: argparse.Namespace, settings: Settings) -> int:
    """Issue, revoke or list personal agent tokens directly in the database.

    This works whether or not the server is running: whoever can run it can
    already read the owner token from the same directory.
    """
    db.make_private(settings.db_path)
    with db.connect(settings.db_path, settings.busy_timeout_ms) as conn:
        db.migrate(conn)
        try:
            with db.transaction(conn):
                if args.action == "issue":
                    agents.check_not_reserved(args.agent, settings.owner)
                    print(agent_tokens.issue(conn, args.agent, now=db.utc_now()))
                elif args.action == "revoke":
                    agent_tokens.revoke(conn, args.agent)
                    print(f"Revoked the token of '{args.agent}'.", file=sys.stderr)
                else:
                    for entry in agent_tokens.list_tokens(conn):
                        print(f"{entry.agent}\tissued {entry.created_at:%Y-%m-%d %H:%M} UTC")
        except BoardError as error:
            print(f"agenthub: {error}", file=sys.stderr)
            return 1
    return 0


def _connect_command(args: argparse.Namespace, settings: Settings) -> int:
    """Print an MCP setup snippet for a client, optionally issuing a token."""
    try:
        agent = agents.clean_id(args.agent)
        agents.check_not_reserved(agent, settings.owner)
        issued_token: str | None = None
        if args.issue_token and args.client != "stdio":
            db.make_private(settings.db_path)
            with db.connect(settings.db_path, settings.busy_timeout_ms) as conn:
                db.migrate(conn)
                with db.transaction(conn):
                    issued_token = agent_tokens.issue(conn, agent, now=db.utc_now())
        base_url = args.url or f"http://{settings.host}:{settings.port}"
        print(render_snippet(args.client, url=base_url, agent=agent, token=issued_token))
    except BoardError as error:
        print(f"agenthub: {error}", file=sys.stderr)
        return 1
    return 0


def _mcp_stdio_command(args: argparse.Namespace, settings: Settings) -> int:
    """Expose the MCP server over stdio against the local board database."""
    pinned: str | None = None
    if args.agent is not None:
        try:
            pinned = agents.clean_id(args.agent)
            agents.check_not_reserved(pinned, settings.owner)
        except BoardError as error:
            print(f"agenthub: {error}", file=sys.stderr)
            return 1

    db.make_private(settings.db_path)
    with db.connect(settings.db_path, settings.busy_timeout_ms) as conn:
        db.migrate(conn)

    caller = Caller(Role.AGENT, pinned) if pinned is not None else Caller(Role.SHARED)
    notifier = Notifier.from_settings(settings)
    server = build_server(settings, notifier=notifier)
    with as_caller(caller):
        asyncio.run(server.run_stdio_async())
    return 0


def _demo_command(args: argparse.Namespace, settings: Settings) -> int:
    """Launch a disposable pre-populated board in a temporary directory."""
    host = getattr(args, "host", None) or settings.host
    port = getattr(args, "port", None) or settings.port
    with tempfile.TemporaryDirectory(prefix="agenthub-demo-") as temp_dir:
        demo_dir = Path(temp_dir)
        demo_dir.chmod(0o700)
        demo_settings = replace(
            settings,
            data_dir=demo_dir,
            token=secrets.token_urlsafe(24),
            agent_token=secrets.token_urlsafe(24),
            host=host,
            port=port,
            webhook_url=None,
        )
        db.make_private(demo_settings.db_path)
        with db.connect(demo_settings.db_path, demo_settings.busy_timeout_ms) as conn:
            db.migrate(conn)
            with db.transaction(conn):
                seed_demo(
                    conn, owner=demo_settings.owner, now=db.utc_now(), lease=demo_settings.lease
                )
        print(
            banner(demo_settings, interactive=sys.stderr.isatty(), demo=True),
            file=sys.stderr,
        )
        uvicorn.run(
            create_app(demo_settings),
            host=host,
            port=port,
            log_level="info",
            access_log=not demo_settings.url_key_auth,
        )
    return 0


def banner(settings: Settings, *, interactive: bool, demo: bool = False) -> str:
    """Describe the running server for whoever started it.

    Args:
        settings: Runtime settings.
        interactive: Whether the output goes to a terminal someone is watching.
        demo: Whether the server is running disposable demo data.

    Returns:
        The start-up message.
    """
    base = f"http://{settings.host}:{settings.port}"
    if settings.ui_dir is None:
        board = "not built (run `pnpm build` in frontend/)"
    elif interactive:
        # The token rides in the URL fragment, which browsers never send to a
        # server. It is only shown on a terminal: redirected output usually
        # ends up in a log file that outlives the session.
        board = f"{base}/#token={settings.token}"
    else:
        board = f"{base}/   (sign in with the token from `agenthub token`)"
    header = (
        "Agenthub demo is running (temporary data; deleted on exit)."
        if demo
        else "Agenthub is running."
    )
    lines = [
        header,
        f"  Board:  {board}",
        f"  MCP:    {base}/mcp   (bearer token from `agenthub agent-token issue <name>`)",
        f"  Data:   {settings.data_dir}",
    ]
    if settings.webhook_url:
        events_list = ", ".join(settings.webhook_events)
        lines.append(f"  Hooks:  enabled ({events_list})")
    if settings.host not in _LOOPBACK_HOSTS:
        lines.append(
            "  Warning: listening beyond this machine over plain HTTP, so tokens travel "
            "unencrypted. Put a TLS-terminating proxy or tunnel in front."
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface.

    Args:
        argv: Arguments without the program name; defaults to the process arguments.

    Returns:
        Process exit code.
    """
    args = _parser().parse_args(argv)
    settings = load_settings()
    if args.command == "token":
        print(settings.agent_token if args.agent else settings.token)
        return 0
    if args.command == "agent-token":
        return _agent_token_command(args, settings)
    if args.command == "connect":
        return _connect_command(args, settings)
    if args.command == "mcp":
        return _mcp_stdio_command(args, settings)
    if args.command == "demo":
        return _demo_command(args, settings)

    host = getattr(args, "host", None) or settings.host
    port = getattr(args, "port", None) or settings.port
    settings = replace(settings, host=host, port=port)
    print(banner(settings, interactive=sys.stderr.isatty()), file=sys.stderr)
    uvicorn.run(
        create_app(settings),
        host=host,
        port=port,
        log_level="info",
        # With URL-key auth the agent token is part of the request path, and
        # the access log would write it to disk on every call.
        access_log=not settings.url_key_auth,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
