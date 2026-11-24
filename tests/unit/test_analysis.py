"""Reading PGNs for the analysis board."""

import pytest

from app.services import analysis
from app.services.analysis import PgnError, parse_pgn


def test_example_game():
    g = parse_pgn(analysis.EXAMPLE_PGN)
    assert (g.white.name, g.black.name, g.result) == (
        "Paul Morphy", "Duke Karl / Count Isouard", "1-0"
    )
    assert len(g.plies) == 33 and g.termination == "Checkmate"
    assert g.date == "1858" and g.opening == "Philidor Defense"
    first, mate = g.plies[0], g.plies[-1]
    assert (first.move_number, first.color, first.san, first.uci) == (1, "w", "e4", "e2e4")
    assert mate.san == "Rd8#" and mate.check == "e8"  # the mated king's square
    assert g.plies[22].san == "O-O-O" and g.plies[22].uci == "e1c1"


def test_move_rows_group_white_and_black():
    rows = parse_pgn("1. e4 e5 2. Nf3 *").move_rows()
    assert [(r["number"], r["white"].san, r["black"] and r["black"].san) for r in rows] == [
        (1, "e4", "e5"),
        (2, "Nf3", None),
    ]


def test_game_starting_with_black_to_move():
    pgn = (
        '[SetUp "1"]\n[FEN "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"]\n\n'
        "1... e5 2. Nf3 *"
    )
    g = parse_pgn(pgn)
    rows = g.move_rows()
    assert rows[0]["white"] is None and rows[0]["black"].san == "e5"
    assert g.start_fen.startswith("rnbqkbnr/pppppppp/8/8/4P3")


def test_names_ratings_titles_and_unknown_headers():
    pgn = (
        '[White "Carlsen, Magnus"]\n[Black "?"]\n[WhiteElo "2830"]\n[WhiteTitle "GM"]\n'
        '[Date "2026.11.??"]\n\n1. d4 d5 1/2-1/2'
    )
    g = parse_pgn(pgn)
    assert (g.white.name, g.white.rating, g.white.title) == ("Carlsen, Magnus", "2830", "GM")
    assert g.black.name == "Black"  # "?" means unknown
    assert g.date == "2026-11" and g.result == "1/2-1/2"


def test_comments_are_kept():
    g = parse_pgn("1. e4 { Best by test } e5 *")
    assert g.plies[0].comment == "Best by test"
    assert g.move_rows()[0]["comments"] == [g.plies[0]]


def test_several_games_in_one_file():
    g = parse_pgn('[White "A"]\n\n1. e4 *\n\n[White "B"]\n\n1. d4 *\n\n[White "C"]\n\n1. c4 *')
    assert g.white.name == "A" and g.games_in_file == 3


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "Paste a game"),
        ("   ", "Paste a game"),
        ("hello world", "No moves found"),
        ("1. e4 e5 2. Ke3 *", "could not be read"),  # illegal move
    ],
)
def test_bad_input(text, message):
    with pytest.raises(PgnError, match=message):
        parse_pgn(text)


def test_too_large():
    with pytest.raises(PgnError, match="too large"):
        parse_pgn("1. e4 *" + " " * analysis.MAX_PGN_BYTES)


def test_piece_svgs_for_all_twelve_pieces():
    svgs = analysis.piece_svgs()
    assert set(svgs) == set("KQRBNPkqrbnp")
    assert all(s.startswith("<svg") for s in svgs.values())


# ---------------------------------------------------------------- moving pieces on the board

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def test_legal_destinations_from_the_start():
    dests = analysis.legal_destinations(START)
    assert sorted(dests["e2"]) == ["e3", "e4"] and sorted(dests["g1"]) == ["f3", "h3"]
    assert "e1" not in dests  # the king can't move yet
    assert sum(len(v) for v in dests.values()) == 20


def test_promotion_target_listed_once():
    fen = "8/4P3/8/8/8/8/k7/4K3 w - - 0 1"
    assert analysis.legal_destinations(fen)["e7"] == ["e8"]  # four promotions, one square


def test_play_move_returns_the_new_position():
    m = analysis.play_move(START, "g1f3")
    assert (m["san"], m["color"], m["move_number"], m["check"], m["game_over"]) == (
        "Nf3", "w", 1, None, ""
    )
    assert m["fen"].startswith("rnbqkbnr/pppppppp/8/8/8/5N2/PPPPPPPP/RNBQKB1R b")


def test_play_move_promotion_check_and_mate():
    m = analysis.play_move("8/4P3/8/8/8/8/k7/4K3 w - - 0 1", "e7e8n")
    assert m["san"] == "e8=N"
    fools = "rnbqkbnr/pppp1ppp/8/4p3/6P1/5P2/PPPPP2P/RNBQKBNR b KQkq - 0 2"
    mate = analysis.play_move(fools, "d8h4")
    assert mate["san"] == "Qh4#" and mate["check"] == "e1" and mate["game_over"] == "Checkmate"


@pytest.mark.parametrize(("fen", "uci", "message"), [
    (START, "e2e5", "isn't legal"),
    (START, "xx", "isn't a move"),
    ("not a fen", "e2e4", "not valid"),
    ("8/8/8/8/8/8/8/8 w - - 0 1", "e2e4", "not valid"),  # no kings
])
def test_play_move_rejects(fen, uci, message):
    with pytest.raises(PgnError, match=message):
        analysis.play_move(fen, uci)
