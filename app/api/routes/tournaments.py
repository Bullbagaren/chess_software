"""Tournament pages: list, create, detail, and the (not yet implemented) modify page."""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession
from app.models import Game, Round, TournamentFormat, TournamentStatus
from app.services import rounds as rounds_service
from app.services import scoresheets, standings
from app.services import tournament_players as players_service
from app.services import tournaments as service
from app.services.pairing import PairingError, swiss
from app.services.permissions import can_manage_tournaments
from app.templating import templates

router = APIRouter(prefix="/tournaments", include_in_schema=False)


def _require_tournament_manager(user) -> None:
    """Only admins and arbiters may create or change tournaments."""
    if not can_manage_tournaments(user):
        raise HTTPException(
            status_code=403, detail="Only admins and arbiters can create or change tournaments."
        )


def _login_redirect(request: Request) -> RedirectResponse:
    return RedirectResponse(f"/login?next={quote(request.url.path)}", status_code=303)


@router.get("", response_class=HTMLResponse)
def tournament_list(request: Request, db: DbSession) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "tournaments/list.html",
        {"active_page": "tournaments", "groups": service.list_tournaments(db)},
    )


# ---------- Create ----------

def _render_form(request: Request, status_code: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "tournaments/new.html",
        {
            "active_page": "tournaments",
            "formats": list(TournamentFormat),
            "values": {"format": TournamentFormat.SWISS.value},
            "players": [service.PlayerEntry("") for _ in range(4)],
            "errors": {},
            **context,
        },
        status_code=status_code,
    )


@router.get("/new", response_class=HTMLResponse, response_model=None)
def new_tournament_form(request: Request, user: CurrentUser) -> HTMLResponse | RedirectResponse:
    if user is None:
        return _login_redirect(request)
    _require_tournament_manager(user)
    return _render_form(request)


# Each player row sends 3 fields (name, team, rating). Starlette's default limit of 1000
# form fields would cap a tournament at ~330 players, so this route reads the form itself.
PLAYER_FIELDS = ("player_name", "player_team", "player_rating")
MAX_FORM_FIELDS = len(PLAYER_FIELDS) * service.MAX_PLAYERS + 50
DETAIL_FIELDS = (
    "name", "format", "start_date", "end_date", "time_control", "location", "rounds",
    "boards_per_table", "table_count",
)


@router.post("/new", response_class=HTMLResponse, response_model=None)
async def create_tournament(
    request: Request, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    if user is None:
        return _login_redirect(request)
    _require_tournament_manager(user)

    try:
        form = await request.form(max_fields=MAX_FORM_FIELDS)
    except Exception:  # noqa: BLE001 — too many fields or malformed body
        return _render_form(
            request,
            status_code=413,
            errors={"players": f"Too many players — the maximum is {service.MAX_PLAYERS}."},
        )

    values = {f: str(form.get(f, "")) for f in DETAIL_FIELDS}
    names, teams, ratings = ([str(v) for v in form.getlist(f)] for f in PLAYER_FIELDS)

    # The three lists line up by position (one entry per row)
    def pad(items: list[str]) -> list[str]:
        return items + [""] * (len(names) - len(items))

    players = [
        service.PlayerEntry(name=n, team=t, rating=r)
        for n, t, r in zip(names, pad(teams), pad(ratings), strict=False)
    ]
    try:
        # Database work is synchronous; run it off the event loop
        tournament = await run_in_threadpool(
            lambda: service.create_tournament(db, created_by=user, players=players, **values)
        )
    except service.TournamentError as exc:
        return _render_form(
            request,
            status_code=422,
            values=values,
            players=players or [service.PlayerEntry("") for _ in range(4)],
            errors=exc.errors,
        )

    return RedirectResponse(f"/tournaments/{tournament.id}", status_code=303)


# ---------- Detail, pairing & results ----------

def _get_or_404(db, tournament_id: int):
    tournament = service.get_tournament(db, tournament_id)
    if tournament is None:
        raise HTTPException(status_code=404, detail="Tournament not found")
    return tournament


def _flash(request: Request, kind: str, text: str) -> None:
    request.session["flash"] = {"kind": kind, "text": text}


RESULTS_FEEDBACK = "results_feedback"
STATUS_CHANGE_TEXT = {
    TournamentStatus.FINISHED: "The tournament is now finished.",
    TournamentStatus.ONGOING: "A result of the last round was removed, so the tournament "
                              "is ongoing again.",
}


def _render_detail(
    request: Request, tournament, user, *, round_number: int | None = None,
    status_code: int = 200, **context,
) -> HTMLResponse:
    rounds = tournament.paired_rounds
    selected = None
    if rounds:
        wanted = round_number or rounds[-1].number
        selected = next((r for r in rounds if r.number == wanted), rounds[-1])
    response = templates.TemplateResponse(
        request,
        "tournaments/detail.html",
        {
            "active_page": "tournaments",
            "t": tournament,
            "selected_round": selected,
            "is_arbiter": rounds_service.can_arbitrate(user, tournament),
            "standings": standings.compute(tournament),
            **context,
        },
        status_code=status_code,
    )
    # Results change all the time during a round (scanned from phones): never show an old copy
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/{tournament_id}", response_class=HTMLResponse)
def tournament_detail(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser,
    round: int | None = None,  # noqa: A002 — query parameter ?round=N
) -> HTMLResponse:
    tournament = _get_or_404(db, tournament_id)
    feedback = request.session.pop(RESULTS_FEEDBACK, None)
    return _render_detail(request, tournament, user, round_number=round, results_feedback=feedback)


@router.post("/{tournament_id}/rounds", response_class=HTMLResponse, response_model=None)
async def pair_round(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    """The "Pair round N" button. Warns about missing results unless told to ignore them."""
    if user is None:
        return _login_redirect(request)
    tournament = await run_in_threadpool(_get_or_404, db, tournament_id)
    if not rounds_service.can_arbitrate(user, tournament):
        raise HTTPException(status_code=403, detail="Only admins and arbiters can pair rounds.")

    form = await request.form()
    expected = str(form.get("expected_round", ""))
    ignore = form.get("ignore_missing_results") == "1"
    try:
        rnd = await run_in_threadpool(
            rounds_service.pair_next_round,
            db,
            tournament,
            expected_round=int(expected) if expected.isdigit() else None,
            ignore_missing_results=ignore,
        )
    except rounds_service.MissingResults as exc:
        # Show the warning; the arbiter can go back or pair anyway
        missing_games = exc.games
        return await run_in_threadpool(
            lambda: _render_detail(
                request, tournament, user, status_code=409, missing_warning=missing_games
            )
        )
    except (PairingError, swiss.EngineNotFound) as exc:
        db.rollback()
        _flash(request, "error", str(exc))
        return RedirectResponse(f"/tournaments/{tournament_id}", status_code=303)

    note = " Games without a result counted as 0 points for both." if ignore else ""
    _flash(request, "success", f"Round {rnd.number} has been paired.{note}")
    return RedirectResponse(
        f"/tournaments/{tournament_id}?round={rnd.number}#rounds", status_code=303
    )


@router.get("/{tournament_id}/rounds/{number}/live")
def round_live(tournament_id: int, number: int, db: DbSession) -> JSONResponse:
    """Current results of a round, polled by the tournament page to show new results live."""
    rnd = db.scalar(
        select(Round)
        .where(Round.tournament_id == tournament_id, Round.number == number)
        .options(selectinload(Round.games), selectinload(Round.tournament))
    )
    if rnd is None:
        return JSONResponse({"error": "Round not found"}, status_code=404)
    labels = rnd.tournament.result_labels
    games = {
        str(g.id): {"result": g.result, "label": labels.get(g.result) if g.result else None}
        for g in rnd.games
        if not g.is_bye
    }
    # The whole tournament (shown next to the "Pair round" button)
    all_missing = db.scalar(
        select(func.count(Game.id))
        .join(Round)
        .where(Round.tournament_id == tournament_id, Game.black_id.is_not(None),
               Game.result.is_(None))
    )
    return JSONResponse(
        {"games": games, "missing": len(rnd.missing_results), "tournament_missing": all_missing},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/{tournament_id}/rounds/{number}/print", response_class=HTMLResponse)
def print_pairings(
    request: Request, tournament_id: int, number: int, db: DbSession, user: CurrentUser
) -> HTMLResponse:
    """Pairing slips to print: names, colours and three result QR codes per board."""
    tournament = _get_or_404(db, tournament_id)
    if not rounds_service.can_arbitrate(user, tournament):
        raise HTTPException(status_code=403, detail="Only admins and arbiters can print pairings.")
    rnd = next((r for r in tournament.paired_rounds if r.number == number), None)
    if rnd is None:
        raise HTTPException(status_code=404, detail="Round not found")
    slips = scoresheets.slips(tournament, rnd)
    return templates.TemplateResponse(
        request,
        "tournaments/print_pairings.html",
        {"t": tournament, "round": rnd, "slips": slips,
         "bye_points": standings.bye_points(tournament.format)},
    )


@router.post("/{tournament_id}/rounds/{number}/results", response_model=None)
async def save_results(
    request: Request, tournament_id: int, number: int, db: DbSession, user: CurrentUser
) -> RedirectResponse:
    if user is None:
        return _login_redirect(request)
    tournament = await run_in_threadpool(_get_or_404, db, tournament_id)
    if not rounds_service.can_arbitrate(user, tournament):
        raise HTTPException(
            status_code=403, detail="Only admins and arbiters can enter results."
        )
    rnd = next((r for r in tournament.paired_rounds if r.number == number), None)
    if rnd is None:
        raise HTTPException(status_code=404, detail="Round not found")

    form = await request.form(max_fields=2 * service.MAX_PLAYERS)
    results = {
        int(key.removeprefix("result_")): str(value)
        for key, value in form.items()
        if key.startswith("result_") and key.removeprefix("result_").isdigit()
    }
    status_before = tournament.status
    try:
        changed = await run_in_threadpool(rounds_service.save_results, db, rnd, results)
    except ValueError as exc:
        feedback = {"kind": "error", "text": str(exc), "games": []}
    else:
        feedback = {"kind": "success", "text": _saved_text(len(changed), number,
                                                           len(rnd.missing_results)),
                    "games": changed}
        if not changed:
            feedback["kind"] = "info"
        if tournament.status != status_before:
            feedback["text"] += " " + STATUS_CHANGE_TEXT[tournament.status]
    # Shown at the top of the round (where the page lands), not at the top of the page
    request.session[RESULTS_FEEDBACK] = {"round": number, **feedback}
    return RedirectResponse(f"/tournaments/{tournament_id}?round={number}#rounds", status_code=303)


@router.post("/{tournament_id}/rounds/{number}/games/{game_id}/swap-colours", response_model=None)
def swap_colours(
    request: Request, tournament_id: int, number: int, game_id: int, db: DbSession,
    user: CurrentUser,
) -> RedirectResponse:
    """The players sat with the wrong colours and have played 10 or more moves: the game
    goes on, so the colours as played are recorded (FIDE Laws 7.3)."""
    if user is None:
        return _login_redirect(request)
    tournament = _get_or_404(db, tournament_id)
    if not rounds_service.can_arbitrate(user, tournament):
        raise HTTPException(status_code=403, detail="Only admins and arbiters can swap colours.")
    rnd = next((r for r in tournament.paired_rounds if r.number == number), None)
    game = next((g for g in rnd.games if g.id == game_id), None) if rnd else None
    if game is None:
        raise HTTPException(status_code=404, detail="Game not found")
    try:
        rounds_service.swap_colours(db, game)
    except ValueError as exc:
        feedback = {"kind": "error", "text": str(exc), "games": []}
    else:
        where = f"table {game.table}, board {game.board}" if game.table else f"board {game.board}"
        text = (f"Colours swapped on {where}: {game.white.name} now has White, "
                f"{game.black.name} Black.")
        if game.result:
            text += f" The result is kept with the players ({tournament.result_labels[game.result]})."
        feedback = {"kind": "success", "text": text, "games": [game.id]}
    request.session[RESULTS_FEEDBACK] = {"round": number, **feedback}
    return RedirectResponse(f"/tournaments/{tournament_id}?round={number}#rounds", status_code=303)


def _seat_text(game) -> str:
    if game.is_bye:
        return "the bye"
    return f"table {game.table}, board {game.board}" if game.table else f"board {game.board}"


def _player_id(raw: str) -> int | None:
    """The hidden id field of a player search box; empty = unchanged."""
    raw = raw.strip()
    if not raw:
        return None
    if not raw.isdigit():
        raise ValueError("Choose the player from the suggestions: start typing a name.")
    return int(raw)


@router.post("/{tournament_id}/rounds/{number}/games/{game_id}/players", response_model=None)
def change_players(
    request: Request, tournament_id: int, number: int, game_id: int, db: DbSession,
    user: CurrentUser,
    white_player: Annotated[str, Form()] = "", black_player: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Players sat down against the wrong opponent and played: record the game as played."""
    if user is None:
        return _login_redirect(request)
    tournament = _get_or_404(db, tournament_id)
    if not rounds_service.can_arbitrate(user, tournament):
        raise HTTPException(status_code=403, detail="Only admins and arbiters can change players.")
    rnd = next((r for r in tournament.paired_rounds if r.number == number), None)
    game = next((g for g in rnd.games if g.id == game_id), None) if rnd else None
    if game is None:
        raise HTTPException(status_code=404, detail="Game not found")
    try:
        change = rounds_service.change_players(
            db, rnd, game, _player_id(white_player), _player_id(black_player)
        )
    except ValueError as exc:
        feedback = {"kind": "error", "text": str(exc), "games": [game.id]}
    else:
        if not change.games:
            feedback = {"kind": "info", "games": [], "text": "Nothing changed — the same players were chosen."}
        else:
            parts = []
            for g in change.games:
                if g.is_bye:
                    parts.append(f"{g.white.name} has the bye")
                else:
                    parts.append(f"{_seat_text(g)}: {g.white.name} – {g.black.name}")
            text = "Players changed — " + "; ".join(parts) + "."
            if change.cleared:
                boards = " and ".join(_seat_text(g) for g in change.cleared)
                text += f" The result on {boards} was cleared — enter it again."
            text += " Reprint the slips for these boards if you scan results."
            feedback = {"kind": "success", "text": text, "games": [g.id for g in change.games]}
    request.session[RESULTS_FEEDBACK] = {"round": number, **feedback}
    return RedirectResponse(f"/tournaments/{tournament_id}?round={number}#rounds", status_code=303)


def _saved_text(changed: int, number: int, missing: int) -> str:
    if not changed:
        text = "Nothing to save — no results were changed."
    else:
        text = f"Saved {changed} result{'s' if changed != 1 else ''} for round {number}."
    if missing:
        return f"{text} {missing} result{'s' if missing != 1 else ''} still missing."
    return f"{text} All results of round {number} are in."


@router.post("/{tournament_id}/delete", response_model=None)
def delete_tournament(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser
) -> RedirectResponse:
    """Remove a tournament with all its players, rounds and results (admins and arbiters)."""
    if user is None:
        return _login_redirect(request)
    _require_tournament_manager(user)
    tournament = _get_or_404(db, tournament_id)
    name = tournament.name
    db.delete(tournament)
    db.commit()
    _flash(request, "success", f"{name} has been removed.")
    return RedirectResponse("/tournaments", status_code=303)


# ---------- Modify (ongoing tournaments only) ----------

def _modifiable(request: Request, db, tournament_id: int, user):
    """The tournament if this user may modify it now; otherwise a response to return."""
    if user is None:
        return None, _login_redirect(request)
    tournament = _get_or_404(db, tournament_id)
    if not rounds_service.can_arbitrate(user, tournament):
        raise HTTPException(
            status_code=403, detail="Only admins and arbiters can modify tournaments."
        )
    if not tournament.can_modify:
        _flash(request, "error", "Only ongoing tournaments can be modified.")
        return None, RedirectResponse(f"/tournaments/{tournament.id}", status_code=303)
    return tournament, None


def _edit_url(tournament_id: int, anchor: str = "") -> str:
    return f"/tournaments/{tournament_id}/edit{anchor}"


@router.get("/{tournament_id}/edit", response_class=HTMLResponse, response_model=None)
def modify_tournament(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    tournament, redirect = _modifiable(request, db, tournament_id, user)
    if redirect:
        return redirect
    return templates.TemplateResponse(
        request,
        "tournaments/edit.html",
        {"active_page": "tournaments", "t": tournament, "errors": {}, "add_values": {}},
    )


@router.post("/{tournament_id}/players", response_class=HTMLResponse, response_model=None)
async def save_players(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    """Save names / teams / ratings for all players at once."""
    tournament, redirect = await run_in_threadpool(_modifiable, request, db, tournament_id, user)
    if redirect:
        return redirect
    form = await request.form(max_fields=4 * service.MAX_PLAYERS)
    edits: dict[int, players_service.PlayerEdit] = {}
    for p in tournament.players:
        if f"rating_{p.id}" in form or f"name_{p.id}" in form:
            edits[p.id] = players_service.PlayerEdit(
                # Names are only sent (and changeable) in Schackfyran
                name=str(form.get(f"name_{p.id}", p.name)),
                team=str(form.get(f"team_{p.id}", p.team or "")),
                rating=str(form.get(f"rating_{p.id}", "")),
            )
    try:
        changed = await run_in_threadpool(players_service.update_players, db, tournament, edits)
    except service.TournamentError as exc:
        db.rollback()
        return templates.TemplateResponse(
            request,
            "tournaments/edit.html",
            {
                "active_page": "tournaments", "t": tournament, "errors": exc.errors,
                "add_values": {}, "submitted": {k: v for k, v in form.items()},
            },
            status_code=422,
        )
    _flash(request, "success", f"Saved changes to {changed} player{'s' if changed != 1 else ''}.")
    return RedirectResponse(_edit_url(tournament_id, "#players"), status_code=303)


@router.post("/{tournament_id}/tables", response_class=HTMLResponse, response_model=None)
async def save_tables(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    """Schackfyran tables.

    Before round 1: the hall layout the draw will use (tables + boards, added/removed freely).
    After the draw: the number of boards at each existing table.
    """
    tournament, redirect = await run_in_threadpool(_modifiable, request, db, tournament_id, user)
    if redirect:
        return redirect
    if not tournament.is_team_event:
        raise HTTPException(status_code=404, detail="Only Schackfyran has tables with boards.")
    form = await request.form(max_fields=1000)
    default = str(form["default_boards"]) if "default_boards" in form else None
    before_draw = not tournament.paired_rounds
    try:
        if before_draw:
            message = await run_in_threadpool(
                players_service.set_table_layout,
                db,
                tournament,
                [str(v) for v in form.getlist("table_label")],
                [str(v) for v in form.getlist("table_boards")],
                default,
            )
            warnings: list[str] = []
        else:
            values = {
                key.removeprefix("boards_"): str(value)
                for key, value in form.items()
                if key.startswith("boards_")
            }
            warnings = await run_in_threadpool(
                players_service.set_table_boards, db, tournament, values, default
            )
            message = "Saved the number of boards per table."
    except service.TournamentError as exc:
        db.rollback()
        tournament = await run_in_threadpool(_get_or_404, db, tournament_id)
        layout = list(
            zip(form.getlist("table_label"), form.getlist("table_boards"), strict=False)
        )
        return templates.TemplateResponse(
            request,
            "tournaments/edit.html",
            {
                "active_page": "tournaments", "t": tournament, "errors": exc.errors,
                "add_values": {}, "submitted_tables": dict(form.items()),
                "submitted_layout": layout,
            },
            status_code=422,
        )
    if warnings:
        _flash(request, "error", "Saved. " + " ".join(warnings))
    else:
        _flash(request, "success", message)
    return RedirectResponse(_edit_url(tournament_id, "#tables"), status_code=303)


@router.post("/{tournament_id}/players/{player_id}/{action}", response_model=None)
def change_player_status(
    request: Request, tournament_id: int, player_id: int, action: str,
    db: DbSession, user: CurrentUser,
) -> RedirectResponse:
    """Withdraw a player (not paired from the next round on) or reinstate them."""
    tournament, redirect = _modifiable(request, db, tournament_id, user)
    if redirect:
        return redirect
    player = next((p for p in tournament.players if p.id == player_id), None)
    if player is None or action not in ("withdraw", "reinstate"):
        raise HTTPException(status_code=404, detail="Not found")
    if action == "withdraw":
        players_service.withdraw(db, tournament, player)
        _flash(
            request, "success",
            f"{player.name} has withdrawn and won't be paired from round "
            f"{tournament.next_round_number} on.",
        )
    else:
        warning = players_service.reinstate(db, tournament, player)
        _flash(
            request, "error" if warning else "success",
            warning or f"{player.name} is back and will be paired from round "
            f"{tournament.next_round_number}.",
        )
    return RedirectResponse(_edit_url(tournament_id, "#players"), status_code=303)


@router.post("/{tournament_id}/players/add", response_class=HTMLResponse, response_model=None)
async def add_player(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    """Late entry."""
    tournament, redirect = await run_in_threadpool(_modifiable, request, db, tournament_id, user)
    if redirect:
        return redirect
    form = await request.form()
    edit = players_service.PlayerEdit(
        name=str(form.get("name", "")),
        team=str(form.get("team", "")),
        rating=str(form.get("rating", "")),
    )
    try:
        _, message = await run_in_threadpool(players_service.add_player, db, tournament, edit)
    except service.TournamentError as exc:
        db.rollback()
        tournament = await run_in_threadpool(_get_or_404, db, tournament_id)
        return templates.TemplateResponse(
            request,
            "tournaments/edit.html",
            {
                "active_page": "tournaments", "t": tournament, "errors": exc.errors,
                "add_values": {"name": edit.name, "team": edit.team, "rating": edit.rating},
            },
            status_code=422,
        )
    _flash(request, "success", message)
    return RedirectResponse(_edit_url(tournament_id, "#add"), status_code=303)
