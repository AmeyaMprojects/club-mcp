"""Seeding and reading must agree: what the seed script writes is what the live client reads back."""

import httpx
import respx

from club_mcp.clubdata import load_club
from club_mcp.config import Settings
from club_mcp.seed import _notion_blocks, seed_notion
from club_mcp.sources.notion import _block_text


def test_notion_blocks_round_trip_through_reader():
    for note in load_club().notes:
        blocks = _notion_blocks(note.lines)
        # The API echoes rich_text back with plain_text filled in.
        for b in blocks:
            body = b[b["type"]]
            body["rich_text"] = [{"plain_text": rt["text"]["content"]} for rt in body["rich_text"]]
        assert [_block_text(b) for b in blocks] == note.lines


@respx.mock
def test_seed_notion_skips_pages_that_exist(monkeypatch):
    monkeypatch.setenv("CLUB_MCP_SEED_PAUSE", "0")
    club = load_club()
    existing_title = club.notes[0].title
    respx.get("https://api.notion.com/v1/blocks/root/children").mock(
        return_value=httpx.Response(
            200, json={"results": [{"type": "child_page", "id": "p", "child_page": {"title": existing_title}}]}
        )
    )
    create = respx.post("https://api.notion.com/v1/pages").mock(return_value=httpx.Response(200, json={"id": "new"}))
    seed_notion(Settings(notion_token="tok", notion_root_page_id="root"))
    assert create.call_count == len(club.notes) - 1
