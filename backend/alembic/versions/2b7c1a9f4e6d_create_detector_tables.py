"""create detector tables

Any detector tables left behind by the pre-Alembic create_all schema are
dropped first (their data is intentionally discarded) so an existing database
ends up with the current columns.

Revision ID: 2b7c1a9f4e6d
Revises: d3f853ab48e4
Create Date: 2026-12-11 09:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel

# revision identifiers, used by Alembic.
revision: str = "2b7c1a9f4e6d"
down_revision: Union[str, Sequence[str], None] = "d3f853ab48e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the detector tables with the current columns."""
    op.execute("DROP TABLE IF EXISTS detector_channel")
    op.execute("DROP TABLE IF EXISTS detector")

    op.create_table(
        "detector",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("description", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("notes", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_detector_name"), "detector", ["name"], unique=True)
    op.create_table(
        "detector_channel",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("detector_id", sa.Integer(), nullable=False),
        sa.Column("power_supply_id", sa.Integer(), nullable=False),
        sa.Column("slot", sa.Integer(), nullable=False),
        sa.Column("channel", sa.Integer(), nullable=False),
        sa.Column("kind", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("label", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("standby_value", sa.Float(), nullable=False),
        sa.Column("working_value", sa.Float(), nullable=False),
        sa.Column("unit", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("iset_value", sa.Float(), nullable=True),
        sa.Column("rup_value", sa.Float(), nullable=True),
        sa.Column("rdwn_value", sa.Float(), nullable=True),
        sa.Column("is_orphaned", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["detector_id"], ["detector.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "power_supply_id",
            "slot",
            "channel",
            name="uq_detector_channel_ps_slot_channel",
        ),
    )
    op.create_index(
        op.f("ix_detector_channel_detector_id"),
        "detector_channel",
        ["detector_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the detector tables."""
    op.drop_index(
        op.f("ix_detector_channel_detector_id"), table_name="detector_channel"
    )
    op.drop_table("detector_channel")
    op.drop_index(op.f("ix_detector_name"), table_name="detector")
    op.drop_table("detector")
