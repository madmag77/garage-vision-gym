"""Imported history (Hevy import spec, 2026-12-10, §4): where a session came from (`source`: 'spotter' for every
session core ran, 'hevy' for an imported workout) and its title as the other app named it; 'import' as a set's
weight source; and body measurements (weight, fat) by date.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

OLD_SOURCES = "weight_source IN ('auto', 'voice', 'watch', 'dashboard', 'edit')"
NEW_SOURCES = "weight_source IN ('auto', 'voice', 'watch', 'dashboard', 'edit', 'import')"


def upgrade() -> None:
    op.add_column("sessions", sa.Column("source", sa.Text(), server_default=sa.text("'spotter'"), nullable=False))
    op.add_column("sessions", sa.Column("title", sa.Text(), nullable=True))
    op.create_check_constraint("sessions_source", "sessions", "source IN ('spotter', 'hevy')")
    op.drop_constraint("sets_weight_source", "sets", type_="check")
    op.create_check_constraint("sets_weight_source", "sets", NEW_SOURCES)
    op.create_table(
        "body_measurements",
        sa.Column("measured_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("weight_kg", postgresql.DOUBLE_PRECISION(), nullable=True),
        sa.Column("fat_percent", postgresql.DOUBLE_PRECISION(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    """Lossy: imported sessions, their sets and the body measurements go (re-run the import after upgrading)."""
    op.drop_table("body_measurements")
    op.execute("DELETE FROM sessions WHERE source <> 'spotter'")
    op.execute("DELETE FROM sets WHERE weight_source = 'import'")
    op.drop_constraint("sets_weight_source", "sets", type_="check")
    op.create_check_constraint("sets_weight_source", "sets", OLD_SOURCES)
    op.drop_constraint("sessions_source", "sessions", type_="check")
    op.drop_column("sessions", "title")
    op.drop_column("sessions", "source")
