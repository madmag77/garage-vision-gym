"""Form feedback: the coaching table (an exercise's cues and form targets, append-only).

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TZ = sa.DateTime(timezone=True)
ID = UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "coaching",
        sa.Column("id", ID, primary_key=True),
        sa.Column("seq", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("exercise_slug", sa.Text(), sa.ForeignKey("exercises.slug"), nullable=False),
        sa.Column("cues", JSONB(), nullable=False),
        sa.Column("targets", JSONB(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("source IN ('manual', 'analysis')", name="coaching_source"),
    )
    op.create_index("coaching_current", "coaching", ["exercise_slug", "created_at", "seq"])


def downgrade() -> None:
    op.drop_table("coaching")
