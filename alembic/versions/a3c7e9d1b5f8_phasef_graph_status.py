"""phaseF corpus.graph_status

Revision ID: a3c7e9d1b5f8
Revises: f2b6d8c1a3e7
Create Date: 2026-08-06 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a3c7e9d1b5f8'
down_revision: Union[str, None] = 'f2b6d8c1a3e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('corpuses',
                  sa.Column('graph_status', sa.String(length=16),
                            server_default='none', nullable=False))


def downgrade() -> None:
    op.drop_column('corpuses', 'graph_status')
