"""add mission planner and DroneApp run tables

Revision ID: a7d9f0c2e4b1
Revises: 1e5138730ee8
Create Date: 2026-12-29 10:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import agridrone.db.types

revision: str = "a7d9f0c2e4b1"
down_revision: str | None = "1e5138730ee8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mission",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("parcel_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("altitude_m", sa.Float(), nullable=False),
        sa.Column("speed_ms", sa.Float(), nullable=False),
        sa.Column("gimbal_pitch_deg", sa.Float(), nullable=False),
        sa.Column("capture_mode", sa.String(length=20), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("lines", sa.JSON(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("estimates", sa.JSON(), nullable=False),
        sa.Column("gsd_cm", sa.Float(), nullable=False),
        sa.Column("path_length_m", sa.Float(), nullable=False),
        sa.Column("created_at", agridrone.db.types.UTCDateTime(), nullable=False),
        sa.Column("updated_at", agridrone.db.types.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["parcel_id"], ["parcel.id"], name=op.f("fk_mission_parcel_id_parcel"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mission")),
    )
    op.create_index("ix_mission_parcel_id", "mission", ["parcel_id"], unique=False)
    op.create_index("ix_mission_status", "mission", ["status"], unique=False)

    op.create_table(
        "mission_run",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("mission_id", sa.Uuid(), nullable=False),
        sa.Column("flight_id", sa.Uuid(), nullable=True),
        sa.Column("pilot", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("started_at", agridrone.db.types.UTCDateTime(), nullable=False),
        sa.Column("ended_at", agridrone.db.types.UTCDateTime(), nullable=True),
        sa.Column("last_point_index", sa.Integer(), nullable=True),
        sa.Column("created_at", agridrone.db.types.UTCDateTime(), nullable=False),
        sa.Column("updated_at", agridrone.db.types.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["mission_id"], ["mission.id"], name=op.f("fk_mission_run_mission_id_mission"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["flight_id"], ["flight.id"], name=op.f("fk_mission_run_flight_id_flight"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mission_run")),
    )
    op.create_index("ix_mission_run_mission_id", "mission_run", ["mission_id"], unique=False)
    op.create_index("ix_mission_run_flight_id", "mission_run", ["flight_id"], unique=False)

    op.create_table(
        "mission_run_event",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("point_index", sa.Integer(), nullable=True),
        sa.Column("event_time", agridrone.db.types.UTCDateTime(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", agridrone.db.types.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["mission_run.id"],
            name=op.f("fk_mission_run_event_run_id_mission_run"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mission_run_event")),
        sa.UniqueConstraint("event_id", name="uq_mission_run_event_event_id"),
    )
    op.create_index("ix_mission_run_event_run_id", "mission_run_event", ["run_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_mission_run_event_run_id", table_name="mission_run_event")
    op.drop_table("mission_run_event")
    op.drop_index("ix_mission_run_flight_id", table_name="mission_run")
    op.drop_index("ix_mission_run_mission_id", table_name="mission_run")
    op.drop_table("mission_run")
    op.drop_index("ix_mission_status", table_name="mission")
    op.drop_index("ix_mission_parcel_id", table_name="mission")
    op.drop_table("mission")
