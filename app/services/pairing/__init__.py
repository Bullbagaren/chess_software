"""Pairing algorithms, one module per tournament format.

Every format module should provide the same two functions so the rest of the app
can call them without knowing the format:

    number_of_rounds(player_count: int) -> int | None
        Rounds needed for this many players. None = the organizer chooses on the form.

    pair_round(players, round_number, history, ...) -> list[Pairing]
        Pairings for one round. `players` are the active players; `history` holds the
        pairings (with results) of all earlier rounds. Formats add keyword options
        (swiss: total_rounds, initial_colour; round_robin: cycles; schackfyran: fallback).

Formats:
  round_robin   FIDE Berger tables (C.05 Annex 1), single or double — pure Python
  swiss         FIDE (Dutch) system C.04.3, Feb 2026 rules — computed by the bbpPairings
                engine (installed in the Docker image), the engine of FIDE-endorsed SwissSys
  schackfyran   Monrad within tables, teams kept apart — pure Python
  knockout      not implemented yet
"""

from dataclasses import dataclass
from enum import StrEnum

from app.models import TournamentPlayer


class PairingError(Exception):
    """No valid pairing exists (e.g. everyone at a table has already met)."""


class Result(StrEnum):
    WHITE_WIN = "1-0"
    BLACK_WIN = "0-1"
    DRAW = "½-½"
    # Never stored: used when the arbiter pairs a round although this game has no result.
    # The game counts as played (the two won't meet again, colours count) but gives
    # 0 points to both players for the pairing.
    UNKNOWN = "?"


@dataclass
class Pairing:
    white: TournamentPlayer
    black: TournamentPlayer | None  # None = white gets a bye
    board: int  # 1 = top board (0 for a bye). Normal tournaments: this is also the table number
    # Schackfyran only: the table this board is at ("A", "B", "12" — a table holds several
    # boards). None for normal tournaments, where table and board are the same thing.
    table: str | None = None
    result: Result | None = None  # filled in when the game is finished

    @property
    def is_bye(self) -> bool:
        return self.black is None


# All earlier rounds: history[0] is round 1, history[1] is round 2, ...
History = list[list[Pairing]]
