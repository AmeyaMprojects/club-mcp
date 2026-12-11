# Build log

Running log of snags, surprises and changes. Raw material for the decision records and the "tell me about
something that broke" interview question. Keep adding to it, especially once you go live.

## 2026-12-11: v0.1 built in fixture mode

- **The MCP Python SDK is on v2.** `from mcp.server.fastmcp import FastMCP` (what most tutorials show) now
  raises an error pointing to the migration guide: FastMCP was renamed `MCPServer`
  (`from mcp.server.mcpserver import MCPServer`), and result fields are snake_case (`is_error`,
  `structured_content`). Pinned `mcp>=2.3,<3` so a v1 install can't break it.
- **Notion's search API matches titles, not page text.** "Find where we discussed the budget" can't be
  answered with `/v1/search`. Changed to reading pages under one shared root and matching locally, capped at
  40 pages, with a cache keyed by `last_edited_time` so unchanged pages aren't re-read. Concurrency capped at
  3 because Notion averages about 3 requests per second.
- **Gmail snippets come HTML-escaped** (`We&#39;re in`). Unescaped before returning, or the model sees
  entities.
- **HubSpot deal search doesn't return associations.** Listing deals with company names takes two extra
  batch calls (deal→company associations, then company names).
- **Google sometimes reports rate limits as 403, not 429** (`rateLimitExceeded` in the body). A plain
  "403 = auth" rule would tell the user to re-authenticate when they should just wait. The retry logic
  checks the body.
- **`Retry-After` can be huge.** Honoring a 120-second wait would leave the assistant hanging. Capped at 8s:
  past that, report `rate_limited` right away.
- **httpx logs full URLs at INFO, query strings included.** Those can contain sponsor email addresses.
  Turned httpx logging down to WARNING and log paths only.
- **Google OAuth apps in "Testing" lose refresh tokens after 7 days.** The token refresher catches
  `invalid_grant` and says exactly that, instead of a generic auth error.
- **HubSpot's search index lags a few seconds behind creates,** so the seed script's "does it already exist?"
  check can miss records made seconds ago. Documented rather than worked around.
- **Notion can't backdate pages.** Seeded notes all look freshly edited in live mode, so "newest first"
  ordering differs from fixture mode.
- Tests: 81 passing. Checked they bite: giving members the `money` permission fails the role matrix, and
  letting source errors escape fails 8 isolation tests.

## To watch when going live

- First real run of each live client: compare actual response shapes with the mocks in
  `tests/test_http_sources.py` and fix any drift. Write down what differed here.
- Time `prep_sponsor_call` against real APIs (logs show per-source `ms`). Note the slowest source.
- Revoke the HubSpot token mid-demo and confirm the `auth` message reads well to a non-engineer.
- Leave the Google app in Testing for 8 days and record the real expiry message (good interview story).
