"""Loads the fake club from seed/club.json and turns day offsets into real dates.

Used by fixture mode (in-memory sources) and by the seed scripts that load the same club into real accounts,
so the demo looks the same either way.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

DEFAULT_SEED_FILE = Path(__file__).resolve().parents[2] / "seed" / "club.json"

# Club stage <-> HubSpot default pipeline stage id. Using the default pipeline means the seed script
# does not need to create custom pipelines or properties in the CRM.
STAGE_TO_HUBSPOT = {
    "asked": "appointmentscheduled",
    "in_talks": "qualifiedtobuy",
    "committed": "contractsent",
    "paid": "closedwon",
    "declined": "closedlost",
}
HUBSPOT_TO_STAGE = {v: k for k, v in STAGE_TO_HUBSPOT.items()}
STAGES = tuple(STAGE_TO_HUBSPOT)


@dataclass
class Deal:
    name: str
    amount: float
    stage: str
    close_date: date
    company: str


@dataclass
class Sponsor:
    name: str
    domain: str
    contacts: list[dict[str, str]]
    deals: list[Deal]


@dataclass
class Event:
    seed_id: str
    title: str
    start: datetime
    end: datetime
    audience: str
    location: str
    description: str


@dataclass
class Email:
    seed_id: str
    sent_at: datetime
    sender: str
    to: str
    subject: str
    body: str
    label: str


@dataclass
class Note:
    seed_id: str
    title: str
    edited: date
    lines: list[str]


@dataclass
class Club:
    name: str
    university: str
    officer_inbox: str
    sponsors: list[Sponsor] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    emails: list[Email] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)


def load_club(path: Path | None = None, today: date | None = None) -> Club:
    raw: dict[str, Any] = json.loads((path or DEFAULT_SEED_FILE).read_text())
    today = today or date.today()
    local_tz = datetime.now().astimezone().tzinfo

    club = Club(**{k: raw["club"][k] for k in ("name", "university", "officer_inbox")})

    for s in raw["sponsors"]:
        deals = [
            Deal(
                name=d["name"],
                amount=float(d["amount"]),
                stage=d["stage"],
                close_date=today + timedelta(days=d["close_offset_days"]),
                company=s["name"],
            )
            for d in s["deals"]
        ]
        club.sponsors.append(Sponsor(name=s["name"], domain=s["domain"], contacts=s["contacts"], deals=deals))

    for e in raw["events"]:
        hour, minute = (int(x) for x in e["time"].split(":"))
        start = datetime.combine(today + timedelta(days=e["offset_days"]), time(hour, minute), tzinfo=local_tz)
        club.events.append(
            Event(
                seed_id=e["seed_id"],
                title=e["title"],
                start=start,
                end=start + timedelta(minutes=e["minutes"]),
                audience=e["audience"],
                location=e["location"],
                description=e["description"],
            )
        )

    for m in raw["emails"]:
        sent_at = datetime.combine(today + timedelta(days=m["offset_days"]), time(9, 30), tzinfo=local_tz)
        club.emails.append(
            Email(
                seed_id=m["seed_id"],
                sent_at=sent_at,
                sender=m["from"],
                to=m["to"],
                subject=m["subject"],
                body=m["body"],
                label=m["label"],
            )
        )

    for n in raw["notes"]:
        edited = today + timedelta(days=n["offset_days"])
        club.notes.append(
            Note(
                seed_id=n["seed_id"],
                title=n["title"].format(date=edited.strftime("%b %d, %Y")),
                edited=edited,
                lines=n["lines"],
            )
        )
    return club
