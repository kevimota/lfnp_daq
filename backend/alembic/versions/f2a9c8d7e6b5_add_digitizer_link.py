"""add link column to caen_digitizer

Digitizers are identified in experiment definitions by link number
instead of database id. Existing rows backfill link from conet_node.

Revision ID: f2a9c8d7e6b5
Revises: e7a1c3d5f9b2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f2a9c8d7e6b5"
down_revision: Union[str, Sequence[str], None] = "e7a1c3d5f9b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "caen_digitizer",
        sa.Column("link", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute("UPDATE caen_digitizer SET link = conet_node WHERE conet_node <> 0")
    op.alter_column("caen_digitizer", "link", server_default=None)


def downgrade() -> None:
    op.drop_column("caen_digitizer", "link")
