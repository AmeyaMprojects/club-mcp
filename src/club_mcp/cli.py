"""Command line entry point.

    club-mcp                 run the MCP server over stdio (what Claude Desktop / Claude Code launch)
    club-mcp status          check every source from the terminal and print the result
    club-mcp auth-google     sign in to Google once and save a read-only token
    club-mcp seed <target>   load the fake club into real accounts: hubspot, google, notion or all
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys


def _setup_logging(verbose: bool) -> None:
    # stdout carries the MCP protocol, so logs must go to stderr.
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines include full URLs with queries


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="club-mcp", description="Larkspur Robotics Club MCP server")
    parser.add_argument("-q", "--quiet", action="store_true", help="only log warnings and errors")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="run the MCP server over stdio (default)")
    sub.add_parser("status", help="check every source and print the result")
    sub.add_parser("auth-google", help="sign in to Google and save a read-only token")
    seed = sub.add_parser("seed", help="load the fake club into real accounts")
    seed.add_argument("target", choices=["hubspot", "google", "notion", "all"])
    args = parser.parse_args(argv)
    _setup_logging(verbose=not args.quiet)

    from .config import load_settings

    settings = load_settings()
    command = args.command or "serve"

    if command == "serve":
        from .server import create_from_settings

        create_from_settings(settings).run()
    elif command == "status":
        asyncio.run(_status(settings))
    elif command == "auth-google":
        from .seed import auth_google_readonly

        auth_google_readonly(settings)
    elif command == "seed":
        from . import seed as seeding

        targets = ["hubspot", "google", "notion"] if args.target == "all" else [args.target]
        for target in targets:
            getattr(seeding, f"seed_{target}")(settings)


async def _status(settings) -> None:
    from .access import load_identity
    from .config import build_sources, new_http_client
    from .service import ClubService

    async with new_http_client() as client:
        service = ClubService(
            load_identity(settings.user, settings.users_file), timeout=settings.timeout, **build_sources(settings, client)
        )
        print(json.dumps({"modes": settings.modes, "sources": await service.source_status()}, indent=2))


if __name__ == "__main__":
    main()
