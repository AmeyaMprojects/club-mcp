from pathlib import Path

import pytest

from club_mcp.access import AccessDenied, load_identity

USERS_FILE = Path(__file__).resolve().parents[1] / "config" / "users.toml"

# (tool call, roles allowed)
MATRIX = [
    (lambda s: s.upcoming_events(), {"president", "treasurer", "officer", "member"}),
    (lambda s: s.search_meeting_notes("budget"), {"president", "treasurer", "officer"}),
    (lambda s: s.recent_sponsor_emails("Acme"), {"president", "treasurer", "officer"}),
    (lambda s: s.prep_sponsor_call("Acme"), {"president", "treasurer", "officer"}),
    (lambda s: s.list_sponsorships(), {"president", "treasurer"}),
]


@pytest.mark.parametrize("call,allowed", MATRIX)
@pytest.mark.parametrize("role", ["president", "treasurer", "officer", "member", "nobody"])
async def test_role_matrix(make_service, call, allowed, role):
    service = make_service(role)
    if role in allowed:
        await call(service)
    else:
        with pytest.raises(AccessDenied):
            await call(service)


async def test_denial_message_says_who_can(make_service):
    with pytest.raises(AccessDenied, match="treasurer or president"):
        await make_service("officer").list_sponsorships()


async def test_member_sees_only_member_events(make_service):
    member = await make_service("member").upcoming_events(days=30)
    officer = await make_service("officer").upcoming_events(days=30)
    assert member["events"], "members should still see member events"
    assert all(e["audience"] == "members" for e in member["events"])
    assert any(e["title"].startswith("Sponsor call") for e in officer["events"])
    assert not any(e["title"].startswith("Sponsor call") for e in member["events"])


async def test_officer_prep_has_no_amounts(make_service):
    result = await make_service("officer").prep_sponsor_call("Acme")
    deals = result["crm"]["deals"]
    assert deals and all("amount" not in d and "payment_overdue" not in d for d in deals)
    assert any("amounts" in w for w in result["withheld"])
    # The heads-up list must not leak the amount either.
    assert not any("$" in h for h in result["heads_up"])


async def test_president_prep_has_amounts(make_service):
    result = await make_service("president").prep_sponsor_call("Acme")
    assert result["crm"]["deals"][0]["amount"] == 2500
    assert "withheld" not in result


def test_load_identity_known_user():
    ident = load_identity("daniel", USERS_FILE)
    assert ident.role == "treasurer" and ident.can("money")


@pytest.mark.parametrize("user", ["", "  ", "mallory", "MAYA"])
def test_unknown_users_fail_closed(user):
    ident = load_identity(user, USERS_FILE)
    assert ident.role is None and ident.permissions == frozenset()


def test_unknown_role_fails_closed(tmp_path):
    f = tmp_path / "users.toml"
    f.write_text('[users.eve]\nname = "Eve"\nrole = "admin"\n')
    assert load_identity("eve", f).permissions == frozenset()


def test_missing_users_file_fails_closed(tmp_path):
    assert load_identity("maya", tmp_path / "nope.toml").role is None
