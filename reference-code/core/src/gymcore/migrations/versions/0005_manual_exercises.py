"""Manual exercises: an exercise's measure (reps, metres or seconds) and no views for one vision does not count; a
set's distance and duration.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

MEASURES = "measure IN ('reps', 'distance', 'time')"


def upgrade() -> None:
    op.add_column("exercises", sa.Column("measure", sa.Text(), server_default=sa.text("'reps'"), nullable=False))
    op.create_check_constraint("exercises_measure", "exercises", MEASURES)
    # exercises_views (views IN (...)) passes NULL as it is
    op.alter_column("exercises", "views", existing_type=sa.Text(), nullable=True)
    op.add_column("sets", sa.Column("distance_m", DOUBLE_PRECISION(), nullable=True))
    op.add_column("sets", sa.Column("duration_s", DOUBLE_PRECISION(), nullable=True))


def downgrade() -> None:
    """Lossy: the manual exercises go, with their blocks, sets and coaching (a counted exercise always has views)."""
    op.drop_column("sets", "duration_s")
    op.drop_column("sets", "distance_m")
    manual = "SELECT slug FROM exercises WHERE views IS NULL"
    op.execute(f"DELETE FROM exercise_blocks WHERE exercise_slug IN ({manual})")  # their sets go with them (CASCADE)
    op.execute(f"DELETE FROM coaching WHERE exercise_slug IN ({manual})")
    op.execute("DELETE FROM exercises WHERE views IS NULL")
    op.alter_column("exercises", "views", existing_type=sa.Text(), nullable=False)
    op.drop_constraint("exercises_measure", "exercises", type_="check")
    op.drop_column("exercises", "measure")
