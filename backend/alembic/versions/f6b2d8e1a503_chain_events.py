"""on-chain discovery events + market data validation on the discovery queue

Revision ID: f6b2d8e1a503
Revises: e5a1c7d9f402
Create Date: 2026-12-18 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f6b2d8e1a503'
down_revision: Union[str, Sequence[str], None] = 'e5a1c7d9f402'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'chain_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('signature', sa.String(length=100), nullable=False),
        sa.Column('adapter', sa.String(length=32), nullable=False),
        sa.Column('instruction', sa.String(length=64), nullable=False),
        sa.Column('slot', sa.Integer(), nullable=True),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('mint', sa.String(length=64), nullable=True),
        sa.Column('pool_address', sa.String(length=64), nullable=True),
        sa.Column('block_time', sa.DateTime(timezone=True), nullable=True),
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.UniqueConstraint('signature', 'adapter', 'instruction', name='uq_chain_event'),
    )
    op.create_index('ix_chain_events_status_received', 'chain_events', ['status', 'received_at'])
    op.create_index('ix_chain_events_mint', 'chain_events', ['mint'])
    with op.batch_alter_table('discovery_queue') as b:
        b.add_column(sa.Column('validation', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('discovery_queue') as b:
        b.drop_column('validation')
    op.drop_index('ix_chain_events_mint', table_name='chain_events')
    op.drop_index('ix_chain_events_status_received', table_name='chain_events')
    op.drop_table('chain_events')
