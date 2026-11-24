from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.api.routes import account, admin, analysis, auth, health, pages, tournaments
from app.config import settings

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="Chess Software")

# Signed session cookie that remembers who is logged in (14 days)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="chess_session",
    max_age=14 * 24 * 3600,
    same_site="lax",
)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

app.include_router(health.router)
app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(tournaments.router)
app.include_router(analysis.router)
app.include_router(admin.router)
app.include_router(account.router)
