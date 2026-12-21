"""drop link column from caen_digitizer

The link number is already stored in the arg column; the separate
column added by f2a9c8d7e6b5 is reverted.

Revision ID: c8e4a1b2d3f4
Revises: f2a9c8d7e6b5
"""
from typing import Sequence, Union

from alembic import op

revision: str = "c8e4a1b2d3f4"
down_revision: Union[str, Sequence[str], None] = "f2a9c8d7e6b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("caen_digitizer", "link")


def downgrade() -> None:
    import sqlalchemy as sa

    op.add_column(
        "caen_digitizer",
        sa.Column("link", sa.Integer(), nullable=False, server_default="0"),
    )
