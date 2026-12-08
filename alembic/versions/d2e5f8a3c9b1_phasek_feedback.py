"""phaseK feedback

Structured feedback from the beta/friends test launch — an always-available
widget, not tied to any one feature. Additive-only migration (one new table).

Revision ID: d2e5f8a3c9b1
Revises: c1d9e4f2a8b6
Create Date: 2026-10-26 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd2e5f8a3c9b1'
down_revision: Union[str, None] = 'c1d9e4f2a8b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FEEDBACK_CONTEXTS = ("general", "chat", "lesson", "session", "diagnostic",
                    "assessment", "history_chat")


def upgrade() -> None:
    op.create_table(
        'feedback',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('context', sa.String(length=16), nullable=False),
        sa.Column('context_id', sa.String(length=64), nullable=False),
        sa.Column('page', sa.String(length=255), nullable=False),
        sa.Column('rating', sa.Integer(), nullable=True),
        sa.Column('comment', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("context IN ('%s')" % "', '".join(FEEDBACK_CONTEXTS),
                           name='feedback_context'),
        sa.CheckConstraint("rating IS NULL OR (rating BETWEEN 1 AND 5)",
                           name='ck_feedback_rating_range'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    # Admin feedback list is always "newest first for my institution" — join
    # through users.institution_id at query time, ordered by id.
    op.create_index('ix_feedback_created', 'feedback', ['created_at'])


def downgrade() -> None:
    op.drop_index('ix_feedback_created', table_name='feedback')
    op.drop_table('feedback')
