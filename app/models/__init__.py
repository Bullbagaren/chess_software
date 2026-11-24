# Import every model here so Alembic can see all tables
from app.models.engine import Engine
from app.models.round import Game, Round
from app.models.tournament import (
    Tournament,
    TournamentFormat,
    TournamentPlayer,
    TournamentStatus,
    TournamentTable,
)
from app.models.user import Role, User

__all__ = [
    "Engine",
    "Game",
    "Role",
    "Round",
    "Tournament",
    "TournamentFormat",
    "TournamentPlayer",
    "TournamentStatus",
    "TournamentTable",
    "User",
]
