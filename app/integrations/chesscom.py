"""Chess.com rating history, from the public API (no login needed).

Chess.com has no rating-history endpoint, so the history is read from the player's games:
  GET https://api.chess.com/pub/player/{name}/games/archives  -> {"archives": [month URLs]}
  GET <month URL>                                             -> {"games": [...]}
Every rated standard-chess game gives the player's rating after that game.

Only the last MONTHS months are read. Finished months never change, so they are cached
for a long time; the current month and the list of months are refreshed every 10 minutes.
Chess.com asks for requests one at a time, so the months are read in order, not in parallel.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from urllib.parse import quote

from app.integrations.base import TTLCache, client, get_json

ARCHIVES_URL = "https://api.chess.com/pub/player/{name}/games/archives"
MONTHS = 24
TIME_CONTROLS = ("bullet", "blitz", "rapid")  # "daily" (correspondence) isn't charted

# (end_time, "YYYY-MM-DD", time control, rating)
Point = tuple[int, str, str, int]

_months = TTLCache(seconds=30 * 24 * 3600, max_items=5000)  # finished months
_results = TTLCache(seconds=600)


def points_from_games(games: list[dict], username: str) -> list[Point]:
    me = username.lower()
    points: list[Point] = []
    for game in games or []:
        tc = game.get("time_class")
        if tc not in TIME_CONTROLS or game.get("rules") != "chess" or not game.get("rated"):
            continue
        white, black = game.get("white") or {}, game.get("black") or {}
        if str(white.get("username", "")).lower() == me:
            side = white
        elif str(black.get("username", "")).lower() == me:
            side = black
        else:
            continue
        rating, end = side.get("rating"), game.get("end_time")
        if not isinstance(rating, int) or not isinstance(end, int):
            continue
        day = datetime.fromtimestamp(end, UTC).date().isoformat()
        points.append((end, day, tc, rating))
    return points


def build_series(points: list[Point]) -> list[dict]:
    """One point per day and time control: the rating after the day's last game."""
    by_tc: dict[str, dict[str, int]] = {}
    for _end, day, tc, rating in sorted(points):
        by_tc.setdefault(tc, {})[day] = rating
    return [
        {"platform": "chesscom", "time_control": tc,
         "points": [[d, r] for d, r in sorted(by_tc[tc].items())]}
        for tc in TIME_CONTROLS
        if tc in by_tc
    ]


async def get_rating_history(username: str) -> list[dict]:
    key = username.lower()
    if (cached := _results.get(key)) is not None:
        return cached
    today = date.today()
    this_month = f"/{today.year}/{today.month:02d}"
    points: list[Point] = []
    async with client() as http:
        archives = await get_json(http, ARCHIVES_URL.format(name=quote(key, safe="")))
        for url in (archives.get("archives") or [])[-MONTHS:]:
            finished = not url.endswith(this_month)
            month_points = _months.get(url) if finished else None
            if month_points is None:
                data = await get_json(http, url)
                month_points = points_from_games(data.get("games"), username)
                if finished:
                    _months.put(url, month_points)
            points.extend(month_points)
    series = build_series(points)
    _results.put(key, series)
    return series
