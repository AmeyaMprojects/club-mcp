# Design: Larkspur Robotics Club MCP server

Status: built (v0.1). Written 2026-12-11.

## Why

Portfolio project for Forward Deployed Engineer roles. It has to show what an FDE does every day: build an
agent-facing integration inside messy, real systems, for a user who is not an engineer, and keep working when
one of those systems misbehaves.

The user is the officer team of a (fictional) campus robotics club. Officers change every year and context is
lost at each handover: who promised money, who was invoiced, what was decided. The club's information is
spread across three tools the officers already use. The server lets an assistant answer questions across all
three, so the officers don't have to remember which tool holds what.

## Who and what

Persona: Maya Okafor, club president, economics major. She asks things like:

- "Prep me for Friday's call with Acme."
- "Who said yes to sponsoring but was never invoiced?"
- "What did we decide about the BuildNight budget?"
- "What's on this week?" (any member can ask this one)

## Sources

| Source | Holds | Auth | Real-world snag it brings |
|---|---|---|---|
| HubSpot (free CRM) | Sponsors (companies), contacts, sponsorship asks (deals) | Private app access token | Search API limit (about 5 requests/second), burst limits, 429s |
| Google Calendar + Gmail | Club events, officer meetings, sponsor email threads | OAuth 2.0, installed-app flow | Refresh tokens die after 7 days while the app is in Testing; Google sometimes reports rate limits as 403 |
| Notion | Meeting notes, event plans, handover guide | Internal integration token | Integration sees only pages shared with it; search API matches titles, not page text; about 3 requests/second |

Deal stages map onto HubSpot's default pipeline so nothing custom has to be created in the CRM:

| Club stage | HubSpot stage id |
|---|---|
| asked | appointmentscheduled |
| in_talks | qualifiedtobuy |
| committed | contractsent |
| paid | closedwon |
| declined | closedlost |

"Committed but not paid, and the expected payment date has passed" is flagged as `payment_overdue`.

## Goals

- Seven read-only tools that answer the persona's questions, one of them across all three sources.
- Each source fails on its own. If HubSpot is down, calendar and notes still answer, and the reply says what's
  missing and why.
- Role-based access: president and treasurer see money; officers see everything else; members see member events.
- Runs with zero accounts (fixture mode) so a reviewer can try it in two minutes, and against real accounts
  (live mode) with seed scripts that load the same fake club.
- Tests that cover failure isolation, retries, access control and response parsing, with no network.

## Non-goals

- Writing to any source from the server (no sending email, no editing deals). See anti-goals.
- Multi-tenant hosting, a web UI, or real student data.
- Full-text search at scale over Notion.

## Anti-goals (would count as failure even if it "works")

- An email in the inbox can make the assistant do something. Email text is untrusted input; the server has no
  tool that sends, forwards or deletes, so a prompt-injection email can't cause harm through this server.
- A member can see sponsorship amounts.
- One slow source makes every answer slow or fail.
- Secrets or email bodies end up in logs or in the repo.

## Approaches considered

1. **One MCP server, three source clients, read-only (chosen).** Small, easy to demo, every failure mode is in
   one process and visible in one log.
2. **Three separate MCP servers, one per source.** Isolation for free, but the cross-source question ("prep me
   for Acme") would have to be stitched together by the model, and there is no single place for access control.
3. **Use existing community MCP servers for each tool and only write glue.** Fastest, but shows the least, and
   their access control and failure behavior are not mine to explain.

## How it works

```
MCP client (a desktop assistant app, an IDE, or MCP Inspector)
        │ stdio
        ▼
server.py  ── tools: whoami, source_status, upcoming_events, search_meeting_notes,
        │          recent_sponsor_emails, list_sponsorships, prep_sponsor_call
        ▼
service.py ── access checks (access.py), per-source timeout + error capture, redaction
        │
        ├── sources/hubspot.py   ┐
        ├── sources/google.py    ├─ live clients over httpx, shared retry/error mapping (sources/base.py)
        ├── sources/notion.py    ┘
        └── sources/fixtures.py  ── same interface, backed by seed/club.json
```

- Every source call goes through one wrapper: timeout, retry on 429/5xx honoring `Retry-After` (capped),
  401/403 mapped to "auth" with a fix-it hint, everything else mapped to "unavailable". The service never lets
  a source exception escape a tool; it turns it into an entry in `unavailable`.
- Identity comes from `CLUB_MCP_USER` at startup, looked up in `config/users.toml`. Unknown user: no access.
- Logs go to stderr (stdout belongs to the MCP protocol). They record tool, user, role, source, HTTP status and
  latency. They never record tokens, query strings, or email text.

## Calls made by the builder (not by the user)

- Python + official MCP SDK v2 (`MCPServer`), httpx for HTTP, google-auth for OAuth.
- Events carry an `audience` extended property (`members` or `officers`). Unlabeled events are treated as
  officers-only (fail closed).
- Gmail returns only headers and the snippet, never the full body. Snippets are HTML-unescaped.
- Notion text search is done locally over pages under one root page, capped at 40 pages, with a cache keyed by
  `last_edited_time`.
- Seed scripts are idempotent (stable seed ids) and use write scopes that are never saved to disk. The server's
  stored Google token holds only read-only scopes.

## Known limits

See README "Known limits".
