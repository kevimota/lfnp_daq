"""add experiment.telegram_chat_id, drop experiment_member.webhook_url (Telegram-only alerts)

Revision ID: b8f2d5e6a3c1
Revises: a7e1c9d4b2f0
"""
from typing import Sequence, Union

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = "b8f2d5e6a3c1"
down_revision: Union[str, Sequence[str], None] = "a7e1c9d4b2f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STR = sqlmodel.sql.sqltypes.AutoString


def upgrade() -> None:
    op.add_column("experiment", sa.Column("telegram_chat_id", STR(), nullable=True))
    op.drop_column("experiment_member", "webhook_url")


def downgrade() -> None:
    op.add_column("experiment_member", sa.Column("webhook_url", STR(), nullable=True))
    op.drop_column("experiment", "telegram_chat_id")
