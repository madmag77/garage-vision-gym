"""Heart rate per set: the bpm when the set began, its average and its maximum, from the Watch's readings (heart-rate
spec §2). Null for a set without readings: no Watch workout, a set added afterwards, a core restart mid-set.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

COLUMNS = ("hr_start", "hr_avg", "hr_max")


def upgrade() -> None:
    for column in COLUMNS:
        op.add_column("sets", sa.Column(column, sa.SmallInteger(), nullable=True))


def downgrade() -> None:
    """Lossy: the sets' heart-rate numbers go (Apple Health keeps the full series)."""
    for column in reversed(COLUMNS):
        op.drop_column("sets", column)
