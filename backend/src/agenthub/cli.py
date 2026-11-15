"""Command line entry point: ``agenthub serve``, ``token`` and ``agent-token``."""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import replace

import uvicorn

from agenthub import db
from agenthub.app import create_app
from agenthub.config import Settings, load_settings
from agenthub.errors import BoardError
from agenthub.store import agent_tokens, agents

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agenthub", description="A board for coding agents.")
    commands = parser.add_subparsers(dest="command")
    serve = commands.add_parser("serve", help="Run the board server (default).")
    serve.add_argument("--host", help="Interface to listen on (default 127.0.0.1).")
    serve.add_argument("--port", type=int, help="Port to listen on (default 8787).")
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


def banner(settings: Settings, *, interactive: bool) -> str:
    """Describe the running server for whoever started it.

    Args:
        settings: Runtime settings.
        interactive: Whether the output goes to a terminal someone is watching.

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
    lines = [
        "Agenthub is running.",
        f"  Board:  {board}",
        f"  MCP:    {base}/mcp   (bearer token from `agenthub agent-token issue <name>`)",
        f"  Data:   {settings.data_dir}",
    ]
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
