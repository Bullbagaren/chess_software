"""Tests for the Schackfyran (Monrad within tables) pairing."""

import random
import time
from collections import Counter
from dataclasses import dataclass

import pytest

from app.services.pairing import Pairing, PairingError, Result
from app.services.pairing import schackfyran as sf


@dataclass(eq=False)
class P:
    """Minimal stand-in for TournamentPlayer."""

    id: int
    team: str | None = None
    table: str | None = None
    start_number: int | None = None
    name: str = ""


def players(n: int, teams: int | None = None, team_size: int | None = None) -> list[P]:
    if team_size:
        return [P(id=i + 1, team=f"Team {i // team_size}") for i in range(n)]
    if teams:
        return [P(id=i + 1, team=f"Team {i % teams}") for i in range(n)]
    return [P(id=i + 1) for i in range(n)]


def one_table(ps: list[P]) -> list[P]:
    for i, p in enumerate(ps, start=1):
        p.table, p.start_number = "A", i
    return ps


def finish(pairings: list[Pairing], rng: random.Random) -> list[Pairing]:
    for pr in pairings:
        if not pr.is_bye:
            pr.result = rng.choice([Result.WHITE_WIN, Result.BLACK_WIN, Result.DRAW])
    return pairings


def ids(pairings: list[Pairing]) -> list[tuple[int, int | None]]:
    return [(p.white.id, p.black.id if p.black else None) for p in pairings]


# ---------------------------------------------------------------- table assignment

def test_table_labels():
    labels = [sf.table_label(i) for i in (0, 1, 25, 26, 27, 51, 52)]
    assert labels == ["A", "B", "Z", "AA", "AB", "AZ", "BA"]


def test_table_sizes_even_and_balanced():
    assert sf.table_sizes(40, 4) == [10, 10, 10, 10]
    assert sf.table_sizes(44, 4) == [12, 12, 10, 10]
    assert sf.table_sizes(41, 4) == [10, 10, 10, 11]  # odd total: exactly one odd table
    assert sf.table_sizes(6, 10) == [2, 2, 2]  # never fewer than 2 players per table


def test_assign_tables_spreads_teams_and_keeps_even_tables():
    ps = players(101, team_size=10)  # 10 full teams + 1 player
    tables = sf.assign_tables(ps, players_per_table=10, rng=random.Random(1))
    sizes = sorted(len(t) for t in tables.values())
    assert sum(sizes) == 101
    assert sum(s % 2 for s in sizes) == 1  # only one odd table
    for table_players in tables.values():
        per_team = Counter(p.team for p in table_players)
        assert max(per_team.values()) <= 2  # 10 teammates over 10 tables: ~1 each
        numbers = sorted(p.start_number for p in table_players)
        assert numbers == list(range(1, len(table_players) + 1))
    assert all(p.table for p in ps)


def test_assign_tables_merges_small_tables_for_the_number_of_rounds():
    ps = players(30)
    # 4 per table would give 7 tiny tables; 5 rounds needs at least 5 + 4 = 9 per table
    tables = sf.assign_tables(ps, players_per_table=4, rounds=5, rng=random.Random(2))
    assert min(len(t) for t in tables.values()) >= 5 + sf.MIN_TABLE_MARGIN
    assert len(tables) == 3


def test_assign_tables_rejects_more_rounds_than_possible():
    with pytest.raises(PairingError, match="at most 4 rounds"):
        sf.assign_tables(players(5), players_per_table=4, rounds=5)


@pytest.mark.parametrize("n", [2, 3, 5, 8, 9, 13, 20, 31, 47, 64, 99])
def test_small_fields_complete_when_rounds_allow(n):
    """Fewer than 100 players: every round gets paired when tables respect the margin."""
    rounds = max(1, min(5, n - sf.MIN_TABLE_MARGIN))
    ps = players(n, team_size=5)
    sf.assign_tables(ps, players_per_table=10, rounds=rounds, rng=random.Random(n))
    rng = random.Random(n + 1)
    history = []
    for r in range(1, rounds + 1):
        history.append(finish(sf.pair_round(ps, r, history), rng))
    assert len(history) == rounds


@pytest.mark.parametrize("boards", [1, 2, 3, 5, 8, 12])
def test_boards_per_table_is_never_exceeded(boards):
    for n in range(6, 120):  # 5 rounds need at least 6 players
        ps = players(n, team_size=5)
        tables = sf.assign_tables(ps, boards_per_table=boards, rounds=5, rng=random.Random(n))
        assert sum(len(t) for t in tables.values()) == n
        for table_players in tables.values():
            # 2 players per board; an odd table may hold one extra player (the bye)
            assert len(table_players) // 2 <= boards
        # and the round-1 pairings fit on the boards
        for pr in sf.pair_round(ps, 1, []):
            assert pr.board <= boards


def test_board_limit_wins_over_the_round_margin():
    ps = players(40)
    # 7 rounds wants tables of 11+, but only 3 boards (6 players) fit at a table
    tables = sf.assign_tables(ps, boards_per_table=3, rounds=7, rng=random.Random(3))
    assert max(len(t) for t in tables.values()) <= 6
    assert len(tables) == sf.tables_needed(40, 3) == 7


def test_round_margin_merges_tables_within_the_board_limit():
    ps = players(40)
    # 10 boards could seat 40 at 2 tables; the margin (5 rounds -> 9+) is already met
    tables = sf.assign_tables(ps, boards_per_table=10, rounds=5, rng=random.Random(4))
    assert sorted(len(t) for t in tables.values()) == [20, 20]


def test_assign_tables_needs_one_size_argument():
    with pytest.raises(ValueError):
        sf.assign_tables(players(10), players_per_table=4, table_count=2)


# ---------------------------------------------------------------- Monrad rules

def test_round_one_pairs_1_2_3_4_with_higher_number_on_white():
    ps = one_table(players(4))
    pairings = sf.pair_round(ps, 1, [])
    # 1-2 and 3-4; "den som har högst nummer har vit": 2 and 4 have white
    assert ids(pairings) == [(2, 1), (4, 3)]
    assert [p.board for p in pairings] == [1, 2]


def test_position_order_groups_by_score_and_keeps_previous_order():
    ps = one_table(players(6))  # positions 1..6
    r1 = sf.pair_round(ps, 1, [])  # (2-1) (4-3) (6-5) with even numbers on white
    r1[0].result = Result.BLACK_WIN  # 1 beats 2      -> 1: 3p, 2: 1p
    r1[1].result = Result.DRAW       # 3 and 4 draw   -> 2p each
    r1[2].result = Result.WHITE_WIN  # 6 beats 5      -> 6: 3p, 5: 1p
    order = [p.id for p in sf.position_order(ps, [r1])]
    # 3p group in previous order (1, 6), then 2p (3, 4), then 1p (2, 5)
    assert order == [1, 6, 3, 4, 2, 5]


def test_fewest_whites_gets_white_tie_goes_to_lower_placed():
    ps = one_table(players(4))
    r1 = sf.pair_round(ps, 1, [])  # whites: 2 and 4
    r1[0].result = Result.WHITE_WIN  # 2 beats 1
    r1[1].result = Result.WHITE_WIN  # 4 beats 3
    r2 = sf.pair_round(ps, 2, [r1])  # order: 2, 4, 1, 3 -> 2 v 4, 1 v 3
    # 2 and 4 both had white once: tie -> lower placed (4) gets white
    # 1 and 3 both had black: 0 whites each -> lower placed (3) gets white
    assert ids(r2) == [(4, 2), (3, 1)]


def test_backtracks_from_the_bottom_when_last_pair_has_met():
    a, b, c, d = one_table(players(4))
    # Straight down would be 1-2 then 3-4, but 3 and 4 have met -> 1-3, 2-4
    met = {1: set(), 2: set(), 3: {4}, 4: {3}}
    pairs = sf._pair_in_order([a, b, c, d], met, allow_same_team=False)
    assert [(x.id, y.id) for x, y in pairs] == [(1, 3), (2, 4)]


def test_teammates_are_not_paired():
    ps = one_table([P(1, "4A"), P(2, "4A"), P(3, "4B"), P(4, "4B")])
    pairings = sf.pair_round(ps, 1, [], allow_same_team_fallback=False)
    assert all(p.white.team != p.black.team for p in pairings)


def test_teammates_only_meet_as_last_resort():
    ps = one_table([P(1, "4A"), P(2, "4A")])
    with pytest.raises(PairingError):
        sf.pair_round(ps, 1, [], allow_same_team_fallback=False)
    assert ids(sf.pair_round(ps, 1, [])) == [(2, 1)]  # fallback allows it


def test_bye_goes_to_lowest_placed_and_only_once():
    ps = one_table(players(5))
    r1 = sf.pair_round(ps, 1, [])
    assert r1[-1].is_bye and r1[-1].white.id == 5  # lowest placed
    for p in r1:
        if not p.is_bye:
            p.result = Result.WHITE_WIN
    r2 = sf.pair_round(ps, 2, [r1])
    bye = next(p for p in r2 if p.is_bye)
    assert bye.white.id != 5  # 5 already had a bye
    # Order after r1: 3p = 2, 4, 5(bye) ; 1p = 1, 3 -> lowest placed without a bye is 3
    assert bye.white.id == 3


def test_late_entry_is_not_given_the_bye_in_their_first_round():
    ps = one_table(players(6))
    rng = random.Random(1)
    r1 = finish(sf.pair_round(ps, 1, []), rng)
    late = P(id=99, table="A", start_number=7)  # joins before round 2: last, 0 points
    r2 = sf.pair_round([*ps, late], 2, [r1])
    bye = next(p for p in r2 if p.is_bye)
    assert bye.white.id != late.id
    assert any(late in (p.white, p.black) for p in r2 if not p.is_bye)  # late entry plays
    # The bye goes to the lowest placed of the others instead
    others = [p for p in sf.position_order(ps, [r1])]
    assert bye.white is others[-1]


def test_late_entry_gets_the_bye_only_if_nobody_else_can():
    ps = one_table(players(2))
    r1 = sf.pair_round(ps, 1, [])
    r1[0].result = Result.WHITE_WIN
    # Round 2 with a third player: one of the first two must sit out
    late = P(id=99, table="A", start_number=3)
    r2 = sf.pair_round([*ps, late], 2, [r1])
    assert next(p for p in r2 if p.is_bye).white.id != late.id
    for p in r2:
        if not p.is_bye:
            p.result = Result.DRAW
    # Round 3: the late entry has played now and is an ordinary bye candidate again
    r3 = sf.pair_round([*ps, late], 3, [r1, r2])
    byes = [p.white.id for r in (r2, r3) for p in r if p.is_bye]
    assert len(byes) == len(set(byes)) == 2  # still at most one bye each


def test_missing_result_is_an_error():
    ps = one_table(players(4))
    r1 = sf.pair_round(ps, 1, [])
    with pytest.raises(PairingError, match="no result"):
        sf.pair_round(ps, 2, [r1])


# ---------------------------------------------------------------- whole tournament

@pytest.mark.parametrize(
    ("n", "team_size", "per_table", "rounds"),
    [
        (600, 25, 20, 7),  # Schackfyran scale: 24 classes of 25 at tables of ~20
        (61, 12, 10, 5),   # big teams, odd total
        (30, 10, 10, 5),   # 3 teams of 10 on 3 tables: many teammates per table
    ],
)
def test_full_tournament_invariants(n, team_size, per_table, rounds):
    rng = random.Random(n)
    ps = players(n, team_size=team_size)
    sf.assign_tables(ps, players_per_table=per_table, rng=rng)

    history = []
    start = time.perf_counter()
    for r in range(1, rounds + 1):
        history.append(finish(sf.pair_round(ps, r, history, allow_same_team_fallback=False), rng))
    elapsed = time.perf_counter() - start

    met: set[frozenset[int]] = set()
    byes: Counter[int] = Counter()
    whites: Counter[int] = Counter()
    blacks: Counter[int] = Counter()
    for round_pairings in history:
        seen = [p.white.id for p in round_pairings]
        seen += [p.black.id for p in round_pairings if p.black]
        assert sorted(seen) == sorted(p.id for p in ps)  # everyone exactly once per round
        for pr in round_pairings:
            if pr.is_bye:
                byes[pr.white.id] += 1
                continue
            assert pr.white.table == pr.black.table == pr.table  # paired within the table
            assert pr.white.team != pr.black.team  # no teammates
            pair = frozenset((pr.white.id, pr.black.id))
            assert pair not in met  # no rematches
            met.add(pair)
            # Monrad colour rule: white is never the one who already had more whites
            assert whites[pr.white.id] <= whites[pr.black.id]
        for pr in round_pairings:  # update counts after the round
            if not pr.is_bye:
                whites[pr.white.id] += 1
                blacks[pr.black.id] += 1

    assert all(count <= 1 for count in byes.values())  # at most one bye each
    # The rule only compares numbers of whites, so a few players can drift (e.g. BBWWBBB);
    # it should still stay small.
    assert all(abs(whites[p.id] - blacks[p.id]) <= 3 for p in ps)
    assert elapsed < 5, f"pairing {n} players x {rounds} rounds took {elapsed:.1f}s"


# ---------------------------------------------------------------- hall layout (table sizes differ)

def test_layout_uses_every_table():
    layout = [("A", 5), ("B", 6), ("C", 5)]
    # 22 players = 11 boards: spread over all three tables, not packed onto A and B
    sizes = dict(sf.layout_sizes(22, layout))
    assert set(sizes) == {"A", "B", "C"} and sum(sizes.values()) == 22
    # Fewer pairs than tables: one pair per table, the last tables stay empty
    assert sf.layout_sizes(4, layout) == [("A", 2), ("B", 2)]


def test_layout_spreads_players_in_proportion_to_boards():
    sizes = dict(sf.layout_sizes(24, [("A", 5), ("B", 6), ("C", 5)]))
    assert sum(sizes.values()) == 24 and set(sizes) == {"A", "B", "C"}
    assert all(size % 2 == 0 for size in sizes.values())
    assert sizes["B"] >= sizes["A"] and sizes["B"] >= sizes["C"]  # the biggest table gets most


def test_layout_odd_player_gets_the_bye_where_there_is_room():
    sizes = dict(sf.layout_sizes(21, [("A", 5), ("B", 6)]))
    assert sum(sizes.values()) == 21
    assert sum(size % 2 for size in sizes.values()) == 1  # exactly one table with a bye


def test_layout_not_enough_boards():
    with pytest.raises(PairingError, match="need 12 boards, but the tables have only 11"):
        sf.layout_sizes(24, [("A", 5), ("B", 6)])


@pytest.mark.parametrize("seed", range(30))
def test_layout_never_exceeds_a_tables_boards(seed):
    rng = random.Random(seed)
    layout = [(sf.table_label(i), rng.randint(2, 12)) for i in range(rng.randint(1, 12))]
    capacity = sum(b for _, b in layout)
    n = rng.randint(2, 2 * capacity)
    boards = dict(layout)
    sizes = sf.layout_sizes(n, layout)
    assert sum(size for _, size in sizes) == n
    for label, size in sizes:
        assert size // 2 <= boards[label]  # 2 per board (+1 bye)


def test_assign_tables_with_a_layout_uses_its_labels_and_spreads_teams():
    ps = players(40, team_size=8)  # 5 teams of 8
    tables = sf.assign_tables(ps, table_layout=[("1", 6), ("2", 8), ("3", 6)], rng=random.Random(5))
    assert set(tables) == {"1", "2", "3"}
    assert all(len(t) // 2 <= {"1": 6, "2": 8, "3": 6}[label] for label, t in tables.items())
    for table_players in tables.values():
        assert max(Counter(p.team for p in table_players).values()) <= 4
