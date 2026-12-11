"""Admin pages. Only users with the admin role get in."""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse

from app.api.deps import CurrentUser, DbSession
from app.config import settings
from app.models import Engine, Role, User
from app.services import accounts, engines
from app.services.permissions import ROLE_DESCRIPTIONS, can_manage_engines, can_manage_users
from app.templating import templates

router = APIRouter(prefix="/admin", include_in_schema=False)


def _require_admin(request: Request, user) -> RedirectResponse | None:
    if user is None:
        return RedirectResponse(f"/login?next={quote(request.url.path)}", status_code=303)
    if not can_manage_engines(user):
        raise HTTPException(status_code=403, detail="Admins only.")
    return None


def _render_engines(request: Request, db, status_code: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "admin/engines.html",
        {
            "active_page": "admin",
            "engines": engines.list_engines(db),
            "max_mb": settings.engine_max_upload_mb,
            "uploads_allowed": settings.engine_uploads,
            "error": None,
            "name_value": "",
            **context,
        },
        status_code=status_code,
    )


@router.get("", response_model=None)
def admin_home(request: Request, user: CurrentUser) -> RedirectResponse:
    if redirect := _require_admin(request, user):
        return redirect
    return RedirectResponse("/admin/users", status_code=303)


@router.get("/engines", response_class=HTMLResponse, response_model=None)
def engine_list(
    request: Request, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    if redirect := _require_admin(request, user):
        return redirect
    return _render_engines(request, db)


@router.post("/engines", response_class=HTMLResponse, response_model=None)
async def upload_engine(
    request: Request, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    if redirect := _require_admin(request, user):
        return redirect
    if not settings.engine_uploads:
        # Refused before the file is even read
        return await run_in_threadpool(
            lambda: _render_engines(
                request, db, status_code=403,
                error="Engine uploads are turned off on this server.",
            )
        )
    form = await request.form(max_part_size=settings.engine_max_upload_mb * 1024 * 1024)
    upload = form.get("file")
    name = str(form.get("name", ""))
    data = await upload.read() if upload is not None and hasattr(upload, "read") else b""
    filename = getattr(upload, "filename", "") or "engine"
    try:
        engine = await run_in_threadpool(
            lambda: engines.add_engine(
                db, name=name, filename=filename, data=data, uploaded_by=user
            )
        )
    except engines.EngineError as exc:
        message = str(exc)
        return await run_in_threadpool(
            lambda: _render_engines(request, db, status_code=422, error=message, name_value=name)
        )
    request.session["flash"] = {
        "kind": "success",
        "text": f"{engine.name} is installed"
        + (f" (reports itself as {engine.uci_name})" if engine.uci_name else "")
        + ". Players can now choose it on the Analysis page.",
    }
    return RedirectResponse("/admin/engines", status_code=303)


@router.post("/engines/{engine_id}/delete", response_model=None)
def delete_engine(
    request: Request, engine_id: int, db: DbSession, user: CurrentUser
) -> RedirectResponse:
    if redirect := _require_admin(request, user):
        return redirect
    engine = db.get(Engine, engine_id)
    if engine is None:
        raise HTTPException(status_code=404, detail="Engine not found")
    name = engine.name
    engines.delete_engine(db, engine)
    request.session["flash"] = {"kind": "success", "text": f"{name} has been removed."}
    return RedirectResponse("/admin/engines", status_code=303)


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

def _require_user_admin(request: Request, user) -> RedirectResponse | None:
    if user is None:
        return RedirectResponse(f"/login?next={quote(request.url.path)}", status_code=303)
    if not can_manage_users(user):
        raise HTTPException(status_code=403, detail="Admins only.")
    return None


def _render_users(request: Request, db, status_code: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "admin/users.html",
        {
            "active_page": "admin",
            "users": accounts.list_users(db),
            "roles": [Role.ADMIN, Role.ARBITER, Role.FUNCTIONARY, Role.PLAYER],
            "role_descriptions": ROLE_DESCRIPTIONS,
            "errors": {},
            "values": {"role": Role.PLAYER.value},
            "row_errors": {},
            **context,
        },
        status_code=status_code,
    )


def _flash(request: Request, text: str, kind: str = "success") -> None:
    request.session["flash"] = {"kind": kind, "text": text}


@router.get("/users", response_class=HTMLResponse, response_model=None)
def user_list(
    request: Request, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    if redirect := _require_user_admin(request, user):
        return redirect
    return _render_users(request, db)


@router.post("/users", response_class=HTMLResponse, response_model=None)
def create_user(
    request: Request,
    db: DbSession,
    user: CurrentUser,
    username: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    role: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    if redirect := _require_user_admin(request, user):
        return redirect
    try:
        created = accounts.admin_create_user(
            db, username=username, email=email, password=password, role=role
        )
    except accounts.AccountError as exc:
        db.rollback()
        values = {"username": username, "email": email, "role": role}
        return _render_users(request, db, status_code=422, errors=exc.errors, values=values)
    _flash(request, f"Account {created.username} ({created.role}) has been created.")
    return RedirectResponse("/admin/users", status_code=303)


def _target(db, user_id: int) -> User:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    return target


def _row_error(request, db, target: User, exc: accounts.AccountError) -> HTMLResponse:
    db.rollback()
    message = " ".join(exc.errors.values())
    return _render_users(request, db, status_code=422, row_errors={target.id: message})


@router.post("/users/{user_id}/role", response_class=HTMLResponse, response_model=None)
def change_role(
    request: Request, user_id: int, db: DbSession, user: CurrentUser,
    role: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    if redirect := _require_user_admin(request, user):
        return redirect
    target = _target(db, user_id)
    try:
        accounts.set_role(db, user, target, role)
    except accounts.AccountError as exc:
        return _row_error(request, db, target, exc)
    article = "an" if target.role == Role.ADMIN else "a"
    _flash(request, f"{target.username} is now {article} {target.role}.")
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/users/{user_id}/password", response_class=HTMLResponse, response_model=None)
def set_password(
    request: Request, user_id: int, db: DbSession, user: CurrentUser,
    new_password: Annotated[str, Form()] = "",
    confirm_password: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    if redirect := _require_user_admin(request, user):
        return redirect
    target = _target(db, user_id)
    try:
        accounts.reset_password(db, target, new=new_password, confirm=confirm_password)
    except accounts.AccountError as exc:
        return _row_error(request, db, target, exc)
    _flash(request, f"New password set for {target.username}.")
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/users/{user_id}/delete", response_class=HTMLResponse, response_model=None)
def remove_user(
    request: Request, user_id: int, db: DbSession, user: CurrentUser
) -> HTMLResponse | RedirectResponse:
    if redirect := _require_user_admin(request, user):
        return redirect
    target = _target(db, user_id)
    name = target.username
    try:
        accounts.delete_user(db, user, target)
    except accounts.AccountError as exc:
        return _row_error(request, db, target, exc)
    _flash(request, f"The account {name} has been removed.")
    return RedirectResponse("/admin/users", status_code=303)
