"""table label and board for player seats

Replaces the integer table_number with a text table label (Schackfyran tables are
labelled with letters or digits) plus a board number within the table.

Revision ID: a3d319f0178e
Revises: 1742113ec518
Create Date: 2026-11-19 12:22:11.963945
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'a3d319f0178e'
down_revision: str | None = '1742113ec518'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('tournament_players', schema=None) as batch_op:
        batch_op.add_column(sa.Column('table_label', sa.String(length=10), nullable=True))
        batch_op.add_column(sa.Column('board', sa.Integer(), nullable=True))

    # Keep any existing table numbers: 7 -> "7"
    op.execute(
        "UPDATE tournament_players SET table_label = CAST(table_number AS VARCHAR(10)) "
        "WHERE table_number IS NOT NULL"
    )

    with op.batch_alter_table('tournament_players', schema=None) as batch_op:
        batch_op.drop_column('table_number')


def downgrade() -> None:
    with op.batch_alter_table('tournament_players', schema=None) as batch_op:
        batch_op.add_column(sa.Column('table_number', sa.Integer(), nullable=True))

    # Only numeric labels survive a downgrade; letter labels ("A") and boards are lost
    rows = op.get_bind().execute(
        sa.text("SELECT id, table_label FROM tournament_players WHERE table_label IS NOT NULL")
    )
    for row_id, label in rows.fetchall():
        if label.isdigit():
            op.execute(
                sa.text("UPDATE tournament_players SET table_number = :n WHERE id = :id").bindparams(
                    n=int(label), id=row_id
                )
            )

    with op.batch_alter_table('tournament_players', schema=None) as batch_op:
        batch_op.drop_column('board')
        batch_op.drop_column('table_label')
