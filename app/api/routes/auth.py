"""Account pages: registration, login and logout."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.database import SessionLocal, get_db
from app.models import User
from app.services import auth as auth_service
from app.services.login_limit import limiter
from app.templating import templates

router = APIRouter(include_in_schema=False)

DbSession = Annotated[Session, Depends(get_db)]


def _log_in(request: Request, user: User) -> None:
    # Start a fresh session so an old session cookie can't be reused (session fixation)
    request.session.clear()
    request.session["user_id"] = user.id


def _safe_next(url: str | None) -> str:
    """Only allow redirects to pages on this site."""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return "/"


# ---------- Registration ----------

def _render_register(request: Request, status_code: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "auth/register.html",
        {"active_page": "register", "values": {}, "errors": {}, **context},
        status_code=status_code,
    )


@router.get("/register", response_class=HTMLResponse)
def register_form(request: Request, db: DbSession) -> HTMLResponse:
    return _render_register(request, registration_open=auth_service.registration_open(db))


@router.post("/register", response_class=HTMLResponse)
def register(
    request: Request,
    db: DbSession,
    username: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    password_confirm: Annotated[str, Form()] = "",
    fide_id: Annotated[str, Form()] = "",
    lichess_username: Annotated[str, Form()] = "",
    chesscom_username: Annotated[str, Form()] = "",
) -> HTMLResponse:
    if not auth_service.registration_open(db):
        return _render_register(request, status_code=403, registration_open=False)

    # Values to put back in the form if something is wrong (never the password)
    values = {
        "username": username,
        "email": email,
        "fide_id": fide_id,
        "lichess_username": lichess_username,
        "chesscom_username": chesscom_username,
    }
    try:
        user = auth_service.create_user(
            db,
            username=username,
            email=email,
            password=password,
            password_confirm=password_confirm,
            fide_id=fide_id,
            lichess_username=lichess_username,
            chesscom_username=chesscom_username,
        )
    except auth_service.RegistrationError as exc:
        return _render_register(
            request, status_code=422, registration_open=True, values=values, errors=exc.errors
        )

    _log_in(request, user)
    return _render_register(request, registration_open=True, created_user=user)


# ---------- Login / logout ----------

def _setup_needed() -> bool:
    """A brand-new server without an admin: offer to set up the first admin account."""
    with SessionLocal() as db:
        return auth_service.registration_open(db)


def _render_login(request: Request, status_code: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "auth/login.html",
        {
            "active_page": "login", "login_value": "", "error": None, "next": "/",
            "setup_needed": _setup_needed(), **context,
        },
        status_code=status_code,
    )


@router.get("/login", response_class=HTMLResponse, response_model=None)
def login_form(request: Request, next: str = "/") -> HTMLResponse | RedirectResponse:
    if request.session.get("user_id"):
        return RedirectResponse(_safe_next(next), status_code=303)
    return _render_login(request, next=_safe_next(next))


@router.post("/login", response_class=HTMLResponse, response_model=None)
def login(
    request: Request,
    db: DbSession,
    login: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "/",
) -> HTMLResponse | RedirectResponse:
    account = auth_service.login_key(db, login)
    address = request.client.host if request.client else "unknown"
    blocked = limiter.check(account, address)
    if blocked:
        # The password isn't even checked, so guessing gains nothing while locked
        response = _render_login(
            request,
            status_code=429,
            login_value=login,
            next=_safe_next(next),
            error=f"Too many failed logins. Try again in {blocked.minutes} minute"
                  f"{'s' if blocked.minutes != 1 else ''}.",
        )
        response.headers["Retry-After"] = str(blocked.retry_after)
        return response

    user = auth_service.authenticate(db, login, password)
    if user is None:
        limiter.failed(account, address)
        return _render_login(
            request,
            status_code=401,
            login_value=login,
            next=_safe_next(next),
            error="Incorrect username/email or password.",
        )
    limiter.succeeded(account, address)
    _log_in(request, user)
    if user.must_change_password:  # password set by an admin: choose your own first
        return RedirectResponse("/account/new-password", status_code=303)
    return RedirectResponse(_safe_next(next), status_code=303)


@router.post("/logout")
def logout(request: Request) -> RedirectResponse:
    request.session.clear()
    return RedirectResponse("/", status_code=303)
