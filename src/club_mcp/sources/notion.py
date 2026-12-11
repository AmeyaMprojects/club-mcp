"""Notion: meeting notes, plans and the handover guide, all as pages under one root page.

Two Notion facts shape this client:
- An internal integration sees only pages explicitly shared with it ("Connections" menu on the page).
  Sharing the root page shares its children too.
- The search endpoint matches page titles, not page text. So text search is done here: list the pages under
  the root, read their blocks, and match locally. Fine for a club; capped so it can't run away.
"""

from __future__ import annotations

import asyncio
from typing import Any

from .base import HttpSource

BASE_URL = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
TEXT_BLOCKS = (
    "paragraph",
    "heading_1",
    "heading_2",
    "heading_3",
    "bulleted_list_item",
    "numbered_list_item",
    "to_do",
    "quote",
    "callout",
)


class NotionSource(HttpSource):
    name = "notion"
    auth_hint = "Notion token is wrong or revoked. Check NOTION_TOKEN."

    def __init__(self, client, token: str, root_page_id: str, max_pages: int = 40, concurrency: int = 3, **kwargs):
        super().__init__(client, **kwargs)
        self._token = token
        self.root_page_id = root_page_id
        self.max_pages = max_pages
        # Notion allows about 3 requests per second on average; keep fan-out at or below that.
        self._sem = asyncio.Semaphore(concurrency)
        self._cache: dict[str, tuple[str, list[str]]] = {}  # page id -> (last_edited_time, lines)

    async def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}", "Notion-Version": NOTION_VERSION}

    async def ping(self) -> None:
        await self.request("GET", f"{BASE_URL}/blocks/{self.root_page_id}")

    async def list_pages(self) -> list[dict[str, str]]:
        pages: list[dict[str, str]] = []
        cursor = None
        while len(pages) < self.max_pages:
            params: dict[str, Any] = {"page_size": 100}
            if cursor:
                params["start_cursor"] = cursor
            data = await self.request("GET", f"{BASE_URL}/blocks/{self.root_page_id}/children", params=params)
            for block in data.get("results") or []:
                if block.get("type") == "child_page":
                    pages.append(
                        {
                            "id": block["id"],
                            "title": block["child_page"].get("title") or "",
                            "edited": block.get("last_edited_time") or "",
                        }
                    )
            if not data.get("has_more"):
                break
            cursor = data.get("next_cursor")
        return pages[: self.max_pages]

    async def page_lines(self, page_id: str, edited: str) -> list[str]:
        cached = self._cache.get(page_id)
        if cached and cached[0] == edited:
            return cached[1]
        async with self._sem:
            data = await self.request("GET", f"{BASE_URL}/blocks/{page_id}/children", params={"page_size": 100})
        lines = [line for block in data.get("results") or [] if (line := _block_text(block))]
        self._cache[page_id] = (edited, lines)
        return lines

    async def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        pages = await self.list_pages()
        texts = await asyncio.gather(*(self.page_lines(p["id"], p["edited"]) for p in pages))
        terms = [t for t in query.lower().split() if t]
        hits = []
        for page, lines in zip(pages, texts):
            matches = [line for line in lines if all(t in line.lower() for t in terms)]
            title_hit = all(t in page["title"].lower() for t in terms)
            if matches or title_hit:
                hits.append(
                    {
                        "title": page["title"],
                        "url": f"https://www.notion.so/{page['id'].replace('-', '')}",
                        "edited": page["edited"][:10],
                        "matches": matches or lines[:6],
                    }
                )
        hits.sort(key=lambda h: h["edited"], reverse=True)
        return hits[:limit]


def _block_text(block: dict[str, Any]) -> str:
    kind = block.get("type")
    if kind not in TEXT_BLOCKS:
        return ""
    body = block.get(kind) or {}
    text = "".join(rt.get("plain_text", "") for rt in body.get("rich_text") or [])
    if kind == "to_do":
        return f"[{'x' if body.get('checked') else ' '}] {text}"
    if kind.startswith("heading"):
        return f"## {text}"
    if kind in ("bulleted_list_item", "numbered_list_item"):
        return f"- {text}"
    return text
