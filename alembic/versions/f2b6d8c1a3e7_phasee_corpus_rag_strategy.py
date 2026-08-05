"""phaseE corpus.rag_strategy

Revision ID: f2b6d8c1a3e7
Revises: e1a4c7b9f0d3
Create Date: 2026-08-05 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f2b6d8c1a3e7'
down_revision: Union[str, None] = 'e1a4c7b9f0d3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('corpuses',
                  sa.Column('rag_strategy', sa.String(length=64),
                            server_default='cograg_safe', nullable=False))


def downgrade() -> None:
    op.drop_column('corpuses', 'rag_strategy')
