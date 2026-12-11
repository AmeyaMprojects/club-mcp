"""End to end: spawn the real server over stdio, the way an MCP client does, and talk MCP to it.

Also proves stdout stays clean: any stray print or log line on stdout would break the protocol.
"""

import os
import sys

from mcp import Client, StdioServerParameters


def _params(user: str, down: str = "") -> StdioServerParameters:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLUB_MCP_", "HUBSPOT_", "GOOGLE_", "NOTION_"))}
    env.update({"CLUB_MCP_USER": user, "CLUB_MCP_MODE": "fixture", "CLUB_MCP_SIMULATE_DOWN": down})
    return StdioServerParameters(command=sys.executable, args=["-m", "club_mcp.cli", "--quiet"], env=env)


def _text(result) -> str:
    return " ".join(getattr(c, "text", "") for c in result.content)


async def test_tools_are_listed_and_read_only():
    async with Client(_params("maya")) as client:
        tools = (await client.list_tools()).tools
    names = {t.name for t in tools}
    assert names == {
        "whoami",
        "source_status",
        "upcoming_events",
        "search_meeting_notes",
        "recent_sponsor_emails",
        "list_sponsorships",
        "prep_sponsor_call",
    }
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


async def test_prep_over_the_wire_with_hubspot_down():
    async with Client(_params("maya", down="hubspot")) as client:
        result = await client.call_tool("prep_sponsor_call", {"company": "Acme"})
    assert not result.is_error
    data = result.structured_content
    assert data["unavailable"][0]["source"] == "hubspot"
    assert data["recent_emails"] and data["meeting_notes"] and data["upcoming_meetings"]


async def test_member_gets_clear_denial_over_the_wire():
    async with Client(_params("sam")) as client:
        result = await client.call_tool("list_sponsorships", {})
    assert result.is_error
    assert "treasurer or president" in _text(result)
