"""exercises.sides may be 'both' (bench press, chest fly: counted from both arms, each rep once).

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("exercises_sides", "exercises", type_="check")
    op.create_check_constraint("exercises_sides", "exercises", "sides IN ('either', 'each', 'both')")


def downgrade() -> None:
    op.execute("UPDATE exercises SET sides = 'either' WHERE sides = 'both'")
    op.drop_constraint("exercises_sides", "exercises", type_="check")
    op.create_check_constraint("exercises_sides", "exercises", "sides IN ('either', 'each')")
