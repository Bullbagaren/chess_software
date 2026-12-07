"""Printable pairing slips with QR codes, so functionaries can scan results as they come in.

Each board gets one slip: White on the left, Black on the right, and three QR codes —
under White, in the middle and under Black. Scanning one gives the result it stands for
(in Schackfyran: 3-1, 2-2 or 1-3) followed by the game it belongs to and the player
printed as White, e.g. ``3-1 G42 W17``. A bare "3-1" would not say *which* game was won,
so the game number travels along; the White player lets a scan stay correct when the
arbiter has swapped the colours after printing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import segno

from app.models import Game, Round, Tournament
from app.services.pairing import Result

# Left to right on the slip: White wins, draw, Black wins
SLIP_RESULTS = (Result.WHITE_WIN, Result.DRAW, Result.BLACK_WIN)

# "W17" (the player printed on the White side) was added later; older slips lack it
PAYLOAD_PATTERN = re.compile(r"^(?P<label>\S+) G(?P<game_id>\d+)(?: W(?P<white_id>\d+))?$")


@dataclass(frozen=True)
class ParsedCode:
    label: str  # the result as printed, from the White side's view: "3-1"
    game_id: int
    white_id: int | None  # who was printed as White; None on slips from before this existed


def qr_payload(game: Game, label: str) -> str:
    """What a QR code contains: the result as printed, the game, and who was printed as
    White, e.g. ``"3-1 G42 W17"``. The last part keeps old slips right if the arbiter
    swaps the colours afterwards (the players sat the wrong way round)."""
    return f"{label} G{game.id} W{game.white_id}"


def parse_payload(text: str) -> ParsedCode | None:
    """The reverse of qr_payload: ``"3-1 G42 W17"`` → ``ParsedCode("3-1", 42, 17)``;
    None for anything else."""
    match = PAYLOAD_PATTERN.match(text.strip())
    if not match:
        return None
    white = match["white_id"]
    return ParsedCode(match["label"], int(match["game_id"]), int(white) if white else None)


def qr_svg(text: str) -> str:
    """A QR code as inline SVG that scales to its box (sharp at any print size)."""
    # Error level M survives a fold or a pencil mark; border 2 is enough on a white slip
    return segno.make(text, error="m", micro=False).svg_inline(omitsize=True, border=2)


@dataclass(frozen=True)
class Code:
    label: str  # "3-1"
    payload: str  # "3-1 G42"
    svg: str


@dataclass(frozen=True)
class Slip:
    game: Game
    codes: tuple[Code, ...]  # under White, middle, under Black; none for a bye

    @property
    def is_bye(self) -> bool:
        return not self.codes


def slips(tournament: Tournament, rnd: Round) -> list[Slip]:
    """One slip per game in board order, byes included (so each table's slips stay together).

    A bye's slip tells the player they don't play; it has no codes (no result to scan).
    """
    labels = tournament.result_labels
    played = []
    for game in rnd.games:
        if game.is_bye or game.black is None:
            played.append(Slip(game, ()))
            continue
        codes = []
        for result in SLIP_RESULTS:
            label = labels.get(result.value, result.value)
            # Plain ASCII inside the code ("1/2-1/2", not "½-½"): every scanner reads it
            payload = qr_payload(game, label.replace("½", "1/2"))
            codes.append(Code(label, payload, qr_svg(payload)))
        played.append(Slip(game, tuple(codes)))
    return played
