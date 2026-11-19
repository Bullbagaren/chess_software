"""Server-rendered HTML pages (Jinja2)."""

import logging
import random
from datetime import date, timedelta
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.integrations import fide

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"
templates = Jinja2Templates(directory=TEMPLATES_DIR)

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)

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
async def dashboard(request: Request, demo: bool = False, fide_id: str | None = None) -> HTMLResponse:
    # TODO: load the user's real rating snapshots (and linked FIDE ID) from the database
    rating_history = _demo_rating_history() if demo else []

    # Temporary until accounts exist: /?fide_id=<id> shows that player's real FIDE ratings.
    # On failure the FIDE tab shows the "No rating data yet" message; the reason is logged.
    if fide_id:
        try:
            fide_series = await fide.get_rating_history(fide_id)
            rating_history = [s for s in rating_history if s["platform"] != "fide"] + fide_series
        except fide.FideError as exc:
            log.warning("FIDE fetch for %s failed: %s", fide_id, exc)

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "active_page": "dashboard",
            "rating_history": rating_history,
            "recent_games": [],
            "tournaments": [],
        },
    )
