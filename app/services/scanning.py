"""Entering results by scanning the QR codes on printed pairing slips.

A code holds the result as printed, the game and who was printed as White, e.g.
``3-1 G42 W17`` (see scoresheets).
A scan never silently overwrites a different result that is already saved: it reports a
conflict, and the functionary can then choose to replace it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from app.models import Game, Tournament, TournamentStatus
from app.services.rounds import flip_result, sync_finished
from app.services.scoresheets import parse_payload


class ScanError(ValueError):
    """The code can't be used: not ours, unknown game, finished tournament, ..."""


Status = Literal["saved", "unchanged", "conflict"]


@dataclass
class ScanOutcome:
    status: Status
    game: Game
    tournament: Tournament
    result: str  # stored result the code stands for: "1-0" / "½-½" / "0-1"
    previous: str | None  # stored result before the scan
    tournament_change: str | None = None  # "finished" when this was the last result

    def label(self, stored: str | None) -> str | None:
        return self.tournament.result_labels.get(stored, stored) if stored else None

    def as_json(self) -> dict:
        g, t = self.game, self.tournament
        return {
            "status": self.status,
            "game": {
                "id": g.id,
                "tournament": t.name,
                "tournament_id": t.id,
                "round": g.round.number,
                "seat": f"Table {g.table} · Board {g.board}" if g.table else f"Board {g.board}",
                "white": g.white.name,
                "black": g.black.name,
            },
            "result": self.result,
            "result_label": self.label(self.result),
            "previous": self.previous,
            "previous_label": self.label(self.previous),
            "tournament_change": self.tournament_change,
        }


def _result_for_label(tournament: Tournament, label: str) -> str | None:
    """The stored result a printed label stands for ("3-1" → "1-0" in Schackfyran)."""
    for stored, shown in tournament.result_labels.items():
        if label in (shown, shown.replace("½", "1/2")):
            return stored
    return None


def _find_game(db: Session, game_id: int, *, allow_finished: bool = False) -> Game:
    game = db.get(Game, game_id)
    if game is None:
        raise ScanError("This code belongs to a game that doesn't exist (any more). "
                        "Was the round paired again? Print new slips.")
    if game.is_bye or game.black is None:
        raise ScanError("This code belongs to a bye; there is no result to enter.")
    tournament = game.round.tournament
    if tournament.status == TournamentStatus.FINISHED and not allow_finished:
        raise ScanError(f"{tournament.name} is finished — ask an arbiter to change a result.")
    return game


def record(db: Session, code: str, *, replace: bool = False) -> ScanOutcome:
    """Save the result a scanned code stands for.

    Returns "saved", "unchanged" (that result was already there) or "conflict" (another
    result is saved; nothing is changed unless `replace` is true).
    """
    parsed = parse_payload(code)
    if parsed is None:
        raise ScanError("That isn't a result code from a printed pairing slip.")
    game = _find_game(db, parsed.game_id)
    tournament = game.round.tournament
    result = _result_for_label(tournament, parsed.label)
    if result is None:
        raise ScanError(f"“{parsed.label}” is not a result in {tournament.name}.")
    # The slip's labels are from the side printed as White. If the arbiter has swapped the
    # colours since printing, that player is now Black: turn the result round.
    if parsed.white_id is not None and parsed.white_id != game.white_id:
        if parsed.white_id != game.black_id:
            raise ScanError("This slip is for other players than the game now has. "
                            "Print new slips for this round.")
        result = flip_result(result)

    previous = game.result
    if previous == result:
        return ScanOutcome("unchanged", game, tournament, result, previous)
    if previous is not None and not replace:
        return ScanOutcome("conflict", game, tournament, result, previous)
    game.result = result
    change = sync_finished(tournament)
    db.commit()
    return ScanOutcome("saved", game, tournament, result, previous, change)


def undo(db: Session, game_id: int, scanned: str, previous: str | None) -> str | None:
    """Put back what was there before a scan, unless someone has changed it since.

    Works even when the scan finished the tournament (it is reopened). Returns
    "reopened" in that case, else None.
    """
    game = _find_game(db, game_id, allow_finished=True)
    valid = set(game.round.tournament.result_labels)
    if scanned not in valid or (previous is not None and previous not in valid):
        raise ScanError("Unknown result.")
    if game.result != scanned:
        raise ScanError("This result has been changed since your scan; nothing was undone.")
    game.result = previous
    change = sync_finished(game.round.tournament)
    db.commit()
    return change
