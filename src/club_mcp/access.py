"""Who can see what.

Identity is fixed when the server starts (CLUB_MCP_USER) and looked up in config/users.toml.
Unknown users and unknown roles get no permissions: fail closed.
"""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass
from pathlib import Path

audit = logging.getLogger("club_mcp.audit")

_OFFICER = frozenset({"events:members", "events:officers", "notes", "email", "sponsors"})
PERMISSIONS: dict[str, frozenset[str]] = {
    "member": frozenset({"events:members"}),
    "officer": _OFFICER,
    "treasurer": _OFFICER | {"money"},
    "president": _OFFICER | {"money"},
}

WHO_CAN = {
    "events:members": "any club member",
    "events:officers": "an officer",
    "notes": "an officer",
    "email": "an officer",
    "sponsors": "an officer",
    "money": "the treasurer or president",
}

PLAIN = {
    "events:members": "see member events",
    "events:officers": "see officer-only events (meetings, sponsor calls)",
    "notes": "read meeting notes",
    "email": "read sponsor email",
    "sponsors": "look up sponsors and their contacts",
    "money": "see sponsorship amounts and payment status",
}


class AccessDenied(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    user_id: str
    name: str
    role: str | None

    @property
    def permissions(self) -> frozenset[str]:
        return PERMISSIONS.get(self.role or "", frozenset())

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def require(self, permission: str, tool: str) -> None:
        if self.can(permission):
            return
        audit.warning("denied user=%s role=%s tool=%s needs=%s", self.user_id, self.role, tool, permission)
        who = f"{self.name} ({self.role})" if self.role else f"'{self.user_id}' (not on the club's user list)"
        raise AccessDenied(f"Not allowed: {who} can't {PLAIN[permission]}. That needs {WHO_CAN[permission]}.")


def load_identity(user_id: str, users_file: Path) -> Identity:
    user_id = (user_id or "").strip()
    try:
        users = tomllib.loads(users_file.read_text()).get("users", {})
    except FileNotFoundError:
        audit.error("users file not found: %s", users_file)
        users = {}
    entry = users.get(user_id) if user_id else None
    if not entry or entry.get("role") not in PERMISSIONS:
        audit.warning("unknown user=%r: no access", user_id)
        return Identity(user_id or "(unset)", "unknown user", None)
    return Identity(user_id, entry.get("name", user_id), entry["role"])
