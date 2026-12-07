"""Lichess rating history, from the public API (no login needed).

  GET https://lichess.org/api/user/{name}/rating-history
  -> [{"name": "blitz", "points": [[2026, 0, 31, 1650], ...]}, ...]   (month 0 = January)

For some accounts Lichess answers that with an empty list even though the account has
rated games. Then what Lichess does share is used instead:
  GET https://lichess.org/api/user/{name}            -> current rating per time control
  GET https://lichess.org/api/user/{name}/activity   -> the last few active days, with the
                                                        rating before and after each day
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from urllib.parse import quote

from app.integrations.base import History, TTLCache, client, get_json

URL = "https://lichess.org/api/user/{name}/rating-history"
PROFILE_URL = "https://lichess.org/api/user/{name}"
ACTIVITY_URL = "https://lichess.org/api/user/{name}/activity"
TIME_CONTROLS = ("bullet", "blitz", "rapid", "classical")
PARTIAL_NOTE = (
    "Lichess doesn't share the full rating history of {name}, so only the current "
    "ratings and the last few active days are shown."
)

_cache = TTLCache(seconds=600)


def _series(by_tc: dict[str, dict[str, int]]) -> list[dict]:
    return [
        {"platform": "lichess", "time_control": tc,
         "points": [[d, r] for d, r in sorted(by_tc[tc].items())]}
        for tc in TIME_CONTROLS
        if by_tc.get(tc)
    ]


def parse_rating_history(data: list[dict]) -> list[dict]:
    """Lichess' answer -> the dashboard's series. One point per day (the last rating)."""
    by_tc: dict[str, dict[str, int]] = {}
    for entry in data or []:
        tc = str(entry.get("name", "")).lower()  # Lichess has sent both "Blitz" and "blitz"
        if tc not in TIME_CONTROLS:  # ultraBullet, correspondence, variants, puzzles: not charted
            continue
        for point in entry.get("points") or []:
            try:
                year, month, day, rating = point
                by_tc.setdefault(tc, {})[date(year, month + 1, day).isoformat()] = int(rating)
            except (TypeError, ValueError):
                continue
    return _series(by_tc)


def recent_ratings(profile: dict, activity: list[dict], today: date | None = None) -> list[dict]:
    """The fallback: each active day's closing rating, plus today's current rating."""
    by_tc: dict[str, dict[str, int]] = {}
    for entry in activity or []:
        try:
            day = datetime.fromtimestamp(entry["interval"]["start"] / 1000, UTC).date().isoformat()
        except (KeyError, TypeError, ValueError):
            continue
        for tc, games in (entry.get("games") or {}).items():
            after = (games.get("rp") or {}).get("after")
            if tc in TIME_CONTROLS and isinstance(after, int):
                by_tc.setdefault(tc, {})[day] = after
    today_iso = (today or date.today()).isoformat()
    for tc, perf in (profile.get("perfs") or {}).items():
        if tc in TIME_CONTROLS and perf.get("games") and isinstance(perf.get("rating"), int):
            by_tc.setdefault(tc, {})[today_iso] = perf["rating"]
    return _series(by_tc)


async def get_rating_history(username: str) -> History:
    key = username.lower()
    if (cached := _cache.get(key)) is not None:
        return cached
    name = quote(username, safe="")
    async with client() as http:
        series = parse_rating_history(await get_json(http, URL.format(name=name)))
        note = None
        if not series:
            profile = await get_json(http, PROFILE_URL.format(name=name))
            activity = await get_json(http, ACTIVITY_URL.format(name=name))
            series = recent_ratings(profile, activity)
            if series:
                note = PARTIAL_NOTE.format(name=profile.get("username", username))
    history = History(series, note)
    _cache.put(key, history)
    return history
