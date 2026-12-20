"""A session's health workout from any platform: {provider, id} replaces the HealthKit-only healthkit_uuid.

`provider` is a slug ("apple_health", "health_connect", ...) and `id` the platform's own id, an opaque string, so a
client on another platform needs no core change.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

BOTH_OR_NEITHER = "(health_provider IS NULL) = (health_workout_id IS NULL)"


def upgrade() -> None:
    op.add_column("sessions", sa.Column("health_provider", sa.Text(), nullable=True))
    op.add_column("sessions", sa.Column("health_workout_id", sa.Text(), nullable=True))
    op.execute(
        "UPDATE sessions SET health_provider = 'apple_health', health_workout_id = healthkit_uuid::text "
        "WHERE healthkit_uuid IS NOT NULL"
    )
    op.drop_column("sessions", "healthkit_uuid")
    op.create_check_constraint("sessions_health_workout", "sessions", BOTH_OR_NEITHER)


def downgrade() -> None:
    """Lossy, and never fails: only apple_health workouts whose id is a UUID survive; other providers' workouts and
    non-UUID ids are dropped."""
    op.drop_constraint("sessions_health_workout", "sessions", type_="check")
    op.add_column("sessions", sa.Column("healthkit_uuid", UUID(as_uuid=True), nullable=True))
    op.execute(
        "UPDATE sessions SET healthkit_uuid = CAST(health_workout_id AS uuid) WHERE health_provider = 'apple_health' "
        "AND health_workout_id ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'"
    )
    op.drop_column("sessions", "health_workout_id")
    op.drop_column("sessions", "health_provider")
