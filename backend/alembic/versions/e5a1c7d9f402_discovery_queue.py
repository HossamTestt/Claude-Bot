"""persistent discovery queue + theoretical (mid) price on orders

Revision ID: e5a1c7d9f402
Revises: d4f9b2a7c315
Create Date: 2026-12-19 06:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5a1c7d9f402'
down_revision: Union[str, Sequence[str], None] = 'd4f9b2a7c315'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'discovery_queue',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('mint', sa.String(length=64), nullable=False),
        sa.Column('symbol', sa.String(length=64), nullable=True),
        sa.Column('name', sa.String(length=128), nullable=True),
        sa.Column('source', sa.String(length=32), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=True),
        sa.Column('pool_address', sa.String(length=64), nullable=True),
        sa.Column('dex_id', sa.String(length=32), nullable=True),
        sa.Column('discovered_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('pair_created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('bonding_status', sa.String(length=16), nullable=True),
        sa.Column('graduated', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('creator', sa.String(length=64), nullable=True),
        sa.Column('price_usd', sa.Float(), nullable=True),
        sa.Column('liquidity_usd', sa.Float(), nullable=True),
        sa.Column('volume_h1_usd', sa.Float(), nullable=True),
        sa.Column('txns_h1', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='PENDING'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('snapshot_price_sol', sa.Float(), nullable=True),
        sa.Column('snapshot_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_eval_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('evaluations', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('note', sa.Text(), nullable=True),
        sa.UniqueConstraint('mint', name='uq_discovery_queue_mint'),
    )
    op.create_index('ix_discovery_queue_status_seen', 'discovery_queue', ['status', 'discovered_at'])
    with op.batch_alter_table('orders') as b:
        b.add_column(sa.Column('mid_price_usd', sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('orders') as b:
        b.drop_column('mid_price_usd')
    op.drop_index('ix_discovery_queue_status_seen', table_name='discovery_queue')
    op.drop_table('discovery_queue')
