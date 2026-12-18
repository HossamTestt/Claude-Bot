"""fund_transfers ledger (deposits and withdrawals)

Revision ID: d4f9b2a7c315
Revises: c3e8a5f1d204
Create Date: 2026-12-18 07:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd4f9b2a7c315'
down_revision: Union[str, Sequence[str], None] = 'c3e8a5f1d204'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'fund_transfers',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('amount_lamports', sa.BigInteger(), nullable=False),
        sa.Column('fee_lamports', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('counterparty', sa.String(length=64), nullable=False),
        sa.Column('signature', sa.String(length=100), nullable=True),
        sa.Column('actor', sa.String(length=32), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('block_time', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('signature', name='uq_fund_transfers_signature'),
    )
    op.create_index('ix_fund_transfers_kind', 'fund_transfers', ['kind'])
    op.create_index('ix_fund_transfers_status', 'fund_transfers', ['status'])
    op.create_index('ix_fund_transfers_created_at', 'fund_transfers', ['created_at'])


def downgrade() -> None:
    op.drop_index('ix_fund_transfers_created_at', table_name='fund_transfers')
    op.drop_index('ix_fund_transfers_status', table_name='fund_transfers')
    op.drop_index('ix_fund_transfers_kind', table_name='fund_transfers')
    op.drop_table('fund_transfers')
