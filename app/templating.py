"""Shared Jinja2 setup. Every template automatically gets `current_user` (or None)."""

import hashlib
from datetime import date
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.database import SessionLocal
from app.models import User
from app.services.permissions import (
    can_manage_engines,
    can_manage_tournaments,
    can_manage_users,
    can_scan_results,
)
from app.services.rounds import can_arbitrate
from app.services.standings import format_points

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def _user_context(request: Request) -> dict:
    user_id = request.session.get("user_id") if "session" in request.scope else None
    if user_id is None:
        return {"current_user": None}
    with SessionLocal() as db:
        user = db.get(User, user_id)
    return {"current_user": user if user and user.is_active else None}


def _flash_context(request: Request) -> dict:
    """One-time message set by a previous request (e.g. "Round 3 has been paired.")."""
    if "session" not in request.scope:
        return {"flash": None}
    return {"flash": request.session.pop("flash", None)}


STATIC_DIR = Path(__file__).resolve().parent / "static"
_static_versions: dict[str, tuple[float, str]] = {}


def static_url(path: str) -> str:
    """URL for a static file with a content hash, e.g. /static/css/main.css?v=3f2a9c1b.

    The hash changes whenever the file changes, so browsers always load the new version
    instead of a stale cached copy.
    """
    file = STATIC_DIR / path
    try:
        mtime = file.stat().st_mtime
    except OSError:
        return f"/static/{path}"
    cached = _static_versions.get(path)
    if cached is None or cached[0] != mtime:
        digest = hashlib.md5(file.read_bytes(), usedforsecurity=False).hexdigest()[:10]
        cached = _static_versions[path] = (mtime, digest)
    return f"/static/{path}?v={cached[1]}"


def _format_date(value: date | None) -> str:
    """date(2026, 11, 3) -> '3 Nov 2026'."""
    return f"{value.day} {value:%b %Y}" if value else ""


templates = Jinja2Templates(
    directory=TEMPLATES_DIR, context_processors=[_user_context, _flash_context]
)
templates.env.filters["date"] = _format_date
templates.env.filters["points"] = format_points
templates.env.globals["static_url"] = static_url
templates.env.globals["can_arbitrate"] = can_arbitrate
templates.env.globals["can_manage_tournaments"] = can_manage_tournaments
templates.env.globals["can_manage_users"] = can_manage_users
templates.env.globals["can_manage_engines"] = can_manage_engines
templates.env.globals["can_scan_results"] = can_scan_results
