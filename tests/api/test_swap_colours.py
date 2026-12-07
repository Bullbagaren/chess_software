"""Swapping colours after pairing: the players sat with the wrong colours and played 10 or
more moves, so the game goes on and the colours as played are recorded (FIDE Laws 7.3)."""

import html
from pathlib import Path

import pytest

from app.config import settings
from app.database import SessionLocal
from app.models import Game, Role, Round
from app.services import rounds as rounds_service
from app.services.tournaments import get_tournament
from tests.api.test_rounds import client_for, make_arbiter, make_tournament, make_user, pair


needs_swiss_engine = pytest.mark.skipif(
    not Path(settings.bbppairings_path).is_file(), reason="Swiss engine only in the Docker image"
)


def text(response) -> str:
    return html.unescape(response.text)


def paired(fmt: str, players: int = 6) -> tuple[int, object, list[int]]:
    """A paired tournament of any format: id, organizer's client, played game ids of round 1."""
    organizer = make_arbiter()
    extra = {"rounds": "3", "boards_per_table": "3"} if fmt == "schackfyran" else {}
    tid = make_tournament(organizer, fmt, players, **extra)
    client = client_for(organizer)
    assert pair(client, tid, 1).status_code == 303
    with SessionLocal() as db:
        rnd = db.query(Round).filter_by(tournament_id=tid, number=1).one()
        return tid, client, [g.id for g in rnd.games if not g.is_bye]


def colours(game_id: int) -> tuple[int, int, str | None]:
    with SessionLocal() as db:
        g = db.get(Game, game_id)
        return g.white_id, g.black_id, g.result


def swap(client, tid: int, game_id: int, number: int = 1):
    return client.post(f"/tournaments/{tid}/rounds/{number}/games/{game_id}/swap-colours",
                       follow_redirects=True)


@pytest.mark.parametrize(
    "fmt", [pytest.param("swiss", marks=needs_swiss_engine), "round_robin", "schackfyran"]
)
def test_arbiter_can_swap_colours_in_every_format(fmt):
    tid, client, (gid, *_) = paired(fmt)
    white, black, _ = colours(gid)
    page = text(swap(client, tid, gid))
    assert colours(gid)[:2] == (black, white)
    assert "Colours swapped on" in page and "now has White" in page
    # Swapping again puts them back
    swap(client, tid, gid)
    assert colours(gid)[:2] == (white, black)


def test_swap_button_explains_the_ten_move_rule_and_is_for_arbiters_only():
    tid, client, (gid, *_) = paired("round_robin")
    page = text(client.get(f"/tournaments/{tid}"))
    assert f'form="swap-{gid}"' in page and "⇄ Colours" in page
    assert "fewer than 10 moves" in page and "restarted with the correct colours" in page

    player = client_for(make_user())
    assert "⇄ Colours" not in text(player.get(f"/tournaments/{tid}"))
    before = colours(gid)
    r = player.post(f"/tournaments/{tid}/rounds/1/games/{gid}/swap-colours")
    assert r.status_code == 403 and colours(gid) == before
    assert client.post(f"/tournaments/{tid}/rounds/1/games/999999/swap-colours").status_code == 404


def test_a_result_already_entered_stays_with_the_players():
    tid, client, (gid, *_) = paired("schackfyran")
    white, black, _ = colours(gid)
    client.post(f"/tournaments/{tid}/rounds/1/results", data={f"result_{gid}": "1-0"})
    page = text(swap(client, tid, gid))
    # The old White still won, and is now Black: 1-0 became 0-1
    assert colours(gid) == (black, white, "0-1")
    assert "The result is kept with the players (1-3)" in page


def test_bye_has_no_colours_to_swap():
    tid, client, _ = paired("round_robin", players=5)
    with SessionLocal() as db:
        rnd = db.query(Round).filter_by(tournament_id=tid, number=1).one()
        bye = next(g for g in rnd.games if g.is_bye)
    page = text(swap(client, tid, bye.id))
    assert "A bye has no colours to swap." in page


@pytest.mark.parametrize(
    "fmt", [pytest.param("swiss", marks=needs_swiss_engine), "schackfyran"]
)
def test_later_pairings_see_the_colours_as_played(fmt):
    tid, client, (gid, *_) = paired(fmt)
    white, black, _ = colours(gid)
    swap(client, tid, gid)
    with SessionLocal() as db:
        history = rounds_service.build_history(get_tournament(db, tid), missing_as_unknown=True)
    game = next(p for p in history[0] if p.black and {p.white.id, p.black.id} == {white, black})
    assert (game.white.id, game.black.id) == (black, white)


# ---------------------------------------------------------------- slips printed before the swap

def scan(code: str):
    return client_for(make_user(Role.FUNCTIONARY)).post("/scan", json={"code": code}).json()


def test_old_slip_still_gives_the_right_winner_after_a_swap():
    tid, client, (gid, *_) = paired("schackfyran")
    printed_white, printed_black, _ = colours(gid)
    page = text(client.get(f"/tournaments/{tid}/rounds/1/print"))
    assert f"3-1 G{gid} W{printed_white}" in page

    swap(client, tid, gid)  # the slip now shows the colours the wrong way round
    # "3-1" under the name printed on the White side: that player won — now they are Black
    r = scan(f"3-1 G{gid} W{printed_white}")
    assert r["status"] == "saved" and r["result"] == "0-1"
    assert colours(gid) == (printed_black, printed_white, "0-1")


def test_code_for_other_players_is_refused():
    tid, client, (gid, other, *_) = paired("schackfyran")
    stranger = colours(other)[0]
    client_r = client_for(make_user(Role.FUNCTIONARY)).post(
        "/scan", json={"code": f"3-1 G{gid} W{stranger}"})
    assert client_r.status_code == 422 and "Print new slips" in client_r.json()["error"]
    assert colours(gid)[2] is None
