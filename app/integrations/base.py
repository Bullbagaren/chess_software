"""Shared bits for reading public data from Lichess and Chess.com."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

# A generic client name: no personal details are sent to the platforms
USER_AGENT = "chess-software (self-hosted club server)"
TIMEOUT = httpx.Timeout(15.0)


@dataclass
class History:
    """Rating series from a platform. `note`: shown when only part of the history was
    shared. `source`: credit shown under the chart when the data's terms ask for it."""

    series: list[dict]
    note: str | None = None
    source: str | None = None


class PlatformUnavailable(Exception):
    """The platform couldn't be reached, was rate limited or answered something unexpected."""


class AccountNotFound(Exception):
    """The platform has no (open) account with this name."""


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=TIMEOUT,
        follow_redirects=True,
    )


async def get_json(http: httpx.AsyncClient, url: str) -> Any:
    try:
        resp = await http.get(url)
    except httpx.HTTPError as exc:
        raise PlatformUnavailable(f"{url}: {exc}") from exc
    if resp.status_code in (404, 410):
        raise AccountNotFound(url)
    if resp.status_code != 200:
        raise PlatformUnavailable(f"{url}: HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise PlatformUnavailable(f"{url}: not JSON") from exc


class TTLCache:
    """A small in-memory cache, so the dashboard doesn't ask the platforms on every visit."""

    def __init__(self, seconds: float, max_items: int = 500):
        self.seconds = seconds
        self.max_items = max_items
        self._items: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any) -> Any | None:
        hit = self._items.get(key)
        if hit is None:
            return None
        stored, value = hit
        if time.monotonic() - stored > self.seconds:
            del self._items[key]
            return None
        return value

    def put(self, key: Any, value: Any) -> None:
        if len(self._items) >= self.max_items:
            del self._items[next(iter(self._items))]  # drop the oldest
        self._items[key] = (time.monotonic(), value)

    def clear(self) -> None:
        self._items.clear()
