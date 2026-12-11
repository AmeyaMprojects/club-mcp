"""Google Calendar and Gmail, sharing one OAuth token.

The token the server keeps on disk holds read-only scopes only. Write scopes are used by the seed script and
are never saved.
"""

from __future__ import annotations

import asyncio
import html
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .base import HttpSource, SourceError

READ_SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
]
CALENDAR_URL = "https://www.googleapis.com/calendar/v3"
GMAIL_URL = "https://gmail.googleapis.com/gmail/v1"
DEFAULT_TOKEN_PATH = Path.home() / ".config" / "club-mcp" / "google_token.json"

REAUTH_HINT = "Run `uv run club-mcp auth-google` to sign in again."


class GoogleTokenProvider:
    """Loads the saved OAuth token and refreshes it when it expires."""

    def __init__(self, token_path: Path = DEFAULT_TOKEN_PATH):
        self.token_path = token_path
        self._creds = None
        self._lock = asyncio.Lock()

    async def token(self, source: str) -> str:
        # Imported here so fixture mode and tests never need google-auth at import time.
        from google.auth.exceptions import RefreshError, TransportError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        async with self._lock:
            if self._creds is None:
                if not self.token_path.exists():
                    raise SourceError(source, "not_configured", f"no Google token at {self.token_path}. {REAUTH_HINT}")
                self._creds = Credentials.from_authorized_user_file(str(self.token_path), READ_SCOPES)
            if not self._creds.valid:
                if not self._creds.refresh_token:
                    raise SourceError(source, "auth", f"Google token has no refresh token. {REAUTH_HINT}")
                try:
                    await asyncio.to_thread(self._creds.refresh, Request())
                except RefreshError as exc:
                    # invalid_grant: the classic one. OAuth apps left in "Testing" publishing status get
                    # refresh tokens that expire after 7 days.
                    raise SourceError(
                        source,
                        "auth",
                        "Google refresh token expired or was revoked (apps in OAuth 'Testing' mode lose them "
                        f"after 7 days). {REAUTH_HINT}",
                    ) from exc
                except TransportError as exc:
                    raise SourceError(source, "unavailable", "could not reach Google to refresh the token") from exc
                save_token(self.token_path, self._creds.to_json())
            return self._creds.token


def save_token(path: Path, token_json: str) -> None:
    """Write the token readable by the current user only, outside the repo."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token_json)
    os.chmod(path, 0o600)


class _GoogleSource(HttpSource):
    auth_hint = "Google rejected the token. " + REAUTH_HINT

    def __init__(self, client, tokens: GoogleTokenProvider, **kwargs: Any):
        super().__init__(client, **kwargs)
        self._tokens = tokens

    async def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self._tokens.token(self.name)}"}


class CalendarSource(_GoogleSource):
    name = "calendar"

    def __init__(self, client, tokens: GoogleTokenProvider, calendar_id: str = "primary", **kwargs: Any):
        super().__init__(client, tokens, **kwargs)
        self.calendar_id = calendar_id

    async def ping(self) -> None:
        await self.request("GET", f"{CALENDAR_URL}/calendars/{quote(self.calendar_id, safe='')}")

    async def upcoming(self, days: int, query: str | None = None) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        params: dict[str, Any] = {
            "timeMin": now.isoformat(),
            "timeMax": (now + timedelta(days=days)).isoformat(),
            "singleEvents": "true",  # expand recurring events into instances
            "orderBy": "startTime",  # only allowed together with singleEvents=true
            "maxResults": 50,
        }
        if query:
            params["q"] = query
        data = await self.request(
            "GET", f"{CALENDAR_URL}/calendars/{quote(self.calendar_id, safe='')}/events", params=params
        )
        return [_event(e) for e in data.get("items") or [] if e.get("status") != "cancelled"]


def _event(e: dict[str, Any]) -> dict[str, Any]:
    start = e.get("start") or {}
    end = e.get("end") or {}
    shared = (e.get("extendedProperties") or {}).get("shared") or {}
    return {
        "title": e.get("summary") or "(no title)",
        # All-day events have `date`, timed events have `dateTime`.
        "start": start.get("dateTime") or start.get("date"),
        "end": end.get("dateTime") or end.get("date"),
        "location": e.get("location") or "",
        "description": e.get("description") or "",
        # Unlabeled events are treated as officers-only: fail closed.
        "audience": shared.get("audience") or "officers",
    }


class GmailSource(_GoogleSource):
    name = "gmail"

    async def ping(self) -> None:
        await self.request("GET", f"{GMAIL_URL}/users/me/profile")

    async def search(self, *, domain: str | None = None, text: str | None = None, limit: int = 5) -> list[dict]:
        if domain:
            q = f"from:{domain} OR to:{domain}"
        elif text:
            q = f'"{text}"'
        else:
            raise ValueError("search needs a domain or text")
        listing = await self.request(
            "GET", f"{GMAIL_URL}/users/me/messages", params={"q": q, "maxResults": limit, "includeSpamTrash": "false"}
        )
        ids = [m["id"] for m in listing.get("messages") or []]
        # Metadata format: headers and snippet only. The server never pulls full bodies.
        messages = await asyncio.gather(
            *(
                self.request(
                    "GET",
                    f"{GMAIL_URL}/users/me/messages/{mid}",
                    params=[("format", "metadata")]
                    + [("metadataHeaders", h) for h in ("From", "To", "Subject", "Date")],
                )
                for mid in ids
            )
        )
        out = [_message(m) for m in messages]
        out.sort(key=lambda m: m["_sort"], reverse=True)
        for m in out:
            m.pop("_sort")
        return out


def _message(m: dict[str, Any]) -> dict[str, Any]:
    headers = {h["name"].lower(): h["value"] for h in (m.get("payload") or {}).get("headers") or []}
    internal_ms = int(m.get("internalDate") or 0)
    return {
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "subject": headers.get("subject", ""),
        "date": datetime.fromtimestamp(internal_ms / 1000, timezone.utc).date().isoformat() if internal_ms else "",
        # Gmail snippets come HTML-escaped ("We&#39;re in"), so unescape before handing them to a model.
        "snippet": html.unescape(m.get("snippet") or ""),
        "_sort": internal_ms,
    }
