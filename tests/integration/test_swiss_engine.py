"""Swiss pairing through bbpPairings (FIDE Dutch, rules in force from 1 Feb 2026).

These tests run the real engine, which is installed in the Docker image. Run them there:

    docker compose run --rm --user root -v "$PWD/tests:/app/tests" app \
        sh -c "pip install -q pytest && pytest tests/integration"

Elsewhere they are skipped.
"""

import os
import random
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pytest

from app.config import settings
from app.services.pairing import Pairing, PairingError, Result, swiss

pytestmark = pytest.mark.skipif(
    not Path(settings.bbppairings_path).is_file(),
    reason="bbpPairings is only installed in the Docker image",
)


@dataclass(eq=False)
class P:
    id: int
    seed: int
    name: str = ""
    rating: int | None = None


def field(n: int) -> list[P]:
    return [
        P(id=1000 + i, seed=i, name=f"Player {i}", rating=2400 - 10 * i) for i in range(1, n + 1)
    ]


def paired_ids(round_pairings: list[Pairing]) -> set[int]:
    return {p.white.id for p in round_pairings} | {p.black.id for p in round_pairings if p.black}


def play(players, rounds, seed=0, absent=None):
    """Play a whole tournament with random results. absent: {round: {player ids}}."""
    rng = random.Random(seed)
    history: list[list[Pairing]] = []
    for r in range(1, rounds + 1):
        out = (absent or {}).get(r, set())
        active = [p for p in players if p.id not in out]
        pairings = swiss.pair_round(active, r, history, total_rounds=rounds, all_players=players)
        for p in pairings:
            if not p.is_bye:
                p.result = rng.choice(list(Result))
        history.append(pairings)
    return history


def engine_check(players, history, rounds) -> list[str]:
    """Let the engine re-check every round; returns the reported discrepancies."""
    trf, _ = swiss.build_trf(players, {p.id for p in players}, history, rounds)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "t.trf")
        Path(path).write_text(trf)
        proc = subprocess.run(
            [settings.bbppairings_path, "--dutch", path, "-c"], capture_output=True, text=True
        )
    assert proc.returncode == 0, proc.stderr
    return [line for line in proc.stdout.splitlines() if line.strip() and "Round #" not in line]


def test_round_one_is_the_dutch_top_half_against_bottom_half():
    players = field(8)
    pairings = swiss.pair_round(players, 1, [], total_rounds=5)
    # S1 = 1-4 vs S2 = 5-8; odd pairing numbers get the initial colour (white)
    assert [(p.white.seed, p.black.seed) for p in pairings] == [(1, 5), (6, 2), (3, 7), (8, 4)]
    assert [p.board for p in pairings] == [1, 2, 3, 4]


def test_initial_colour_black_flips_round_one():
    pairings = swiss.pair_round(field(8), 1, [], total_rounds=5, initial_colour="B")
    assert [(p.white.seed, p.black.seed) for p in pairings] == [(5, 1), (2, 6), (7, 3), (4, 8)]


def test_odd_field_gives_the_bye_to_the_lowest_player():
    pairings = swiss.pair_round(field(7), 1, [], total_rounds=5)
    assert pairings[-1].is_bye and pairings[-1].white.seed == 7 and pairings[-1].board == 0


@pytest.mark.parametrize(("n", "rounds", "seed"), [(8, 5, 1), (21, 7, 2), (40, 9, 3), (101, 7, 4)])
def test_whole_tournament_passes_the_engines_fide_check(n, rounds, seed):
    players = field(n)
    history = play(players, rounds, seed)
    assert engine_check(players, history, rounds) == []

    met: set[frozenset[int]] = set()
    byes: Counter[int] = Counter()
    for round_pairings in history:
        seen = [p.white.id for p in round_pairings]
        seen += [p.black.id for p in round_pairings if p.black]
        assert sorted(seen) == sorted(p.id for p in players)
        for p in round_pairings:
            if p.is_bye:
                byes[p.white.id] += 1
                continue
            pair = frozenset((p.white.id, p.black.id))
            assert pair not in met  # C1: no rematches
            met.add(pair)
    assert all(v == 1 for v in byes.values())  # C2: at most one bye


def test_absent_and_withdrawn_players_are_left_out_and_keep_their_numbers():
    players = field(10)
    absent = {2: {players[0].id}, 3: {players[0].id, players[9].id}}  # #1 misses 2-3, #10 misses 3
    history = play(players, 4, seed=5, absent=absent)
    assert players[0].id not in paired_ids(history[1])
    assert players[0].id not in paired_ids(history[2])
    assert players[9].id not in paired_ids(history[2])
    assert players[0].id in paired_ids(history[3])  # back in round 4
    assert engine_check(players, history, 4) == []


def test_impossible_pairing_raises():
    players = field(4)
    history = play(players, 3, seed=6)  # 4 players, 3 rounds: everyone has met everyone
    with pytest.raises(PairingError, match="No valid pairing"):
        swiss.pair_round(players, 4, history, total_rounds=4)


def test_missing_result_raises():
    players = field(4)
    r1 = swiss.pair_round(players, 1, [], total_rounds=3)
    with pytest.raises(PairingError, match="no result"):
        swiss.pair_round(players, 2, [r1], total_rounds=3)


def test_names_with_non_ascii_letters_are_fine():
    players = [P(1, 1, "Åsa Öberg"), P(2, 2, "Jürgen Müller"), P(3, 3, "Zoë"), P(4, 4, "Ægir")]
    assert len(swiss.pair_round(players, 1, [], total_rounds=3)) == 2
