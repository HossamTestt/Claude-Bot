"""exit rules stored on the position + take-profit levels already sold

Revision ID: b8d4f0a2c716
Revises: a7c3e9f1b605
Create Date: 2026-12-22 16:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b8d4f0a2c716'
down_revision: Union[str, Sequence[str], None] = 'a7c3e9f1b605'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('positions') as b:
        b.add_column(sa.Column('exit_params', sa.JSON(), nullable=True))
        b.add_column(sa.Column('tp_done', sa.Integer(), nullable=False, server_default='0'))
    # a partial profit already taken is level 1 of 1
    op.execute("UPDATE positions SET tp_done = 1 WHERE partial_at IS NOT NULL")


def downgrade() -> None:
    with op.batch_alter_table('positions') as b:
        b.drop_column('tp_done')
        b.drop_column('exit_params')
