"""My account: name, email, linked chess accounts, password. (No profile pictures.)"""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.api.deps import CurrentUser, DbSession
from app.services import accounts
from app.services.permissions import ROLE_DESCRIPTIONS
from app.templating import templates

router = APIRouter(prefix="/account", include_in_schema=False)


def _render(request: Request, user, status_code: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "account/account.html",
        {
            "active_page": "account",
            "user": user,
            "role_description": ROLE_DESCRIPTIONS.get(user.role, ""),
            "errors": {},
            "values": {},
            **context,
        },
        status_code=status_code,
    )


def _login(request: Request) -> RedirectResponse:
    return RedirectResponse(f"/login?next={quote(request.url.path)}", status_code=303)


@router.get("", response_class=HTMLResponse, response_model=None)
def account_page(request: Request, user: CurrentUser) -> HTMLResponse | RedirectResponse:
    if user is None:
        return _login(request)
    return _render(request, user)


@router.get("/new-password", response_class=HTMLResponse, response_model=None)
def new_password_form(request: Request, user: CurrentUser) -> HTMLResponse | RedirectResponse:
    """First login with an admin-set password: choose your own."""
    if user is None:
        return _login(request)
    if not user.must_change_password:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(
        request, "account/new_password.html", {"active_page": "account", "errors": {}}
    )


@router.post("/new-password", response_class=HTMLResponse, response_model=None)
def save_new_password(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    new_password: Annotated[str, Form()] = "",
    confirm_password: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    if user is None:
        return _login(request)
    try:
        accounts.choose_first_password(db, user, new=new_password, confirm=confirm_password)
    except accounts.AccountError as exc:
        return templates.TemplateResponse(
            request, "account/new_password.html",
            {"active_page": "account", "errors": exc.errors}, status_code=422,
        )
    request.session["flash"] = {"kind": "success", "text": "Your new password is saved. Welcome!"}
    return RedirectResponse("/", status_code=303)


@router.post("/profile", response_class=HTMLResponse, response_model=None)
def save_profile(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    full_name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    fide_id: Annotated[str, Form()] = "",
    lichess_username: Annotated[str, Form()] = "",
    chesscom_username: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    if user is None:
        return _login(request)
    values = {
        "full_name": full_name, "email": email, "fide_id": fide_id,
        "lichess_username": lichess_username, "chesscom_username": chesscom_username,
    }
    try:
        notes = accounts.update_profile(db, user, **values)
    except accounts.AccountError as exc:
        db.rollback()
        return _render(request, user, status_code=422, errors=exc.errors, values=values)
    request.session["flash"] = {
        "kind": "info" if notes else "success",
        "text": " ".join(["Your details have been saved.", *notes]),
    }
    return RedirectResponse("/account", status_code=303)


@router.post("/password", response_class=HTMLResponse, response_model=None)
def save_password(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    current_password: Annotated[str, Form()] = "",
    new_password: Annotated[str, Form()] = "",
    confirm_password: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    if user is None:
        return _login(request)
    try:
        accounts.change_password(
            db, user, current=current_password, new=new_password, confirm=confirm_password
        )
    except accounts.AccountError as exc:
        return _render(request, user, status_code=422, errors=exc.errors)
    request.session["flash"] = {"kind": "success", "text": "Your password has been changed."}
    return RedirectResponse("/account", status_code=303)
