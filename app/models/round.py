from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Round(Base):
    __tablename__ = "rounds"
    __table_args__ = (UniqueConstraint("tournament_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tournament_id: Mapped[int] = mapped_column(
        ForeignKey("tournaments.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]  # 1-based
    # The arbiter paired this round although earlier results were missing
    paired_with_missing_results: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    tournament: Mapped["Tournament"] = relationship(back_populates="paired_rounds")  # noqa: F821
    games: Mapped[list["Game"]] = relationship(
        back_populates="round", cascade="all, delete-orphan", order_by="Game.position"
    )

    @property
    def missing_results(self) -> list["Game"]:
        return [g for g in self.games if not g.is_bye and g.result is None]


class Game(Base):
    """One board in a round (or a bye: black_id is None)."""

    __tablename__ = "games"

    id: Mapped[int] = mapped_column(primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("rounds.id", ondelete="CASCADE"), index=True)
    position: Mapped[int]  # display order within the round, as returned by the pairing
    table: Mapped[str | None] = mapped_column("table_label", String(10))  # Schackfyran tables
    board: Mapped[int]  # 0 for a bye
    white_id: Mapped[int] = mapped_column(ForeignKey("tournament_players.id", ondelete="CASCADE"))
    black_id: Mapped[int | None] = mapped_column(
        ForeignKey("tournament_players.id", ondelete="CASCADE")
    )
    result: Mapped[str | None] = mapped_column(String(5))  # "1-0" / "0-1" / "½-½", None = missing

    round: Mapped[Round] = relationship(back_populates="games")
    white: Mapped["TournamentPlayer"] = relationship(foreign_keys=[white_id])  # noqa: F821
    black: Mapped["TournamentPlayer | None"] = relationship(foreign_keys=[black_id])  # noqa: F821

    @property
    def is_bye(self) -> bool:
        return self.black_id is None

    @property
    def seat(self) -> str:
        if self.is_bye:
            return "Bye"
        return f"{self.table} · {self.board}" if self.table else str(self.board)
