from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import Date, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class TournamentFormat(StrEnum):
    ROUND_ROBIN = "round_robin"
    SWISS = "swiss"
    KNOCKOUT = "knockout"
    SCHACKFYRAN = "schackfyran"  # Swedish format, pairing in app/services/pairing/schackfyran.py

    @property
    def label(self) -> str:
        return {
            "round_robin": "Round robin",
            "swiss": "Swiss",
            "knockout": "Knockout",
            "schackfyran": "Schackfyran",
        }[self.value]

    @property
    def is_team_event(self) -> bool:
        """Every player must belong to a team (e.g. a school class in Schackfyran)."""
        return self == TournamentFormat.SCHACKFYRAN

    @property
    def tables_hold_multiple_boards(self) -> bool:
        """Schackfyran: a table (labelled with letters or digits) holds several boards.
        Other formats: a table is a single board and is numbered."""
        return self == TournamentFormat.SCHACKFYRAN

    @property
    def rounds_chosen_by_organizer(self) -> bool:
        """Formats where the organizer types the number of rounds on the create form."""
        return self in (TournamentFormat.SWISS, TournamentFormat.SCHACKFYRAN)


class TournamentStatus(StrEnum):
    UPCOMING = "upcoming"   # created, not started yet
    ONGOING = "ongoing"     # rounds are being played — the only state that can be modified
    FINISHED = "finished"

    @property
    def label(self) -> str:
        return self.value.capitalize()


class Tournament(Base):
    __tablename__ = "tournaments"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    format: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=TournamentStatus.UPCOMING, index=True)
    time_control: Mapped[str | None] = mapped_column(String(30))
    location: Mapped[str | None] = mapped_column(String(100))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    rounds: Mapped[int | None]
    # Schackfyran: boards available at one table (practical limit). A table seats
    # 2 players per board, so this caps how many players a table gets.
    boards_per_table: Mapped[int | None]

    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # Swiss: colour for pairing number 1 in round 1, drawn by lot when round 1 is paired
    initial_colour: Mapped[str | None] = mapped_column(String(1))

    players: Mapped[list["TournamentPlayer"]] = relationship(
        back_populates="tournament",
        cascade="all, delete-orphan",
        order_by="TournamentPlayer.seed",
    )
    # Rounds paired so far (`rounds` above is the planned number of rounds)
    paired_rounds: Mapped[list["Round"]] = relationship(  # noqa: F821
        back_populates="tournament",
        cascade="all, delete-orphan",
        order_by="Round.number",
    )

    @property
    def next_round_number(self) -> int:
        return len(self.paired_rounds) + 1

    @property
    def all_rounds_paired(self) -> bool:
        return self.rounds is not None and len(self.paired_rounds) >= self.rounds

    @property
    def missing_results(self) -> list["Game"]:  # noqa: F821
        return [g for r in self.paired_rounds for g in r.missing_results]

    @property
    def format_label(self) -> str:
        return TournamentFormat(self.format).label

    @property
    def status_label(self) -> str:
        return TournamentStatus(self.status).label

    @property
    def is_team_event(self) -> bool:
        return TournamentFormat(self.format).is_team_event

    @property
    def team_count(self) -> int:
        return len({p.team for p in self.players if p.team})

    @property
    def can_modify(self) -> bool:
        """Only ongoing tournaments can be modified (players withdrawn, renamed, added)."""
        return self.status == TournamentStatus.ONGOING

    @property
    def active_players(self) -> list["TournamentPlayer"]:
        return [p for p in self.players if p.is_active]

    @property
    def can_add_players(self) -> bool:
        """Late entries: Swiss and Schackfyran always; other formats only before round 1
        (a round-robin schedule is fixed once play starts)."""
        fmt = TournamentFormat(self.format)
        if fmt in (TournamentFormat.SWISS, TournamentFormat.SCHACKFYRAN):
            return True
        return not self.paired_rounds

    def __repr__(self) -> str:
        return f"<Tournament {self.id} {self.name!r} ({self.status})>"


class TournamentPlayer(Base):
    __tablename__ = "tournament_players"
    __table_args__ = (UniqueConstraint("tournament_id", "seed"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tournament_id: Mapped[int] = mapped_column(
        ForeignKey("tournaments.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    # Required in team events (Schackfyran: the school class); optional club/team otherwise
    team: Mapped[str | None] = mapped_column(String(100))
    rating: Mapped[int | None]
    seed: Mapped[int]  # 1 = top seed (highest rating)
    # Where the player sits. None = not assigned yet.
    #   Normal tournaments: table is a number ("1", "2", ...), one table = one board,
    #   and board is None.
    #   Schackfyran: table is a label, letters or digits ("A", "B", "12"), and one table holds
    #   several boards, so `board` says which board at that table the player is on.
    # Stored in column "table_label" because TABLE is a reserved word in SQL.
    table: Mapped[str | None] = mapped_column("table_label", String(10))
    board: Mapped[int | None]
    # Schackfyran/Monrad: random number drawn within the table ("lottningsnummer"). It is the
    # position order for round 1, and every later round's order is built from it.
    start_number: Mapped[int | None]
    # Left the tournament early: the number of rounds already paired when they withdrew
    # (0 = before round 1). They keep their games and points but are no longer paired.
    withdrawn_after_round: Mapped[int | None]

    @property
    def is_active(self) -> bool:
        return self.withdrawn_after_round is None

    @property
    def seat(self) -> str:
        """Human-readable seat, e.g. '12' or 'A, board 3'."""
        if not self.table:
            return ""
        return f"{self.table}, board {self.board}" if self.board else self.table
    # Set when the player is also a registered user of this server
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    tournament: Mapped[Tournament] = relationship(back_populates="players")
