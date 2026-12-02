"""Result scanner: functionaries point a webcam or phone camera at the printed QR codes."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DbSession
from app.services import scanning
from app.services.permissions import can_scan_results
from app.templating import templates

router = APIRouter(prefix="/scan", include_in_schema=False)


def _require_scanner(user) -> None:
    if not can_scan_results(user):
        raise HTTPException(
            status_code=403,
            detail="Only functionaries, arbiters and admins can scan results.",
        )


@router.get("", response_class=HTMLResponse)
def scan_page(request: Request, user: CurrentUser) -> HTMLResponse:
    _require_scanner(user)
    return templates.TemplateResponse(request, "scan/scan.html", {"active_page": "scan"})


class ScanIn(BaseModel):
    code: str = Field(max_length=200)
    replace: bool = False


class UndoIn(BaseModel):
    game_id: int
    result: str = Field(max_length=10)  # what the scan saved
    previous: str | None = Field(default=None, max_length=10)  # what to put back


def _error(message: str, status_code: int = 422) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status_code)


@router.post("")
def scan_code(body: ScanIn, db: DbSession, user: CurrentUser) -> JSONResponse:
    if not can_scan_results(user):
        return _error("Your account can't enter results.", 403)
    try:
        outcome = scanning.record(db, body.code, replace=body.replace)
    except scanning.ScanError as exc:
        return _error(str(exc))
    return JSONResponse(outcome.as_json())


@router.post("/undo")
def undo_scan(body: UndoIn, db: DbSession, user: CurrentUser) -> JSONResponse:
    if not can_scan_results(user):
        return _error("Your account can't enter results.", 403)
    try:
        change = scanning.undo(db, body.game_id, body.result, body.previous)
    except scanning.ScanError as exc:
        return _error(str(exc), 409)
    return JSONResponse({"status": "undone", "tournament_change": change})
