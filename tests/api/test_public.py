"""Public tournament pages: readable without logging in, showing only pairings and standings."""

import html
import re

from app.models import Role
from tests.api.test_rounds import (
    client_for,
    enter_all_results,
    games,
    make_arbiter,
    make_tournament,
    make_user,
    pair,
)


def text(response) -> str:
    return html.unescape(response.text)


def anonymous():
    return client_for(None)


def started(fmt: str = "schackfyran", players: int = 10, rounds_played: int = 1) -> int:
    organizer = make_arbiter()
    extra = {"rounds": "4", "boards_per_table": "5"} if fmt == "schackfyran" else {}
    tid = make_tournament(organizer, fmt, players, **extra)
    client = client_for(organizer)
    for number in range(1, rounds_played + 1):
        pair(client, tid, number)
        if number < rounds_played:
            enter_all_results(client, tid, number)
    return tid


def test_anyone_can_see_it_without_logging_in():
    tid = started()
    r = anonymous().get(f"/public/tournaments/{tid}", follow_redirects=False)
    assert r.status_code == 200
    page = text(r)
    assert "Current round · Round 1" in page and "Round 1 of 4" in page
    assert "Standings" in page and "Team standings" in page  # Schackfyran is a team event
    assert r.headers["cache-control"] == "no-cache"


def test_nothing_else_is_shown():
    tid = started()
    page = text(anonymous().get(f"/public/tournaments/{tid}"))
    for hidden in ('href="/analysis"', 'href="/tournaments"', 'href="/admin"', 'href="/scan"',
                   "Log out", "Log in", "<select", "<form", "Save results", "Print pairings",
                   "Modify", "Pair round", "Remove tournament", "results missing"):
        assert hidden not in page, hidden
    # Even when an admin opens it
    admin_page = text(client_for(make_user(Role.ADMIN)).get(f"/public/tournaments/{tid}"))
    assert "<select" not in admin_page and 'href="/admin"' not in admin_page


def test_results_and_earlier_rounds():
    tid = started("round_robin", 4, rounds_played=2)  # round 1 has results, round 2 is on
    client = anonymous()
    current = text(client.get(f"/public/tournaments/{tid}"))
    assert "Current round · Round 2" in current
    assert current.count('title="Not finished yet"') == 2  # 2 boards, no results yet

    first = text(client.get(f"/public/tournaments/{tid}?round=1"))
    assert "Round 1" in first and "Current round" not in first
    shown = re.findall(r"<strong>([^<]+)</strong>", first)
    assert shown.count("1-0") == len([g for g in games(tid, 1) if not g.is_bye])
    assert "Team standings" not in first  # not a team event


def test_before_the_start_and_unknown_tournaments():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)  # nothing paired
    assert "hasn't been paired yet" in text(anonymous().get(f"/public/tournaments/{tid}"))
    r = anonymous().get("/public/tournaments/999999")
    assert r.status_code == 404 and "Tournament not found" in text(r)


def test_only_the_public_pages_are_open():
    tid = started()
    for path in (f"/tournaments/{tid}", f"/public/../tournaments/{tid}", "/public/admin"):
        r = anonymous().get(path, follow_redirects=False)
        assert r.status_code in (303, 404), path
        assert "Standings" not in r.text


def test_public_page_button_for_admins_and_arbiters_only():
    tid = started()
    link = f'href="/public/tournaments/{tid}"'
    assert link in client_for(make_user(Role.ARBITER)).get(f"/tournaments/{tid}").text
    assert link in client_for(make_user(Role.ADMIN)).get(f"/tournaments/{tid}").text
    assert link not in client_for(make_user()).get(f"/tournaments/{tid}").text
