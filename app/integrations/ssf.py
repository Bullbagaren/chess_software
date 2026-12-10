"""FIDE ratings of Swedish chess players, from Sveriges Schackförbund's public API.

The player is given by FIDE ID or SSF member ID (the account field takes either):
  GET https://member.schack.se/public/api/v1/player/fideid/{fide_id}/date/{YYYY-MM-DD}
  GET https://member.schack.se/public/api/v1/player/{ssf_id}/date/{YYYY-MM-DD}
  -> {"firstName": ..., "elo": {"rating": 2601, "date": "2026-12-01",
                                "rapidRating": 2611, "blitzRating": 2592, ...} | null, ...}
The number is tried as a FIDE ID first, then as an SSF member ID. 404 for both: the
player isn't in SSF's member system (then the FIDE website is used instead).

Each request gives one month's rating list, so the history is read month by month,
backwards from now. It stops after a year without any rating (the player wasn't rated
before that) and never goes further back than MAX_MONTHS. Finished months never change and
are cached for a long time, so SSF is only asked about the newest month after that.

Terms of use (https://halvarsson.no-ip.com/wordpressssf/anvandarvillkor/): free to use,
SSF must be credited as the source where the data is shown (see SOURCE), and the API
must not be loaded unreasonably (hence the cache and at most PARALLEL requests at a time).
"""

from __future__ import annotations

import asyncio
from datetime import date

from app.integrations.base import AccountNotFound, History, TTLCache, client, get_json

BASE_URL = "https://member.schack.se/public/api/v1"
SOURCE = "FIDE ratings from Sveriges Schackförbund (member.schack.se)"
MAX_MONTHS = 120
BATCH = 12  # months asked for at a time; a batch without any rating ends the history
PARALLEL = 4

# FIDE's "standard" rating is shown as the "classical" series, as in app.integrations.fide
FIELDS = {"classical": "rating", "rapid": "rapidRating", "blitz": "blitzRating"}

# The number is tried as a FIDE ID first, then as an SSF member ID
LOOKUPS = ("player/fideid", "player")

_months = TTLCache(seconds=30 * 24 * 3600, max_items=20000)  # (lookup, id, month) -> elo
_results = TTLCache(seconds=6 * 3600)  # rating lists come out once a month


def months_back(today: date, count: int) -> list[date]:
    """The first day of this month and the `count - 1` months before it, newest first."""
    year, month = today.year, today.month
    out = []
    for _ in range(count):
        out.append(date(year, month, 1))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return out


def build_series(elos: list[dict | None]) -> list[dict]:
    points: dict[str, dict[str, int]] = {}
    for elo in elos:
        if not elo or not elo.get("date"):
            continue
        for tc, key in FIELDS.items():
            rating = elo.get(key)
            if isinstance(rating, int) and rating > 0:
                points.setdefault(tc, {})[elo["date"][:10]] = rating
    return [
        {"platform": "fide", "time_control": tc,
         "points": [[d, r] for d, r in sorted(points[tc].items())]}
        for tc in FIELDS
        if tc in points
    ]


async def get_rating_history(player_id: str, today: date | None = None) -> History:
    """`player_id`: a FIDE ID or an SSF member ID. Raises AccountNotFound when SSF knows
    neither."""
    player_id = str(player_id).strip()
    if (cached := _results.get(player_id)) is not None:
        return cached
    months = months_back(today or date.today(), MAX_MONTHS)
    this_month = months[0]
    limit = asyncio.Semaphore(PARALLEL)

    async def elo_for(http, lookup: str, month: date) -> dict | None:
        key = (lookup, player_id, month)
        if month != this_month and (hit := _months.get(key)) is not None:
            return hit or None  # {} = no rating that month
        url = f"{BASE_URL}/{lookup}/{player_id}/date/{month.isoformat()}"
        async with limit:
            try:
                player = await get_json(http, url)
            except AccountNotFound:
                if month == this_month:
                    raise  # SSF doesn't know the player by this kind of ID
                player = None  # an older month SSF has no list for: no rating then
        elo = player.get("elo") if isinstance(player, dict) else None
        if month != this_month:
            _months.put(key, elo or {})
        return elo

    async with client() as http:
        for lookup in LOOKUPS:
            try:
                elos = [await elo_for(http, lookup, this_month)]
                break
            except AccountNotFound:
                continue
        else:
            raise AccountNotFound(f"SSF knows no player with FIDE or SSF ID {player_id}")
        for start in range(1, MAX_MONTHS, BATCH):
            batch = await asyncio.gather(
                *(elo_for(http, lookup, m) for m in months[start:start + BATCH])
            )
            elos.extend(batch)
            if not any(batch):
                break
    history = History(build_series(elos), source=SOURCE)
    _results.put(player_id, history)
    return history


# ---------------------------------------------------------------- players (FIDE report)

async def player(http, player_id: str, day: date) -> dict | None:
    """SSF's data for a FIDE ID or SSF member ID on a given day; None if SSF knows neither."""
    for lookup in LOOKUPS:
        try:
            found = await get_json(http, f"{BASE_URL}/{lookup}/{player_id}/date/{day.isoformat()}")
        except AccountNotFound:
            continue
        if isinstance(found, dict):
            return found
    return None


async def search(http, first_name: str, last_name: str) -> list[dict]:
    """SSF members with this first and last name (SSF matches the start of the names)."""
    from urllib.parse import quote

    url = f"{BASE_URL}/player/fornamn/{quote(first_name, safe='')}/efternamn/{quote(last_name, safe='')}"
    try:
        found = await get_json(http, url)
    except AccountNotFound:
        return []
    return found if isinstance(found, list) else []
