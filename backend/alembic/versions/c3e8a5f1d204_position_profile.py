"""position SNIPE profile + entry liquidity

Revision ID: c3e8a5f1d204
Revises: b7d2c41e9a10
Create Date: 2026-12-18 06:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3e8a5f1d204'
down_revision: Union[str, Sequence[str], None] = 'b7d2c41e9a10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('positions') as batch:
        batch.add_column(sa.Column('profile', sa.String(length=32), nullable=True))
        batch.add_column(sa.Column('entry_liquidity_usd', sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('positions') as batch:
        batch.drop_column('entry_liquidity_usd')
        batch.drop_column('profile')
