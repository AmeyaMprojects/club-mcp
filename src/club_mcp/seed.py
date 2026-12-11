"""Load the fake club into real accounts, and the one-time Google sign-in.

Least privilege: the server only ever holds read scopes. Seeding needs write scopes, so:
- Google: seeding runs its own sign-in with write scopes and keeps that token in memory only.
- HubSpot: use HUBSPOT_SEED_TOKEN (a second private app with write scopes) if set, else HUBSPOT_TOKEN.
- Notion: turn on "Insert content" for the integration while seeding, then turn it off again.

Every seed function is safe to re-run: it looks for what it created before and skips it.
"""

from __future__ import annotations

import base64
import email.utils
import os
import sys
import time
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .clubdata import STAGE_TO_HUBSPOT, load_club
from .config import Settings
from .sources.base import parse_retry_after
from .sources.google import CALENDAR_URL, DEFAULT_TOKEN_PATH, GMAIL_URL, READ_SCOPES, save_token
from .sources.notion import BASE_URL as NOTION_URL
from .sources.notion import NOTION_VERSION

HUBSPOT_URL = "https://api.hubapi.com"
SEED_SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/gmail.insert",
    "https://www.googleapis.com/auth/gmail.readonly",  # only to check for messages seeded earlier
]
DEFAULT_CLIENT_SECRETS = Path.home() / ".config" / "club-mcp" / "client_secret.json"


def say(msg: str) -> None:
    print(msg, file=sys.stderr)


def _req(client: httpx.Client, method: str, url: str, *, pause: float = 0.0, **kw: Any) -> dict[str, Any]:
    for attempt in range(4):
        resp = client.request(method, url, **kw)
        if resp.status_code == 429 and attempt < 3:
            wait = parse_retry_after(resp.headers.get("Retry-After")) or 2.0 * (attempt + 1)
            say(f"  rate limited, waiting {wait:.0f}s")
            time.sleep(min(wait, 30))
            continue
        if resp.status_code >= 400:
            raise SystemExit(f"{method} {httpx.URL(url).path} failed: {resp.status_code} {resp.text[:300]}")
        if pause:
            time.sleep(pause)
        return resp.json() if resp.content else {}
    raise SystemExit(f"{method} {httpx.URL(url).path} kept getting rate limited")


# ------------------------------------------------------------------------------------------- Google


def _client_secrets() -> Path:
    path = Path(os.environ.get("GOOGLE_CLIENT_SECRETS", str(DEFAULT_CLIENT_SECRETS))).expanduser()
    if not path.exists():
        raise SystemExit(
            f"No OAuth client file at {path}. Create a Desktop OAuth client in Google Cloud, download its JSON, "
            "and point GOOGLE_CLIENT_SECRETS at it (see README, 'Going live')."
        )
    return path


def _google_flow(scopes: list[str]):
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(_client_secrets()), scopes)
    return flow.run_local_server(port=0, access_type="offline", prompt="consent", open_browser=True)


def auth_google_readonly(settings: Settings) -> None:
    creds = _google_flow(READ_SCOPES)
    path = settings.google_token_path or DEFAULT_TOKEN_PATH
    save_token(path, creds.to_json())
    say(f"Saved a read-only Google token to {path} (file mode 600).")
    say("If your OAuth app is in 'Testing' status, this token stops refreshing after 7 days.")


def seed_google(settings: Settings) -> None:
    club = load_club(settings.seed_file)
    say("Signing in to Google with write scopes for seeding (token is not saved)...")
    creds = _google_flow(SEED_SCOPES)
    headers = {"Authorization": f"Bearer {creds.token}"}
    cal_id = settings.google_calendar_id
    with httpx.Client(headers=headers, timeout=20) as client:
        say(f"Calendar '{cal_id}':")
        events_url = f"{CALENDAR_URL}/calendars/{quote(cal_id, safe='')}/events"
        for ev in club.events:
            existing = _req(client, "GET", events_url, params={"privateExtendedProperty": f"seed_id={ev.seed_id}"})
            if existing.get("items"):
                say(f"  skip  {ev.title} ({ev.start:%b %d})")
                continue
            _req(
                client,
                "POST",
                events_url,
                json={
                    "summary": ev.title,
                    "location": ev.location,
                    "description": ev.description,
                    "start": {"dateTime": ev.start.isoformat()},
                    "end": {"dateTime": ev.end.isoformat()},
                    "extendedProperties": {"shared": {"audience": ev.audience}, "private": {"seed_id": ev.seed_id}},
                },
                pause=0.2,
            )
            say(f"  added {ev.title} ({ev.start:%b %d})")

        say("Gmail:")
        for m in club.emails:
            msg_id = f"<{m.seed_id}@larkspur-robotics.example>"
            found = _req(client, "GET", f"{GMAIL_URL}/users/me/messages", params={"q": f"rfc822msgid:{msg_id}"})
            if found.get("messages"):
                say(f"  skip  {m.subject}")
                continue
            mime = EmailMessage()
            mime["From"] = m.sender
            mime["To"] = m.to
            mime["Subject"] = m.subject
            mime["Date"] = email.utils.format_datetime(m.sent_at)
            mime["Message-ID"] = msg_id
            mime.set_content(m.body)
            raw = base64.urlsafe_b64encode(mime.as_bytes()).decode()
            labels = [m.label] + (["UNREAD"] if m.label == "INBOX" else [])
            _req(
                client,
                "POST",
                f"{GMAIL_URL}/users/me/messages",
                params={"internalDateSource": "dateHeader"},
                json={"raw": raw, "labelIds": labels},
                pause=0.2,
            )
            say(f"  added {m.subject}")


# ------------------------------------------------------------------------------------------ HubSpot


def _hs_find(client: httpx.Client, obj: str, prop: str, value: str) -> str | None:
    data = _req(
        client,
        "POST",
        f"{HUBSPOT_URL}/crm/v3/objects/{obj}/search",
        json={"filterGroups": [{"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]}], "limit": 1},
        pause=0.25,  # search endpoints allow about 5 requests per second
    )
    results = data.get("results") or []
    return str(results[0]["id"]) if results else None


def _hs_associate(client: httpx.Client, from_obj: str, from_id: str, to_obj: str, to_id: str) -> None:
    _req(client, "PUT", f"{HUBSPOT_URL}/crm/v4/objects/{from_obj}/{from_id}/associations/default/{to_obj}/{to_id}")


def seed_hubspot(settings: Settings) -> None:
    token = os.environ.get("HUBSPOT_SEED_TOKEN") or settings.hubspot_token
    if not token:
        raise SystemExit("Set HUBSPOT_SEED_TOKEN (a private app with write scopes) or HUBSPOT_TOKEN.")
    if not os.environ.get("HUBSPOT_SEED_TOKEN"):
        say("Using HUBSPOT_TOKEN for seeding. Remove its write scopes afterwards so the server stays read-only.")
    club = load_club(settings.seed_file)
    say("HubSpot:")
    with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=20) as client:
        for sponsor in club.sponsors:
            company_id = _hs_find(client, "companies", "domain", sponsor.domain)
            if company_id:
                say(f"  skip  company {sponsor.name}")
            else:
                company_id = str(
                    _req(
                        client,
                        "POST",
                        f"{HUBSPOT_URL}/crm/v3/objects/companies",
                        json={"properties": {"name": sponsor.name, "domain": sponsor.domain}},
                    )["id"]
                )
                say(f"  added company {sponsor.name}")

            for c in sponsor.contacts:
                contact_id = _hs_find(client, "contacts", "email", c["email"])
                if not contact_id:
                    contact_id = str(
                        _req(
                            client,
                            "POST",
                            f"{HUBSPOT_URL}/crm/v3/objects/contacts",
                            json={
                                "properties": {
                                    "firstname": c["first"],
                                    "lastname": c["last"],
                                    "email": c["email"],
                                    "jobtitle": c["title"],
                                }
                            },
                        )["id"]
                    )
                    _hs_associate(client, "contacts", contact_id, "companies", company_id)
                    say(f"  added contact {c['first']} {c['last']}")

            for d in sponsor.deals:
                if _hs_find(client, "deals", "dealname", d.name):
                    say(f"  skip  deal {d.name}")
                    continue
                deal_id = str(
                    _req(
                        client,
                        "POST",
                        f"{HUBSPOT_URL}/crm/v3/objects/deals",
                        json={
                            "properties": {
                                "dealname": d.name,
                                "amount": str(d.amount),
                                "pipeline": "default",
                                "dealstage": STAGE_TO_HUBSPOT[d.stage],
                                "closedate": f"{d.close_date.isoformat()}T12:00:00Z",
                            }
                        },
                    )["id"]
                )
                _hs_associate(client, "deals", deal_id, "companies", company_id)
                say(f"  added deal {d.name} ({d.stage})")
    say("Note: HubSpot search takes a few seconds to index new records. Re-running right away may add duplicates.")


# ------------------------------------------------------------------------------------------- Notion


def _notion_blocks(lines: list[str]) -> list[dict[str, Any]]:
    def rich(text: str) -> list[dict[str, Any]]:
        return [{"type": "text", "text": {"content": text}}]

    blocks = []
    for line in lines:
        if line.startswith("## "):
            blocks.append({"type": "heading_2", "heading_2": {"rich_text": rich(line[3:])}})
        elif line.startswith("- "):
            blocks.append({"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": rich(line[2:])}})
        elif line.startswith(("[ ] ", "[x] ")):
            blocks.append({"type": "to_do", "to_do": {"rich_text": rich(line[4:]), "checked": line[1] == "x"}})
        else:
            blocks.append({"type": "paragraph", "paragraph": {"rich_text": rich(line)}})
    return blocks


def seed_notion(settings: Settings) -> None:
    if not (settings.notion_token and settings.notion_root_page_id):
        raise SystemExit("Set NOTION_TOKEN and NOTION_ROOT_PAGE_ID first (see README, 'Going live').")
    club = load_club(settings.seed_file)
    headers = {"Authorization": f"Bearer {settings.notion_token}", "Notion-Version": NOTION_VERSION}
    root = settings.notion_root_page_id
    say("Notion:")
    with httpx.Client(headers=headers, timeout=20) as client:
        children = _req(client, "GET", f"{NOTION_URL}/blocks/{root}/children", params={"page_size": 100})
        existing = {b["child_page"]["title"] for b in children.get("results") or [] if b.get("type") == "child_page"}
        for note in club.notes:
            if note.title in existing:
                say(f"  skip  {note.title}")
                continue
            _req(
                client,
                "POST",
                f"{NOTION_URL}/pages",
                json={
                    "parent": {"page_id": root},
                    "properties": {"title": {"title": [{"text": {"content": note.title}}]}},
                    "children": _notion_blocks(note.lines),
                },
                pause=float(os.environ.get("CLUB_MCP_SEED_PAUSE", "0.35")),  # Notion averages ~3 requests/second
            )
            say(f"  added {note.title}")
