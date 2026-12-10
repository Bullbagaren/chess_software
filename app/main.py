from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.api.routes import (
    account,
    admin,
    analysis,
    auth,
    fide_report,
    health,
    pages,
    public,
    scan,
    tournaments,
)
from app.auth_gate import LoginRequiredMiddleware
from app.config import session_secret, settings

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="Chess Software")

# Only the login screen is visible until you log in (runs inside the session middleware,
# which is added after it and therefore runs first)
app.add_middleware(LoginRequiredMiddleware)

# Signed session cookie that remembers who is logged in (14 days)
app.add_middleware(
    SessionMiddleware,
    secret_key=session_secret(),  # random per server unless SECRET_KEY is set
    session_cookie="chess_session",
    max_age=14 * 24 * 3600,
    same_site="lax",
    https_only=settings.secure_cookies,  # SECURE_COOKIES: the browser never sends it over http
)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

app.include_router(health.router)
app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(fide_report.router)
app.include_router(tournaments.router)
app.include_router(analysis.router)
app.include_router(admin.router)
app.include_router(account.router)
app.include_router(scan.router)
app.include_router(public.router)
