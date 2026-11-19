# Import every model here so Alembic can see all tables
from app.models.user import Role, User

__all__ = ["Role", "User"]
