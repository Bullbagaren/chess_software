"""Scoreboard: player and team standings."""

import re

from app.database import SessionLocal
from app.models import Tournament
from app.services import standings
from tests.api.test_rounds import (
    client_for,
    games,
    make_arbiter,
    make_tournament,
    make_user,
    pair,
)


def results(client, tid, number, values):
    """values: results in board order, e.g. ["1-0", "1/2-1/2"]."""
    gs = [g for g in games(tid, number) if not g.is_bye]
    data = {f"result_{g.id}": v for g, v in zip(gs, values, strict=True)}
    client.post(f"/tournaments/{tid}/rounds/{number}/results", data=data)
    return gs


def compute(tid):
    from app.services.tournaments import get_tournament

    with SessionLocal() as db:
        return standings.compute(get_tournament(db, tid))


def test_format_points():
    shown = [standings.format_points(v) for v in (0, 0.5, 1, 2.5, 10.0)]
    assert shown == ["0", "½", "1", "2½", "10"]


def test_players_list_before_round_one_scoreboard_after():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    page = client.get(f"/tournaments/{tid}").text
    assert ">Players <" in page and ">Seed<" in page and "Points" not in page

    pair(client, tid, 1)
    page = client.get(f"/tournaments/{tid}").text
    assert ">Standings <" in page and "Points" in page
    assert "2 games without a result not counted yet" in page


def test_round_robin_points_ranks_and_sonneborn_berger():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    for n, values in ((1, ["1-0", "1/2-1/2"]), (2, ["0-1", "1-0"]), (3, ["1-0", "0-1"])):
        pair(client, tid, n)
        results(client, tid, n, values)

    s = compute(tid)
    assert s.pending == 0 and s.tiebreak_label == "SB"
    assert sum(r.points for r in s.rows) == 6  # 6 games, 1 point each
    assert [r.points for r in s.rows] == sorted((r.points for r in s.rows), reverse=True)
    assert s.rows[0].rank == 1

    # Recompute Sonneborn-Berger independently from the stored games
    points = {r.player.id: r.points for r in s.rows}
    expected_sb = dict.fromkeys(points, 0.0)
    for n in (1, 2, 3):
        for g in games(tid, n):
            if g.result == "1-0":
                expected_sb[g.white_id] += points[g.black_id]
            elif g.result == "0-1":
                expected_sb[g.black_id] += points[g.white_id]
            elif g.result == "½-½":
                expected_sb[g.white_id] += points[g.black_id] / 2
                expected_sb[g.black_id] += points[g.white_id] / 2
    for r in s.rows:
        assert r.played == 3
        assert r.tiebreak == expected_sb[r.player.id]

    page = client.get(f"/tournaments/{tid}").text
    assert 'class="is-leader"' in page
    assert "After round 3" in page


def test_shared_ranks_for_equal_scores():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    results(client, tid, 1, ["1/2-1/2", "1/2-1/2"])  # everyone ½, SB equal
    assert [r.rank for r in compute(tid).rows] == [1, 1, 1, 1]


def test_pending_games_give_no_points():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    gs = results(client, tid, 1, ["1-0", ""])
    s = compute(tid)
    assert s.pending == 1
    by_id = {r.player.id: r for r in s.rows}
    assert by_id[gs[0].white_id].points == 1 and by_id[gs[0].black_id].points == 0
    assert by_id[gs[1].white_id].pending == 1 and by_id[gs[1].white_id].points == 0


def test_schackfyran_uses_monrad_points_and_team_standings():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 10, rounds="3", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    results(client, tid, 1, ["1-0", "0-1", "1/2-1/2", "1-0", "1-0"])

    s = compute(tid)
    assert s.tiebreak_label is None
    assert sorted(r.points for r in s.rows) == [1, 1, 1, 1, 2, 2, 3, 3, 3, 3]  # 3 / 2 / 1
    assert sum(t.points for t in s.teams) == sum(r.points for r in s.rows)
    assert len(s.teams) == 5

    page = client.get(f"/tournaments/{tid}").text
    assert "Team standings" in page
    assert re.search(r'class="num points">3<', page)


def test_byes_score_by_format():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 5)  # odd: someone gets a bye
    client = client_for(organizer)
    pair(client, tid, 1)
    s = compute(tid)
    bye_rows = [r for r in s.rows if r.byes]
    assert len(bye_rows) == 1 and bye_rows[0].points == 1
    # A bye counts as a win in the record too
    (row,) = bye_rows
    assert (row.wins, row.draws, row.losses, row.played) == (1, 0, 0, 1)
    with SessionLocal() as db:
        assert db.get(Tournament, tid).format == "round_robin"
    page = client.get(f"/tournaments/{tid}").text
    assert "(incl. 1 bye)" in page


def test_schackfyran_bye_is_a_win_worth_3():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 11, rounds="3", boards_per_table="3")
    client = client_for(organizer)
    pair(client, tid, 1)
    (row,) = [r for r in compute(tid).rows if r.byes]
    assert (row.points, row.wins, row.played) == (3, 1, 1)


def test_schackfyran_results_are_shown_as_monrad_points():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 6, rounds="3", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    page = client.get(f"/tournaments/{tid}").text
    results_form = page.split('id="round-results"')[1].split("</form>")[0]  # the result dropdowns
    options = re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)</option>', results_form)
    shown = {label for value, label in options if value}
    assert shown == {"3-1", "2-2", "1-3"}  # white's points first
    assert ">1-0<" not in page and ">0-1<" not in page

    results(client, tid, 1, ["1-0", "1/2-1/2", "0-1"])
    stored = [g.result for g in games(tid, 1)]
    assert stored == ["1-0", "½-½", "0-1"]  # stored the same way for every format

    page = client.get(f"/tournaments/{tid}").text
    assert re.search(r'<option value="1-0" selected>3-1</option>', page)
    assert re.search(r'<option value="1/2-1/2" selected>2-2</option>', page)
    assert re.search(r'<option value="0-1" selected>1-3</option>', page)

    player = client_for(make_user())  # a player's read-only view
    visitor = player.get(f"/tournaments/{tid}").text
    shown_results = re.findall(r'<span class="result-text">([^<]+)</span>', visitor)
    assert shown_results == ["3-1", "2-2", "1-3"]

    # Points were already Monrad: win 3, draw 2, loss 1
    assert sorted(r.points for r in compute(tid).rows) == [1, 1, 2, 2, 3, 3]


def test_other_formats_keep_chess_results():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    page = client.get(f"/tournaments/{tid}").text
    results_form = page.split('id="round-results"')[1].split("</form>")[0]  # the result dropdowns
    options = re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)</option>', results_form)
    assert {label for value, label in options if value} == {"1-0", "½-½", "0-1"}


def test_schackfyran_standings_are_unique_monrad_positions_per_table():
    from app.services import rounds as rounds_service
    from app.services.pairing import schackfyran as sf
    from app.services.tournaments import get_tournament

    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 16, rounds="4", boards_per_table="4")
    client = client_for(organizer)
    pair(client, tid, 1)  # two tables of 8
    results(client, tid, 1, ["1/2-1/2"] * 8)  # everyone draws: one big score group

    s = compute(tid)
    assert s.by_table
    by_table: dict[str, list] = {}
    for row in s.rows:
        by_table.setdefault(row.player.table, []).append(row)
    with SessionLocal() as db:
        t = get_tournament(db, tid)
        history = rounds_service.build_history(t, missing_as_unknown=True)
        for label, rows in by_table.items():
            # 1, 2, 3 ... per table — nobody shares a place, even with equal points
            assert [r.rank for r in rows] == list(range(1, len(rows) + 1))
            at_table = [p for p in t.players if p.table == label]
            expected = [p.id for p in sf.position_order(at_table, history)]
            assert [r.player.id for r in rows] == expected  # the order the pairing uses

    page = client.get(f"/tournaments/{tid}").text
    assert "Pos.</abbr>" in page and ">Table A<" in page and ">Table B<" in page

    # Round 2 is paired from exactly this order: position 1 plays on board 1 of each table
    pair(client, tid, 2)
    for label, rows in by_table.items():
        board_one = next(g for g in games(tid, 2) if g.table == label and g.board == 1)
        assert rows[0].player.id in (board_one.white_id, board_one.black_id)
