"""Tournament pages: list, create, detail, and the (not yet implemented) modify page."""

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse

from app.api.deps import CurrentUser, DbSession
from app.models import TournamentFormat
from app.services import rounds as rounds_service
from app.services import standings
from app.services import tournaments as service
from app.services.pairing import PairingError, swiss
from app.templating import templates

router = APIRouter(prefix="/tournaments", include_in_schema=False)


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
    return _render_form(request)


# Each player row sends 3 fields (name, team, rating). Starlette's default limit of 1000
# form fields would cap a tournament at ~330 players, so this route reads the form itself.
PLAYER_FIELDS = ("player_name", "player_team", "player_rating")
MAX_FORM_FIELDS = len(PLAYER_FIELDS) * service.MAX_PLAYERS + 50
DETAIL_FIELDS = (
    "name", "format", "start_date", "end_date", "time_control", "location", "rounds",
    "boards_per_table",
)


@router.post("/new", response_class=HTMLResponse, response_model=None)
async def create_tournament(
    request: Request, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    if user is None:
        return _login_redirect(request)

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
            service.create_tournament, db, created_by=user, players=players, **values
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


def _render_detail(
    request: Request, tournament, user, *, round_number: int | None = None,
    status_code: int = 200, **context,
) -> HTMLResponse:
    rounds = tournament.paired_rounds
    selected = None
    if rounds:
        wanted = round_number or rounds[-1].number
        selected = next((r for r in rounds if r.number == wanted), rounds[-1])
    return templates.TemplateResponse(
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


@router.get("/{tournament_id}", response_class=HTMLResponse)
def tournament_detail(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser,
    round: int | None = None,  # noqa: A002 — query parameter ?round=N
) -> HTMLResponse:
    return _render_detail(request, _get_or_404(db, tournament_id), user, round_number=round)


@router.post("/{tournament_id}/rounds", response_class=HTMLResponse, response_model=None)
async def pair_round(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    """The "Pair round N" button. Warns about missing results unless told to ignore them."""
    if user is None:
        return _login_redirect(request)
    tournament = await run_in_threadpool(_get_or_404, db, tournament_id)
    if not rounds_service.can_arbitrate(user, tournament):
        raise HTTPException(status_code=403, detail="Only the organizer or an arbiter can pair.")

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


@router.post("/{tournament_id}/rounds/{number}/results", response_model=None)
async def save_results(
    request: Request, tournament_id: int, number: int, db: DbSession, user: CurrentUser
) -> RedirectResponse:
    if user is None:
        return _login_redirect(request)
    tournament = await run_in_threadpool(_get_or_404, db, tournament_id)
    if not rounds_service.can_arbitrate(user, tournament):
        raise HTTPException(
            status_code=403, detail="Only the organizer or an arbiter can enter results."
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
    try:
        changed = await run_in_threadpool(rounds_service.save_results, db, rnd, results)
    except ValueError as exc:
        _flash(request, "error", str(exc))
    else:
        missing = len(rnd.missing_results)
        text = f"Saved {changed} result{'s' if changed != 1 else ''} for round {number}."
        if missing:
            text += f" {missing} still missing."
        _flash(request, "success", text)
    return RedirectResponse(f"/tournaments/{tournament_id}?round={number}#rounds", status_code=303)


@router.get("/{tournament_id}/edit", response_class=HTMLResponse, response_model=None)
def modify_tournament(
    request: Request, tournament_id: int, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    """Placeholder: the modify logic comes later. Only ongoing tournaments can be modified."""
    if user is None:
        return _login_redirect(request)
    tournament = service.get_tournament(db, tournament_id)
    if tournament is None:
        raise HTTPException(status_code=404, detail="Tournament not found")
    if not tournament.can_modify:
        return RedirectResponse(f"/tournaments/{tournament.id}", status_code=303)
    # TODO: edit form (results, late entries, withdrawals, pairings) — also restrict to
    # the organizer / arbiters / admins once roles are enforced
    return templates.TemplateResponse(
        request, "tournaments/edit.html", {"active_page": "tournaments", "t": tournament}
    )
