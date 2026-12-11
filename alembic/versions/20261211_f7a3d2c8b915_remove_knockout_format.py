"""remove the knockout format

Knockout was never pairable (no rounds can exist), so knockout tournaments become Swiss,
the default format; their players and settings are kept.

Revision ID: f7a3d2c8b915
Revises: e5b2c7d91a40
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f7a3d2c8b915"
down_revision: str | None = "e5b2c7d91a40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE tournaments SET format = 'swiss' WHERE format = 'knockout'")


def downgrade() -> None:
    pass  # which tournaments were knockout isn't known any more
