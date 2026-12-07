"""Server-rendered HTML pages (Jinja2)."""

import random
from datetime import date, timedelta

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app.api.deps import CurrentUser
from app.services import ratings
from app.templating import templates

router = APIRouter(include_in_schema=False)

TIME_CONTROLS = ("bullet", "blitz", "rapid", "classical")


def _demo_rating_history() -> list[dict]:
    """Sample rating history so the chart can be previewed before real data exists."""
    rng = random.Random(42)
    today = date.today()
    start_ratings = {
        "lichess": {"bullet": 1580, "blitz": 1690, "rapid": 1760, "classical": 1820},
        "chesscom": {"bullet": 1240, "blitz": 1390, "rapid": 1510},
        # FIDE: standard (shown as "classical"), rapid, blitz — published monthly
        "fide": {"classical": 1710, "rapid": 1665, "blitz": 1640},
    }
    series = []
    for platform, ratings in start_ratings.items():
        for tc, rating in ratings.items():
            points = []
            if platform == "fide":
                # One point per month, smaller changes
                month = date(today.year - 2, today.month, 1)
                while month <= today:
                    rating += rng.randint(-12, 15)
                    points.append([month.isoformat(), rating])
                    month = (month + timedelta(days=32)).replace(day=1)
            else:
                day = today - timedelta(days=540)
                step = {"bullet": 4, "blitz": 5, "rapid": 9, "classical": 21}[tc]
                while day <= today:
                    rating += rng.randint(-18, 21)
                    points.append([day.isoformat(), rating])
                    day += timedelta(days=step + rng.randint(0, step))
            series.append({"platform": platform, "time_control": tc, "points": points})
    return series


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, user: CurrentUser, demo: bool = False) -> HTMLResponse:
    """The page shows at once; the chart loads the real ratings from /dashboard/ratings."""
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "active_page": "dashboard",
            "demo": demo,
            "rating_history": _demo_rating_history() if demo else [],
            "linked": ratings.linked_accounts(user) if user else [],
            "recent_games": [],
            "tournaments": [],
        },
    )


@router.get("/dashboard/ratings")
async def dashboard_ratings(user: CurrentUser) -> JSONResponse:
    """Rating history of the logged-in user's linked Lichess / Chess.com / FIDE accounts."""
    if user is None:
        return JSONResponse({"error": "Log in first."}, status_code=401)
    history = await ratings.rating_history(user)
    return JSONResponse(
        {"series": history.series, "problems": history.problems, "sources": history.sources},
        headers={"Cache-Control": "no-store"},
    )
