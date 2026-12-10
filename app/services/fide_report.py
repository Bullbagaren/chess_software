"""FIDE rating report: the tournament as a TRF file (FIDE Tournament Report File, TRF26).

Specification: https://tec.fide.com/trf-2026/ (TRF-2026.pdf). The file is what the
federation's rating officer uploads to FIDE. For rating, FIDE identifies players by their
FIDE ID; everything else in a player line is informative.

What is written:
  012-132   tournament header (name, city, federation, dates, players, arbiters, time
            control, round dates). Round dates are the days the rounds were paired.
  142/152   number of rounds and the initial colour (Swiss)
  162       the scoring system, when it isn't 1 / ½ / 0 (Schackfyran)
  192/222   coded tournament type and time control, when they can be worked out
  001       one line per player: sex, title, "Lastname, Firstname", FIDE rating,
            federation, FIDE ID, points, rank and every round (opponent, colour, result)

Byes are written as pairing-allocated byes ("0000 - U"), as the app gives a bye the same
points as a win. Rounds a player wasn't in (late entry, withdrawn) are "0000 - Z".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.models import Tournament, TournamentFormat
from app.services import standings as standings_service
from app.services.pairing import Result

TITLES = ("GM", "IM", "WGM", "FM", "WIM", "CM", "WFM", "WCM")
FEDERATION_RE = re.compile(r"^[A-Z]{3}$")
FIDE_ID_RE = re.compile(r"^\d{1,11}$")

TYPE_CODES = {  # 192: from FIDE's Tournament-Type Code Table
    TournamentFormat.SWISS: "FIDE_DUTCH",  # bbpPairings: FIDE (Dutch) system
    TournamentFormat.ROUND_ROBIN: "FIDE_ROUNDROBIN",  # Berger tables
    TournamentFormat.SCHACKFYRAN: "CUSTOM_SWISS",  # Monrad within tables
    TournamentFormat.KNOCKOUT: "CUSTOM_KNOCKOUT",
}
TYPE_TEXT = {  # 092: free text
    TournamentFormat.SWISS: "Swiss (FIDE Dutch system)",
    TournamentFormat.ROUND_ROBIN: "Round robin",
    TournamentFormat.SCHACKFYRAN: "Schackfyran (Monrad within tables)",
    TournamentFormat.KNOCKOUT: "Knockout",
}

RESULT_CODES = {  # (white's code, black's code) for a played game
    Result.WHITE_WIN.value: ("1", "0"),
    Result.BLACK_WIN.value: ("0", "1"),
    Result.DRAW.value: ("=", "="),
}


# ---------------------------------------------------------------- small helpers

def _put(line: list[str], column: int, text: str) -> None:
    """Write `text` into a fixed-width line at 1-based `column`."""
    start = column - 1
    if len(line) < start + len(text):
        line.extend(" " * (start + len(text) - len(line)))
    line[start:start + len(text)] = list(text)


def _ascii(text: str) -> str:
    """TRF is plain fixed-width text: å ä ö é … become a a o e (FIDE stores names in ASCII)."""
    import unicodedata

    text = text.replace("ß", "ss").replace("Æ", "AE").replace("æ", "ae")
    text = text.replace("Ø", "O").replace("ø", "o").replace("Ð", "D").replace("ð", "d")
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if ord(c) < 128 and not unicodedata.combining(c))


def trf_name(name: str) -> str:
    """'Nils Grandelius' -> 'Grandelius, Nils'. A name with a comma is taken as written."""
    name = " ".join((name or "").split())
    if "," not in name and " " in name:
        first, last = name.rsplit(" ", 1)
        name = f"{last}, {first}"
    return _ascii(name)[:33]


def _points(value: float) -> str:
    return f"{value:4.1f}"


def encoded_time_control(text: str | None) -> str | None:
    """'90+30' / "90' + 30''" / '15 min + 10 s' -> '5400+30'; '60' -> '3600'. None if unclear."""
    if not text:
        return None
    m = re.fullmatch(
        r"\s*(\d{1,3})\s*(?:min|m|'|′)?\s*(?:\+\s*(\d{1,3})\s*(?:sec|s|''|\"|″)?)?\s*", text
    )
    if not m:
        return None
    seconds = int(m[1]) * 60
    return f"{seconds}+{int(m[2])}" if m[2] else str(seconds)


def rating_kind(time_control: str | None) -> str:
    """'standard' / 'rapid' / 'blitz' from the time control (FIDE: time for 60 moves)."""
    code = encoded_time_control(time_control)
    if not code:
        return "standard"
    base, _, inc = code.partition("+")
    minutes = (int(base) + 60 * int(inc or 0)) / 60
    if minutes <= 10:
        return "blitz"
    if minutes < 60:
        return "rapid"
    return "standard"


def _round_dates(tournament: Tournament) -> list[date]:
    out = []
    for rnd in tournament.paired_rounds:
        created = rnd.created_at.date() if rnd.created_at else tournament.start_date
        out.append(created)
    return out


# ---------------------------------------------------------------- checks

@dataclass
class Check:
    level: str  # "error": FIDE can't rate it this way / "warning": worth a look
    text: str


def checks(tournament: Tournament) -> list[Check]:
    out: list[Check] = []
    if tournament.status != "finished":
        out.append(Check("error", "The tournament isn't finished yet."))
    if not tournament.city:
        out.append(Check("warning", "Fill in the city."))
    if not tournament.federation:
        out.append(Check("warning", "Fill in the federation (e.g. SWE)."))
    if not tournament.chief_arbiter:
        out.append(Check("warning", "Fill in the chief arbiter (name and FIDE ID)."))
    missing_id = [p.name for p in tournament.players if not p.fide_id]
    if missing_id:
        names = ", ".join(missing_id[:8]) + (f" and {len(missing_id) - 8} more" if len(missing_id) > 8 else "")
        out.append(Check(
            "warning",
            f"{len(missing_id)} player{'s have' if len(missing_id) != 1 else ' has'} no FIDE ID: "
            f"{names}. Players without a FIDE ID have to be registered with FIDE by the "
            "federation before the tournament can be rated.",
        ))
    seen: dict[str, str] = {}
    for p in tournament.players:
        if p.fide_id and p.fide_id in seen:
            out.append(Check("error", f"{seen[p.fide_id]} and {p.name} have the same FIDE ID {p.fide_id}."))
        elif p.fide_id:
            seen[p.fide_id] = p.name
    if tournament.missing_results:
        out.append(Check("error", f"{len(tournament.missing_results)} games have no result."))
    return out


# ---------------------------------------------------------------- the file

def build_trf(tournament: Tournament, today: date | None = None) -> str:
    fmt = TournamentFormat(tournament.format)
    standings = standings_service.compute(tournament)
    rows = {r.player.id: r for r in standings.rows}

    # Starting rank: seed order (the order the players were ranked in before round 1)
    players = sorted(tournament.players, key=lambda p: (p.seed, p.id))
    number = {p.id: i for i, p in enumerate(players, start=1)}

    # Rank: points (and the tiebreak shown in the standings); ties allowed
    by_score = sorted(rows.values(), key=lambda r: (-r.points, -(r.tiebreak or 0)))
    rank: dict[int, int] = {}
    for i, r in enumerate(by_score, start=1):
        prev = by_score[i - 2] if i > 1 else None
        same = prev is not None and (prev.points, prev.tiebreak) == (r.points, r.tiebreak)
        rank[r.player.id] = rank[prev.player.id] if same else i

    # Every player's rounds: (opponent number, colour, code)
    rounds = tournament.paired_rounds
    entries: dict[int, list[tuple[int, str, str]]] = {p.id: [] for p in players}
    for rnd in rounds:
        seen = set()
        for g in rnd.games:
            seen.add(g.white_id)
            if g.is_bye:
                entries[g.white_id].append((0, "-", "U"))
                continue
            seen.add(g.black_id)
            w_code, b_code = RESULT_CODES.get(g.result or "", ("Z", "Z"))
            if g.result is None:  # not expected in a finished tournament: written as not played
                entries[g.white_id].append((0, "-", "Z"))
                entries[g.black_id].append((0, "-", "Z"))
                continue
            entries[g.white_id].append((number[g.black_id], "w", w_code))
            entries[g.black_id].append((number[g.white_id], "b", b_code))
        for p in players:
            if p.id not in seen:
                entries[p.id].append((0, "-", "Z"))

    start = tournament.start_date
    end = tournament.end_date or (_round_dates(tournament)[-1] if rounds else start)
    rated = sum(1 for p in players if p.fide_rating)
    lines = [
        f"012 {_ascii(tournament.name)}",
        f"022 {_ascii(tournament.city or tournament.location or '')}".rstrip(),
        f"032 {tournament.federation or ''}".rstrip(),
        f"042 {start:%Y/%m/%d}",
        f"052 {end:%Y/%m/%d}",
        f"062 {len(players)}",
        f"072 {rated}",
    ]
    if tournament.is_team_event:
        lines.append(f"082 {tournament.team_count}")
    lines.append(f"092 {TYPE_TEXT.get(fmt, fmt.value)}")
    lines.append(f"102 {_ascii(tournament.chief_arbiter or '')}".rstrip())
    for deputy in (tournament.deputy_arbiters or "").splitlines():
        if deputy.strip():
            lines.append(f"112 {_ascii(deputy.strip())}")
    lines.append(f"122 {_ascii(tournament.time_control or '')}".rstrip())
    if rounds:
        line: list[str] = list("132")
        for i, day in enumerate(_round_dates(tournament)):
            _put(line, 92 + 10 * i, f"{day:%y/%m/%d}")
        lines.append("".join(line))
    lines.append(f"142 {tournament.rounds or len(rounds)}")
    if fmt == TournamentFormat.SWISS and tournament.initial_colour:
        lines.append(f"152 {tournament.initial_colour.upper()}")  # stored as "W" / "B"
    win, draw, loss = standings_service.POINT_SYSTEMS.get(fmt, standings_service.STANDARD_POINTS)
    if (win, draw, loss) != standings_service.STANDARD_POINTS:
        line = list("162")
        for column, symbol, value in ((6, "W", win), (15, "D", draw), (24, "L", loss)):
            _put(line, column, symbol)
            _put(line, column + 1, _points(value))
        lines.append("".join(line))
    lines.append(f"192 {TYPE_CODES.get(fmt, 'CUSTOM_SWISS')}")
    if code := encoded_time_control(tournament.time_control):
        lines.append(f"222 {code}")

    for p in players:
        row = rows[p.id]
        line = []
        _put(line, 1, "001")
        _put(line, 5, f"{number[p.id]:>4}")
        if p.sex:
            _put(line, 10, p.sex)
        if p.title:
            _put(line, 11, f"{p.title:>3}")
        _put(line, 15, f"{trf_name(p.name):<33}")
        if p.fide_rating:
            _put(line, 49, f"{p.fide_rating:>4}")
        if p.federation:
            _put(line, 54, f"{p.federation:<3}")
        if p.fide_id:
            _put(line, 58, f"{p.fide_id:>11}")
        _put(line, 81, _points(row.points))
        _put(line, 86, f"{rank[p.id]:>4}")
        for i, (opponent, colour, code) in enumerate(entries[p.id]):
            column = 92 + 10 * i
            _put(line, column, f"{opponent:>4}" if opponent else "0000")
            _put(line, column + 5, colour)
            _put(line, column + 7, code)
        lines.append("".join(line).rstrip())

    # Remark 1: every line ends with CR (written as CR LF, which FIDE's tools read)
    return "\r\n".join(lines) + "\r\n"


def file_name(tournament: Tournament) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", _ascii(tournament.name)).strip("_") or "tournament"
    return f"{slug}_{tournament.start_date:%Y%m%d}.trf"


# ---------------------------------------------------------------- filling in from SSF

RATING_FIELDS = {"standard": "rating", "rapid": "rapidRating", "blitz": "blitzRating"}


@dataclass
class FillResult:
    filled: list[str]  # players that got data
    not_found: list[str]  # no FIDE-registered SSF member with that name
    ambiguous: list[str]  # several SSF members with that name: fill in by hand
    unreachable: bool = False


def _apply(p, info: dict, kind: str) -> bool:
    """Copy SSF's data onto a tournament player, only into empty fields. True if anything changed."""
    changed = False
    fide_id = info.get("fideid")
    if not p.fide_id and isinstance(fide_id, int) and fide_id > 0:
        p.fide_id, changed = str(fide_id), True
    if not p.sex and info.get("sex") in (0, 1):
        p.sex, changed = ("m" if info["sex"] == 0 else "w"), True
    elo = info.get("elo") or {}
    if not p.title and elo.get("title") in TITLES:
        p.title, changed = elo["title"], True
    rating = elo.get(RATING_FIELDS[kind])
    if not p.fide_rating and isinstance(rating, int) and rating > 0:
        p.fide_rating, changed = rating, True
    return changed


async def fill_in(tournament: Tournament, linked_ids: dict[int, str] | None = None) -> FillResult:
    """Fill empty FIDE fields of the players:
      1. a player linked to an account here with a FIDE/SSF ID (`linked_ids`, by tournament
         player id): that ID, looked up at SSF
      2. a player with a FIDE ID: rating, title and sex from SSF
      3. otherwise: search SSF by name; used only when exactly one FIDE-registered member
         has that name
    Ratings are taken from the rating list of the tournament's start month, for the
    rating type the time control belongs to (standard / rapid / blitz).
    Nothing typed in by hand is overwritten. The caller commits.
    """
    import asyncio

    from app.integrations import ssf
    from app.integrations.base import PlatformUnavailable, client

    kind = rating_kind(tournament.time_control)
    day = tournament.start_date
    result = FillResult([], [], [])
    limit = asyncio.Semaphore(ssf.PARALLEL)

    async def one(http, p) -> None:
        async with limit:
            known = p.fide_id or (linked_ids or {}).get(p.id)
            if known:
                info = await ssf.player(http, known, day)
                if info and _apply(p, info, kind):
                    result.filled.append(p.name)
                return
            parts = p.name.replace(",", " ").split()
            if len(parts) < 2:
                result.not_found.append(p.name)
                return
            if "," in p.name:  # "Last, First"
                last, first = p.name.split(",", 1)[0].strip(), " ".join(p.name.split(",", 1)[1].split())
            else:
                first, last = " ".join(parts[:-1]), parts[-1]
            matches = [
                m for m in await ssf.search(http, first, last)
                if isinstance(m.get("fideid"), int) and m["fideid"] > 0
                and str(m.get("lastName", "")).lower() == last.lower()
                and str(m.get("firstName", "")).lower() == first.lower()
            ]
            if len(matches) > 1:
                result.ambiguous.append(p.name)
                return
            if not matches:
                result.not_found.append(p.name)
                return
            info = await ssf.player(http, str(matches[0]["fideid"]), day) or matches[0]
            if _apply(p, info, kind):
                result.filled.append(p.name)

    try:
        async with client() as http:
            await asyncio.gather(*(one(http, p) for p in tournament.players))
    except PlatformUnavailable:
        result.unreachable = True
    return result
