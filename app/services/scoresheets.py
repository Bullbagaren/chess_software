"""Printable pairing slips with QR codes, so functionaries can scan results as they come in.

Each board gets one slip: White on the left, Black on the right, and three QR codes —
under White, in the middle and under Black. Scanning one gives the result it stands for
(in Schackfyran: 3-1, 2-2 or 1-3) followed by the game it belongs to, e.g. ``3-1 G42``.
A bare "3-1" would not say *which* game was won, so the game number travels along; the
scanner can read the result from the start and the game from the end.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import segno

from app.models import Game, Round, Tournament
from app.services.pairing import Result

# Left to right on the slip: White wins, draw, Black wins
SLIP_RESULTS = (Result.WHITE_WIN, Result.DRAW, Result.BLACK_WIN)

PAYLOAD_PATTERN = re.compile(r"^(?P<label>\S+) G(?P<game_id>\d+)$")


def qr_payload(game: Game, label: str) -> str:
    """What a QR code contains: the result as printed, then the game, e.g. ``"3-1 G42"``."""
    return f"{label} G{game.id}"


def parse_payload(text: str) -> tuple[str, int] | None:
    """The reverse of qr_payload: ``"3-1 G42"`` → ``("3-1", 42)``; None for anything else."""
    match = PAYLOAD_PATTERN.match(text.strip())
    return (match["label"], int(match["game_id"])) if match else None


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
    codes: tuple[Code, Code, Code]  # under White, middle, under Black


def slips(tournament: Tournament, rnd: Round) -> tuple[list[Slip], list[Game]]:
    """One slip per played game (in board order) and the byes, which need no codes."""
    labels = tournament.result_labels
    played, byes = [], []
    for game in rnd.games:
        if game.is_bye or game.black is None:
            byes.append(game)
            continue
        codes = []
        for result in SLIP_RESULTS:
            label = labels.get(result.value, result.value)
            # Plain ASCII inside the code ("1/2-1/2", not "½-½"): every scanner reads it
            payload = qr_payload(game, label.replace("½", "1/2"))
            codes.append(Code(label, payload, qr_svg(payload)))
        played.append(Slip(game, tuple(codes)))
    return played, byes
