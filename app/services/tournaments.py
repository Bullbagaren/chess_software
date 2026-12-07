"""Tournament creation and queries."""

import math
import re
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Game,
    Round,
    Tournament,
    TournamentFormat,
    TournamentPlayer,
    TournamentStatus,
    TournamentTable,
    User,
)
from app.services.pairing import round_robin, schackfyran

MIN_PLAYERS = 2
MAX_PLAYERS = 1000
MAX_ROUNDS = 30
MAX_BOARDS_PER_TABLE = 200
MAX_TABLES = 200
TABLE_LABEL_RE = re.compile(r"^[A-Za-z0-9]{1,10}$")


def check_seat(fmt: TournamentFormat | None, table: str | None, board: int | None) -> str | None:
    """Validate a seat assignment for this format. Returns an error message or None."""
    if table is None and board is None:
        return None
    if table is None:
        return "a board needs a table."
    if fmt and fmt.tables_hold_multiple_boards:
        if not TABLE_LABEL_RE.match(table):
            return "table must be letters or digits (e.g. A, B, 12), at most 10 characters."
        if board is not None and board < 1:
            return "board number must be 1 or higher."
        return None
    if not table.isdigit() or int(table) < 1:
        return "table must be a number, 1 or higher."
    if board is not None:
        return "boards within a table are only used in Schackfyran (here one table is one board)."
    return None


class TournamentError(Exception):
    """Validation failed. `errors` maps form field name -> message."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


def parse_table_layout(labels: list[str], boards: list[str]) -> list[tuple[str, int]]:
    """Schackfyran hall layout from form rows (label + boards per table).

    Empty rows are skipped; labels are letters or digits ("A", "12"), stored in capitals.
    Raises ValueError with a readable message. Returns [] when no table was given.
    """
    boards = boards + [""] * (len(labels) - len(boards))
    layout: list[tuple[str, int]] = []
    seen: set[str] = set()
    for raw_label, raw_boards in zip(labels, boards, strict=False):
        label, count = raw_label.strip().upper(), raw_boards.strip()
        if not label and not count:
            continue
        if not TABLE_LABEL_RE.match(label):
            raise ValueError(
                f"Table {label or '(no name)'}: use letters or digits, e.g. A, B or 12."
            )
        if label in seen:
            raise ValueError(f"Table {label} is listed twice.")
        if not count.isdigit() or not 1 <= int(count) <= MAX_BOARDS_PER_TABLE:
            raise ValueError(f"Table {label}: enter 1–{MAX_BOARDS_PER_TABLE} boards.")
        seen.add(label)
        layout.append((label, int(count)))
    return sorted(layout, key=lambda t: (len(t[0]), t[0]))


def layout_capacity_error(player_count: int, layout: list[tuple[str, int]]) -> str | None:
    """A message if the tables can't seat this many players (2 per board + 1 bye)."""
    needed, available = player_count // 2, sum(b for _, b in layout)
    if layout and needed > available:
        return (
            f"{player_count} players need {needed} boards, but the tables have {available}. "
            "Add boards or tables."
        )
    return None


def table_count_error(player_count: int, tables: int, rounds: int | None) -> str | None:
    """A message if this many tables can't work for the players and rounds.

    Every table needs a pair of players, and Monrad needs at least rounds + 1 players at
    a table so nobody meets the same opponent twice.
    """
    pairs = player_count // 2
    if tables > pairs:
        return f"{player_count} players fill at most {max(pairs, 1)} table{'s' if pairs != 1 else ''}."
    if rounds:
        smallest = 2 * (pairs // tables)
        if smallest < rounds + 1:
            most = max(t for t in range(1, tables + 1) if t == 1 or 2 * (pairs // t) >= rounds + 1)
            return (
                f"With {rounds} rounds every table needs at least {rounds + 1} players, but "
                f"{tables} tables would get only {smallest}. Use at most {most} "
                f"table{'s' if most != 1 else ''} for {player_count} players."
            )
    return None


@dataclass
class PlayerEntry:
    name: str
    rating: str = ""
    team: str = ""
    # Seat assignment (None = not assigned). See TournamentPlayer.table / .board:
    #   normal tournaments: table is a number, board unused
    #   Schackfyran: table is letters or digits ("A", "12"), board = board number at that table
    table: str | None = None
    board: int | None = None


def default_rounds(fmt: TournamentFormat, player_count: int) -> int | None:
    """Number of rounds a format needs for this many players (None = not known)."""
    if player_count < 2:
        return 0
    if fmt == TournamentFormat.SCHACKFYRAN:
        return schackfyran.number_of_rounds(player_count)
    if fmt == TournamentFormat.ROUND_ROBIN:
        return round_robin.number_of_rounds(player_count)
    if fmt == TournamentFormat.KNOCKOUT:
        return math.ceil(math.log2(player_count))
    # Swiss: enough rounds to find a clear winner, a common rule of thumb
    return min(math.ceil(math.log2(player_count)) + 2, player_count - 1)


def _parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def create_tournament(
    db: Session,
    *,
    created_by: User,
    name: str,
    format: str,
    start_date: str,
    end_date: str = "",
    time_control: str = "",
    location: str = "",
    rounds: str = "",
    boards_per_table: str = "",
    table_count: str = "",
    table_labels: list[str] | None = None,
    table_boards: list[str] | None = None,
    players: list[PlayerEntry],
) -> Tournament:
    errors: dict[str, str] = {}
    name = name.strip()
    time_control = time_control.strip()
    location = location.strip()

    if not 3 <= len(name) <= 100:
        errors["name"] = "Give the tournament a name (3–100 characters)."

    try:
        fmt = TournamentFormat(format)
    except ValueError:
        fmt = None
        errors["format"] = "Choose a format."

    start = _parse_date(start_date)
    end = _parse_date(end_date)
    if start is None:
        errors["start_date"] = "Choose a start date."
    if end_date and end is None:
        errors["end_date"] = "Invalid date."
    elif start and end and end < start:
        errors["end_date"] = "The end date can't be before the start date."

    if len(time_control) > 30:
        errors["time_control"] = "Keep it short, e.g. 90+30 or 15+10."
    if len(location) > 100:
        errors["location"] = "At most 100 characters."

    # Players: skip empty rows, validate the rest. Collect several problems at once —
    # with hundreds of participants, fixing them one per submit would be painful.
    team_event = bool(fmt and fmt.is_team_event)
    # (name, team, rating, entry order, table, board)
    cleaned: list[tuple[str, str | None, int | None, int, str | None, int | None]] = []
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    for i, p in enumerate(players):
        row = i + 1
        pname, pteam, prating = p.name.strip(), p.team.strip(), p.rating.strip()
        if not (pname or pteam or prating):
            continue
        if not pname:
            problems.append(f"Row {row}: missing name.")
            continue
        if len(pname) > 100 or len(pteam) > 100:
            problems.append(f"Row {row}: name and team can be at most 100 characters.")
            continue
        if team_event and not pteam:
            problems.append(f"Row {row} ({pname}): every player needs a team.")
            continue
        # Same name is fine in different teams (two "Erik Andersson" in different classes)
        key = (pname.lower(), pteam.lower())
        if key in seen:
            problems.append(f"Row {row}: {pname}{f' ({pteam})' if pteam else ''} is listed twice.")
            continue
        rating = None
        if prating:
            if not prating.isdigit() or not 0 < int(prating) < 4000:
                problems.append(f"Row {row} ({pname}): rating must be a number between 1 and 3999.")
                continue
            rating = int(prating)
        table = (p.table or "").strip().upper() or None  # "a" and "A" are the same table
        if seat_error := check_seat(fmt, table, p.board):
            problems.append(f"Row {row} ({pname}): {seat_error}")
            continue
        seen.add(key)
        cleaned.append((pname, pteam or None, rating, i, table, p.board))

    if problems:
        shown = problems[:5]
        more = len(problems) - len(shown)
        errors["players"] = " ".join(shown) + (f" …and {more} more." if more else "")
    else:
        if len(cleaned) < MIN_PLAYERS:
            errors["players"] = f"Add at least {MIN_PLAYERS} players."
        elif len(cleaned) > MAX_PLAYERS:
            errors["players"] = f"At most {MAX_PLAYERS} players."

    # Rounds are only chosen by hand for Swiss/Schackfyran; other formats follow from the
    # player count
    round_count: int | None = None
    if fmt and fmt.rounds_chosen_by_organizer and rounds.strip():
        if not rounds.strip().isdigit() or not 1 <= int(rounds) <= MAX_ROUNDS:
            errors["rounds"] = f"Between 1 and {MAX_ROUNDS} rounds."
        else:
            round_count = int(rounds)
    if fmt and round_count is None:
        round_count = default_rounds(fmt, len(cleaned))

    # Schackfyran tables: the form asks for the number of tables (boards per table is
    # optional and worked out from the players when empty). Fine-tuning single tables
    # happens on the Modify page; the service still takes a full layout too.
    boards: int | None = None
    layout: list[tuple[str, int]] = []
    if fmt and fmt.tables_hold_multiple_boards:
        count_raw, boards_raw = table_count.strip(), boards_per_table.strip()
        if boards_raw:
            if not boards_raw.isdigit() or not 1 <= int(boards_raw) <= MAX_BOARDS_PER_TABLE:
                errors["boards_per_table"] = f"Between 1 and {MAX_BOARDS_PER_TABLE} boards."
            else:
                boards = int(boards_raw)
        if count_raw:
            if not count_raw.isdigit() or not 1 <= int(count_raw) <= MAX_TABLES:
                errors["table_count"] = f"Between 1 and {MAX_TABLES} tables."
            elif "players" not in errors and "boards_per_table" not in errors:
                count = int(count_raw)
                if problem := table_count_error(len(cleaned), count, round_count):
                    errors["table_count"] = problem
                else:
                    pairs = len(cleaned) // 2
                    if boards is None:
                        boards = max(1, math.ceil(pairs / count))
                    layout = [(schackfyran.table_label(i), boards) for i in range(count)]
                    if problem := layout_capacity_error(len(cleaned), layout):
                        errors["boards_per_table"] = problem
        elif table_labels or table_boards:
            try:
                layout = parse_table_layout(table_labels or [], table_boards or [])
            except ValueError as exc:
                errors["tables"] = str(exc)
            else:
                if "players" not in errors and (
                    problem := layout_capacity_error(len(cleaned), layout)
                ):
                    errors["tables"] = problem
        if not count_raw and not layout and boards is None and "boards_per_table" not in errors:
            errors["table_count"] = "How many tables are there?"

    if errors:
        raise TournamentError(errors)

    # Seeding: highest rating first, unrated players after, ties keep entry order
    cleaned.sort(key=lambda p: (p[2] is None, -(p[2] or 0), p[3]))

    # Link players whose name matches a registered username
    names = [p[0].lower() for p in cleaned]
    username = func.lower(User.username)
    user_ids = dict(db.execute(select(username, User.id).where(username.in_(names))).all())

    tournament = Tournament(
        name=name,
        format=fmt,
        status=TournamentStatus.ONGOING if start <= date.today() else TournamentStatus.UPCOMING,
        time_control=time_control or None,
        location=location or None,
        start_date=start,
        end_date=end,
        rounds=round_count,
        boards_per_table=boards,
        created_by_id=created_by.id,
        players=[
            TournamentPlayer(
                name=pname,
                team=pteam,
                rating=rating,
                seed=seed,
                table=table,
                board=board,
                user_id=user_ids.get(pname.lower()),
            )
            for seed, (pname, pteam, rating, _, table, board) in enumerate(cleaned, start=1)
        ],
        tables=[TournamentTable(label=label, boards=count) for label, count in layout],
    )
    db.add(tournament)
    db.commit()
    db.refresh(tournament)
    return tournament


def _start_if_due(db: Session, tournaments: list[Tournament]) -> None:
    """Upcoming tournaments become ongoing on their start date (so they can be modified
    on the day, e.g. to fix the table layout before round 1)."""
    today = date.today()
    started = [
        t for t in tournaments
        if t.status == TournamentStatus.UPCOMING and t.start_date <= today
    ]
    for t in started:
        t.status = TournamentStatus.ONGOING
    if started:
        db.commit()


def list_tournaments(db: Session) -> dict[str, list[Tournament]]:
    """All tournaments grouped by status, most relevant first within each group."""
    rows = db.scalars(
        select(Tournament)
        .options(selectinload(Tournament.players))
        .order_by(Tournament.start_date.desc(), Tournament.id.desc())  # newest first
    ).all()
    _start_if_due(db, list(rows))
    groups: dict[str, list[Tournament]] = {s.value: [] for s in TournamentStatus}
    for t in rows:
        groups.setdefault(t.status, []).append(t)
    groups[TournamentStatus.UPCOMING].sort(key=lambda t: t.start_date)  # soonest first
    return groups


def get_tournament(db: Session, tournament_id: int) -> Tournament | None:
    """A tournament with its players, rounds and games loaded (a few queries, not hundreds)."""
    games = selectinload(Tournament.paired_rounds).selectinload(Round.games)
    tournament = db.scalar(
        select(Tournament)
        .options(
            selectinload(Tournament.players),
            selectinload(Tournament.tables),
            games.selectinload(Game.white),
            games.selectinload(Game.black),
        )
        .where(Tournament.id == tournament_id)
    )
    if tournament is not None:
        _start_if_due(db, [tournament])
    return tournament
