"""phaseG learning_evidence

The append-only observation log behind the derived mastery map. Existing
students keep their cached mastery (nothing is backfilled — pre-Phase-G history
was never recorded at this granularity and inventing rows would fabricate an
audit trail); evidence accumulates from the next activity onward.

Revision ID: a4d8e2f19c07
Revises: a3c7e9d1b5f8
Create Date: 2026-08-13 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'a4d8e2f19c07'
down_revision: Union[str, None] = 'a3c7e9d1b5f8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EVIDENCE_SOURCES = ("session_step", "review", "diagnostic", "test_attempt",
                    "explain_back", "chat")


def upgrade() -> None:
    op.create_table(
        'learning_evidence',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('student_id', sa.Integer(), nullable=False),
        sa.Column('topic_id', sa.String(length=64), nullable=False),
        sa.Column('topic_title', sa.String(length=255), nullable=False),
        sa.Column('cognitive', sa.String(length=32), nullable=False),
        sa.Column('source', sa.String(length=32), nullable=False),
        sa.Column('source_id', sa.Integer(), nullable=True),
        sa.Column('correct', sa.Integer(), nullable=False),
        sa.Column('total', sa.Integer(), nullable=False),
        sa.Column('placement', sa.Boolean(), nullable=False),
        sa.Column('misconception', sa.Text(), nullable=False),
        sa.Column('detail', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("source IN ('%s')" % "', '".join(EVIDENCE_SOURCES),
                           name='evidence_source'),
        sa.ForeignKeyConstraint(['student_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    # Replay order for rebuild_mastery(): every row for one student, oldest first.
    op.create_index('ix_learning_evidence_student', 'learning_evidence',
                    ['student_id', 'id'])
    # Per-topic drill-down ("what made this a 'master'?").
    op.create_index('ix_learning_evidence_topic', 'learning_evidence',
                    ['student_id', 'topic_id'])


def downgrade() -> None:
    op.drop_index('ix_learning_evidence_topic', table_name='learning_evidence')
    op.drop_index('ix_learning_evidence_student', table_name='learning_evidence')
    op.drop_table('learning_evidence')
