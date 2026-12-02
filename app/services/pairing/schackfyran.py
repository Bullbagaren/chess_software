"""Schackfyran pairing — Swedish team event, paired with the Monrad system.

Every player belongs to a team (player.team) and the event can have hundreds of participants.

How it works
------------
1. `assign_tables()` (once, before round 1) draws the players onto tables:
   - every table gets an even number of players (one table gets an odd number only
     when the total is odd), so byes are rare,
   - no table gets more players than its boards seat (Tournament.boards_per_table,
     chosen on the create form: 2 players per board, +1 on an odd table for the bye),
   - given the number of rounds, tables are kept big enough (rounds + 4 players) that
     the pairing doesn't run out of new opponents — small fields get fewer, larger tables,
     but never more than the boards allow,
   - each team is spread over as many tables as possible, because players from the
     same team may not meet,
   - every player gets a random start number within the table (the Monrad "lottning").
   Tables are labelled A, B, C, ... (Z, AA, AB, ...). A table holds several boards.

2. `pair_round()` pairs each table separately with Monrad ("Att lotta monrad"):
   1) count the players at the table
   2) position order: round 1 = start number; later rounds = grouped by score
      (win 3, draw 2, loss 1), keeping the previous round's order within each score group
   3) odd number of players: the lowest-placed player who hasn't had a bye gets it
      (a player can only have one bye per tournament). A player added late who hasn't
      played yet is skipped: they would otherwise sit at the bottom with 0 points and get
      the bye in their very first round. They only get it if nobody else can.
   4) the highest-placed player meets the highest-placed opponent they haven't met —
      and, for Schackfyran, who isn't on the same team
   5) fewest whites gets white; on equal whites the lower-placed player gets white
      (round 1: 1-2, 3-4 ... with 2 and 4 on white)
   6) if the last pair has already met, the pairing is redone from the bottom up,
      one pair at a time (backtracking)

Seats: player.table = "A" (the table), Pairing.board = board number at that table this round.
"""

import math
import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Protocol

from app.services.pairing import History, Pairing, PairingError, Result

WIN_POINTS = 3
DRAW_POINTS = 2
LOSS_POINTS = 1
# Points for a bye. The Monrad description doesn't say; a bye usually counts as a win.
# TODO: check against the Schackfyran rules.
BYE_POINTS = 3

# Monrad pairs one round at a time without looking ahead, so a table needs some spare
# opponents. Simulations (2-99 players, 3-7 rounds, tables of 4-20) completed every round in
# 99-100% of tournaments when the smallest table had at least rounds + 4 players, versus
# ~50-75% with rounds + 1 or + 2. assign_tables() merges tables to keep this margin.
MIN_TABLE_MARGIN = 4


class Player(Protocol):
    """What the pairing needs from a player (TournamentPlayer satisfies this)."""

    id: int
    team: str | None
    table: str | None
    start_number: int | None


# ---------------------------------------------------------------------------
# Rounds
# ---------------------------------------------------------------------------

def number_of_rounds(player_count: int) -> int | None:
    """None = the organizer chooses the number of rounds on the create form."""
    return None


# ---------------------------------------------------------------------------
# Table assignment
# ---------------------------------------------------------------------------

def table_label(index: int) -> str:
    """0 -> 'A', 25 -> 'Z', 26 -> 'AA', 27 -> 'AB', ..."""
    label = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        label = chr(ord("A") + rem) + label
    return label


def _label_sort_key(label: str) -> tuple[int, str]:
    return (len(label), label)  # A..Z before AA..AZ


def table_sizes(player_count: int, table_count: int) -> list[int]:
    """Split players over tables: even sizes, as equal as possible.

    An odd total puts the one extra player on the last table (that table will have a bye).
    """
    if player_count < 2:
        raise PairingError("Need at least 2 players.")
    table_count = max(1, min(table_count, player_count // 2))  # at least 2 players per table
    base, extra = divmod(player_count // 2, table_count)
    sizes = [2 * (base + 1) if i < extra else 2 * base for i in range(table_count)]
    if player_count % 2:
        sizes[-1] += 1
    return sizes


def _team_key(player: Player) -> str | None:
    return player.team.strip().lower() if player.team and player.team.strip() else None


def tables_needed(player_count: int, boards_per_table: int) -> int:
    """Fewest tables that seat everyone when a table has `boards_per_table` boards.

    A table seats 2 players per board; an odd table may hold one extra player (the bye).
    """
    if boards_per_table < 1:
        raise ValueError("A table needs at least 1 board.")
    return max(1, math.ceil((player_count // 2) / boards_per_table))


def layout_sizes(player_count: int, layout: Sequence[tuple[str, int]]) -> list[tuple[str, int]]:
    """How many players each table of a real hall layout gets in the draw.

    layout: (label, boards) per table, in the order tables should be used (A, B, C, ...).

    Uses the tables in order and only as many as needed (fuller tables give Monrad more
    opponents), then spreads the players over those tables in proportion to their boards:
    an even number per table, never more than 2 × boards, plus one odd player out (the
    bye) on the table with the most room. Returns (label, players) for the tables used.
    """
    if player_count < 2:
        raise PairingError("Need at least 2 players.")
    pairs_needed = player_count // 2
    available = sum(boards for _, boards in layout)
    if available < pairs_needed:
        raise PairingError(
            f"{player_count} players need {pairs_needed} boards, but the tables have only "
            f"{available} — add {pairs_needed - available} board"
            f"{'s' if pairs_needed - available != 1 else ''} or another table."
        )

    used = 0
    capacity = 0
    while capacity < pairs_needed:  # fewest tables (in order) that seat everyone
        capacity += layout[used][1]
        used += 1
    chosen = list(layout[:used])

    pairs = [0] * len(chosen)
    for _ in range(pairs_needed):  # one pair at a time to the table with the most room left
        i = min(
            (i for i, (_, boards) in enumerate(chosen) if pairs[i] < boards),
            key=lambda i: (pairs[i] / chosen[i][1], i),
        )
        pairs[i] += 1
    sizes = [2 * p for p in pairs]
    if player_count % 2:  # the odd player sits out (bye) where there is the most room
        i = min(range(len(chosen)), key=lambda i: (pairs[i] / chosen[i][1], i))
        sizes[i] += 1
    return [(label, size) for (label, _), size in zip(chosen, sizes, strict=True) if size]


def assign_tables(
    players: Sequence[Player],
    *,
    boards_per_table: int | None = None,
    players_per_table: int | None = None,
    table_count: int | None = None,
    table_layout: Sequence[tuple[str, int]] | None = None,
    rounds: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, list[Player]]:
    """Draw players onto tables (sets player.table and player.start_number).

    Size the tables with exactly one of:
      boards_per_table   the physical limit: no table gets more players than its boards
                         seat (2 per board, +1 on an odd table for the bye) — what the
                         tournament form stores
      players_per_table  a wanted table size (rounded to fit)
      table_count        an exact number of tables
      table_layout       the real hall: (label, boards) per table, e.g. [("A", 5), ("B", 6)]
                         — see layout_sizes()
    Give `rounds` too: tables are then merged (fewer, larger tables) until the smallest
    has at least rounds + MIN_TABLE_MARGIN players, so the Monrad pairing doesn't run out
    of opponents late in the tournament. With boards_per_table, merging never goes past
    the boards available — the board limit wins over the margin. A table_layout is used
    as given (it already fills as few tables as possible).
    Returns {table label: players in start-number order}.
    """
    sizing = (boards_per_table, players_per_table, table_count, table_layout)
    if sum(x is not None for x in sizing) != 1:
        raise ValueError(
            "Give exactly one of boards_per_table, players_per_table, table_count or table_layout."
        )
    rng = rng or random.Random()
    n = len(players)
    if rounds is not None and n <= rounds:
        raise PairingError(
            f"{n} players can play at most {n - 1} rounds without meeting someone twice "
            f"({rounds} requested)."
        )
    if table_layout is not None:
        labelled = layout_sizes(n, table_layout)
        labels = [label for label, _ in labelled]
        sizes = [size for _, size in labelled]
    else:
        if boards_per_table is not None:
            table_count = tables_needed(n, boards_per_table)
        elif players_per_table is not None:
            table_count = max(1, round(n / max(2, players_per_table)))
        sizes = table_sizes(n, table_count)

        def fits(candidate: list[int]) -> bool:
            return boards_per_table is None or max(s // 2 for s in candidate) <= boards_per_table

        if rounds is not None:
            while len(sizes) > 1 and min(sizes) < rounds + MIN_TABLE_MARGIN:
                merged = table_sizes(n, len(sizes) - 1)
                if not fits(merged):
                    break
                sizes = merged
        labels = [table_label(i) for i in range(len(sizes))]
    tables: list[list[Player]] = [[] for _ in sizes]
    team_at_table: list[Counter[str]] = [Counter() for _ in sizes]

    # Group by team; players without a team are their own group (no constraint)
    groups: dict[object, list[Player]] = defaultdict(list)
    for p in players:
        groups[_team_key(p) or ("solo", id(p))].append(p)
    ordered_groups = list(groups.values())
    rng.shuffle(ordered_groups)
    for group in ordered_groups:
        rng.shuffle(group)
    # Biggest teams first, while every table still has room to spread them
    ordered_groups.sort(key=len, reverse=True)

    for group in ordered_groups:
        for p in group:
            key = _team_key(p)
            open_tables = [t for t in range(len(sizes)) if len(tables[t]) < sizes[t]]
            best = min(
                open_tables,
                key=lambda t: (
                    team_at_table[t][key] if key else 0,  # fewest teammates already there
                    len(tables[t]) / sizes[t],            # then the emptiest table
                    rng.random(),                         # then random
                ),
            )
            tables[best].append(p)
            if key:
                team_at_table[best][key] += 1

    result: dict[str, list[Player]] = {}
    for label, table_players in zip(labels, tables, strict=True):
        rng.shuffle(table_players)  # the lottning: random start numbers
        for number, p in enumerate(table_players, start=1):
            p.table = label
            p.start_number = number
        result[label] = table_players
    return result


def place_late_player(
    player: Player,
    all_players: Sequence[Player],
    *,
    boards_per_table: int | None,
    table_boards: Mapping[str, int] | None = None,
) -> tuple[str, bool]:
    """Seat a player who joins after the table draw (sets player.table and .start_number).

    Chooses, in order of preference:
      1. a table where the player still fits on the boards
      2. a table with an odd number of players (it becomes even — no bye needed)
      3. the table with the fewest teammates
      4. the table with the fewest players, then the first label
    The player gets the next start number at that table, so they start at the bottom of the
    table's position order (they have 0 points anyway).

    Returns (table label, over_capacity). over_capacity is True when every table was full
    and the player was seated anyway — the arbiter needs to add a board there.
    """
    def active(p: Player) -> bool:
        return getattr(p, "withdrawn_after_round", None) is None

    seated = [p for p in all_players if p is not player and p.table]
    labels = sorted({p.table for p in seated}, key=_label_sort_key)
    if not labels:
        raise PairingError("The tables haven't been drawn yet (that happens at round 1).")

    count: Counter[str] = Counter(p.table for p in seated if active(p))
    team = _team_key(player)
    teammates: Counter[str] = Counter(
        p.table for p in seated if active(p) and team and _team_key(p) == team
    )

    def fits(label: str) -> bool:
        # n + 1 players need (n + 1) // 2 boards; an odd player out gets the bye.
        # A table's own number of boards (table_boards) wins over the default.
        boards = (table_boards or {}).get(label, boards_per_table)
        return boards is None or (count[label] + 1) // 2 <= boards

    candidates = [label for label in labels if fits(label)]
    over_capacity = not candidates
    best = min(
        candidates or labels,
        key=lambda label: (
            count[label] % 2 == 0,  # odd tables first
            teammates[label],
            count[label],
            _label_sort_key(label),
        ),
    )
    player.table = best
    player.start_number = 1 + max(
        (p.start_number or 0 for p in all_players if p.table == best and p is not player),
        default=0,
    )
    return best, over_capacity


# ---------------------------------------------------------------------------
# Monrad pairing
# ---------------------------------------------------------------------------

def _points(pairing: Pairing) -> dict[int, int]:
    """Points each player got from one finished pairing."""
    if pairing.is_bye:
        return {pairing.white.id: BYE_POINTS}
    if pairing.result is None:
        raise PairingError(
            f"Table {pairing.table} board {pairing.board} has no result yet — "
            "enter all results before pairing the next round."
        )
    white, black = pairing.white.id, pairing.black.id
    if pairing.result == Result.UNKNOWN:  # arbiter paired without this result
        return {white: 0, black: 0}
    if pairing.result == Result.WHITE_WIN:
        return {white: WIN_POINTS, black: LOSS_POINTS}
    if pairing.result == Result.BLACK_WIN:
        return {white: LOSS_POINTS, black: WIN_POINTS}
    return {white: DRAW_POINTS, black: DRAW_POINTS}


def position_order(players: Sequence[Player], history: History) -> list[Player]:
    """Monrad position order for the next round (index 0 = position 1).

    Round 1: start number. After each round: stable sort by total score, so players with
    the same score keep the order they had before that round.
    """
    order = sorted(players, key=lambda p: (p.start_number is None, p.start_number or 0, p.id))
    ids = {p.id for p in players}
    scores: Counter[int] = Counter()
    for round_pairings in history:
        for pairing in round_pairings:
            if pairing.white.id in ids or (pairing.black and pairing.black.id in ids):
                scores.update(_points(pairing))
        order.sort(key=lambda p: -scores[p.id])  # sort() is stable
    return order


def standings(players: Sequence[Player], history: History) -> list[tuple[Player, int]]:
    """(player, points) in current position order."""
    scores: Counter[int] = Counter()
    for round_pairings in history:
        for pairing in round_pairings:
            scores.update(_points(pairing))
    return [(p, scores[p.id]) for p in position_order(players, history)]


def _same_team(a: Player, b: Player) -> bool:
    ka, kb = _team_key(a), _team_key(b)
    return ka is not None and ka == kb


def _pair_in_order(
    order: list[Player], met: dict[int, set[int]], allow_same_team: bool
) -> list[tuple[Player, Player]] | None:
    """Top player meets the highest-placed allowed opponent; backtrack from the bottom.

    Depth-first: when the pairs further down can't be completed, the search goes back to
    the pair above and tries that player's next opponent — "bryts lottningen nerifrån med
    ett par i taget". Failed sub-lists are remembered so big tables stay fast.
    """
    failed: set[frozenset[int]] = set()

    def solve(remaining: list[Player]) -> list[tuple[Player, Player]] | None:
        if not remaining:
            return []
        key = frozenset(p.id for p in remaining)
        if key in failed:
            return None
        top, rest = remaining[0], remaining[1:]
        for i, opponent in enumerate(rest):
            if opponent.id in met[top.id]:
                continue
            if not allow_same_team and _same_team(top, opponent):
                continue
            below = solve(rest[:i] + rest[i + 1:])
            if below is not None:
                return [(top, opponent), *below]
        failed.add(key)
        return None

    return solve(order)


def _pair_table(
    label: str, players: list[Player], history: History, allow_same_team_fallback: bool
) -> list[Pairing]:
    order = position_order(players, history)
    ids = {p.id for p in players}

    met: dict[int, set[int]] = defaultdict(set)
    whites: Counter[int] = Counter()
    had_bye: set[int] = set()
    took_part: set[int] = set()  # played a game or had a bye in an earlier round
    for round_pairings in history:
        for pairing in round_pairings:
            took_part.add(pairing.white.id)
            if pairing.black is not None:
                took_part.add(pairing.black.id)
            if pairing.white.id not in ids:
                continue
            if pairing.is_bye:
                had_bye.add(pairing.white.id)
                continue
            met[pairing.white.id].add(pairing.black.id)
            met[pairing.black.id].add(pairing.white.id)
            whites[pairing.white.id] += 1

    # Bye candidates: lowest placed first, only players who haven't had one. Late entries
    # playing their first round come last, so they get a game (in round 1 nobody has played,
    # so this changes nothing there).
    if len(order) % 2:
        lowest_first = [p for p in reversed(order) if p.id not in had_bye]
        newcomers = [p for p in lowest_first if history and p.id not in took_part]
        bye_candidates: list[Player | None] = [
            *(p for p in lowest_first if p not in newcomers), *newcomers
        ]
        if not bye_candidates:
            raise PairingError(f"Table {label}: everyone has already had a bye.")
    else:
        bye_candidates = [None]

    attempts = [False, True] if allow_same_team_fallback else [False]
    for allow_same_team in attempts:
        for bye in bye_candidates:
            to_pair = [p for p in order if p is not bye]
            pairs = _pair_in_order(to_pair, met, allow_same_team)
            if pairs is None:
                continue
            result = []
            for board, (higher, lower) in enumerate(pairs, start=1):
                # Fewest whites gets white; on a tie the lower-placed player gets white
                if whites[higher.id] < whites[lower.id]:
                    white, black = higher, lower
                else:
                    white, black = lower, higher
                result.append(Pairing(white=white, black=black, board=board, table=label))
            if bye is not None:
                result.append(Pairing(white=bye, black=None, board=0, table=label))
            return result

    raise PairingError(
        f"Table {label}: no valid pairing left — every remaining pair has already met"
        + ("" if allow_same_team_fallback else " or is on the same team")
        + "."
    )


def pair_round(
    players: Iterable[Player],
    round_number: int,
    history: History,
    *,
    allow_same_team_fallback: bool = True,
) -> list[Pairing]:
    """Pairings for `round_number` (1-based), table by table.

    players:  the active players; each needs .table and .start_number (run assign_tables first)
    history:  pairings of all earlier rounds, with results; history[0] is round 1
    allow_same_team_fallback:
              teammates never meet if there is any other valid pairing. Only when a table
              can't be paired at all otherwise are teammates allowed to meet (set False to
              raise PairingError instead).
    returns:  Pairing(white, black, board, table) per board, tables in order A, B, ...;
              a bye is Pairing(player, None, board=0, table)
    """
    if round_number != len(history) + 1:
        raise PairingError(
            f"Round {round_number} requested, but history has {len(history)} rounds."
        )

    by_table: dict[str, list[Player]] = defaultdict(list)
    for p in players:
        if not p.table:
            raise PairingError("Every player needs a table — run assign_tables() first.")
        by_table[p.table].append(p)

    pairings: list[Pairing] = []
    for label in sorted(by_table, key=_label_sort_key):
        pairings.extend(_pair_table(label, by_table[label], history, allow_same_team_fallback))
    return pairings
