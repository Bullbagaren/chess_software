"""Round robin (Berger tables, FIDE C.05 Annex 1)."""

from collections import Counter
from dataclasses import dataclass
from itertools import combinations

import pytest

from app.services.pairing import PairingError
from app.services.pairing import round_robin as rr

# FIDE Handbook C.05 Annex 1, table for 7 or 8 players
FIDE_TABLE_8 = [
    [(1, 8), (2, 7), (3, 6), (4, 5)],
    [(8, 5), (6, 4), (7, 3), (1, 2)],
    [(2, 8), (3, 1), (4, 7), (5, 6)],
    [(8, 6), (7, 5), (1, 4), (2, 3)],
    [(3, 8), (4, 2), (5, 1), (6, 7)],
    [(8, 7), (1, 6), (2, 5), (3, 4)],
    [(4, 8), (5, 3), (6, 2), (7, 1)],
]


@dataclass(eq=False)
class P:
    id: int
    seed: int


def field(n: int) -> list[P]:
    return [P(id=100 + i, seed=i) for i in range(1, n + 1)]


def play_all(players: list[P], cycles: int = 1) -> list[list]:
    history: list[list] = []
    for r in range(1, rr.number_of_rounds(len(players), cycles) + 1):
        history.append(rr.pair_round(players, r, history, cycles=cycles))
    return history


def test_berger_table_matches_fide_handbook():
    assert rr.berger_table(8) == FIDE_TABLE_8


def test_seven_players_use_the_eight_table_with_eight_as_bye():
    players = field(7)
    history = play_all(players)
    assert len(history) == 7
    for round_pairings, table_round in zip(history, FIDE_TABLE_8, strict=True):
        games = {(p.white.seed, p.black.seed) for p in round_pairings if not p.is_bye}
        assert games == {(w, b) for w, b in table_round if 8 not in (w, b)}
        bye = [p.white.seed for p in round_pairings if p.is_bye]
        assert bye == [next(w if b == 8 else b for w, b in table_round if 8 in (w, b))]


@pytest.mark.parametrize("n", [2, 3, 4, 5, 6, 9, 10, 13, 16, 20])
def test_single_round_robin_everyone_meets_once(n):
    players = field(n)
    history = play_all(players)
    met = Counter()
    byes = Counter()
    for round_pairings in history:
        seen = [p.white.id for p in round_pairings]
        seen += [p.black.id for p in round_pairings if p.black]
        assert sorted(seen) == sorted(p.id for p in players)  # everyone once per round
        for p in round_pairings:
            if p.is_bye:
                byes[p.white.id] += 1
            else:
                met[frozenset((p.white.id, p.black.id))] += 1
    assert set(met) == {frozenset(pair) for pair in combinations([p.id for p in players], 2)}
    assert set(met.values()) == {1}
    if n % 2:
        assert sorted(byes.values()) == [1] * n  # odd field: everyone sits out once


@pytest.mark.parametrize("n", [4, 6, 7, 8, 10, 14])
def test_double_round_robin_both_colours_and_no_three_in_a_row(n):
    players = field(n)
    history = play_all(players, cycles=2)
    games = Counter()
    colours: dict[int, list[str]] = {p.id: [] for p in players}
    for round_pairings in history:
        for p in round_pairings:
            if p.is_bye:
                continue
            games[(p.white.id, p.black.id)] += 1
            colours[p.white.id].append("W")
            colours[p.black.id].append("B")
    for a, b in combinations([p.id for p in players], 2):
        assert games[(a, b)] == 1 and games[(b, a)] == 1  # once with each colour
    for seq in colours.values():
        assert "WWW" not in "".join(seq) and "BBB" not in "".join(seq)


def test_round_out_of_range():
    players = field(4)
    history = play_all(players)
    with pytest.raises(PairingError):
        rr.pair_round(players, 4, history)
