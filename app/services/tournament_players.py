"""Changing the field of an ongoing tournament: withdraw / reinstate, edit, late entries."""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Tournament, TournamentFormat, TournamentPlayer, TournamentTable, User
from app.services.pairing import PairingError, schackfyran
from app.services.tournaments import (
    MAX_BOARDS_PER_TABLE,
    MAX_PLAYERS,
    TournamentError,
    layout_capacity_error,
    parse_table_layout,
)


@dataclass
class PlayerEdit:
    name: str
    team: str = ""
    rating: str = ""


def _clean(tournament: Tournament, edit: PlayerEdit) -> tuple[str, str | None, int | None]:
    """Validated (name, team, rating) or ValueError with a readable message."""
    name, team, rating = edit.name.strip(), edit.team.strip(), edit.rating.strip()
    if not name:
        raise ValueError("a name is required")
    if len(name) > 100 or len(team) > 100:
        raise ValueError("name and team can be at most 100 characters")
    if tournament.is_team_event and not team:
        raise ValueError("every player needs a team")
    value = None
    if rating:
        if not rating.isdigit() or not 0 < int(rating) < 4000:
            raise ValueError("rating must be a number between 1 and 3999")
        value = int(rating)
    return name, team or None, value


def _duplicate_key(name: str, team: str | None) -> tuple[str, str]:
    return name.lower(), (team or "").lower()


def update_players(db: Session, tournament: Tournament, edits: dict[int, PlayerEdit]) -> int:
    """Rename players / change team / rating. Nothing is saved if anything is invalid.

    Returns the number of players changed.
    """
    by_id = {p.id: p for p in tournament.players}
    new_values: dict[int, tuple[str, str | None, int | None]] = {}
    problems: list[str] = []
    for pid, edit in edits.items():
        player = by_id.get(pid)
        if player is None:
            continue
        try:
            new_values[pid] = _clean(tournament, edit)
        except ValueError as exc:
            problems.append(f"{player.name}: {exc}.")
            continue
        if not tournament.names_editable and new_values[pid][0] != player.name:
            problems.append(f"{player.name}: names can only be changed in Schackfyran.")

    # Same name in the same team twice is not allowed (different teams is fine)
    seen: dict[tuple[str, str], str] = {}
    for p in tournament.players:
        name, team, _ = new_values.get(p.id, (p.name, p.team, p.rating))
        key = _duplicate_key(name, team)
        if key in seen:
            problems.append(f"{name}{f' ({team})' if team else ''} is listed twice.")
        seen[key] = name

    if problems:
        shown = problems[:5]
        more = f" …and {len(problems) - 5} more." if len(problems) > 5 else ""
        raise TournamentError({"players": " ".join(shown) + more + " Nothing was saved."})

    changed = 0
    for pid, (name, team, rating) in new_values.items():
        p = by_id[pid]
        if (p.name, p.team, p.rating) != (name, team, rating):
            p.name, p.team, p.rating = name, team, rating
            changed += 1
    db.commit()
    return changed


def withdraw(db: Session, tournament: Tournament, player: TournamentPlayer) -> None:
    """The player leaves: kept in the standings with their games, never paired again."""
    if not player.is_active:
        return
    player.withdrawn_after_round = len(tournament.paired_rounds)
    db.commit()


def reinstate(db: Session, tournament: Tournament, player: TournamentPlayer) -> str | None:
    """Undo a withdrawal. Returns a warning if their table is now over its board limit."""
    if player.is_active:
        return None
    player.withdrawn_after_round = None
    db.commit()
    return table_warning(tournament, player.table) if player.table else None


def table_warning(tournament: Tournament, label: str) -> str | None:
    """A warning if a table has more active players than its boards seat."""
    boards = tournament.table_boards.get(label)
    if boards is None:
        return None
    players = sum(1 for p in tournament.players if p.table == label and p.is_active)
    if players // 2 > boards:  # an odd player out gets the bye and needs no board
        return (
            f"Table {label} has {players} players but only {boards} board"
            f"{'s' if boards != 1 else ''} ({2 * boards + 1} players at most)."
        )
    return None


def set_table_boards(
    db: Session, tournament: Tournament, values: dict[str, str], default: str | None = None
) -> list[str]:
    """Schackfyran: change the number of boards at individual tables (and the default
    used for the table draw / tables without their own number).

    Nothing is saved if any value is invalid. Returns warnings for tables that now have
    more players than their boards seat.
    """
    def parse(raw: str, what: str) -> int:
        raw = raw.strip()
        if not raw.isdigit() or not 1 <= int(raw) <= MAX_BOARDS_PER_TABLE:
            raise TournamentError(
                {"tables": f"{what}: enter a number of boards between 1 and "
                           f"{MAX_BOARDS_PER_TABLE}. Nothing was saved."}
            )
        return int(raw)

    new_default = parse(default, "Default") if default is not None else tournament.boards_per_table
    labels = set(tournament.table_labels)
    wanted = {
        label: parse(raw, f"Table {label}") for label, raw in values.items() if label in labels
    }

    tournament.boards_per_table = new_default
    existing = {t.label: t for t in tournament.tables}
    for label, boards in wanted.items():  # every table keeps its own number of boards
        row = existing.get(label)
        if row is None:
            tournament.tables.append(TournamentTable(label=label, boards=boards))
        else:
            row.boards = boards
    db.commit()
    return [w for label in tournament.table_labels if (w := table_warning(tournament, label))]


def set_table_layout(
    db: Session,
    tournament: Tournament,
    labels: list[str],
    boards: list[str],
    default: str | None = None,
) -> str:
    """Before round 1: replace the hall layout (the tables and their boards) that the
    table draw will use. No rows = no layout (equal tables from the default).

    Returns a short description for the arbiter.
    """
    if tournament.paired_rounds:
        raise TournamentError(
            {"tables": "The tables have been drawn — change boards per table instead."}
        )
    try:
        layout = parse_table_layout(labels, boards)
    except ValueError as exc:
        raise TournamentError({"tables": f"{exc} Nothing was saved."}) from exc
    if default is not None:
        raw = default.strip()
        if not raw.isdigit() or not 1 <= int(raw) <= MAX_BOARDS_PER_TABLE:
            raise TournamentError(
                {"tables": f"Default: enter 1–{MAX_BOARDS_PER_TABLE} boards. Nothing was saved."}
            )
        tournament.boards_per_table = int(raw)
    active = len(tournament.active_players)
    if problem := layout_capacity_error(active, layout):
        raise TournamentError({"tables": f"{problem} Nothing was saved."})

    tournament.tables.clear()
    db.flush()  # remove the old rows before adding labels that may be reused
    tournament.tables.extend(TournamentTable(label=label, boards=count) for label, count in layout)
    db.commit()
    if not layout:
        return "No table layout: the draw makes equal tables from the default boards per table."
    total = sum(count for _, count in layout)
    return (
        f"Saved {len(layout)} table{'s' if len(layout) != 1 else ''} with {total} boards "
        f"(seats {2 * total} players, plus one on a bye; {active} registered)."
    )


def add_player(
    db: Session, tournament: Tournament, edit: PlayerEdit
) -> tuple[TournamentPlayer, str]:
    """Late entry. Returns the new player and a message for the arbiter."""
    if not tournament.can_add_players:
        raise TournamentError(
            {"add": "Players can't be added to a round robin after round 1 has been paired."}
        )
    if len(tournament.players) >= MAX_PLAYERS:
        raise TournamentError({"add": f"At most {MAX_PLAYERS} players."})
    try:
        name, team, rating = _clean(tournament, edit)
    except ValueError as exc:
        raise TournamentError({"add": f"{str(exc).capitalize()}."}) from exc
    key = _duplicate_key(name, team)
    if any(_duplicate_key(p.name, p.team) == key for p in tournament.players):
        who = f"{name} ({team})" if team else name
        raise TournamentError({"add": f"{who} is already in the tournament."})

    user_id = db.scalar(select(User.id).where(func.lower(User.username) == name.lower()))
    player = TournamentPlayer(
        name=name,
        team=team,
        rating=rating,
        seed=1 + max((p.seed for p in tournament.players), default=0),  # next pairing number
        user_id=user_id,
    )
    tournament.players.append(player)

    rounds_played = len(tournament.paired_rounds)
    message = f"{name} has been added."
    fmt = TournamentFormat(tournament.format)
    if fmt == TournamentFormat.SCHACKFYRAN and rounds_played:
        try:
            table, over = schackfyran.place_late_player(
                player,
                tournament.players,
                boards_per_table=tournament.boards_per_table,
                table_boards=tournament.table_boards,
            )
        except PairingError as exc:
            db.rollback()
            raise TournamentError({"add": str(exc)}) from exc
        message = f"{name} has been added at table {table}."
        if over:
            message += (
                f" Every table was full, so table {table} now needs an extra board "
                f"(more than its {tournament.table_boards.get(table)})."
            )
    if rounds_played:
        message += f" They join from round {rounds_played + 1} with 0 points."
    db.commit()
    return player, message
