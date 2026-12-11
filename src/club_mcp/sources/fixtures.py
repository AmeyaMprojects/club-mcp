"""In-memory sources backed by seed/club.json. Same methods and output shapes as the live clients.

`down` simulates an outage, so the failure demo works without revoking a real token.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from ..clubdata import Club
from .base import SourceError


class _Fixture:
    name = "fixture"

    def __init__(self, club: Club, down: bool = False, delay: float = 0.0):
        self.club = club
        self.down = down
        self.delay = delay

    async def _check(self) -> None:
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.down:
            raise SourceError(self.name, "unavailable", "simulated outage (CLUB_MCP_SIMULATE_DOWN)")

    async def ping(self) -> None:
        await self._check()


class FixtureHubSpot(_Fixture):
    name = "hubspot"

    async def find_company(self, query: str) -> dict[str, Any] | None:
        await self._check()
        q = query.strip().lower()
        for i, s in enumerate(self.club.sponsors):
            if q and (q in s.name.lower() or q in s.domain.lower()):
                return {"id": str(i), "name": s.name, "domain": s.domain}
        return None

    async def company_contacts(self, company_id: str) -> list[dict[str, str]]:
        await self._check()
        s = self.club.sponsors[int(company_id)]
        return [{"name": f"{c['first']} {c['last']}", "email": c["email"], "title": c["title"]} for c in s.contacts]

    async def company_deals(self, company_id: str, company_name: str) -> list[dict[str, Any]]:
        await self._check()
        deals = sorted(self.club.sponsors[int(company_id)].deals, key=lambda d: d.close_date, reverse=True)
        return [_deal(d) for d in deals]

    async def list_deals(self, stage: str | None = None) -> list[dict[str, Any]]:
        await self._check()
        deals = [d for s in self.club.sponsors for d in s.deals if stage is None or d.stage == stage]
        return [_deal(d) for d in sorted(deals, key=lambda d: d.close_date)]


def _deal(d) -> dict[str, Any]:
    return {
        "name": d.name,
        "amount": d.amount,
        "stage": d.stage,
        "close_date": d.close_date.isoformat(),
        "company": d.company,
    }


class FixtureCalendar(_Fixture):
    name = "calendar"

    async def upcoming(self, days: int, query: str | None = None) -> list[dict[str, Any]]:
        await self._check()
        now = datetime.now(timezone.utc)
        until = now + timedelta(days=days)
        out = []
        for e in sorted(self.club.events, key=lambda e: e.start):
            if not (now <= e.start <= until):
                continue
            if query and query.lower() not in f"{e.title} {e.description} {e.location}".lower():
                continue
            out.append(
                {
                    "title": e.title,
                    "start": e.start.isoformat(),
                    "end": e.end.isoformat(),
                    "location": e.location,
                    "description": e.description,
                    "audience": e.audience,
                }
            )
        return out


class FixtureGmail(_Fixture):
    name = "gmail"

    async def search(self, *, domain: str | None = None, text: str | None = None, limit: int = 5) -> list[dict]:
        await self._check()
        hits = []
        for m in sorted(self.club.emails, key=lambda m: m.sent_at, reverse=True):
            if domain and domain.lower() in f"{m.sender} {m.to}".lower():
                hits.append(m)
            elif text and text.lower() in f"{m.sender} {m.to} {m.subject} {m.body}".lower():
                hits.append(m)
        return [
            {
                "from": m.sender,
                "to": m.to,
                "subject": m.subject,
                "date": m.sent_at.date().isoformat(),
                "snippet": m.body[:200],
            }
            for m in hits[:limit]
        ]


class FixtureNotion(_Fixture):
    name = "notion"

    async def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        await self._check()
        terms = [t for t in query.lower().split() if t]
        hits = []
        for n in sorted(self.club.notes, key=lambda n: n.edited, reverse=True):
            matches = [line for line in n.lines if all(t in line.lower() for t in terms)]
            if matches or all(t in n.title.lower() for t in terms):
                hits.append(
                    {
                        "title": n.title,
                        "url": f"fixture://notion/{n.seed_id}",
                        "edited": n.edited.isoformat(),
                        "matches": matches or n.lines[:6],
                    }
                )
        return hits[:limit]

