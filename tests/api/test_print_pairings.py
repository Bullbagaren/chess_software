"""Printed Schackfyran pairing slips: White left, Black right, three result QR codes."""

import html
import io
import re

import pytest

from app.database import SessionLocal
from app.models import Game, Role, Round
from app.services import scoresheets
from tests.api.test_rounds import client_for, games, make_arbiter, make_tournament, make_user, pair


def text(response) -> str:
    return html.unescape(response.text)


def paired_schackfyran(players: int = 11) -> tuple[int, object]:
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", players, rounds="3", boards_per_table="3")
    client = client_for(organizer)
    assert pair(client, tid, 1).status_code == 303
    return tid, client


def slips_in(page: str) -> list[str]:
    return re.findall(r'<article class="slip".*?</article>', page, flags=re.S)


def test_payloads_say_result_and_game():
    tid, _ = paired_schackfyran()
    game = next(g for g in games(tid, 1) if not g.is_bye)
    assert scoresheets.qr_payload(game, "3-1") == f"3-1 G{game.id} W{game.white_id}"
    parsed = scoresheets.parse_payload(f"1-3 G{game.id} W{game.white_id}")
    assert (parsed.label, parsed.game_id, parsed.white_id) == ("1-3", game.id, game.white_id)
    # Slips printed before the White player was added to the code still work
    old = scoresheets.parse_payload(f"1-3 G{game.id}")
    assert (old.label, old.game_id, old.white_id) == ("1-3", game.id, None)
    assert scoresheets.parse_payload("hello") is None


def test_slip_per_board_with_white_left_and_codes_in_order():
    tid, client = paired_schackfyran(11)  # 11 players: 5 boards and one bye
    r = client.get(f"/tournaments/{tid}/rounds/1/print")
    assert r.status_code == 200
    page = text(r)
    with SessionLocal() as db:
        rnd = db.query(Round).filter_by(tournament_id=tid, number=1).one()
        played = [(g.id, g.white.name, g.black.name) for g in rnd.games if not g.is_bye]
    slips = slips_in(page)
    assert len(slips) == len(played)
    for slip, (gid, white, black) in zip(slips, played, strict=True):
        # White's name comes before Black's: left and right on the slip
        names = re.findall(r'<div class="player-name">([^<]+)</div>', slip)
        assert names == [white, black]
        payloads = re.findall(r'data-payload="([^"]+)"', slip)
        with SessionLocal() as db:
            wid = db.get(Game, gid).white_id
        assert payloads == [f"3-1 G{gid} W{wid}", f"2-2 G{gid} W{wid}", f"1-3 G{gid} W{wid}"]
        assert slip.count("<svg") == 3
    # The player without an opponent gets a slip too: told they have a bye, no codes
    (bye,) = re.findall(r'<article class="slip slip-bye".*?</article>', page, flags=re.S)
    with SessionLocal() as db:
        rnd = db.query(Round).filter_by(tournament_id=tid, number=1).one()
        (bye_game,) = [g for g in rnd.games if g.is_bye]
        bye_name, bye_table = bye_game.white.name, bye_game.table
    assert f'<div class="player-name">{bye_name}</div>' in bye
    words = " ".join(re.sub(r"<[^>]+>", "", bye).split())
    assert f"Table {bye_table} · Bye" in words and "you get 3 points." in words
    assert "<svg" not in bye and "data-payload" not in bye
    assert "5 boards + 1 bye" in page


def test_print_button_and_access():
    tid, organizer = paired_schackfyran(6)
    assert f"/tournaments/{tid}/rounds/1/print" in organizer.get(f"/tournaments/{tid}").text
    player = client_for(make_user())
    assert "Print pairings" not in player.get(f"/tournaments/{tid}").text
    assert player.get(f"/tournaments/{tid}/rounds/1/print").status_code == 403
    visitor = client_for(None).get(f"/tournaments/{tid}/rounds/1/print", follow_redirects=False)
    assert visitor.status_code == 303 and "/login" in visitor.headers["location"]
    admin = client_for(make_user(Role.ADMIN))
    assert admin.get(f"/tournaments/{tid}/rounds/1/print").status_code == 200
    assert organizer.get(f"/tournaments/{tid}/rounds/9/print").status_code == 404


def test_other_formats_use_plain_ascii_results():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    page = text(client.get(f"/tournaments/{tid}/rounds/1/print"))
    assert 'data-payload="1/2-1/2 G' in page and 'data-payload="1-0 G' in page


def test_codes_scan_back_to_their_result():
    zxingcpp = pytest.importorskip("zxingcpp")
    pytest.importorskip("PIL")
    import segno
    from PIL import Image

    tid, _ = paired_schackfyran(6)
    game = next(g for g in games(tid, 1) if not g.is_bye)
    for label in ("3-1", "2-2", "1-3"):
        payload = scoresheets.qr_payload(game, label)
        buffer = io.BytesIO()
        segno.make(payload, error="m", micro=False).save(buffer, kind="png", scale=6, border=2)
        buffer.seek(0)
        (found,) = zxingcpp.read_barcodes(Image.open(buffer))
        parsed = scoresheets.parse_payload(found.text)
        assert (parsed.label, parsed.game_id, parsed.white_id) == (label, game.id, game.white_id)


def test_bye_slip_in_other_formats_shows_their_points():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 5)  # odd: one bye each round
    client = client_for(organizer)
    pair(client, tid, 1)
    page = text(client.get(f"/tournaments/{tid}/rounds/1/print"))
    (bye,) = re.findall(r'<article class="slip slip-bye".*?</article>', page, flags=re.S)
    words = " ".join(re.sub(r"<[^>]+>", "", bye).split())
    assert "you get 1 point." in words and "Table" not in words
