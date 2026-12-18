"""position strategy column (STANDARD / SNIPE)

Revision ID: b7d2c41e9a10
Revises: 81cf5ce383f0
Create Date: 2026-12-18 03:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7d2c41e9a10'
down_revision: Union[str, Sequence[str], None] = '81cf5ce383f0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('positions') as batch:
        batch.add_column(sa.Column('strategy', sa.String(length=16), nullable=False, server_default='STANDARD'))


def downgrade() -> None:
    with op.batch_alter_table('positions') as batch:
        batch.drop_column('strategy')
