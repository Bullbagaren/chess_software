"""Scoreboard: player and team standings for a tournament.

Points per format:
  Swiss / round robin              win 1, draw ½, loss 0
  Schackfyran (Monrad)             win 3, draw 2, loss 1
A bye counts as a win: the win's points, and a W in the wins / draws / losses record.
Games without a result give no points yet; they are counted as `pending`.

Tiebreaks (simplified — no virtual opponents for byes):
  Swiss         Buchholz: sum of the current points of every opponent played
  Round robin   Sonneborn-Berger: points of beaten opponents + half of drawn opponents' points
  Schackfyran   none — Monrad has no ties: each player has a unique position at their
                table (score group, then the order from before the previous round)
"""

from dataclasses import dataclass, field

from app.models import Tournament, TournamentFormat, TournamentPlayer
from app.services import rounds as rounds_service
from app.services.pairing import Result, schackfyran

POINT_SYSTEMS = {
    # format: (win, draw, loss); a bye counts as a win
    TournamentFormat.SCHACKFYRAN: (
        schackfyran.WIN_POINTS,
        schackfyran.DRAW_POINTS,
        schackfyran.LOSS_POINTS,
    ),
}
STANDARD_POINTS = (1.0, 0.5, 0.0)


def bye_points(fmt: TournamentFormat | str) -> float:
    """Points a bye is worth in this format: the same as a win."""
    return POINT_SYSTEMS.get(TournamentFormat(fmt), STANDARD_POINTS)[0]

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
    # Schackfyran: rows grouped by table, rank = Monrad position at the table (unique)
    by_table: bool = False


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
    win, draw, loss = POINT_SYSTEMS.get(fmt, STANDARD_POINTS)
    rows = {p.id: PlayerRow(player=p) for p in tournament.players}
    pending_total = 0

    for rnd in tournament.paired_rounds:
        for game in rnd.games:
            white = rows.get(game.white_id)
            if game.is_bye:
                if white:
                    # A bye counts as a win: in the points and in the W / D / L record
                    white.byes += 1
                    white.wins += 1
                    white.points += win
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

    by_table = fmt == TournamentFormat.SCHACKFYRAN and any(r.player.table for r in rows.values())
    if by_table:
        ordered = _monrad_positions(tournament, rows)
    else:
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
    return Standings(
        ordered, team_rows, label, help_text, pending_total, has_results, by_table=by_table
    )


def _monrad_positions(tournament: Tournament, rows: dict[int, PlayerRow]) -> list[PlayerRow]:
    """Schackfyran: each table is its own Monrad group, and every player has a unique
    position at their table ("ett nytt nummer efter varje rond och den nya placeringen"):
    score groups, and within a group the order from before the previous round.

    Uses the same position_order() the pairing uses, so the scoreboard always shows the
    order the next round will be paired from. rank = position at the table (1, 2, 3, ...).
    Rows come table by table (A, B, ...); players without a table (late, unseated) last.
    """
    history = rounds_service.build_history(tournament, missing_as_unknown=True)
    ordered: list[PlayerRow] = []
    for label in tournament.table_labels:
        at_table = [r.player for r in rows.values() if r.player.table == label]
        for position, player in enumerate(schackfyran.position_order(at_table, history), 1):
            row = rows[player.id]
            row.rank = position
            ordered.append(row)
    unseated = sorted(
        (r for r in rows.values() if not r.player.table), key=lambda r: r.player.seed
    )
    for row in unseated:
        row.rank = 0
    return ordered + unseated
