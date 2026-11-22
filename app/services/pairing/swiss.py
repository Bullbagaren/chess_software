"""Swiss pairing: FIDE (Dutch) System, C.04.3 (in force from 1 Feb 2026), via bbpPairings.

The pairings are computed by bbpPairings v6.0.0, the engine used by the FIDE-endorsed
tournament manager SwissSys. It implements the Dutch rules in force from 1 February 2026.
  https://github.com/BieremaBoyzProgramming/bbpPairings  (Apache-2.0)
The engine is installed in the Docker image at /usr/local/bin/bbpPairings (see Dockerfile).

This module only translates: it writes the tournament as a TRF file (FIDE's Tournament
Report File, with the TRF(x) extensions the engine reads), runs the engine, and reads the
pairings back. No pairing decisions are made in Python.

Note: FIDE endorses complete programs after a review, not engines on their own, so this app
is not itself a FIDE-endorsed program — its Swiss pairings come from the engine used inside
one.
"""

import os
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from app.config import settings
from app.services.pairing import History, Pairing, PairingError, Result

ENGINE_VERSION = "6.0.0"
ENGINE_TIMEOUT_SECONDS = 120

WHITE, BLACK = "W", "B"
WIN_POINTS, DRAW_POINTS, LOSS_POINTS = 1.0, 0.5, 0.0
BYE_POINTS = 1.0  # a pairing-allocated bye scores as a win (C.04.1)


class Player(Protocol):
    id: int
    seed: int
    name: str
    rating: int | None


class EngineNotFound(RuntimeError):
    """bbpPairings is not installed (it is part of the Docker image)."""


def number_of_rounds(player_count: int) -> int | None:
    """None = the organizer declares the number of rounds in advance (C.04.1)."""
    return None


def engine_path() -> str:
    path = settings.bbppairings_path
    if not path or not Path(path).is_file():
        raise EngineNotFound(
            f"bbpPairings not found at {path!r}. It is installed in the Docker image; "
            "set BBPPAIRINGS_PATH to use it elsewhere."
        )
    return path


# ---------------------------------------------------------------------------
# TRF export
# ---------------------------------------------------------------------------

def _put(line: list[str], column: int, text: str) -> None:
    """Write `text` into a fixed-width line at 1-based `column`."""
    start = column - 1
    if len(line) < start + len(text):
        line.extend(" " * (start + len(text) - len(line)))
    line[start:start + len(text)] = list(text)


def _trf_name(name: str) -> str:
    # TRF is a fixed-width text format; keep the 33-character name field ASCII-safe
    return (name or "").encode("ascii", "replace").decode()[:33]


_RESULT_CODES = {
    Result.WHITE_WIN: ("1", "0", WIN_POINTS, LOSS_POINTS),
    Result.BLACK_WIN: ("0", "1", LOSS_POINTS, WIN_POINTS),
    Result.DRAW: ("=", "=", DRAW_POINTS, DRAW_POINTS),
    # Missing result, paired anyway by the arbiter: a played game with 0 points for both
    Result.UNKNOWN: ("0", "0", LOSS_POINTS, LOSS_POINTS),
}


def build_trf(
    players: Sequence[Player],
    active_ids: set[int],
    history: History,
    total_rounds: int,
    initial_colour: str = WHITE,
) -> tuple[str, dict[int, Player]]:
    """The tournament as TRF text, plus {pairing number: player}.

    Pairing numbers (TPN) follow seed order. Players not in `active_ids` get a zero-point
    bye ("0000 - Z") for the round being paired, so the engine leaves them out. Rounds a
    player missed (late entry, absence) are written as zero-point byes too.
    """
    ordered = sorted(players, key=lambda p: (p.seed, p.id))
    number_of = {p.id: i for i, p in enumerate(ordered, start=1)}
    by_number = {number_of[p.id]: p for p in ordered}

    entries: dict[int, list[tuple[int, str, str]]] = {p.id: [] for p in ordered}
    points: dict[int, float] = {p.id: 0.0 for p in ordered}
    for round_pairings in history:
        seen: set[int] = set()
        for pr in round_pairings:
            if pr.white.id not in number_of or (pr.black and pr.black.id not in number_of):
                raise PairingError("History contains a player who is not in the player list.")
            seen.add(pr.white.id)
            if pr.is_bye:
                entries[pr.white.id].append((0, "-", "U"))  # pairing-allocated bye
                points[pr.white.id] += BYE_POINTS
                continue
            seen.add(pr.black.id)
            if pr.result is None:
                raise PairingError(
                    f"Board {pr.board} has no result yet — enter all results first."
                )
            w_code, b_code, w_points, b_points = _RESULT_CODES[pr.result]
            entries[pr.white.id].append((number_of[pr.black.id], "w", w_code))
            entries[pr.black.id].append((number_of[pr.white.id], "b", b_code))
            points[pr.white.id] += w_points
            points[pr.black.id] += b_points
        for p in ordered:
            if p.id not in seen:
                entries[p.id].append((0, "-", "Z"))  # missed this round: zero-point bye

    lines = [
        "012 Chess Software tournament",
        f"XXR {total_rounds}",
        f"XXC {'white1' if initial_colour == WHITE else 'black1'}",
    ]
    for p in ordered:
        line: list[str] = []
        _put(line, 1, "001")
        _put(line, 5, f"{number_of[p.id]:>4}")
        _put(line, 15, f"{_trf_name(p.name):<33}")
        if p.rating:
            _put(line, 49, f"{p.rating:>4}")
        _put(line, 81, f"{points[p.id]:>4.1f}")
        round_entries = list(entries[p.id])
        if p.id not in active_ids:
            round_entries.append((0, "-", "Z"))  # not paired in the round being paired
        for i, (opponent, colour, code) in enumerate(round_entries):
            column = 92 + 10 * i
            _put(line, column, "0000" if opponent == 0 else f"{opponent:>4}")
            _put(line, column + 5, colour)
            _put(line, column + 7, code)
        lines.append("".join(line).rstrip())
    return "\n".join(lines) + "\n", by_number


# ---------------------------------------------------------------------------
# Pairing
# ---------------------------------------------------------------------------

def _run_engine(trf: str) -> str:
    executable = engine_path()
    with tempfile.TemporaryDirectory(prefix="pairing-") as tmp:
        trf_file = os.path.join(tmp, "tournament.trf")
        out_file = os.path.join(tmp, "pairings.txt")
        Path(trf_file).write_text(trf, encoding="ascii", newline="\n")
        try:
            proc = subprocess.run(
                [executable, "--dutch", trf_file, "-p", out_file],
                capture_output=True,
                text=True,
                timeout=ENGINE_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise PairingError("The pairing engine took too long.") from exc
        if proc.returncode == 1:
            raise PairingError(
                "No valid pairing exists for this round (e.g. too many players have "
                "already met each other)."
            )
        if proc.returncode != 0:
            raise RuntimeError(
                f"bbpPairings failed (exit {proc.returncode}): {proc.stderr.strip()}"
            )
        return Path(out_file).read_text()


def pair_round(
    players: Sequence[Player],
    round_number: int,
    history: History,
    *,
    total_rounds: int,
    all_players: Sequence[Player] | None = None,
    initial_colour: str = WHITE,
) -> list[Pairing]:
    """Pairings for `round_number` (1-based), computed by bbpPairings (FIDE Dutch).

    players:         the players to pair this round
    total_rounds:    the declared number of rounds (required by the Dutch rules)
    all_players:     everyone in the tournament, including withdrawn or absent players
                     (they keep their pairing numbers); defaults to `players` plus anyone
                     in the history
    initial_colour:  colour of pairing number 1 in round 1, drawn by lot ("W" or "B")
    returns:         boards in engine order (board 1 first); a bye is Pairing(p, None, 0)
    """
    if round_number != len(history) + 1:
        raise PairingError(
            f"Round {round_number} requested, but history has {len(history)} rounds."
        )
    if not 1 <= round_number <= total_rounds:
        raise PairingError(
            f"Round {round_number} is outside the {total_rounds} declared rounds."
        )
    if initial_colour not in (WHITE, BLACK):
        raise ValueError('initial_colour must be "W" or "B".')
    if len(players) < 2:
        raise PairingError("Need at least 2 players.")

    everyone: dict[int, Player] = {p.id: p for p in (all_players or players)}
    for p in players:
        everyone.setdefault(p.id, p)
    for round_pairings in history:
        for pr in round_pairings:
            everyone.setdefault(pr.white.id, pr.white)
            if pr.black:
                everyone.setdefault(pr.black.id, pr.black)

    trf, by_number = build_trf(
        list(everyone.values()), {p.id for p in players}, history, total_rounds, initial_colour
    )
    output = _run_engine(trf).split()

    count = int(output[0])
    numbers = [int(x) for x in output[1:]]
    if len(numbers) != 2 * count:
        raise RuntimeError(f"Unexpected bbpPairings output: {' '.join(output)!r}")

    pairings: list[Pairing] = []
    bye: Pairing | None = None
    board = 0
    for white, black in zip(numbers[::2], numbers[1::2], strict=True):
        if black == 0:
            bye = Pairing(white=by_number[white], black=None, board=0)
            continue
        board += 1
        pairings.append(Pairing(white=by_number[white], black=by_number[black], board=board))
    if bye:
        pairings.append(bye)
    return pairings
