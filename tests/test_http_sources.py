"""Live clients against mocked HTTP (respx). Shapes follow the public API docs for each service."""

import json
import logging
from pathlib import Path

import httpx
import pytest
import respx

from club_mcp.sources.base import HttpSource, SourceError, parse_retry_after
from club_mcp.sources.google import CalendarSource, GmailSource, GoogleTokenProvider
from club_mcp.sources.hubspot import HubSpotSource
from club_mcp.sources.notion import NotionSource


class StaticTokens:
    async def token(self, source):
        return "test-token"


@pytest.fixture
async def client():
    async with httpx.AsyncClient() as c:
        yield c


@pytest.fixture
def sleeps():
    return []


@pytest.fixture
def fake_sleep(sleeps):
    async def _sleep(seconds):
        sleeps.append(seconds)

    return _sleep


# ------------------------------------------------------------------ shared retry / error mapping


class Plain(HttpSource):
    name = "plain"


@respx.mock
async def test_429_honors_retry_after_then_succeeds(client, fake_sleep, sleeps):
    route = respx.get("https://api.test/x").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json={"ok": True})]
    )
    assert await Plain(client, sleep=fake_sleep).request("GET", "https://api.test/x") == {"ok": True}
    assert sleeps == [2.0] and route.call_count == 2


@respx.mock
async def test_429_gives_up_after_max_retries(client, fake_sleep, sleeps):
    respx.get("https://api.test/x").mock(return_value=httpx.Response(429))
    with pytest.raises(SourceError) as err:
        await Plain(client, sleep=fake_sleep, max_retries=2).request("GET", "https://api.test/x")
    assert err.value.kind == "rate_limited"
    assert sleeps == [0.5, 1.0]  # exponential backoff when no Retry-After


@respx.mock
async def test_long_retry_after_fails_fast_instead_of_hanging(client, fake_sleep, sleeps):
    respx.get("https://api.test/x").mock(return_value=httpx.Response(429, headers={"Retry-After": "120"}))
    with pytest.raises(SourceError) as err:
        await Plain(client, sleep=fake_sleep, max_retry_wait=8).request("GET", "https://api.test/x")
    assert err.value.kind == "rate_limited" and sleeps == []


@respx.mock
async def test_google_style_403_rate_limit_is_retried(client, fake_sleep, sleeps):
    body = {"error": {"code": 403, "errors": [{"reason": "rateLimitExceeded"}]}}
    respx.get("https://api.test/x").mock(
        side_effect=[httpx.Response(403, json=body), httpx.Response(200, json={"ok": 1})]
    )
    assert await Plain(client, sleep=fake_sleep).request("GET", "https://api.test/x") == {"ok": 1}
    assert len(sleeps) == 1


@pytest.mark.parametrize("status,kind", [(401, "auth"), (403, "auth"), (404, "not_found"), (400, "bad_response")])
@respx.mock
async def test_status_mapping(client, status, kind):
    respx.get("https://api.test/x").mock(return_value=httpx.Response(status, json={}))
    with pytest.raises(SourceError) as err:
        await Plain(client).request("GET", "https://api.test/x")
    assert err.value.kind == kind


@respx.mock
async def test_5xx_retried_then_unavailable(client, fake_sleep):
    respx.get("https://api.test/x").mock(return_value=httpx.Response(503))
    with pytest.raises(SourceError) as err:
        await Plain(client, sleep=fake_sleep).request("GET", "https://api.test/x")
    assert err.value.kind == "unavailable"


@respx.mock
async def test_timeout_maps_to_unavailable(client):
    respx.get("https://api.test/x").mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(SourceError) as err:
        await Plain(client).request("GET", "https://api.test/x")
    assert err.value.kind == "unavailable"


@respx.mock
async def test_logs_never_include_query_strings(client, caplog):
    respx.get("https://api.test/search").mock(return_value=httpx.Response(200, json={}))
    with caplog.at_level(logging.INFO, logger="club_mcp.sources"):
        await Plain(client).request("GET", "https://api.test/search", params={"q": "jordan.lee@acmerobotics.example"})
    assert "jordan.lee" not in caplog.text and "/search" in caplog.text


def test_parse_retry_after():
    assert parse_retry_after("3") == 3.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("garbage") is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0  # date in the past


# ------------------------------------------------------------------ HubSpot


@respx.mock
async def test_hubspot_find_company_prefers_exact_name(client):
    route = respx.post("https://api.hubapi.com/crm/v3/objects/companies/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"id": "1", "properties": {"name": "Acme Robotics Supply East", "domain": "east.example"}},
                    {"id": "2", "properties": {"name": "Acme Robotics Supply", "domain": "acmerobotics.example"}},
                ]
            },
        )
    )
    found = await HubSpotSource(client, "tok").find_company("acme robotics supply")
    assert found == {"id": "2", "name": "Acme Robotics Supply", "domain": "acmerobotics.example"}
    assert route.calls[0].request.headers["Authorization"] == "Bearer tok"
    assert json.loads(route.calls[0].request.content)["query"] == "acme robotics supply"


@respx.mock
async def test_hubspot_list_deals_maps_stages_and_companies(client):
    respx.post("https://api.hubapi.com/crm/v3/objects/deals/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "10",
                        "properties": {
                            "dealname": "BuildNight Gold",
                            "amount": "2500",
                            "dealstage": "contractsent",
                            "closedate": "2026-12-02T00:00:00Z",
                        },
                    },
                    {"id": "11", "properties": {"dealname": "Mystery", "amount": "", "dealstage": "custom123"}},
                ]
            },
        )
    )
    respx.post("https://api.hubapi.com/crm/v4/associations/deals/companies/batch/read").mock(
        return_value=httpx.Response(200, json={"results": [{"from": {"id": "10"}, "to": [{"toObjectId": 7}]}]})
    )
    respx.post("https://api.hubapi.com/crm/v3/objects/companies/batch/read").mock(
        return_value=httpx.Response(200, json={"results": [{"id": "7", "properties": {"name": "Acme Robotics Supply"}}]})
    )
    deals = await HubSpotSource(client, "tok").list_deals()
    assert deals[0] == {
        "name": "BuildNight Gold",
        "amount": 2500.0,
        "stage": "committed",
        "close_date": "2026-12-02",
        "company": "Acme Robotics Supply",
    }
    # Unknown stage ids pass through untouched; missing amount and company don't crash.
    assert deals[1]["stage"] == "custom123" and deals[1]["amount"] is None and deals[1]["company"] == ""


@respx.mock
async def test_hubspot_stage_filter_uses_pipeline_id(client):
    route = respx.post("https://api.hubapi.com/crm/v3/objects/deals/search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    await HubSpotSource(client, "tok").list_deals("paid")
    sent = json.loads(route.calls[0].request.content)
    assert sent["filterGroups"][0]["filters"][0] == {"propertyName": "dealstage", "operator": "EQ", "value": "closedwon"}


# ------------------------------------------------------------------ Google


@respx.mock
async def test_calendar_normalizes_and_defaults_audience_to_officers(client):
    route = respx.get("https://www.googleapis.com/calendar/v3/calendars/club%40group.calendar.google.com/events").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "summary": "Build session",
                        "start": {"dateTime": "2026-12-13T18:00:00-05:00"},
                        "end": {"dateTime": "2026-12-13T20:00:00-05:00"},
                        "extendedProperties": {"shared": {"audience": "members"}},
                    },
                    {"summary": "Unlabeled thing", "start": {"date": "2026-12-14"}, "end": {"date": "2026-12-15"}},
                    {"summary": "Gone", "status": "cancelled", "start": {"date": "2026-12-14"}},
                ]
            },
        )
    )
    events = await CalendarSource(client, StaticTokens(), "club@group.calendar.google.com").upcoming(7, "build")
    assert [e["audience"] for e in events] == ["members", "officers"]
    assert events[1]["start"] == "2026-12-14"
    params = route.calls[0].request.url.params
    assert params["singleEvents"] == "true" and params["orderBy"] == "startTime" and params["q"] == "build"


@respx.mock
async def test_gmail_uses_metadata_only_and_unescapes_snippets(client):
    respx.get("https://gmail.googleapis.com/gmail/v1/users/me/messages").mock(
        return_value=httpx.Response(200, json={"messages": [{"id": "a"}, {"id": "b"}]})
    )

    def message(request):
        mid = request.url.path.rsplit("/", 1)[1]
        assert request.url.params["format"] == "metadata"
        return httpx.Response(
            200,
            json={
                "id": mid,
                "internalDate": "1765000000000" if mid == "a" else "1765500000000",
                "snippet": "We&#39;re in for Gold" if mid == "a" else "Following up",
                "payload": {"headers": [{"name": "Subject", "value": f"msg {mid}"}, {"name": "From", "value": "x"}]},
            },
        )

    respx.get(url__regex=r"https://gmail\.googleapis\.com/gmail/v1/users/me/messages/\w+").mock(side_effect=message)
    msgs = await GmailSource(client, StaticTokens()).search(domain="acmerobotics.example")
    assert [m["subject"] for m in msgs] == ["msg b", "msg a"]  # newest first
    assert msgs[1]["snippet"] == "We're in for Gold"


async def test_google_missing_token_file_is_not_configured(tmp_path):
    with pytest.raises(SourceError) as err:
        await GoogleTokenProvider(tmp_path / "none.json").token("gmail")
    assert err.value.kind == "not_configured" and "auth-google" in err.value.detail


async def test_google_expired_refresh_token_explains_testing_mode(tmp_path, monkeypatch):
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials

    token_file = tmp_path / "t.json"
    token_file.write_text(
        json.dumps(
            {
                "token": "old",
                "refresh_token": "r",
                "client_id": "c",
                "client_secret": "s",
                "token_uri": "https://oauth2.googleapis.com/token",
                "expiry": "2020-01-01T00:00:00Z",
            }
        )
    )

    def boom(self, request):
        raise RefreshError("invalid_grant: Token has been expired or revoked.")

    monkeypatch.setattr(Credentials, "refresh", boom)
    with pytest.raises(SourceError) as err:
        await GoogleTokenProvider(token_file).token("calendar")
    assert err.value.kind == "auth" and "7 days" in err.value.detail


def test_saved_token_is_private(tmp_path):
    from club_mcp.sources.google import save_token

    path = tmp_path / "dir" / "token.json"
    save_token(path, "{}")
    assert oct(path.stat().st_mode & 0o777) == "0o600"


# ------------------------------------------------------------------ Notion


def _block(kind, text, **extra):
    return {"type": kind, kind: {"rich_text": [{"plain_text": text}], **extra}}


@respx.mock
async def test_notion_search_pages_text_and_cache(client):
    respx.get("https://api.notion.com/v1/blocks/root/children").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "results": [
                        {"type": "child_page", "id": "p-1", "child_page": {"title": "Officer meeting"},
                         "last_edited_time": "2026-12-08T10:00:00.000Z"},
                        {"type": "paragraph", "paragraph": {"rich_text": []}},
                    ],
                    "has_more": True,
                    "next_cursor": "c2",
                },
            ),
            httpx.Response(
                200,
                json={
                    "results": [
                        {"type": "child_page", "id": "p-2", "child_page": {"title": "BuildNight plan"},
                         "last_edited_time": "2026-11-11T10:00:00.000Z"}
                    ],
                    "has_more": False,
                },
            ),
        ]
        * 2
    )
    page1 = respx.get("https://api.notion.com/v1/blocks/p-1/children").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    _block("heading_2", "Action items"),
                    _block("to_do", "Daniel: send Acme invoice", checked=False),
                    _block("to_do", "Book atrium", checked=True),
                    {"type": "image", "image": {}},
                ]
            },
        )
    )
    respx.get("https://api.notion.com/v1/blocks/p-2/children").mock(
        return_value=httpx.Response(200, json={"results": [_block("bulleted_list_item", "Food: $2,200")]})
    )
    notion = NotionSource(client, "tok", "root")
    hits = await notion.search("acme invoice")
    assert hits == [
        {
            "title": "Officer meeting",
            "url": "https://www.notion.so/p1",
            "edited": "2026-12-08",
            "matches": ["[ ] Daniel: send Acme invoice"],
        }
    ]
    await notion.search("food")
    assert page1.call_count == 1, "unchanged pages are served from cache"
    assert respx.calls[0].request.headers["Notion-Version"] == "2022-06-28"
