"""partial exits on positions + signal outcomes

Revision ID: a7c3e9f1b605
Revises: f6b2d8e1a503
Create Date: 2026-12-20 01:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7c3e9f1b605'
down_revision: Union[str, Sequence[str], None] = 'f6b2d8e1a503'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('positions') as b:
        b.add_column(sa.Column('partial_proceeds_usd', sa.Float(), nullable=False, server_default='0'))
        b.add_column(sa.Column('partial_fees_usd', sa.Float(), nullable=False, server_default='0'))
        b.add_column(sa.Column('partial_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        'signal_outcomes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('mint', sa.String(length=64), nullable=False),
        sa.Column('symbol', sa.String(length=64), nullable=True),
        sa.Column('profile', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('entered', sa.Boolean(), nullable=False),
        sa.Column('path', sa.JSON(), nullable=False),
        sa.Column('baseline', sa.JSON(), nullable=True),
        sa.Column('current', sa.JSON(), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_signal_outcomes_created_at', 'signal_outcomes', ['created_at'])
    op.create_index('ix_signal_outcomes_status', 'signal_outcomes', ['status'])


def downgrade() -> None:
    op.drop_table('signal_outcomes')
    with op.batch_alter_table('positions') as b:
        b.drop_column('partial_at')
        b.drop_column('partial_fees_usd')
        b.drop_column('partial_proceeds_usd')
