"""create sensor registry table

/sensor/names used to scan sensor_data for the latest row per sensor; the
registry keeps that cost constant as history grows. Backfilled from the
latest reading per sensor name.

Revision ID: e7a1c3d5f9b2
Revises: c4d1e2f3a5b6
"""
from typing import Sequence, Union

import sqlalchemy as sa
import sqlmodel
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e7a1c3d5f9b2"
down_revision: Union[str, Sequence[str], None] = "c4d1e2f3a5b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STR = sqlmodel.sql.sqltypes.AutoString


def upgrade() -> None:
    op.create_table(
        "sensor",
        sa.Column("name", STR(), nullable=False),
        sa.Column("attributes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("name"),
    )
    op.execute(
        """
        INSERT INTO sensor (name, attributes, last_seen)
        SELECT name, attributes, timestamp FROM (
            SELECT DISTINCT ON (name) name, timestamp,
                COALESCE(
                    (SELECT jsonb_agg(key) FROM jsonb_object_keys(data) AS key),
                    '[]'::jsonb
                ) AS attributes
            FROM sensor_data
            ORDER BY name, timestamp DESC
        ) latest
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_table("sensor")
