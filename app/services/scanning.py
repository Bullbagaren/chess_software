"""Entering results by scanning the QR codes on printed pairing slips.

A code holds the result as printed and the game, e.g. ``3-1 G42`` (see scoresheets).
A scan never silently overwrites a different result that is already saved: it reports a
conflict, and the functionary can then choose to replace it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from app.models import Game, Tournament, TournamentStatus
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
        }


def _result_for_label(tournament: Tournament, label: str) -> str | None:
    """The stored result a printed label stands for ("3-1" → "1-0" in Schackfyran)."""
    for stored, shown in tournament.result_labels.items():
        if label in (shown, shown.replace("½", "1/2")):
            return stored
    return None


def _find_game(db: Session, game_id: int) -> Game:
    game = db.get(Game, game_id)
    if game is None:
        raise ScanError("This code belongs to a game that doesn't exist (any more). "
                        "Was the round paired again? Print new slips.")
    if game.is_bye or game.black is None:
        raise ScanError("This code belongs to a bye; there is no result to enter.")
    if game.round.tournament.status == TournamentStatus.FINISHED:
        raise ScanError(f"{game.round.tournament.name} is finished; results can't be changed.")
    return game


def record(db: Session, code: str, *, replace: bool = False) -> ScanOutcome:
    """Save the result a scanned code stands for.

    Returns "saved", "unchanged" (that result was already there) or "conflict" (another
    result is saved; nothing is changed unless `replace` is true).
    """
    parsed = parse_payload(code)
    if parsed is None:
        raise ScanError("That isn't a result code from a printed pairing slip.")
    label, game_id = parsed
    game = _find_game(db, game_id)
    tournament = game.round.tournament
    result = _result_for_label(tournament, label)
    if result is None:
        raise ScanError(f"“{label}” is not a result in {tournament.name}.")

    previous = game.result
    if previous == result:
        return ScanOutcome("unchanged", game, tournament, result, previous)
    if previous is not None and not replace:
        return ScanOutcome("conflict", game, tournament, result, previous)
    game.result = result
    db.commit()
    return ScanOutcome("saved", game, tournament, result, previous)


def undo(db: Session, game_id: int, scanned: str, previous: str | None) -> Game:
    """Put back what was there before a scan, unless someone has changed it since."""
    game = _find_game(db, game_id)
    valid = set(game.round.tournament.result_labels)
    if scanned not in valid or (previous is not None and previous not in valid):
        raise ScanError("Unknown result.")
    if game.result != scanned:
        raise ScanError("This result has been changed since your scan; nothing was undone.")
    game.result = previous
    db.commit()
    return game
