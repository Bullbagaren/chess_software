"""FIDE rating integration.

FIDE has no official public API, so this reads the public pages on ratings.fide.com:
  - https://ratings.fide.com/profile/{fide_id}         -> player name + current ratings
  - https://ratings.fide.com/profile/{fide_id}/chart   -> monthly rating history table

If FIDE changes its page layout, the regular expressions below are the place to fix.
"""

import html
import re
from dataclasses import dataclass
from datetime import date

import httpx

BASE_URL = "https://ratings.fide.com"
USER_AGENT = "chess-software (self-hosted)"
TIMEOUT = httpx.Timeout(15.0)

# FIDE's "standard" rating is shown as the "classical" series in the app,
# so colors and tiles line up with the other platforms.
TIME_CONTROLS = ("classical", "rapid", "blitz")

_MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1
)}

_NAME_RE = re.compile(r'<h1 class="player-title">(.*?)</h1>', re.S)
_CURRENT_RE = {
    "classical": re.compile(r'class="profile-standart[^"]*">.*?<p>\s*(\d+)\s*</p>', re.S),
    "rapid": re.compile(r'class="profile-rapid[^"]*">.*?<p>\s*(\d+)\s*</p>', re.S),
    "blitz": re.compile(r'class="profile-blitz[^"]*">.*?<p>\s*(\d+)\s*</p>', re.S),
}
# One table row: period, std rating, std games, rapid, rapid games, blitz, blitz games
_ROW_RE = re.compile(
    r"<td width=75[^>]*>(.*?)</td>" + r"\s*<td[^>]*>(.*?)</td>" * 6,
    re.S,
)


class FideError(Exception):
    """FIDE could not be reached or returned something unexpected."""


class FidePlayerNotFound(FideError):
    """No FIDE player exists with this ID."""


@dataclass
class FideProfile:
    fide_id: str
    name: str
    ratings: dict[str, int | None]  # time_control -> current rating (None = unrated)


def _clean(cell: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", cell)).replace("\xa0", " ").strip()


def _to_int(cell: str) -> int | None:
    text = _clean(cell)
    return int(text) if text.isdigit() and int(text) > 0 else None


def _parse_period(text: str) -> date | None:
    """'2026-Nov' -> date(2026, 11, 1)."""
    try:
        year, month = _clean(text).split("-")
        return date(int(year), _MONTHS[month[:3].title()], 1)
    except (ValueError, KeyError):
        return None


def _validate_id(fide_id: str) -> str:
    fide_id = str(fide_id).strip()
    if not fide_id.isdigit():
        raise FidePlayerNotFound(f"Invalid FIDE ID: {fide_id!r}")
    return fide_id


async def _get(client: httpx.AsyncClient, path: str) -> str:
    try:
        resp = await client.get(BASE_URL + path)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise FideError(f"Could not reach ratings.fide.com: {exc}") from exc
    return resp.text


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True
    )


async def get_profile(fide_id: str) -> FideProfile:
    fide_id = _validate_id(fide_id)
    async with _client() as client:
        page = await _get(client, f"/profile/{fide_id}")

    name_match = _NAME_RE.search(page)
    if not name_match:
        raise FidePlayerNotFound(f"No FIDE player with ID {fide_id}")

    ratings: dict[str, int | None] = {}
    for tc, pattern in _CURRENT_RE.items():
        m = pattern.search(page)
        ratings[tc] = int(m.group(1)) if m and int(m.group(1)) > 0 else None

    return FideProfile(fide_id=fide_id, name=_clean(name_match.group(1)), ratings=ratings)


async def get_rating_history(fide_id: str) -> list[dict]:
    """Monthly rating history in the same shape the dashboard chart uses:

    [{"platform": "fide", "time_control": "classical", "points": [["2026-11-01", 1950], ...]}, ...]
    Points are sorted oldest -> newest; months without a rating are skipped.
    """
    fide_id = _validate_id(fide_id)
    async with _client() as client:
        page = await _get(client, f"/profile/{fide_id}/chart")

    rows = _ROW_RE.findall(page)
    if not rows:
        raise FidePlayerNotFound(f"No FIDE rating history for ID {fide_id}")

    points: dict[str, list[list]] = {tc: [] for tc in TIME_CONTROLS}
    for period, std, _std_games, rapid, _rapid_games, blitz, _blitz_games in rows:
        day = _parse_period(period)
        if day is None:
            continue
        for tc, cell in (("classical", std), ("rapid", rapid), ("blitz", blitz)):
            rating = _to_int(cell)
            if rating is not None:
                points[tc].append([day.isoformat(), rating])

    return [
        {"platform": "fide", "time_control": tc, "points": sorted(pts)}
        for tc, pts in points.items()
        if pts
    ]
