"""indexes that make deleting old scan data fast

Revision ID: e5b7d1f3a946
Revises: d2a6c8e4f130
Create Date: 2026-12-23 18:00:00

"""
from typing import Sequence, Union

from alembic import op


revision: str = 'e5b7d1f3a946'
down_revision: Union[str, Sequence[str], None] = 'd2a6c8e4f130'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES = (('analysis_results', 'snapshot_id'), ('opportunities', 'security_check_id'), ('opportunities', 'analysis_id'))


def upgrade() -> None:
    for table, column in INDEXES:
        op.create_index(op.f(f'ix_{table}_{column}'), table, [column])


def downgrade() -> None:
    for table, column in INDEXES:
        op.drop_index(op.f(f'ix_{table}_{column}'), table_name=table)
