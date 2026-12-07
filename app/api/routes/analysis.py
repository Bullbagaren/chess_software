"""Analysis page: a board (empty start position or a loaded PGN) and engine analysis."""

import json

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DbSession
from app.models import Engine, Role
from app.services import analysis, engines
from app.templating import templates

router = APIRouter(prefix="/analysis", include_in_schema=False)


def _render(
    request: Request, db, user, status_code: int = 200, **context
) -> HTMLResponse:
    game = context.pop("game", None)
    return templates.TemplateResponse(
        request,
        "analysis/board.html",
        {
            "active_page": "analysis",
            "game": game or analysis.empty_game(),
            "has_game": game is not None,
            "error": None,
            "pgn": "",
            "pieces": analysis.piece_svgs(),
            "engines": engines.list_engines(db),
            "can_use_engine": user is not None,
            "is_admin": bool(user and user.role == Role.ADMIN),
            **context,
        },
        status_code=status_code,
    )


@router.get("", response_class=HTMLResponse)
def analysis_page(
    request: Request, db: DbSession, user: CurrentUser, example: bool = False
) -> HTMLResponse:
    if example:
        return _render(request, db, user, game=analysis.parse_pgn(analysis.EXAMPLE_PGN),
                       pgn=analysis.EXAMPLE_PGN)
    return _render(request, db, user)


@router.post("", response_class=HTMLResponse)
async def load_game(request: Request, db: DbSession, user: CurrentUser) -> HTMLResponse:
    form = await request.form()
    pgn = str(form.get("pgn", ""))
    try:
        game = analysis.parse_pgn(pgn)
    except analysis.PgnError as exc:
        message = str(exc)
        return await run_in_threadpool(
            lambda: _render(request, db, user, status_code=422, error=message, pgn=pgn)
        )
    return await run_in_threadpool(lambda: _render(request, db, user, game=game, pgn=pgn))


class PositionRequest(BaseModel):
    fen: str = Field(max_length=100)


class MoveRequest(BaseModel):
    fen: str = Field(max_length=100)
    uci: str = Field(max_length=5)


@router.post("/legal")
def legal_moves(body: PositionRequest) -> JSONResponse:
    """Legal destinations for every piece, so the board can show where a piece may go."""
    try:
        return JSONResponse({"dests": analysis.legal_destinations(body.fen)})
    except analysis.PgnError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)


@router.post("/move")
def make_move(body: MoveRequest) -> JSONResponse:
    """Play a move dragged on the board; returns the new position (checked by python-chess)."""
    try:
        return JSONResponse(analysis.play_move(body.fen, body.uci))
    except analysis.PgnError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)


class EngineRequest(BaseModel):
    engine_id: int
    fen: str = Field(max_length=100)
    seconds: float = 1.0
    lines: int = 1


@router.post("/engine")
async def run_engine(body: EngineRequest, db: DbSession, user: CurrentUser) -> JSONResponse:
    """Analyse one position with an uploaded engine (logged-in users only)."""
    if user is None:
        return JSONResponse({"error": "Log in to use an engine."}, status_code=401)
    engine = await run_in_threadpool(db.get, Engine, body.engine_id)
    if engine is None:
        return JSONResponse({"error": "That engine is no longer available."}, status_code=404)
    try:
        lines = await engines.analyse(engine, body.fen, body.seconds, body.lines)
    except engines.EngineError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    return JSONResponse(
        {
            "engine": engine.name,
            "lines": [line.__dict__ for line in lines],
        }
    )


def _event(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


@router.get("/engine/stream", response_model=None)
async def stream_engine(
    db: DbSession, user: CurrentUser,
    engine_id: int, fen: str = Query(max_length=100), seconds: float = 30.0, lines: int = 1,
) -> StreamingResponse | JSONResponse:
    """Live analysis (server-sent events): the engine's lines several times a second while
    it thinks, until the time is up. Closing the connection (another position was
    chosen) stops the engine."""
    if user is None:
        return JSONResponse({"error": "Log in to use an engine."}, status_code=401)
    engine = await run_in_threadpool(db.get, Engine, engine_id)
    if engine is None:
        return JSONResponse({"error": "That engine is no longer available."}, status_code=404)
    name = engine.name

    async def events():
        try:
            async for current, done in engines.analyse_stream(engine, fen, seconds, lines):
                yield _event({"engine": name, "lines": [line.__dict__ for line in current],
                              "done": done})
        except engines.EngineError as exc:
            yield _event({"error": str(exc), "done": True})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        # No caching, and no buffering in a proxy: every update should arrive at once
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
