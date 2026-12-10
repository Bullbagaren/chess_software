"""Account creation and validation."""

import re

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Role, User
from app.security import hash_password, verify_password
from app.services import platforms

USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{3,30}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 8


class RegistrationError(Exception):
    """Validation failed. `errors` maps form field name -> message."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


# Checked when the username doesn't exist, so a failed login takes the same time either way
# (otherwise response time would reveal which usernames exist)
_DUMMY_HASH = hash_password("not-a-real-password")


def find_user(db: Session, login: str) -> User | None:
    """The account a username or email belongs to."""
    login = login.strip().lower()
    return db.scalar(
        select(User).where((func.lower(User.username) == login) | (User.email == login))
    )


def login_key(db: Session, login: str) -> str:
    """Names one account however it is typed (username, email, other capitals), so failed
    logins are counted together; an unknown name is counted as typed."""
    user = find_user(db, login)
    return f"user:{user.id}" if user else f"name:{login.strip().lower()[:200]}"


def authenticate(db: Session, login: str, password: str) -> User | None:
    """Return the user if `login` (username or email) and password match an active account."""
    user = find_user(db, login)
    if user is None:
        verify_password(_DUMMY_HASH, password)
        return None
    if not verify_password(user.password_hash, password) or not user.is_active:
        return None
    return user


def user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


def admin_exists(db: Session) -> bool:
    return db.scalar(select(User.id).where(User.role == Role.ADMIN).limit(1)) is not None


def registration_open(db: Session) -> bool:
    """There is no public sign-up: admins create accounts. The only exception is a brand-new
    server without any admin, where the first admin account is set up on the website
    (unless FIRST_RUN_SETUP is off: then only scripts/create_user.py makes it)."""
    return settings.first_run_setup and not admin_exists(db)


def _validate(
    db: Session,
    *,
    username: str,
    email: str,
    password: str,
    password_confirm: str | None,
    fide_id: str | None,
) -> dict[str, str]:
    errors: dict[str, str] = {}

    if not USERNAME_RE.match(username):
        errors["username"] = "3–30 characters: letters, numbers, - and _ only."
    elif db.scalar(select(User.id).where(func.lower(User.username) == username.lower())):
        errors["username"] = "This username is already taken."

    if not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address."
    elif db.scalar(select(User.id).where(User.email == email)):
        errors["email"] = "An account with this email already exists."

    if len(password) < MIN_PASSWORD_LENGTH:
        errors["password"] = f"Use at least {MIN_PASSWORD_LENGTH} characters."
    elif password_confirm is not None and password != password_confirm:
        errors["password_confirm"] = "Passwords don't match."

    if fide_id and not fide_id.isdigit():
        errors["fide_id"] = "A FIDE or SSF ID contains digits only."
    return errors


def create_user(
    db: Session,
    *,
    username: str,
    email: str,
    password: str,
    password_confirm: str | None = None,
    role: Role | None = None,
    fide_id: str | None = None,
    lichess_username: str | None = None,
    chesscom_username: str | None = None,
) -> User:
    """Validate and create an account.

    If `role` is not given, the account becomes admin when no admin exists yet, otherwise player.
    Raises RegistrationError with per-field messages.
    """
    username = username.strip()
    email = email.strip().lower()
    fide_id = (fide_id or "").strip() or None

    errors = _validate(
        db,
        username=username,
        email=email,
        password=password,
        password_confirm=password_confirm,
        fide_id=fide_id,
    )
    # Lichess / Chess.com: a name, @name or profile link; checked and looked up
    linked = platforms.resolve(
        db, {"lichess_username": lichess_username, "chesscom_username": chesscom_username}
    )
    errors.update(linked.errors)
    if errors:
        raise RegistrationError(errors)

    if role is None:
        role = Role.PLAYER if admin_exists(db) else Role.ADMIN

    user = User(
        username=username,
        email=email,
        password_hash=hash_password(password),
        role=role,
        fide_id=fide_id,
        lichess_username=linked.values["lichess_username"],
        chesscom_username=linked.values["chesscom_username"],
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:  # two sign-ups with the same name at the same moment
        db.rollback()
        raise RegistrationError({"username": "This username or email is already taken."}) from exc
    db.refresh(user)
    return user
