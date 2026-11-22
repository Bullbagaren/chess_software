"""Round-robin pairing with FIDE Berger tables (FIDE Handbook C.05, Annex 1).

Building the tables (verified against the handbook's 7/8-player table):
  1. round 1: 1–n, 2–(n−1), 3–(n−2), ...   (player named first has White)
  2. next round: add n/2 to every number except n, wrapping around within 1 … n−1
  3. player n switches side (White/Black) every round; the others keep their side
With an odd number of players the highest number (n+1) is the bye.

Double round robin: the last two rounds of the first cycle are swapped, and the second
cycle repeats the first with colours reversed, so nobody gets the same colour three times
in a row.

Berger numbers come from the players' seed order (seed 1 = number 1). FIDE draws the
numbers by lot; shuffle the seeds before round 1 if you want that.
"""

from collections.abc import Sequence
from typing import Protocol

from app.services.pairing import History, Pairing, PairingError


class Player(Protocol):
    id: int
    seed: int


def number_of_rounds(player_count: int, cycles: int = 1) -> int:
    """Rounds per cycle: n − 1 for an even field, n for an odd field (everyone gets one bye)."""
    if player_count < 2:
        return 0
    per_cycle = player_count - 1 if player_count % 2 == 0 else player_count
    return per_cycle * cycles


def berger_table(n: int) -> list[list[tuple[int, int]]]:
    """All rounds for an even n as (white, black) Berger numbers, boards in table order."""
    if n < 2 or n % 2:
        raise ValueError("berger_table needs an even number of players (add a bye slot).")
    half = n // 2

    def shift(x: int) -> int:
        return x if x == n else (x - 1 + half) % (n - 1) + 1

    rounds = []
    pairs = [(i, n + 1 - i) for i in range(1, half + 1)]
    for _ in range(n - 1):
        rounds.append(pairs)
        next_pairs = []
        for white, black in pairs:
            w, b = shift(white), shift(black)
            # Player n changes side every round; everyone else keeps theirs
            next_pairs.append((b, w) if n in (w, b) else (w, b))
        pairs = next_pairs
    return rounds


def schedule(n: int, cycles: int = 1) -> list[list[tuple[int, int]]]:
    """Every round for n players (any n ≥ 2) and 1 or 2 cycles.

    An odd n uses the table for n + 1; pairs with number n + 1 are byes.
    """
    if cycles not in (1, 2):
        raise ValueError("cycles must be 1 (single) or 2 (double round robin).")
    size = n if n % 2 == 0 else n + 1
    first = berger_table(size)
    if cycles == 1:
        return first
    # Double: swap the last two rounds of cycle 1; cycle 2 = original cycle 1, colours reversed
    cycle_one = first[:-2] + [first[-1], first[-2]] if len(first) >= 2 else first
    cycle_two = [[(b, w) for w, b in rnd] for rnd in first]
    return cycle_one + cycle_two


def pair_round(
    players: Sequence[Player], round_number: int, history: History, *, cycles: int = 1
) -> list[Pairing]:
    """Pairings for `round_number` (1-based) from the Berger table.

    `players` must be the full field from round 1 (Berger numbers depend on it), in any
    order — they are numbered by seed. A bye is Pairing(player, None, board=0).
    """
    n = len(players)
    if n < 2:
        raise PairingError("A round robin needs at least 2 players.")
    if round_number != len(history) + 1:
        raise PairingError(
            f"Round {round_number} requested, but history has {len(history)} rounds."
        )
    rounds = schedule(n, cycles)
    if not 1 <= round_number <= len(rounds):
        raise PairingError(f"A round robin of {n} players has only {len(rounds)} rounds.")

    by_number = {i: p for i, p in enumerate(sorted(players, key=lambda p: (p.seed, p.id)), 1)}
    pairings: list[Pairing] = []
    bye: Pairing | None = None
    board = 0
    for white, black in rounds[round_number - 1]:
        if white > n or black > n:  # the bye slot of an odd field
            bye = Pairing(white=by_number[min(white, black)], black=None, board=0)
            continue
        board += 1
        pairings.append(Pairing(white=by_number[white], black=by_number[black], board=board))
    if bye:
        pairings.append(bye)
    return pairings
