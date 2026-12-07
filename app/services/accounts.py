"""Account settings (for everyone) and user management (admins)."""

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import Engine, Role, Tournament, TournamentPlayer, User
from app.security import hash_password, verify_password
from app.services import platforms
from app.services.auth import (
    EMAIL_RE,
    MIN_PASSWORD_LENGTH,
    RegistrationError,
    create_user,
)


class AccountError(Exception):
    """Validation failed. `errors` maps form field name -> message."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(errors.values()))
        self.errors = errors


# ---------------------------------------------------------------------------
# My account
# ---------------------------------------------------------------------------

def update_profile(
    db: Session,
    user: User,
    *,
    full_name: str,
    email: str,
    fide_id: str = "",
    lichess_username: str = "",
    chesscom_username: str = "",
) -> list[str]:
    """Save the account details. Returns notes to show (e.g. a platform couldn't be
    reached to check a username). Raises AccountError with per-field messages."""
    full_name, email = full_name.strip(), email.strip().lower()
    fide_id = fide_id.strip()
    errors: dict[str, str] = {}
    if len(full_name) > 100:
        errors["full_name"] = "At most 100 characters."
    if not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address."
    elif db.scalar(select(User.id).where(User.email == email, User.id != user.id)):
        errors["email"] = "Another account already uses this email."
    if fide_id and not fide_id.isdigit():
        errors["fide_id"] = "A FIDE or SSF ID contains digits only."
    # Lichess / Chess.com: a name, @name or profile link; checked and looked up
    linked = platforms.resolve(
        db,
        {"lichess_username": lichess_username, "chesscom_username": chesscom_username},
        current=user,
    )
    errors.update(linked.errors)
    if errors:
        raise AccountError(errors)
    user.full_name = full_name or None
    user.email = email
    user.fide_id = fide_id or None
    user.lichess_username = linked.values["lichess_username"]
    user.chesscom_username = linked.values["chesscom_username"]
    db.commit()
    return linked.notes


def _check_new_password(new: str, confirm: str) -> dict[str, str]:
    if len(new) < MIN_PASSWORD_LENGTH:
        return {"new_password": f"Use at least {MIN_PASSWORD_LENGTH} characters."}
    if new != confirm:
        return {"confirm_password": "The passwords don't match."}
    return {}


def change_password(db: Session, user: User, *, current: str, new: str, confirm: str) -> None:
    if not verify_password(user.password_hash, current):
        raise AccountError({"current_password": "That isn't your current password."})
    if errors := _check_new_password(new, confirm):
        raise AccountError(errors)
    user.password_hash = hash_password(new)
    user.must_change_password = False
    db.commit()


def choose_first_password(db: Session, user: User, *, new: str, confirm: str) -> None:
    """After logging in with a password an admin set: the user picks their own."""
    if errors := _check_new_password(new, confirm):
        raise AccountError(errors)
    if verify_password(user.password_hash, new):
        raise AccountError(
            {"new_password": "Choose a different password from the one you were given."}
        )
    user.password_hash = hash_password(new)
    user.must_change_password = False
    db.commit()


# ---------------------------------------------------------------------------
# User management (admins)
# ---------------------------------------------------------------------------

def list_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).order_by(func.lower(User.username))))


def _admin_count(db: Session) -> int:
    return db.scalar(
        select(func.count()).select_from(User).where(User.role == Role.ADMIN, User.is_active)
    ) or 0


def admin_create_user(
    db: Session, *, username: str, email: str, password: str, role: str
) -> User:
    try:
        role_value = Role(role)
    except ValueError as exc:
        raise AccountError({"role": "Choose a role."}) from exc
    try:
        user = create_user(
            db, username=username, email=email, password=password, role=role_value
        )
    except RegistrationError as exc:
        raise AccountError(exc.errors) from exc
    user.must_change_password = True  # the admin chose it: the user picks their own
    db.commit()
    return user


def set_role(db: Session, actor: User, target: User, role: str) -> None:
    try:
        new_role = Role(role)
    except ValueError as exc:
        raise AccountError({"role": "Choose a role."}) from exc
    if target.id == actor.id and new_role != Role.ADMIN:
        raise AccountError({"role": "You can't remove your own admin role."})
    if target.role == Role.ADMIN and new_role != Role.ADMIN and _admin_count(db) <= 1:
        raise AccountError({"role": "There must always be at least one admin."})
    target.role = new_role
    db.commit()


def reset_password(db: Session, target: User, *, new: str, confirm: str) -> None:
    """An admin sets a new password; the user must choose their own at the next login."""
    if errors := _check_new_password(new, confirm):
        raise AccountError(errors)
    target.password_hash = hash_password(new)
    target.must_change_password = True
    db.commit()


def delete_user(db: Session, actor: User, target: User) -> None:
    """Remove an account. What it created (tournaments, engines) stays; links to it are cleared."""
    if target.id == actor.id:
        raise AccountError({"delete": "You can't remove your own account."})
    if target.role == Role.ADMIN and _admin_count(db) <= 1:
        raise AccountError({"delete": "There must always be at least one admin."})
    # Clear references explicitly (SQLite doesn't enforce ON DELETE SET NULL by default)
    db.execute(update(Tournament).where(Tournament.created_by_id == target.id)
               .values(created_by_id=None))
    db.execute(update(TournamentPlayer).where(TournamentPlayer.user_id == target.id)
               .values(user_id=None))
    db.execute(update(Engine).where(Engine.uploaded_by_id == target.id)
               .values(uploaded_by_id=None))
    db.delete(target)
    db.commit()
