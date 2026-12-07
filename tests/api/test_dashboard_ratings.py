"""Dashboard rating history from the linked Lichess / Chess.com / FIDE accounts.
The platforms are faked here: tests never call the real websites."""

import asyncio
import html
from datetime import UTC, date, datetime

import pytest

from app.database import SessionLocal
from app.integrations import base, chesscom, fide, lichess, ssf
from app.models import User
from app.services import ratings
from tests.api.test_rounds import client_for, make_user


def link(username: str, **accounts) -> None:
    with SessionLocal() as db:
        user = db.query(User).filter_by(username=username).one()
        for column, value in accounts.items():
            setattr(user, column, value)
        db.commit()


# ---------------------------------------------------------------- reading the platforms' answers

def test_lichess_history_is_parsed():
    data = [
        {"name": "Blitz", "points": [[2026, 0, 31, 1650], [2026, 0, 31, 1662], [2026, 10, 2, 1700]]},
        {"name": "puzzle", "points": [[2026, 0, 1, 2100]]},  # not charted
        {"name": "ultraBullet", "points": [[2026, 0, 1, 2100]]},
        {"name": "classical", "points": []},
    ]
    assert lichess.parse_rating_history(data) == [
        {"platform": "lichess", "time_control": "blitz",
         "points": [["2026-01-31", 1662], ["2026-11-02", 1700]]},  # month 0 = January
    ]


def game(white, black, rating_w, rating_b, when, time_class="blitz", rated=True, rules="chess"):
    return {
        "time_class": time_class, "rated": rated, "rules": rules,
        "end_time": int(datetime(*when, tzinfo=UTC).timestamp()),
        "white": {"username": white, "rating": rating_w},
        "black": {"username": black, "rating": rating_b},
    }


def test_chesscom_history_comes_from_the_games():
    games = [
        game("Me", "x", 1400, 1500, (2026, 3, 1, 10)),
        game("y", "me", 1500, 1412, (2026, 3, 1, 12)),  # same day: the later game counts
        game("me", "z", 1300, 1300, (2026, 3, 2), time_class="rapid"),
        game("me", "z", 999, 999, (2026, 3, 3), rated=False),
        game("me", "z", 999, 999, (2026, 3, 3), rules="chess960"),
        game("me", "z", 999, 999, (2026, 3, 3), time_class="daily"),
        game("other", "z", 999, 999, (2026, 3, 3)),
    ]
    assert chesscom.build_series(chesscom.points_from_games(games, "ME")) == [
        {"platform": "chesscom", "time_control": "blitz", "points": [["2026-03-01", 1412]]},
        {"platform": "chesscom", "time_control": "rapid", "points": [["2026-03-02", 1300]]},
    ]


@pytest.fixture
def fake_web(monkeypatch):
    """Fake answers for base.get_json: {url: json or exception}; unknown URLs give 404."""
    answers: dict[str, object] = {}
    calls: list[str] = []

    async def fake_get_json(_http, url):
        calls.append(url)
        answer = answers.get(url, base.AccountNotFound(url))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(lichess, "get_json", fake_get_json)
    monkeypatch.setattr(chesscom, "get_json", fake_get_json)
    monkeypatch.setattr(ssf, "get_json", fake_get_json)
    ssf._months.clear()
    ssf._results.clear()
    lichess._cache.clear()
    chesscom._results.clear()
    chesscom._months.clear()
    return answers, calls


def test_chesscom_reads_the_months_in_turn_and_caches_finished_ones(fake_web):
    answers, calls = fake_web
    old = "https://api.chess.com/pub/player/me/games/2020/01"
    answers["https://api.chess.com/pub/player/me/games/archives"] = {"archives": [old]}
    answers[old] = {"games": [game("me", "x", 1400, 1500, (2020, 1, 5))]}
    first = asyncio.run(chesscom.get_rating_history("Me"))
    chesscom._results.clear()  # the per-user result expires; the finished month doesn't
    assert asyncio.run(chesscom.get_rating_history("Me")) == first
    assert calls.count(old) == 1
    assert first[0]["points"] == [["2020-01-05", 1400]]


# ---------------------------------------------------------------- the dashboard

def test_dashboard_button_goes_to_the_account_page():
    page = client_for(make_user()).get("/").text
    assert 'href="/account#chess-accounts"' in page
    assert "/settings/accounts" not in page
    assert 'data-src="/dashboard/ratings"' not in page  # nothing linked: nothing to load
    assert 'id="chess-accounts"' in client_for(make_user()).get("/account").text


def test_dashboard_loads_ratings_when_accounts_are_linked():
    user = make_user()
    link(user, lichess_username="Someone")
    page = html.unescape(client_for(user).get("/").text)
    assert 'data-src="/dashboard/ratings"' in page
    assert "Linked accounts" in page
    assert "Fetching from Lichess…" in page


def test_ratings_endpoint_combines_platforms_and_reports_problems(monkeypatch):
    async def lichess_ok(name):
        return [{"platform": "lichess", "time_control": "blitz", "points": [["2026-01-01", 1500]]}]

    async def chesscom_down(name):
        raise base.PlatformUnavailable("HTTP 429")

    async def fide_missing(fide_id):
        raise fide.FidePlayerNotFound(fide_id)

    monkeypatch.setitem(ratings.FETCHERS, "lichess", lichess_ok)
    monkeypatch.setitem(ratings.FETCHERS, "chesscom", chesscom_down)
    monkeypatch.setitem(ratings.FETCHERS, "fide", fide_missing)
    user = make_user()
    link(user, lichess_username="Someone", chesscom_username="someone", fide_id="123")
    data = client_for(user).get("/dashboard/ratings").json()
    assert data["series"] == [
        {"platform": "lichess", "time_control": "blitz", "points": [["2026-01-01", 1500]]}]
    assert data["problems"] == [
        "Chess.com couldn't be reached, so those ratings aren't shown. Try again later.",
        "No ELO rating history was found for the ID 123. Check the FIDE/SSF ID on My account.",
    ]


def test_ratings_endpoint_with_nothing_linked_asks_nobody(monkeypatch):
    async def must_not_run(name):
        raise AssertionError("no account is linked")

    for key in ratings.FETCHERS:
        monkeypatch.setitem(ratings.FETCHERS, key, must_not_run)
    assert client_for(make_user()).get("/dashboard/ratings").json() == {
        "series": [], "problems": [], "sources": []}


# ---------------------------------------------------------------- Lichess without full history

def test_lichess_fallback_uses_activity_and_current_ratings():
    profile = {"username": "Hidden_History", "perfs": {
        "blitz": {"games": 338, "rating": 1547},
        "bullet": {"games": 43, "rating": 1396, "prov": True},
        "correspondence": {"games": 0, "rating": 1500},  # not charted
        "rapid": {"games": 0, "rating": 1500},  # never played: no point
    }}
    day = lambda y, m, d: int(datetime(y, m, d, tzinfo=UTC).timestamp() * 1000)  # noqa: E731
    activity = [
        {"interval": {"start": day(2026, 11, 18)}, "games": {"blitz": {"rp": {"before": 1564, "after": 1547}}}},
        {"interval": {"start": day(2026, 11, 17)}, "games": {"blitz": {"rp": {"before": 1546, "after": 1564}}}},
        {"interval": {"start": day(2026, 11, 16)}, "puzzles": {}},
    ]
    assert lichess.recent_ratings(profile, activity, today=date(2026, 12, 7)) == [
        {"platform": "lichess", "time_control": "bullet", "points": [["2026-12-07", 1396]]},
        {"platform": "lichess", "time_control": "blitz",
         "points": [["2026-11-17", 1564], ["2026-11-18", 1547], ["2026-12-07", 1547]]},
    ]


def test_lichess_empty_history_falls_back_with_a_note(fake_web):
    answers, _ = fake_web
    answers["https://lichess.org/api/user/Hidden_History/rating-history"] = []
    answers["https://lichess.org/api/user/Hidden_History"] = {
        "username": "Hidden_History", "perfs": {"rapid": {"games": 5, "rating": 1677}}}
    answers["https://lichess.org/api/user/Hidden_History/activity"] = []
    history = asyncio.run(lichess.get_rating_history("Hidden_History"))
    assert history.series[0]["time_control"] == "rapid"
    assert history.note.startswith("Lichess doesn't share the full rating history of Hidden_History")

    user = make_user()
    link(user, lichess_username="Hidden_History")
    data = client_for(user).get("/dashboard/ratings").json()  # served from the cache
    assert data["series"] == history.series
    assert data["problems"] == [history.note]


# ---------------------------------------------------------------- FIDE via SSF

SSF = "https://member.schack.se/public/api/v1/player/fideid/1710400/date/"


def elo(day, std, rapid=0, blitz=0):
    return {"id": 1, "elo": {"rating": std, "date": day, "rapidRating": rapid, "blitzRating": blitz}}


def test_ssf_months_back_crosses_years():
    assert ssf.months_back(date(2026, 2, 17), 3) == [date(2026, 2, 1), date(2026, 1, 1), date(2025, 12, 1)]


def test_ssf_history_reads_months_until_a_year_without_rating(fake_web):
    answers, calls = fake_web
    answers[SSF + "2026-12-01"] = elo("2026-12-01", 2601, 2611, 2592)
    answers[SSF + "2026-11-01"] = elo("2026-11-01", 2596, 2611, 2592)
    answers[SSF + "2026-10-01"] = elo("2026-10-01", 2610, 0, 0)  # 0 = unrated: no point
    for month in ssf.months_back(date(2026, 9, 1), 30):
        answers.setdefault(SSF + month.isoformat(), {"id": 1, "elo": None})
    history = asyncio.run(ssf.get_rating_history("1710400", today=date(2026, 12, 7)))
    assert history.source == ssf.SOURCE
    assert history.series == [
        {"platform": "fide", "time_control": "classical",
         "points": [["2026-10-01", 2610], ["2026-11-01", 2596], ["2026-12-01", 2601]]},
        {"platform": "fide", "time_control": "rapid", "points": [["2026-11-01", 2611], ["2026-12-01", 2611]]},
        {"platform": "fide", "time_control": "blitz", "points": [["2026-11-01", 2592], ["2026-12-01", 2592]]},
    ]
    assert len(calls) == 1 + 12 + 12  # the first batch had ratings, the second none: stop

    calls.clear()
    ssf._results.clear()  # a new month's list: only the current month is asked again
    asyncio.run(ssf.get_rating_history("1710400", today=date(2026, 12, 7)))
    assert calls == [SSF + "2026-12-01"]


def test_fide_ids_unknown_to_ssf_use_the_fide_website(fake_web, monkeypatch):
    async def from_fide(fide_id):
        return [{"platform": "fide", "time_control": "classical", "points": [["2026-12-01", 2830]]}]

    monkeypatch.setattr(fide, "get_rating_history", from_fide)
    result = asyncio.run(ratings.fide_history("1503014"))  # SSF answers 404
    assert result[0]["points"] == [["2026-12-01", 2830]]


def test_ssf_is_credited_under_the_chart(fake_web):
    answers, _ = fake_web
    answers[SSF + date.today().replace(day=1).isoformat()] = elo("2026-12-01", 2601)
    user = make_user()
    link(user, fide_id="1710400")
    data = client_for(user).get("/dashboard/ratings").json()
    assert data["sources"] == [ssf.SOURCE]
    assert 'id="rating-sources"' in client_for(user).get("/").text


def test_an_ssf_member_id_works_too(fake_web):
    answers, calls = fake_web
    member = "https://member.schack.se/public/api/v1/player/348805/date/"
    answers[member + "2026-12-01"] = elo("2026-12-01", 2601)
    history = asyncio.run(ssf.get_rating_history("348805", today=date(2026, 12, 7)))
    assert history.series[0]["points"] == [["2026-12-01", 2601]]
    assert calls[0] == "https://member.schack.se/public/api/v1/player/fideid/348805/date/2026-12-01"
    assert all(url.startswith(member) for url in calls[1:])  # then only as a member ID


def test_dashboard_says_elo_and_account_says_fide_ssf():
    user = make_user()
    assert '>ELO</button>' in client_for(user).get("/").text
    assert "FIDE/SSF ID" in client_for(user).get("/account").text
