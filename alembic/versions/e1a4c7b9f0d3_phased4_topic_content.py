"""phaseD4 topic_content warm cache

Revision ID: e1a4c7b9f0d3
Revises: d9f3a1b7c2e5
Create Date: 2026-08-05 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'e1a4c7b9f0d3'
down_revision: Union[str, None] = 'd9f3a1b7c2e5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'topic_content',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('topic_id', sa.Integer(), nullable=False),
        sa.Column('level', sa.String(length=32), nullable=False),
        sa.Column('strategy', sa.String(length=64), nullable=False),
        sa.Column('script', sa.Text(), nullable=False),
        sa.Column('qa_pairs', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('sequence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('source', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['topic_id'], ['corpus_topics.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('topic_id', 'level', 'strategy', name='uq_topic_content'),
    )


def downgrade() -> None:
    op.drop_table('topic_content')
