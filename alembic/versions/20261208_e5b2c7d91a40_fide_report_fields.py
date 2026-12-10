"""fields for the FIDE rating report (TRF)

Tournament: city, federation, chief arbiter, deputy arbiters.
Player: FIDE ID, federation, sex, title and FIDE rating as written in the report.

Revision ID: e5b2c7d91a40
Revises: c3f1a9e2d4b7
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5b2c7d91a40"
down_revision: str | None = "c3f1a9e2d4b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("tournaments") as batch:
        batch.add_column(sa.Column("city", sa.String(60), nullable=True))
        batch.add_column(sa.Column("federation", sa.String(3), nullable=True))
        batch.add_column(sa.Column("chief_arbiter", sa.String(100), nullable=True))
        batch.add_column(sa.Column("deputy_arbiters", sa.Text(), nullable=True))
    with op.batch_alter_table("tournament_players") as batch:
        batch.add_column(sa.Column("fide_id", sa.String(11), nullable=True))
        batch.add_column(sa.Column("federation", sa.String(3), nullable=True))
        batch.add_column(sa.Column("sex", sa.String(1), nullable=True))
        batch.add_column(sa.Column("title", sa.String(3), nullable=True))
        batch.add_column(sa.Column("fide_rating", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("tournament_players") as batch:
        for column in ("fide_rating", "title", "sex", "federation", "fide_id"):
            batch.drop_column(column)
    with op.batch_alter_table("tournaments") as batch:
        for column in ("deputy_arbiters", "chief_arbiter", "federation", "city"):
            batch.drop_column(column)
