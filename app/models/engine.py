from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Engine(Base):
    """A UCI chess engine uploaded by an admin (not shipped with the app).

    The program lives in the data volume: <data_dir>/engines/<id>/<filename>.
    """

    __tablename__ = "engines"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))  # shown to players, e.g. "Stockfish 17"
    uci_name: Mapped[str] = mapped_column(String(200), default="")  # what the engine reports
    uci_author: Mapped[str] = mapped_column(String(200), default="")
    path: Mapped[str] = mapped_column(String(500))  # relative to the engines directory
    size_bytes: Mapped[int] = mapped_column(default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    uploaded_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:
        return f"<Engine {self.id} {self.name!r}>"
