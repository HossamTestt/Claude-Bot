"""coin sources: which source opened a position, and which one owns a coin

Revision ID: c9e1f3b5d728
Revises: b8d4f0a2c716
Create Date: 2026-12-22 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c9e1f3b5d728'
down_revision: Union[str, Sequence[str], None] = 'b8d4f0a2c716'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('positions') as b:
        b.add_column(sa.Column('source', sa.String(16), nullable=True))
    op.create_table('token_claims',
                    sa.Column('token_id', sa.Integer(), sa.ForeignKey('tokens.id', ondelete='CASCADE'), nullable=False),
                    sa.Column('mode', sa.String(16), nullable=False),
                    sa.Column('source', sa.String(16), nullable=False),
                    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
                    sa.PrimaryKeyConstraint('token_id', 'mode'))
    op.execute("UPDATE positions SET source = CASE "
               "WHEN id IN (SELECT position_id FROM trade_proposals WHERE reason = 'MANUAL_ENTRY' AND position_id IS NOT NULL) THEN 'manual' "
               "WHEN profile = 'PUMP_FUN_EARLY_LAUNCH' THEN 'pumpfun' ELSE 'dex' END")
    # a coin belongs to the source of its first trade
    op.execute("INSERT INTO token_claims (token_id, mode, source, created_at) SELECT token_id, mode, source, created_at FROM positions "
               "WHERE id IN (SELECT MIN(id) FROM positions GROUP BY token_id, mode)")


def downgrade() -> None:
    op.drop_table('token_claims')
    with op.batch_alter_table('positions') as b:
        b.drop_column('source')
