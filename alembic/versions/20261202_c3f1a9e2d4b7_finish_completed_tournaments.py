"""finish tournaments whose last round is already complete

Tournaments now finish automatically when every result of their last round is in. This
catches up the ones that were already complete before that rule existed.

Revision ID: c3f1a9e2d4b7
Revises: 7b9a15242d02
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c3f1a9e2d4b7"
down_revision: str | None = "7b9a15242d02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE tournaments SET status = 'finished'
            WHERE status = 'ongoing'
              AND rounds IS NOT NULL
              AND EXISTS (
                  SELECT 1 FROM rounds r
                  WHERE r.tournament_id = tournaments.id AND r.number = tournaments.rounds
              )
              AND NOT EXISTS (
                  SELECT 1 FROM games g JOIN rounds r ON g.round_id = r.id
                  WHERE r.tournament_id = tournaments.id AND r.number = tournaments.rounds
                    AND g.black_id IS NOT NULL AND g.result IS NULL
              )
            """
        )
    )


def downgrade() -> None:
    # Data-only catch-up: nothing to undo (the app reopens a tournament by itself when a
    # result of its last round is removed).
    pass
