"""FIDE rating report of a finished tournament: check / fill in the FIDE data, download TRF."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.models import TournamentStatus, User
from app.services import fide_report
from app.services import rounds as rounds_service
from app.services import tournaments as service
from app.templating import templates

router = APIRouter(prefix="/tournaments", include_in_schema=False)


def _load(request: Request, db, user, tournament_id: int):
    """The tournament, for arbiters and admins, once it's finished."""
    tournament = service.get_tournament(db, tournament_id)
    if tournament is None:
        raise HTTPException(status_code=404, detail="Tournament not found")
    if not rounds_service.can_arbitrate(user, tournament):
        raise HTTPException(status_code=403, detail="Only admins and arbiters can make the FIDE report.")
    if tournament.status != TournamentStatus.FINISHED:
        raise HTTPException(status_code=409, detail="The FIDE report is made once the tournament is finished.")
    return tournament


def _page(request: Request, tournament, status_code: int = 200, errors=None, fill=None):
    return templates.TemplateResponse(
        request,
        "tournaments/fide_report.html",
        {
            "active_page": "tournaments",
            "t": tournament,
            "players": sorted(tournament.players, key=lambda p: (p.seed, p.id)),
            "checks": fide_report.checks(tournament),
            "errors": errors or {},
            "fill": fill,
            "titles": fide_report.TITLES,
            "rating_kind": fide_report.rating_kind(tournament.time_control),
        },
        status_code=status_code,
    )


def _redirect(tournament_id: int) -> RedirectResponse:
    return RedirectResponse(f"/tournaments/{tournament_id}/fide-report", status_code=303)


@router.get("/{tournament_id}/fide-report", response_class=HTMLResponse, response_model=None)
def report_page(request: Request, tournament_id: int, db: DbSession, user: CurrentUser):
    if user is None:
        return RedirectResponse(f"/login?next=/tournaments/{tournament_id}/fide-report", status_code=303)
    tournament = _load(request, db, user, tournament_id)
    fill = request.session.pop("fide_fill", None)
    return _page(request, tournament, fill=fill)


def _apply_form(tournament, form) -> dict[str, str]:
    """Copy the typed FIDE data onto the tournament and its players. Returns errors."""
    errors: dict[str, str] = {}
    tournament.city = (form.get("city") or "").strip()[:60] or None
    federation = (form.get("federation") or "").strip().upper()
    if federation and not fide_report.FEDERATION_RE.match(federation):
        errors["federation"] = "Three letters, e.g. SWE."
    tournament.federation = federation or None
    tournament.chief_arbiter = (form.get("chief_arbiter") or "").strip()[:100] or None
    tournament.deputy_arbiters = (form.get("deputy_arbiters") or "").strip() or None
    for p in tournament.players:
        if f"fide_id_{p.id}" not in form:
            continue  # not on the page (e.g. added since it was opened)
        fide_id = (form.get(f"fide_id_{p.id}") or "").strip()
        if fide_id and not fide_report.FIDE_ID_RE.match(fide_id):
            errors[f"fide_id_{p.id}"] = "Digits only."
        p.fide_id = fide_id or None
        fed = (form.get(f"federation_{p.id}") or "").strip().upper()
        if fed and not fide_report.FEDERATION_RE.match(fed):
            errors[f"federation_{p.id}"] = "Three letters."
        p.federation = fed or None
        sex = (form.get(f"sex_{p.id}") or "").strip()
        p.sex = sex if sex in ("m", "w") else None
        title = (form.get(f"title_{p.id}") or "").strip().upper()
        p.title = title if title in fide_report.TITLES else None
        rating = (form.get(f"fide_rating_{p.id}") or "").strip()
        valid = rating.isdigit() and 0 < int(rating) < 4000
        if rating and not valid:
            errors[f"fide_rating_{p.id}"] = "A rating, e.g. 1850."
        p.fide_rating = int(rating) if valid else None
    return errors


def _show_errors(request, db, tournament_id: int, form, errors):
    """Nothing is saved: re-show the page with the values as typed and the errors."""
    db.rollback()
    tournament = service.get_tournament(db, tournament_id)
    for key in ("city", "federation", "chief_arbiter", "deputy_arbiters"):
        setattr(tournament, key, form.get(key) or None)
    for p in tournament.players:
        for key in ("fide_id", "federation", "sex", "title", "fide_rating"):
            setattr(p, key, form.get(f"{key}_{p.id}") or None)
    response = _page(request, tournament, status_code=422, errors=errors)
    db.rollback()  # the typed values were only for showing
    return response


@router.post("/{tournament_id}/fide-report", response_class=HTMLResponse, response_model=None)
async def save_report_data(request: Request, tournament_id: int, db: DbSession, user: CurrentUser):
    """Save the tournament's and players' FIDE data typed on the page."""
    if user is None:
        return RedirectResponse("/login", status_code=303)
    tournament = _load(request, db, user, tournament_id)
    form = await request.form()
    if errors := _apply_form(tournament, form):
        return _show_errors(request, db, tournament_id, form, errors)
    db.commit()
    request.session["flash"] = {"kind": "success", "text": "The FIDE details are saved."}
    return _redirect(tournament_id)


@router.post("/{tournament_id}/fide-report/fill", response_class=HTMLResponse, response_model=None)
async def fill_from_ssf(request: Request, tournament_id: int, db: DbSession, user: CurrentUser):
    """Save what was typed, then fill the empty FIDE fields from linked accounts and SSF."""
    if user is None:
        return RedirectResponse("/login", status_code=303)
    tournament = _load(request, db, user, tournament_id)
    form = await request.form()
    if errors := _apply_form(tournament, form):
        return _show_errors(request, db, tournament_id, form, errors)
    user_ids = {p.user_id for p in tournament.players if p.user_id}
    linked_users = {
        u.id: u.fide_id for u in db.scalars(select(User).where(User.id.in_(user_ids)))
    } if user_ids else {}
    linked = {p.id: linked_users[p.user_id] for p in tournament.players
              if p.user_id and linked_users.get(p.user_id)}
    result = await fide_report.fill_in(tournament, linked)
    if not tournament.federation:
        tournament.federation = "SWE"  # filled from SSF's register: a Swedish tournament
    db.commit()
    request.session["fide_fill"] = {
        "filled": result.filled, "not_found": result.not_found,
        "ambiguous": result.ambiguous, "unreachable": result.unreachable,
    }
    return _redirect(tournament_id)


@router.get("/{tournament_id}/fide-report.trf", response_model=None)
def download_trf(request: Request, tournament_id: int, db: DbSession, user: CurrentUser):
    if user is None:
        return RedirectResponse("/login", status_code=303)
    tournament = _load(request, db, user, tournament_id)
    text = fide_report.build_trf(tournament)
    return Response(
        text.encode("ascii", "replace"),
        media_type="text/plain; charset=us-ascii",
        headers={"Content-Disposition": f'attachment; filename="{fide_report.file_name(tournament)}"'},
    )
