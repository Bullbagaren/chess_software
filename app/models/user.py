from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Role(StrEnum):
    ADMIN = "admin"        # server settings, user management
    ARBITER = "arbiter"    # create and run tournaments
    FUNCTIONARY = "functionary"  # scans results from the printed pairing slips
    PLAYER = "player"      # own games, analysis and stats


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    # Optional; shown instead of the username where the name appears
    full_name: Mapped[str | None] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default=Role.PLAYER)
    is_active: Mapped[bool] = mapped_column(default=True)
    # Set when an admin chose the password (new account or reset): the user must pick
    # their own password right after logging in
    must_change_password: Mapped[bool] = mapped_column(default=False)

    # Linked chess accounts (all optional)
    fide_id: Mapped[str | None] = mapped_column(String(20))
    lichess_username: Mapped[str | None] = mapped_column(String(50))
    chesscom_username: Mapped[str | None] = mapped_column(String(50))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"<User {self.id} {self.username!r} ({self.role})>"
