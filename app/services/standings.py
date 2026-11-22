"""Scoreboard: player and team standings for a tournament.

Points per format:
  Swiss / round robin / knockout   win 1, draw ½, loss 0, bye 1
  Schackfyran (Monrad)             win 3, draw 2, loss 1, bye BYE_POINTS (3)
Games without a result give no points yet; they are counted as `pending`.

Tiebreaks (simplified — no virtual opponents for byes):
  Swiss         Buchholz: sum of the current points of every opponent played
  Round robin   Sonneborn-Berger: points of beaten opponents + half of drawn opponents' points
  Schackfyran   none — ties keep seed order
"""

from dataclasses import dataclass, field

from app.models import Tournament, TournamentFormat, TournamentPlayer
from app.services.pairing import Result, schackfyran

POINT_SYSTEMS = {
    # format: (win, draw, loss, bye)
    TournamentFormat.SCHACKFYRAN: (
        schackfyran.WIN_POINTS,
        schackfyran.DRAW_POINTS,
        schackfyran.LOSS_POINTS,
        schackfyran.BYE_POINTS,
    ),
}
STANDARD_POINTS = (1.0, 0.5, 0.0, 1.0)

TIEBREAK_LABELS = {
    TournamentFormat.SWISS: ("Buchholz", "Sum of the opponents' points"),
    TournamentFormat.ROUND_ROBIN: (
        "SB",
        "Sonneborn-Berger: points of beaten opponents plus half of drawn opponents' points",
    ),
}


@dataclass
class PlayerRow:
    player: TournamentPlayer
    rank: int = 0
    points: float = 0.0
    wins: int = 0
    draws: int = 0
    losses: int = 0
    byes: int = 0
    pending: int = 0
    tiebreak: float | None = None
    # (opponent id, my result: "W"/"D"/"L") for tiebreak calculation
    _games: list[tuple[int, str]] = field(default_factory=list, repr=False)

    @property
    def played(self) -> int:
        return self.wins + self.draws + self.losses


@dataclass
class TeamRow:
    team: str
    rank: int = 0
    points: float = 0.0
    players: int = 0
    played: int = 0


@dataclass
class Standings:
    rows: list[PlayerRow]
    teams: list[TeamRow]
    tiebreak_label: str | None
    tiebreak_help: str | None
    pending: int  # games without a result
    has_results: bool


def format_points(value: float) -> str:
    """3.5 -> '3½', 0.5 -> '½', 4.0 -> '4'."""
    whole = int(value)
    if value - whole == 0.5:
        return f"{whole}½" if whole else "½"
    return f"{value:g}"


def _assign_ranks(rows: list, key) -> None:
    """Shared ranks for equal keys: 1, 2, 2, 4."""
    previous = None
    for i, row in enumerate(rows, start=1):
        k = key(row)
        if k != previous:
            row.rank = i
            previous = k
        else:
            row.rank = rows[i - 2].rank


def compute(tournament: Tournament) -> Standings:
    fmt = TournamentFormat(tournament.format)
    win, draw, loss, bye = POINT_SYSTEMS.get(fmt, STANDARD_POINTS)
    rows = {p.id: PlayerRow(player=p) for p in tournament.players}
    pending_total = 0

    for rnd in tournament.paired_rounds:
        for game in rnd.games:
            white = rows.get(game.white_id)
            if game.is_bye:
                if white:
                    white.byes += 1
                    white.points += bye
                continue
            black = rows.get(game.black_id)
            if not game.result:
                pending_total += 1
                for row in (white, black):
                    if row:
                        row.pending += 1
                continue
            outcome = {
                Result.WHITE_WIN.value: ("W", "L"),
                Result.BLACK_WIN.value: ("L", "W"),
                Result.DRAW.value: ("D", "D"),
            }[game.result]
            for row, mine, opponent_id in (
                (white, outcome[0], game.black_id),
                (black, outcome[1], game.white_id),
            ):
                if row is None:
                    continue
                if mine == "W":
                    row.wins += 1
                    row.points += win
                elif mine == "D":
                    row.draws += 1
                    row.points += draw
                else:
                    row.losses += 1
                    row.points += loss
                row._games.append((opponent_id, mine))

    # Tiebreaks use the opponents' final points, so they come after all games are counted
    if fmt == TournamentFormat.SWISS:
        for row in rows.values():
            row.tiebreak = sum(rows[o].points for o, _ in row._games if o in rows)
    elif fmt == TournamentFormat.ROUND_ROBIN:
        for row in rows.values():
            row.tiebreak = sum(
                rows[o].points * (1 if r == "W" else 0.5)
                for o, r in row._games
                if o in rows and r in ("W", "D")
            )

    ordered = sorted(
        rows.values(),
        key=lambda r: (-r.points, -(r.tiebreak or 0), r.player.seed, r.player.id),
    )
    _assign_ranks(ordered, key=lambda r: (r.points, r.tiebreak))

    # Team standings: sum of the members' points
    teams: dict[str, TeamRow] = {}
    for row in ordered:
        team = (row.player.team or "").strip()
        if not team:
            continue
        team_row = teams.setdefault(team.lower(), TeamRow(team=team))
        team_row.points += row.points
        team_row.players += 1
        team_row.played += row.played
    team_rows = sorted(teams.values(), key=lambda t: (-t.points, t.team.lower()))
    _assign_ranks(team_rows, key=lambda t: t.points)

    label, help_text = TIEBREAK_LABELS.get(fmt, (None, None))
    has_results = any(r.played or r.byes for r in ordered)
    return Standings(ordered, team_rows, label, help_text, pending_total, has_results)
