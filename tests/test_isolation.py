"""One source failing must never take down the others."""

import pytest

from club_mcp.sources import fixtures


@pytest.mark.parametrize("down", ["hubspot", "calendar", "gmail", "notion"])
async def test_prep_survives_any_single_outage(make_service, down):
    result = await make_service("president", down={down}).prep_sponsor_call("Acme")
    assert [u["source"] for u in result["unavailable"]] == [down]
    sections = {
        "hubspot": result["crm"],
        "calendar": result["upcoming_meetings"],
        "gmail": result["recent_emails"],
        "notion": result["meeting_notes"],
    }
    for source, section in sections.items():
        if source == down:
            assert section is None
        else:
            assert section, f"{source} should still answer while {down} is down"


async def test_prep_with_everything_down_still_returns(make_service):
    result = await make_service("president", down={"hubspot", "calendar", "gmail", "notion"}).prep_sponsor_call("Acme")
    assert {u["source"] for u in result["unavailable"]} == {"hubspot", "calendar", "gmail", "notion"}


async def test_gmail_falls_back_to_text_search_when_crm_down(make_service):
    result = await make_service("president", down={"hubspot"}).recent_sponsor_emails("Acme")
    assert "text" in result["searched_by"]
    assert result["emails"], "should still find Acme emails by name"
    assert result["unavailable"][0]["source"] == "hubspot"


async def test_slow_source_times_out_without_blocking_others(make_service, club):
    slow_notion = fixtures.FixtureNotion(club, delay=5)
    result = await make_service("president", timeout=0.2, notion=slow_notion).prep_sponsor_call("Acme")
    assert result["unavailable"] == [{"source": "notion", "reason": "unavailable", "detail": "no answer within 0.2s"}]
    assert result["crm"]["found"]


async def test_unexpected_exception_is_contained(make_service):
    class Broken:
        async def search(self, *a, **kw):
            raise KeyError("surprise")

    result = await make_service("president", notion=Broken()).prep_sponsor_call("Acme")
    assert result["unavailable"] == [
        {"source": "notion", "reason": "bad_response", "detail": "unexpected error (see server log)"}
    ]
    assert result["recent_emails"]


async def test_source_status_reports_each_source(make_service):
    status = await make_service("member", down={"gmail"}).source_status()
    assert status["hubspot"] == "ok" and status["notion"] == "ok"
    assert status["gmail"]["reason"] == "unavailable"


async def test_single_source_tools_report_outage(make_service):
    service = make_service("president", down={"hubspot", "calendar", "notion"})
    for result in (
        await service.list_sponsorships(),
        await service.upcoming_events(),
        await service.search_meeting_notes("budget"),
    ):
        assert result["unavailable"]
