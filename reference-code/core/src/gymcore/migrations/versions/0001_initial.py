"""M3 schema: exercises, sessions, exercise_blocks, sets, reps, recordings, jobs.

Revision ID: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION, JSONB, UUID

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TZ = sa.DateTime(timezone=True)
ID = UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "exercises",
        sa.Column("slug", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("views", sa.Text(), nullable=False),
        sa.Column("sides", sa.Text(), nullable=False),
        sa.Column("counter_config", JSONB(), nullable=False),
        sa.CheckConstraint("views IN ('3d', 'side_only')", name="exercises_views"),
        sa.CheckConstraint("sides IN ('either', 'each')", name="exercises_sides"),
    )
    op.create_table(
        "sessions",
        sa.Column("id", ID, primary_key=True),
        sa.Column("started_at", TZ, nullable=False),
        sa.Column("ended_at", TZ, nullable=True),
        sa.Column("closed_at", TZ, nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("ended_reason", sa.Text(), nullable=True),
        sa.Column("healthkit_uuid", ID, nullable=True),
        sa.CheckConstraint("status IN ('open', 'ended')", name="sessions_status"),
        sa.CheckConstraint("ended_reason IN ('voice', 'watch', 'app', 'dashboard', 'timeout')", name="sessions_reason"),
    )
    op.create_index(
        "sessions_one_open", "sessions", ["status"], unique=True, postgresql_where=sa.text("status = 'open'")
    )
    op.create_index("sessions_started_at", "sessions", ["started_at"])
    op.create_table(
        "exercise_blocks",
        sa.Column("id", ID, primary_key=True),
        sa.Column("session_id", ID, sa.ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("exercise_slug", sa.Text(), sa.ForeignKey("exercises.slug"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("started_at", TZ, nullable=False),
        sa.Column("ended_at", TZ, nullable=True),
        sa.UniqueConstraint("session_id", "position", name="exercise_blocks_position"),
    )
    op.create_index("exercise_blocks_exercise", "exercise_blocks", ["exercise_slug"])
    op.create_table(
        "sets",
        sa.Column("id", ID, primary_key=True),
        sa.Column("block_id", ID, sa.ForeignKey("exercise_blocks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("weight_kg", DOUBLE_PRECISION(), nullable=True),
        sa.Column("weight_source", sa.Text(), nullable=False),
        sa.Column("reps", sa.Integer(), nullable=False),
        sa.Column("partial_reps", sa.Integer(), nullable=False),
        sa.Column("reps_by_side", JSONB(), nullable=True),
        sa.Column("reps_edited", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("started_at", TZ, nullable=False),
        sa.Column("ended_at", TZ, nullable=True),
        sa.Column("vision_set", sa.Integer(), nullable=True),
        sa.Column("vision_count", sa.Integer(), nullable=True),
        sa.Column("vision_partial_count", sa.Integer(), nullable=True),
        sa.UniqueConstraint("block_id", "position", name="sets_position"),
        sa.CheckConstraint(
            "weight_source IN ('auto', 'voice', 'watch', 'dashboard', 'edit')", name="sets_weight_source"
        ),
    )
    op.create_table(
        "reps",
        sa.Column("id", ID, primary_key=True),
        sa.Column("set_id", ID, sa.ForeignKey("sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("t_start", TZ, nullable=False),
        sa.Column("t_far", TZ, nullable=True),
        sa.Column("t_end", TZ, nullable=False),
        sa.Column("side", sa.Text(), nullable=True),
        sa.Column("flags", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("metrics", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.UniqueConstraint("set_id", "position", name="reps_position"),
    )
    op.create_table(
        "recordings",
        sa.Column("id", ID, primary_key=True),
        sa.Column("set_id", ID, sa.ForeignKey("sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("camera", sa.Text(), nullable=False),
        sa.Column("part", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("t_start", TZ, nullable=False),
        sa.Column("t_end", TZ, nullable=False),
        sa.Column("deleted_at", TZ, nullable=True),
        sa.UniqueConstraint("set_id", "camera", "part", name="recordings_set_camera_part"),
        sa.CheckConstraint("camera IN ('side', 'front')", name="recordings_camera"),
        sa.CheckConstraint("part >= 1", name="recordings_part"),
    )
    op.create_table(
        "jobs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("session_id", ID, sa.ForeignKey("sessions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("run_after", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="jobs_status"),
    )
    op.create_index("jobs_queue", "jobs", ["status", "run_after"])


def downgrade() -> None:
    for table in ("jobs", "recordings", "reps", "sets", "exercise_blocks", "sessions", "exercises"):
        op.drop_table(table)
