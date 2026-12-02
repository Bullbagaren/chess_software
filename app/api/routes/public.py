"""Public pages: readable without logging in (e.g. shared with players and spectators).

They show only a tournament's pairings, results and standings — nothing about the server,
its accounts or how the tournament is run.
"""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.api.deps import DbSession
from app.models import TournamentStatus
from app.services import standings
from app.services import tournaments as service
from app.templating import templates

router = APIRouter(prefix="/public", include_in_schema=False)


@router.get("/tournaments/{tournament_id}", response_class=HTMLResponse)
def public_tournament(
    request: Request, tournament_id: int, db: DbSession,
    round: int | None = None,  # noqa: A002 — query parameter ?round=N
) -> HTMLResponse:
    tournament = service.get_tournament(db, tournament_id)
    if tournament is None:
        response = templates.TemplateResponse(
            request, "public/not_found.html", {}, status_code=404
        )
        return response

    rounds = tournament.paired_rounds
    current = rounds[-1] if rounds else None
    selected = current
    if round is not None:
        selected = next((r for r in rounds if r.number == round), current)
    response = templates.TemplateResponse(
        request,
        "public/tournament.html",
        {
            "t": tournament,
            "started": tournament.status != TournamentStatus.UPCOMING,
            "current_round": current,
            "selected_round": selected,
            "standings": standings.compute(tournament) if rounds else None,
        },
    )
    # Results come in during the round: always fetch the latest version
    response.headers["Cache-Control"] = "no-cache"
    return response
