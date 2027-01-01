"""Command line entry point for Agenthub."""

import argparse
import asyncio
import os
import secrets
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import uvicorn

from agenthub import db, hook, setup
from agenthub.app import create_app
from agenthub.auth import Caller, Role, as_caller
from agenthub.config import Settings, load_settings
from agenthub.connect import CLIENT_IDS, render_snippet
from agenthub.demo import seed_demo
from agenthub.errors import BoardError
from agenthub.mcp_server import build_server
from agenthub.store import agent_tokens, agents, sessions
from agenthub.webhooks import Notifier

# Agents that start the tools once per session, and where they put its id.
_SESSION_ID_IN = {"grok": "GROK_SESSION_ID"}
# The hook that names the session runs at the same time as the tools start.
SESSION_WAIT_SECONDS = 2.0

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

    setup_cmd = commands.add_parser(
        "setup",
        help="Connect the coding agents on this machine: hooks, board tools and skills.",
    )
    setup_cmd.add_argument(
        "agents",
        nargs="*",
        metavar="agent",
        help=f"Agents to connect: {', '.join(setup.HOSTS)} (default: all that are installed).",
    )
    setup_cmd.add_argument(
        "--remove", action="store_true", help="Disconnect them again. Keeps the board itself."
    )
    setup_cmd.add_argument("--yes", "-y", action="store_true", help="Don't ask for confirmation.")

    mcp_cmd = commands.add_parser(
        "mcp", help="Run the MCP server over stdio against the local board database."
    )
    mcp_cmd.add_argument(
        "--agent",
        help="Pin this stdio session to one agent name (same protection as a personal token).",
    )
    mcp_cmd.add_argument(
        "--session-of",
        choices=sorted(_SESSION_ID_IN),
        help="Act under the name of the agent session that started this (used by `setup`).",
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


def _confirmed(args: argparse.Namespace) -> bool | None:
    """Ask for a go-ahead; None when there is nobody to ask."""
    if args.yes:
        return True
    if not sys.stdin.isatty():
        print("agenthub: nobody to ask here. Run it again with --yes to go ahead.", file=sys.stderr)
        return None
    return input("Continue? [y/N] ").strip().lower() in {"y", "yes"}


def _setup_command(args: argparse.Namespace, settings: Settings) -> int:
    """Connect or disconnect the coding agents on this machine."""
    unknown = [name for name in args.agents if name not in setup.HOSTS]
    if unknown:
        print(
            f"agenthub: unknown agent '{unknown[0]}'. Choose from: {', '.join(setup.HOSTS)}.",
            file=sys.stderr,
        )
        return 2
    chosen = [setup.HOSTS[name] for name in args.agents or setup.HOSTS]
    return _disconnect(args, settings, chosen) if args.remove else _connect(args, settings, chosen)


def _list(hosts: Sequence[setup.Host]) -> str:
    """Name agents the way a sentence does: "A, B and C"."""
    *others, last = [host.label for host in hosts]
    return f"{', '.join(others)} and {last}" if others else last


def _connect(args: argparse.Namespace, settings: Settings, chosen: Sequence[setup.Host]) -> int:
    hosts = [host for host in chosen if setup.is_installed(host)]
    missing = [host.label for host in chosen if host not in hosts]
    if not hosts or (args.agents and missing):
        print(f"agenthub: not installed here: {', '.join(missing)}.", file=sys.stderr)
        return 1
    try:
        python = setup.lasting_python()
    except BoardError as error:
        print(f"agenthub: {error}", file=sys.stderr)
        return 1
    folder = settings.data_dir.resolve()
    running = setup.running_board(settings)
    if running == "":
        print(
            f"agenthub: the board running on port {settings.port} is an older version that can't"
            " show sessions. Restart it, then run setup again.",
            file=sys.stderr,
        )
        return 1
    if running is not None and running != db.board_id(settings.db_path):
        print(
            f"agenthub: the board running on port {settings.port} keeps its data somewhere else"
            f" than {folder}, so it would never show these agents. Run setup with the same"
            " AGENTHUB_DATA_DIR as that board. If it runs in Docker, start it on a folder of"
            f" this machine first: AGENTHUB_DATA={folder} docker compose up -d --build",
            file=sys.stderr,
        )
        return 1

    print(f"This installs an agenthub plugin in {_list(hosts)}:")
    print("  Hooks   Sessions and subagents show up on the board: folder name, state and the")
    print("          sort of work (editing, running commands), never what is said.")
    print("  Tools   The board's tools, running on this machine without a token.")
    print("  Skills  How to work with the board.")
    print(f"They connect to the board in {folder}.")
    print("Undo it at any time with `agenthub setup --remove`.")
    go_ahead = _confirmed(args)
    if not go_ahead:
        return 2 if go_ahead is None else 1

    failed = False
    advised: set[str] = set()
    try:
        setup.check_python(python)
    except BoardError as error:
        print(f"agenthub: {error}", file=sys.stderr)
        return 1
    # The hooks never create anything, so the board has to exist beforehand.
    db.make_private(settings.db_path)
    with db.connect(settings.db_path, settings.busy_timeout_ms) as conn:
        db.migrate(conn)
    for host in hosts:
        try:
            setup.connect(host, settings, python=python)
        except BoardError as error:
            print(f"\nagenthub: {host.label} is not connected. {error}", file=sys.stderr)
            failed = True
            continue
        print(f"\n{host.label} is connected. {host.next_step}")
        for command in setup.entries_made_by_hand(host):
            if command in advised:
                continue
            advised.add(command)
            print("It also has an agenthub entry made by hand. Remove that one with:")
            print(f"  {command}")
    return 1 if failed else 0


def _disconnect(args: argparse.Namespace, settings: Settings, chosen: Sequence[setup.Host]) -> int:
    hosts = [host for host in chosen if setup.is_connected(host, settings)]
    if not hosts:
        print("Nothing to remove.")
        return 0
    print(f"This removes the agenthub plugin from {_list(hosts)}.")
    print("The board and everything on it stay.")
    go_ahead = _confirmed(args)
    if not go_ahead:
        return 2 if go_ahead is None else 1
    failed = False
    for host in hosts:
        try:
            setup.disconnect(host, settings)
            print(f"{host.label} is disconnected.")
        except BoardError as error:
            print(f"agenthub: {host.label}: {error}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


def _name_of_session(settings: Settings, kind: str) -> str | None:
    """Find the board name of the agent session that started this process."""
    session_id = os.environ.get(_SESSION_ID_IN[kind])
    if not session_id:
        return None
    give_up = time.monotonic() + SESSION_WAIT_SECONDS
    while True:
        with db.connect(settings.db_path, settings.busy_timeout_ms) as conn:
            name = sessions.name_of(conn, kind=kind, session_id=session_id)
        if name is not None or time.monotonic() > give_up:
            return name
        time.sleep(0.05)


def _mcp_stdio_command(args: argparse.Namespace, settings: Settings) -> int:
    """Expose the MCP server over stdio against the local board database."""
    # The server knows best who the owner is, whatever this process was told.
    settings = replace(settings, owner=db.board_owner(settings.db_path) or settings.owner)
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
    greeting = ""
    if pinned is None and args.session_of is not None:
        name = _name_of_session(settings, args.session_of)
        # Only a default: the session's subagents use the same server, under
        # their own names.
        caller = Caller(Role.SHARED, name)
        if name is not None:
            # Grok's hook cannot tell the model anything when a session starts.
            with db.connect(settings.db_path, settings.busy_timeout_ms) as conn:
                greeting = hook.briefing(conn, name)
    notifier = Notifier.from_settings(settings)
    server = build_server(settings, notifier=notifier, greeting=greeting)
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
    if args.command == "setup":
        return _setup_command(args, settings)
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
