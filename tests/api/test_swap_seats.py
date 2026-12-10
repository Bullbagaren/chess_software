"""Players sat down against the wrong opponent and played: the arbiter edits the pairing
(✎ Players) and picks who actually played. A player taken from another board swaps seats
with the one they replace."""

import pytest

from app.database import SessionLocal
from app.models import Game, Round
from tests.api.test_rounds import client_for, enter_all_results, make_user, pair
from tests.api.test_swap_colours import colours, needs_swiss_engine, paired, text


def change(client, tid: int, game_id: int, white="", black="", number: int = 1):
    return client.post(f"/tournaments/{tid}/rounds/{number}/games/{game_id}/players",
                       data={"white_player": str(white), "black_player": str(black)},
                       follow_redirects=True)


def round_games(tid: int, number: int = 1) -> list[Game]:
    with SessionLocal() as db:
        rnd = db.query(Round).filter_by(tournament_id=tid, number=number).one()
        return [db.get(Game, g.id) for g in rnd.games]


@pytest.mark.parametrize(
    "fmt", [pytest.param("swiss", marks=needs_swiss_engine), "round_robin", "schackfyran"]
)
def test_wrong_opponent_is_recorded_as_played(fmt):
    # Board 1 A–B and board 2 C–D were played as A–C and B–D: C replaces B on board 1
    tid, client, (g1, g2, *_) = paired(fmt)
    a, b, _ = colours(g1)
    c, d, _ = colours(g2)
    page = text(change(client, tid, g1, black=c))
    assert colours(g1)[:2] == (a, c)
    assert colours(g2)[:2] == (b, d)  # B took C's seat
    assert "Players changed — " in page


def test_both_players_can_be_changed_at_once():
    tid, client, (g1, g2, *_) = paired("round_robin")
    a, b, _ = colours(g1)
    c, d, _ = colours(g2)
    change(client, tid, g1, white=c, black=d)
    assert colours(g1)[:2] == (c, d)
    assert colours(g2)[:2] == (a, b)


def test_results_of_the_games_involved_are_cleared():
    tid, client, (g1, g2, g3, *_) = paired("round_robin")
    client.post(f"/tournaments/{tid}/rounds/1/results",
                data={f"result_{g1}": "1-0", f"result_{g2}": "0-1", f"result_{g3}": "1-0"})
    c, _, _ = colours(g2)
    page = text(change(client, tid, g1, black=c))
    assert colours(g1)[2] is None and colours(g2)[2] is None
    assert colours(g3)[2] == "1-0"  # not involved
    assert "was cleared — enter it again" in page


def test_unchanged_and_refused_cases():
    tid, client, (g1, *_) = paired("round_robin")
    a, b, _ = colours(g1)
    assert "Nothing changed" in text(change(client, tid, g1))
    assert "Nothing changed" in text(change(client, tid, g1, white=a, black=b))
    assert "already play each other" in text(change(client, tid, g1, white=b))
    assert "against themselves" in text(change(client, tid, g1, white=b, black=b))
    assert "this round's players" in text(change(client, tid, g1, black=999999))
    assert "Choose the player from the suggestions" in text(change(client, tid, g1, black="Anna"))
    assert colours(g1)[:2] == (a, b)  # nothing changed


def test_only_the_latest_round_can_be_changed():
    tid, client, (g1, g2, *_) = paired("round_robin")
    enter_all_results(client, tid, 1)
    assert pair(client, tid, 2).status_code == 303
    page = client.get(f"/tournaments/{tid}?round=1").text
    assert 'data-edit-players="' not in page  # no ✎ Players in an earlier round
    c, _, _ = colours(g2)
    assert "Round 2 has already been paired" in text(change(client, tid, g1, black=c))


def test_button_on_each_pairing_for_arbiters_only():
    tid, client, gids = paired("round_robin")
    page = client.get(f"/tournaments/{tid}?round=1").text
    assert page.count("data-edit-players=") == len(gids)
    assert 'list="round-players-1"' in page  # the search dropdown
    other = client_for(make_user())
    assert 'data-edit-players="' not in other.get(f"/tournaments/{tid}?round=1").text
    g = round_games(tid)[0]
    r = other.post(f"/tournaments/{tid}/rounds/1/games/{g.id}/players",
                   data={"white_player": str(g.black_id)}, follow_redirects=False)
    assert r.status_code == 403


def test_bye_can_be_changed_outside_swiss():
    tid, client, _ = paired("round_robin", players=5)
    games = round_games(tid)
    bye = next(g for g in games if g.is_bye)
    played = next(g for g in games if not g.is_bye)
    change(client, tid, bye.id, white=played.black_id)  # the bye player actually played
    with SessionLocal() as db:
        assert db.get(Game, bye.id).white_id == played.black_id
        assert db.get(Game, played.id).black_id == bye.white_id


@needs_swiss_engine
def test_swiss_bye_stays_where_fide_put_it():
    tid, client, (g1, *_) = paired("swiss", players=5)
    games = round_games(tid)
    bye = next(g for g in games if g.is_bye)
    assert "can't be moved" in text(change(client, tid, g1, white=bye.white_id))
    assert "can't be moved" in text(change(client, tid, bye.id, white=colours(g1)[0]))
    page = client.get(f"/tournaments/{tid}?round=1").text
    assert f'data-id="{bye.white_id}"' not in page  # not offered in the search
