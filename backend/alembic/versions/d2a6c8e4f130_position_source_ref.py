"""what a position was copied from (wallet and transaction)

Revision ID: d2a6c8e4f130
Revises: c9e1f3b5d728
Create Date: 2026-12-22 20:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd2a6c8e4f130'
down_revision: Union[str, Sequence[str], None] = 'c9e1f3b5d728'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('positions') as b:
        b.add_column(sa.Column('source_ref', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('positions') as b:
        b.drop_column('source_ref')
