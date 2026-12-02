"""Login gate: nothing but the login screen is visible until you log in.

Runs on every request (inside the session middleware):
  * not logged in -> pages redirect to /login, background requests get 401
  * logged in but must change the admin-set password -> only the change-password page
    (and Log out) work until a new password is chosen
"""

from urllib.parse import quote

from fastapi.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.database import SessionLocal
from app.models import User

PUBLIC_PATHS = {"/login", "/logout", "/health", "/register"}  # /register: first admin only
PUBLIC_PREFIXES = ("/static/", "/public/")  # /public/: tournament pages for spectators
PASSWORD_CHANGE_PATH = "/account/new-password"


def _user_state(user_id: int) -> tuple[bool, bool] | None:
    """(is_active, must_change_password), or None if the user doesn't exist."""
    with SessionLocal() as db:
        user = db.get(User, user_id)
        return (user.is_active, user.must_change_password) if user else None


def _wants_json(scope: Scope) -> bool:
    headers = dict(scope.get("headers") or [])
    content_type = headers.get(b"content-type", b"").decode()
    accept = headers.get(b"accept", b"").decode()
    return content_type.startswith("application/json") or (
        "application/json" in accept and "text/html" not in accept
    )


def _target(scope: Scope) -> str:
    path = scope.get("path", "/")
    query = scope.get("query_string", b"").decode()
    return path + (f"?{query}" if query else "")


class LoginRequiredMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "/")
        if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
            await self.app(scope, receive, send)
            return

        session = scope.get("session") or {}
        user_id = session.get("user_id")
        state = await run_in_threadpool(_user_state, user_id) if user_id else None

        if state is None or not state[0]:  # not logged in (or account gone / disabled)
            session.clear()
            if _wants_json(scope):
                response = JSONResponse({"error": "Log in first."}, status_code=401)
            else:
                next_url = _target(scope) if scope.get("method") == "GET" else "/"
                location = "/login" if next_url == "/" else f"/login?next={quote(next_url)}"
                response = RedirectResponse(location, status_code=303)
            await response(scope, receive, send)
            return

        if state[1] and path != PASSWORD_CHANGE_PATH:  # must choose their own password first
            if _wants_json(scope):
                response = JSONResponse(
                    {"error": "Choose a new password first."}, status_code=403
                )
            else:
                response = RedirectResponse(PASSWORD_CHANGE_PATH, status_code=303)
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
