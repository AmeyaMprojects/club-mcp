"""Settings from environment variables, and building the sources they describe.

Each source runs in `fixture` mode (fake club from seed/club.json, no account needed) or `live` mode
(real API). CLUB_MCP_MODE sets the default; HUBSPOT_MODE, GOOGLE_MODE and NOTION_MODE override per source,
so you can go live one source at a time.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .clubdata import DEFAULT_SEED_FILE, load_club
from .sources.base import NotConfiguredSource

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCES = ("hubspot", "google", "notion")


@dataclass
class Settings:
    user: str = ""
    users_file: Path = PROJECT_ROOT / "config" / "users.toml"
    modes: dict[str, str] = field(default_factory=lambda: {s: "fixture" for s in SOURCES})
    simulate_down: frozenset[str] = frozenset()
    timeout: float = 8.0
    seed_file: Path = DEFAULT_SEED_FILE
    hubspot_token: str = ""
    notion_token: str = ""
    notion_root_page_id: str = ""
    google_calendar_id: str = "primary"
    google_token_path: Path | None = None


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    default_mode = env.get("CLUB_MCP_MODE", "fixture").lower()
    modes = {s: env.get(f"{s.upper()}_MODE", default_mode).lower() for s in SOURCES}
    for source, mode in modes.items():
        if mode not in ("fixture", "live"):
            raise ValueError(f"{source} mode must be 'fixture' or 'live', got {mode!r}")
    token_path = env.get("GOOGLE_TOKEN_PATH")
    return Settings(
        user=env.get("CLUB_MCP_USER", ""),
        users_file=Path(env.get("CLUB_MCP_USERS_FILE", str(PROJECT_ROOT / "config" / "users.toml"))),
        modes=modes,
        simulate_down=frozenset(
            s.strip().lower() for s in env.get("CLUB_MCP_SIMULATE_DOWN", "").split(",") if s.strip()
        ),
        timeout=float(env.get("CLUB_MCP_TIMEOUT", "8")),
        seed_file=Path(env.get("CLUB_MCP_SEED_FILE", str(DEFAULT_SEED_FILE))),
        hubspot_token=env.get("HUBSPOT_TOKEN", ""),
        notion_token=env.get("NOTION_TOKEN", ""),
        notion_root_page_id=env.get("NOTION_ROOT_PAGE_ID", ""),
        google_calendar_id=env.get("GOOGLE_CALENDAR_ID", "primary"),
        google_token_path=Path(token_path).expanduser() if token_path else None,
    )


def build_sources(settings: Settings, client: httpx.AsyncClient) -> dict[str, Any]:
    """Returns {"crm", "calendar", "gmail", "notion"}. Missing live credentials never stop the server."""
    from .sources import fixtures

    club = None
    if "fixture" in settings.modes.values():
        club = load_club(settings.seed_file)
    down = settings.simulate_down
    out: dict[str, Any] = {}

    if settings.modes["hubspot"] == "fixture":
        out["crm"] = fixtures.FixtureHubSpot(club, down="hubspot" in down)
    elif not settings.hubspot_token:
        out["crm"] = NotConfiguredSource("hubspot", "HUBSPOT_TOKEN")
    else:
        from .sources.hubspot import HubSpotSource

        out["crm"] = HubSpotSource(client, settings.hubspot_token)

    if settings.modes["google"] == "fixture":
        out["calendar"] = fixtures.FixtureCalendar(club, down="calendar" in down or "google" in down)
        out["gmail"] = fixtures.FixtureGmail(club, down="gmail" in down or "google" in down)
    else:
        from .sources.google import DEFAULT_TOKEN_PATH, CalendarSource, GmailSource, GoogleTokenProvider

        tokens = GoogleTokenProvider(settings.google_token_path or DEFAULT_TOKEN_PATH)
        out["calendar"] = CalendarSource(client, tokens, settings.google_calendar_id)
        out["gmail"] = GmailSource(client, tokens)

    if settings.modes["notion"] == "fixture":
        out["notion"] = fixtures.FixtureNotion(club, down="notion" in down)
    elif not (settings.notion_token and settings.notion_root_page_id):
        out["notion"] = NotConfiguredSource("notion", "NOTION_TOKEN and NOTION_ROOT_PAGE_ID")
    else:
        from .sources.notion import NotionSource

        out["notion"] = NotionSource(client, settings.notion_token, settings.notion_root_page_id)

    return out


def new_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0), headers={"User-Agent": "club-mcp/0.1"})
