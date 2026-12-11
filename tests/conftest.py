from datetime import date

import pytest

from club_mcp.access import Identity
from club_mcp.clubdata import load_club
from club_mcp.service import ClubService
from club_mcp.sources import fixtures

USERS = {
    "president": Identity("maya", "Maya Okafor", "president"),
    "treasurer": Identity("daniel", "Daniel Reyes", "treasurer"),
    "officer": Identity("priya", "Priya Natarajan", "officer"),
    "member": Identity("sam", "Sam Whitfield", "member"),
    "nobody": Identity("mallory", "unknown user", None),
}


@pytest.fixture
def club():
    return load_club(today=date.today())


@pytest.fixture
def make_service(club):
    """Build a ClubService on fixture sources. Pass down={'hubspot', ...} to simulate outages,
    or override any source with a keyword argument."""

    def _make(role="president", down=(), timeout=2.0, **overrides):
        sources = {
            "crm": fixtures.FixtureHubSpot(club, down="hubspot" in down),
            "calendar": fixtures.FixtureCalendar(club, down="calendar" in down),
            "gmail": fixtures.FixtureGmail(club, down="gmail" in down),
            "notion": fixtures.FixtureNotion(club, down="notion" in down),
        }
        sources.update(overrides)
        return ClubService(USERS[role], timeout=timeout, **sources)

    return _make
