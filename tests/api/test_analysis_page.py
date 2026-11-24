"""Analysis page."""

import html
import json
import re

import pytest

from app.services.analysis import EXAMPLE_PGN
from tests.api.test_rounds import client_for, make_user


@pytest.fixture(scope="module")
def client():
    """Everything needs a login now; a player can use the analysis board."""
    return client_for(make_user())


def game_json(page: str) -> dict:
    raw = re.search(r'<script id="game-data" type="application/json">(.*?)</script>', page, re.S)
    return json.loads(raw.group(1))


def test_without_a_game_the_board_shows_the_start_position(client):
    page = client.get("/analysis").text
    assert 'name="pgn"' in page and "Try an example game" in page
    assert 'id="board"' in page  # the board is always there
    data = game_json(page)
    assert data["plies"] == [] and data["start_fen"].startswith("rnbqkbnr/pppppppp/8/8/8/8")
    assert 'id="move-list"' not in page  # no moves yet
    assert 'aria-current="page">Analysis' in page  # nav highlights Analysis


def test_example_game_shows_board_names_and_moves(client):
    page = html.unescape(client.get("/analysis?example=1").text)
    assert 'id="board"' in page
    assert "Paul Morphy" in page and "Duke Karl / Count Isouard" in page
    assert page.count('class="move" data-ply=') == 33
    assert ">Rd8#<" in page and "Checkmate" in page
    data = game_json(client.get("/analysis?example=1").text)
    assert data["white"]["name"] == "Paul Morphy" and len(data["plies"]) == 33


def test_pasted_pgn_is_analyzed(client):
    pgn = '[White "Anna Berg"]\n[Black "Erik Lund"]\n[WhiteElo "1850"]\n\n1. e4 e5 2. Nf3 Nc6 1-0'
    r = client.post("/analysis", data={"pgn": pgn})
    page = html.unescape(r.text)
    assert r.status_code == 200
    assert "Anna Berg" in page and "Erik Lund" in page and ">1850<" in page
    assert page.count('class="move" data-ply=') == 4


def test_invalid_pgn_shows_the_error_and_keeps_the_text(client):
    r = client.post("/analysis", data={"pgn": "1. e4 e5 2. Ke3"})
    page = html.unescape(r.text)
    assert r.status_code == 422
    assert "The game could not be read" in page
    assert "1. e4 e5 2. Ke3" in page  # kept in the textarea for fixing


def test_board_script_and_pieces_are_included(client):
    page = client.get("/analysis?example=1").text
    assert "/static/js/analysis-board.js?v=" in page
    pieces = json.loads(
        re.search(r'<script id="piece-data" type="application/json">(.*?)</script>', page, re.S)
        .group(1)
    )
    assert set(pieces) == set("KQRBNPkqrbnp")


def test_example_pgn_round_trips_through_the_form(client):
    r = client.post("/analysis", data={"pgn": EXAMPLE_PGN})
    assert r.status_code == 200 and "Paul Morphy" in html.unescape(r.text)


def test_legal_and_move_endpoints(client):
    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    r = client.post("/analysis/legal", json={"fen": start})
    assert r.status_code == 200 and sorted(r.json()["dests"]["b1"]) == ["a3", "c3"]
    r = client.post("/analysis/move", json={"fen": start, "uci": "e2e4"})
    assert r.status_code == 200 and r.json()["san"] == "e4"
    r = client.post("/analysis/move", json={"fen": start, "uci": "e2e5"})
    assert r.status_code == 422 and "isn't legal" in r.json()["error"]
    assert client.post("/analysis/legal", json={"fen": "junk"}).status_code == 422


def test_page_has_the_resize_handle_and_move_hint(client):
    page = client.get("/analysis").text
    assert 'id="board-resizer"' in page and 'role="separator"' in page
    assert "Drag a piece" in page and 'id="line-panel"' in page and 'id="promotion"' in page
