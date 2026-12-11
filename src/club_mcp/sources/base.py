"""Shared HTTP plumbing for every live source.

One place decides what an upstream failure means, so every tool reports failures the same way:

    auth            token missing, expired or revoked (401, most 403s)
    rate_limited    429, or a Google 403 whose reason is a rate limit, after retries ran out
    unavailable     timeouts, network errors, 5xx after retries
    not_found       404
    not_configured  live mode was asked for but a credential or id is missing
    bad_response    anything else we did not expect
"""

from __future__ import annotations

import asyncio
import email.utils
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

import httpx

log = logging.getLogger("club_mcp.sources")

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
GOOGLE_RATE_LIMIT_REASONS = ("rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded")


class SourceError(Exception):
    """A source could not answer. Carries a machine-readable kind and a human-readable detail."""

    def __init__(self, source: str, kind: str, detail: str):
        super().__init__(f"{source}: {kind}: {detail}")
        self.source = source
        self.kind = kind
        self.detail = detail

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "reason": self.kind, "detail": self.detail}


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After is either a number of seconds or an HTTP date."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


class HttpSource:
    """Base class for live sources. Subclasses set `name` and implement `auth_headers`."""

    name = "source"
    auth_hint = "check the credentials in your environment"

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        max_retries: int = 2,
        max_retry_wait: float = 8.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.client = client
        self.max_retries = max_retries
        self.max_retry_wait = max_retry_wait
        self._sleep = sleep

    async def auth_headers(self) -> dict[str, str]:
        return {}

    def _is_rate_limit_403(self, resp: httpx.Response) -> bool:
        if resp.status_code != 403:
            return False
        text = resp.text
        return any(reason in text for reason in GOOGLE_RATE_LIMIT_REASONS)

    async def request(self, method: str, url: str, **kwargs: Any) -> Any:
        attempt = 0
        extra_headers = kwargs.pop("headers", {})
        while True:
            # Re-read auth headers on every attempt: a Google token may have been refreshed meanwhile.
            headers = {**(await self.auth_headers()), **extra_headers}
            started = time.monotonic()
            try:
                resp = await self.client.request(method, url, headers=headers, **kwargs)
            except httpx.TimeoutException as exc:
                log.warning("source=%s %s %s outcome=timeout", self.name, method, _path(url))
                raise SourceError(self.name, "unavailable", "request timed out") from exc
            except httpx.TransportError as exc:
                log.warning("source=%s %s %s outcome=network_error", self.name, method, _path(url))
                raise SourceError(self.name, "unavailable", f"network error ({type(exc).__name__})") from exc

            elapsed_ms = int((time.monotonic() - started) * 1000)
            log.info("source=%s %s %s status=%s ms=%s", self.name, method, _path(url), resp.status_code, elapsed_ms)

            rate_limited = resp.status_code == 429 or self._is_rate_limit_403(resp)
            if rate_limited or resp.status_code in RETRYABLE_STATUS:
                wait = parse_retry_after(resp.headers.get("Retry-After"))
                if wait is None:
                    wait = 0.5 * (2**attempt)
                if attempt < self.max_retries and wait <= self.max_retry_wait:
                    attempt += 1
                    log.info("source=%s retry=%s wait_s=%.1f", self.name, attempt, wait)
                    await self._sleep(wait)
                    continue
                if rate_limited:
                    raise SourceError(self.name, "rate_limited", f"rate limited (asked to wait {wait:.0f}s)")
                raise SourceError(self.name, "unavailable", f"upstream error {resp.status_code}")

            if resp.status_code in (401, 403):
                raise SourceError(self.name, "auth", f"{resp.status_code} from {self.name}: {self.auth_hint}")
            if resp.status_code == 404:
                raise SourceError(self.name, "not_found", f"404 for {_path(url)}")
            if resp.status_code >= 400:
                raise SourceError(self.name, "bad_response", f"unexpected status {resp.status_code}")
            if resp.status_code == 204 or not resp.content:
                return {}
            try:
                return resp.json()
            except ValueError as exc:
                raise SourceError(self.name, "bad_response", "response was not JSON") from exc


class NotConfiguredSource:
    """Stands in for a live source whose credentials are missing, so the server still starts."""

    def __init__(self, name: str, missing: str):
        self.name = name
        self.missing = missing

    def __getattr__(self, attr: str):
        async def _fail(*args: Any, **kwargs: Any):
            raise SourceError(self.name, "not_configured", f"missing {self.missing}")

        return _fail


def _path(url: str) -> str:
    """Log only the path. Query strings can carry search terms or email addresses."""
    return httpx.URL(url).path if "://" in url else url.split("?", 1)[0]
