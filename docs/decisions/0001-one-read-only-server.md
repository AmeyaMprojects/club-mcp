# 0001: One read-only MCP server over three sources

Status: accepted, 2026-12-11. *(Draft written with Claude. Rewrite it in your own words before you show it to
anyone: interviewers will ask you to defend every line.)*

## Context

Club officers need answers that span three tools: sponsor deals in HubSpot, events and email in Google, and
meeting notes in Notion. The most useful question ("prep me for my call with Acme") needs all of them at once.
The officers aren't engineers, so the assistant has to explain gaps in plain language rather than fail.

The inbox is the riskiest input: anyone can email the club, and an email can contain instructions aimed at the
assistant.

## Decision

Build **one** MCP server with a client per source, and make **every tool read-only**.

- The cross-source tool (`prep_sponsor_call`) runs the sources concurrently, each under its own timeout, and
  returns whatever answered plus an `unavailable` list for what didn't.
- No tool sends, forwards, edits or deletes. The stored Google token has read-only scopes.

## Alternatives considered

1. **Three servers, one per source.** Isolation comes for free, but the model would have to stitch the Acme
   answer together across three servers, access control would live in three places, and the demo would need
   three configs. Rejected.
2. **Existing community MCP servers plus glue.** Fastest to build, but I couldn't explain or guarantee their
   failure handling or access control, and that's the part this project exists to show. Rejected.
3. **Include write tools** (e.g. "send the invoice email"). Useful, but it puts private data, untrusted email
   and a way to send data out in one agent. A single injected email could then leak the inbox. Rejected for
   v1. If added later: a separate server or tool behind explicit human confirmation, with the recipient fixed
   by code rather than chosen by the model.

## Consequences

- One process and one log show every failure mode, which makes debugging and the demo simple.
- A bug in one source client could in principle affect the process. Mitigated by catching every exception at
  the source boundary and returning it as `bad_response` (tested).
- The assistant can tell officers what to do but can't do it for them. That's acceptable for v1, and the
  safety argument is easy to explain.
