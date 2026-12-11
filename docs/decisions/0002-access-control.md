# 0002: Role-based access, fail closed, refuse visibly

Status: accepted, 2026-12-11. *(Draft written with Claude. Rewrite it in your own words.)*

## Context

Sponsorship amounts and payment status are sensitive, even inside a club: general members shouldn't see what
each company pays. Officers turn over every year, so removing access has to be trivial.

## Decision

- Four roles (president, treasurer, officer, member) mapped to permissions in code, and users mapped to
  roles in `config/users.toml`.
- **Fail closed.** Unknown user, unknown role, or a missing users file means no permissions. Unlabeled
  calendar events count as officers-only.
- **Refuse visibly.** All tools stay listed. A call the role can't make returns a plain-English refusal that
  says who *can* make it, and is written to an audit log. When a role can use a tool but not see every field
  (an officer prepping a sponsor call), the fields are removed and named in `withheld`.

## Alternatives considered

1. **Hide tools the role can't use.** Smaller attack surface, but then the assistant just says "I can't do
   that" with no reason, and the non-technical user can't tell a permission problem from a bug. Rejected. The
   refusal message is the better experience, and access is still enforced server-side on every call.
2. **Let the model decide what to show.** Never. Redaction happens in code before the data reaches the model.

## Consequences

- Identity is whatever `CLUB_MCP_USER` says at launch: fine for one officer's laptop, wrong for a shared
  deployment. A shared version needs the HTTP transport with OAuth, mapping each token to a role. Listed in
  the README's known limits.
- Removing a graduating officer means deleting one entry. Nothing else changes.
