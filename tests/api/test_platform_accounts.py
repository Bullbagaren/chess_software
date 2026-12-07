"""Linking Lichess / Chess.com accounts: profile links, format rules per platform,
one account per platform account, and the lookup on the platform (faked here — tests
never call the real websites)."""

import html

import httpx
import pytest

from app.config import settings
from app.database import SessionLocal
from app.models import User
from app.services import platforms
from tests.api.test_rounds import client_for, make_user


def text(response) -> str:
    return html.unescape(response.text)


def save(client, **fields):
    data = {"full_name": "", "email": f"x{id(client)}@example.com", "fide_id": "",
            "lichess_username": "", "chesscom_username": "", **fields}
    return client.post("/account/profile", data=data, follow_redirects=True)


def linked(username: str) -> tuple[str | None, str | None]:
    with SessionLocal() as db:
        u = db.query(User).filter_by(username=username).one()
        return u.lichess_username, u.chesscom_username


# ---------------------------------------------------------------- reading what was typed

@pytest.mark.parametrize(("typed", "name"), [
    ("Some_Player", "Some_Player"),
    ("  @Some_Player ", "Some_Player"),
    ("https://lichess.org/@/Some_Player", "Some_Player"),
    ("lichess.org/@/Some_Player/all", "Some_Player"),
    ("https://en.lichess.org/@/Some_Player?tab=games", "Some_Player"),
])
def test_lichess_profile_links(typed, name):
    assert platforms.extract_name(platforms.LICHESS, typed) == name


@pytest.mark.parametrize(("typed", "name"), [
    ("https://www.chess.com/member/Some-Player", "Some-Player"),
    ("chess.com/member/Some-Player/games", "Some-Player"),
    ("https://www.chess.com/de/member/Some-Player", "Some-Player"),
    ("@Some-Player", "Some-Player"),
])
def test_chesscom_profile_links(typed, name):
    assert platforms.extract_name(platforms.CHESSCOM, typed) == name


@pytest.mark.parametrize(("platform", "name", "ok"), [
    (platforms.LICHESS, "ab", True),
    (platforms.LICHESS, "a" * 30, True),  # older Lichess accounts have up to 30
    (platforms.LICHESS, "a" * 31, False),
    (platforms.LICHESS, "has space", False),
    (platforms.LICHESS, "åsa", False),
    (platforms.CHESSCOM, "ab", False),  # at least 3
    (platforms.CHESSCOM, "a" * 25, True),
    (platforms.CHESSCOM, "a" * 26, False),
    (platforms.CHESSCOM, "_abc", False),  # starts and ends with a letter or digit
    (platforms.CHESSCOM, "abc-", False),
    (platforms.CHESSCOM, "a_b-c", True),
])
def test_format_rules_per_platform(platform, name, ok):
    if ok:
        platforms.check_format(platform, name)
    else:
        with pytest.raises(platforms.PlatformNameError):
            platforms.check_format(platform, name)


def test_pasted_link_is_saved_as_the_username():
    user = make_user()
    r = save(client_for(user), lichess_username="https://lichess.org/@/Link_Test",
             chesscom_username="https://www.chess.com/member/link-test")
    assert "Your details have been saved." in text(r)
    assert linked(user) == ("Link_Test", "link-test")


def test_bad_format_explains_the_rules():
    r = save(client_for(make_user()), chesscom_username="ab")
    assert r.status_code == 422
    assert "That doesn't look like a Chess.com username (3–25 characters" in text(r)


def test_one_account_here_per_platform_account():
    save(client_for(make_user()), lichess_username="Shared_Name")
    other = make_user()
    r = save(client_for(other), lichess_username="shared_name")  # capitals don't matter
    assert r.status_code == 422
    assert "Another account here is already linked to the Lichess account shared_name." in text(r)
    assert linked(other) == (None, None)


def test_empty_unlinks():
    user = make_user()
    client = client_for(user)
    save(client, lichess_username="Unlink_Me")
    save(client, lichess_username="")
    assert linked(user) == (None, None)


# ---------------------------------------------------------------- looking the account up

@pytest.fixture
def platform_api(monkeypatch):
    """Fake Lichess / Chess.com APIs: {url: (status, json)}; unknown URLs give 404."""
    answers: dict[str, object] = {}
    calls: list[str] = []

    def fake_fetch(url):
        calls.append(url)
        answer = answers.get(url, (404, None))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(settings, "platform_lookup", True)
    monkeypatch.setattr(platforms, "_fetch_json", fake_fetch)
    return answers, calls


def test_found_accounts_get_the_platforms_capitals(platform_api):
    answers, _ = platform_api
    answers["https://lichess.org/api/user/found_one"] = (200, {"id": "found_one", "username": "Found_One"})
    answers["https://api.chess.com/pub/player/found-two"] = (
        200, {"username": "found-two", "url": "https://www.chess.com/member/Found-Two", "status": "basic"})
    user = make_user()
    r = save(client_for(user), lichess_username="found_one", chesscom_username="FOUND-TWO")
    assert "Your details have been saved." in text(r)
    assert linked(user) == ("Found_One", "Found-Two")


def test_missing_and_closed_accounts_are_refused(platform_api):
    answers, _ = platform_api
    answers["https://lichess.org/api/user/Gone_Away"] = (200, {"id": "gone_away", "username": "Gone_Away", "disabled": True})
    answers["https://api.chess.com/pub/player/closed-one"] = (
        200, {"username": "closed-one", "url": "https://www.chess.com/member/closed-one",
              "status": "closed:fair_play_violations"})
    client = client_for(make_user())
    page = text(save(client, lichess_username="No_Such_Player"))
    assert "There is no Lichess account called No_Such_Player." in page
    page = text(save(client, lichess_username="Gone_Away", chesscom_username="closed-one"))
    assert "The Lichess account Gone_Away is closed." in page
    assert "The Chess.com account closed-one is closed." in page


def test_unreachable_platform_saves_as_typed_with_a_note(platform_api):
    answers, _ = platform_api
    answers["https://lichess.org/api/user/Offline_Check"] = httpx.ConnectError("no internet")
    answers["https://api.chess.com/pub/player/rate-limited"] = (429, None)
    user = make_user()
    page = text(save(client_for(user), lichess_username="Offline_Check",
                     chesscom_username="rate-limited"))
    assert "Your details have been saved." in page
    assert "Lichess couldn't be reached to check Offline_Check; it was saved as typed." in page
    assert "Chess.com couldn't be reached to check rate-limited" in page
    assert linked(user) == ("Offline_Check", "rate-limited")


def test_unchanged_names_are_not_looked_up_again(platform_api):
    answers, calls = platform_api
    answers["https://lichess.org/api/user/Same_Name"] = (200, {"id": "same_name", "username": "Same_Name"})
    client = client_for(make_user())
    save(client, lichess_username="Same_Name")
    save(client, lichess_username="Same_Name", full_name="Changed something else")
    assert calls.count("https://lichess.org/api/user/Same_Name") == 1
