"""index sensor_data on (name, timestamp DESC)

The /sensor/names endpoint reads the latest row per sensor with
DISTINCT ON (name) ORDER BY name, timestamp DESC.  Without a matching
composite index Postgres scans and sorts the whole table on every call.

Revision ID: c4d1e2f3a5b6
Revises: b8f2d5e6a3c1
"""
from typing import Sequence, Union

from alembic import op

revision: str = "c4d1e2f3a5b6"
down_revision: Union[str, Sequence[str], None] = "b8f2d5e6a3c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "ix_sensor_data_name_timestamp"


def upgrade() -> None:
    # CONCURRENTLY: sensors keep writing while the index is built.
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY {INDEX_NAME} "
            "ON sensor_data (name, timestamp DESC)"
        )
    # Redundant prefix of the new composite index.
    op.drop_index(op.f("ix_sensor_data_name"), table_name="sensor_data")


def downgrade() -> None:
    op.create_index(op.f("ix_sensor_data_name"), "sensor_data", ["name"], unique=False)
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY {INDEX_NAME}")
