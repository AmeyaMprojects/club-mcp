"""HubSpot CRM: sponsors are companies, sponsorship asks are deals.

Auth: a private app access token (Bearer). Read scopes the server needs:
crm.objects.companies.read, crm.objects.contacts.read, crm.objects.deals.read.
"""

from __future__ import annotations

from typing import Any

from ..clubdata import HUBSPOT_TO_STAGE, STAGE_TO_HUBSPOT
from .base import HttpSource

BASE_URL = "https://api.hubapi.com"
DEAL_PROPS = ["dealname", "amount", "dealstage", "closedate"]


class HubSpotSource(HttpSource):
    name = "hubspot"
    auth_hint = "HubSpot token is missing scopes, expired or revoked. Check HUBSPOT_TOKEN."

    def __init__(self, client, token: str, **kwargs: Any):
        super().__init__(client, **kwargs)
        self._token = token

    async def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    async def ping(self) -> None:
        await self.request("GET", f"{BASE_URL}/crm/v3/objects/companies", params={"limit": 1})

    async def find_company(self, query: str) -> dict[str, Any] | None:
        # `query` searches HubSpot's default searchable properties (name, domain, website), which copes
        # with partial names like "Acme" better than a CONTAINS_TOKEN filter on a multi-word name.
        data = await self.request(
            "POST",
            f"{BASE_URL}/crm/v3/objects/companies/search",
            json={"query": query, "properties": ["name", "domain"], "limit": 5},
        )
        results = data.get("results") or []
        if not results:
            return None
        wanted = query.strip().lower()
        best = next((r for r in results if (r["properties"].get("name") or "").lower() == wanted), results[0])
        props = best["properties"]
        return {"id": str(best["id"]), "name": props.get("name") or "", "domain": props.get("domain") or ""}

    async def company_contacts(self, company_id: str) -> list[dict[str, str]]:
        data = await self.request(
            "POST",
            f"{BASE_URL}/crm/v3/objects/contacts/search",
            json={
                "filterGroups": [
                    {"filters": [{"propertyName": "associations.company", "operator": "EQ", "value": company_id}]}
                ],
                "properties": ["firstname", "lastname", "email", "jobtitle"],
                "limit": 20,
            },
        )
        contacts = []
        for r in data.get("results") or []:
            p = r["properties"]
            name = " ".join(x for x in (p.get("firstname"), p.get("lastname")) if x)
            contacts.append({"name": name, "email": p.get("email") or "", "title": p.get("jobtitle") or ""})
        return contacts

    async def company_deals(self, company_id: str, company_name: str) -> list[dict[str, Any]]:
        data = await self.request(
            "POST",
            f"{BASE_URL}/crm/v3/objects/deals/search",
            json={
                "filterGroups": [
                    {"filters": [{"propertyName": "associations.company", "operator": "EQ", "value": company_id}]}
                ],
                "properties": DEAL_PROPS,
                "sorts": [{"propertyName": "closedate", "direction": "DESCENDING"}],
                "limit": 50,
            },
        )
        return [_deal(r, company_name) for r in data.get("results") or []]

    async def list_deals(self, stage: str | None = None) -> list[dict[str, Any]]:
        body: dict[str, Any] = {
            "properties": DEAL_PROPS,
            "sorts": [{"propertyName": "closedate", "direction": "ASCENDING"}],
            "limit": 100,
        }
        if stage:
            body["filterGroups"] = [
                {"filters": [{"propertyName": "dealstage", "operator": "EQ", "value": STAGE_TO_HUBSPOT[stage]}]}
            ]
        data = await self.request("POST", f"{BASE_URL}/crm/v3/objects/deals/search", json=body)
        results = data.get("results") or []
        names = await self._company_names_for_deals([str(r["id"]) for r in results])
        return [_deal(r, names.get(str(r["id"]), "")) for r in results]

    async def _company_names_for_deals(self, deal_ids: list[str]) -> dict[str, str]:
        """Deal search results carry no associations, so look them up in two batch calls."""
        if not deal_ids:
            return {}
        assoc = await self.request(
            "POST",
            f"{BASE_URL}/crm/v4/associations/deals/companies/batch/read",
            json={"inputs": [{"id": d} for d in deal_ids]},
        )
        deal_to_company: dict[str, str] = {}
        for row in assoc.get("results") or []:
            targets = row.get("to") or []
            if targets:
                deal_to_company[str(row["from"]["id"])] = str(targets[0]["toObjectId"])
        company_ids = sorted(set(deal_to_company.values()))
        if not company_ids:
            return {}
        companies = await self.request(
            "POST",
            f"{BASE_URL}/crm/v3/objects/companies/batch/read",
            json={"inputs": [{"id": c} for c in company_ids], "properties": ["name"]},
        )
        company_names = {str(c["id"]): c["properties"].get("name") or "" for c in companies.get("results") or []}
        return {deal: company_names.get(company, "") for deal, company in deal_to_company.items()}


def _deal(result: dict[str, Any], company: str) -> dict[str, Any]:
    p = result["properties"]
    raw_amount = p.get("amount")
    try:
        amount = float(raw_amount) if raw_amount not in (None, "") else None
    except ValueError:
        amount = None
    stage_id = p.get("dealstage") or ""
    return {
        "name": p.get("dealname") or "",
        "amount": amount,
        "stage": HUBSPOT_TO_STAGE.get(stage_id, stage_id),
        # closedate comes back as an ISO timestamp; the date part is all the club cares about.
        "close_date": (p.get("closedate") or "")[:10] or None,
        "company": company,
    }
