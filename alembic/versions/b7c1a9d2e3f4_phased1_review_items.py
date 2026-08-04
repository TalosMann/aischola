"""phaseD1 review_items (spaced repetition)

Revision ID: b7c1a9d2e3f4
Revises: e0ecfbf56c5d
Create Date: 2026-07-28 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'b7c1a9d2e3f4'
down_revision: Union[str, None] = 'e0ecfbf56c5d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'review_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('student_id', sa.Integer(), nullable=False),
        sa.Column('topic_id', sa.String(length=64), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('answer', sa.Text(), nullable=False),
        sa.Column('distractors', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('cognitive', sa.String(length=32), nullable=False),
        sa.Column('box', sa.Integer(), nullable=False),
        sa.Column('due_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('misses', sa.Integer(), nullable=False),
        sa.Column('seen', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['student_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_review_items_due', 'review_items',
                    ['student_id', 'due_at'])


def downgrade() -> None:
    op.drop_index('ix_review_items_due', table_name='review_items')
    op.drop_table('review_items')
