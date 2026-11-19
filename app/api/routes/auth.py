"""Account pages: registration (login comes next)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.api.routes.pages import templates
from app.database import get_db
from app.services import auth as auth_service

router = APIRouter(include_in_schema=False)

DbSession = Annotated[Session, Depends(get_db)]


def _render(request: Request, status_code: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "auth/register.html",
        {"active_page": "register", "values": {}, "errors": {}, **context},
        status_code=status_code,
    )


@router.get("/register", response_class=HTMLResponse)
def register_form(request: Request, db: DbSession) -> HTMLResponse:
    return _render(request, registration_open=auth_service.registration_open(db))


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
        return _render(request, status_code=403, registration_open=False)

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
        return _render(request, status_code=422, registration_open=True, values=values, errors=exc.errors)

    return _render(request, registration_open=True, created_user=user)
