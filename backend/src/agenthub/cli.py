"""Command line entry point: ``agenthub serve`` and ``agenthub token``."""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import replace

import uvicorn

from agenthub.app import create_app
from agenthub.config import Settings, load_settings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agenthub", description="A board for coding agents.")
    commands = parser.add_subparsers(dest="command")
    serve = commands.add_parser("serve", help="Run the board server (default).")
    serve.add_argument("--host", help="Interface to listen on (default 127.0.0.1).")
    serve.add_argument("--port", type=int, help="Port to listen on (default 8787).")
    commands.add_parser("token", help="Print the access token.")
    return parser


def _banner(settings: Settings) -> str:
    base = f"http://{settings.host}:{settings.port}"
    # The token rides in the URL fragment, which browsers never send to a
    # server, so it stays out of access logs.
    board = (
        f"{base}/#token={settings.token}"
        if settings.ui_dir is not None
        else "not built (run `pnpm build` in frontend/)"
    )
    return "\n".join(
        [
            "Agenthub is running.",
            f"  Board:    {board}",
            f"  MCP:      {base}/mcp   (Authorization: Bearer <token>)",
            f"  Data:     {settings.data_dir}",
            "  Token:    run `agenthub token`",
        ]
    )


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
        print(settings.token)
        return 0

    host = getattr(args, "host", None) or settings.host
    port = getattr(args, "port", None) or settings.port
    settings = replace(settings, host=host, port=port)
    print(_banner(settings), file=sys.stderr)
    uvicorn.run(create_app(settings), host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
