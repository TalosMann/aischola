"""phaseJ RAG-strategy learning-outcomes experiments

Three new tables (experiments, experiment_assignments, corpus_strategy_builds)
plus additive nullable columns on tests/test_questions. Corpus itself and
LearningEvidence are deliberately untouched — every non-experiment path stays
byte-for-byte unaffected (see experiments/assignment.py::resolve_strategy_for_topic).

Revision ID: c1d9e4f2a8b6
Revises: b5e9c4d7a1f2
Create Date: 2026-10-23 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'c1d9e4f2a8b6'
down_revision: Union[str, None] = 'b5e9c4d7a1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EXPERIMENT_STATUSES = ("building", "active", "paused", "completed", "failed")
TEST_PHASES = ("pre", "post")
BUILD_STATUSES = ("building", "ready", "failed")


def upgrade() -> None:
    op.create_table(
        'experiments',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('corpus_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('arms', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('%s')" % "', '".join(EXPERIMENT_STATUSES),
                           name='experiment_status'),
        sa.ForeignKeyConstraint(['corpus_id'], ['corpuses.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )

    op.create_table(
        'experiment_assignments',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('experiment_id', sa.Integer(), nullable=False),
        sa.Column('student_id', sa.Integer(), nullable=False),
        sa.Column('topic_id', sa.String(length=64), nullable=False),
        sa.Column('arm', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['experiment_id'], ['experiments.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['student_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('experiment_id', 'student_id', 'topic_id',
                            name='uq_experiment_assignment'),
    )
    # Per-arm aggregation (the whole point of the design — GROUP BY arm per topic).
    op.create_index('ix_experiment_assignments_arm', 'experiment_assignments',
                    ['experiment_id', 'topic_id', 'arm'])
    # Per-student rollups / lookup-or-create path.
    op.create_index('ix_experiment_assignments_student', 'experiment_assignments',
                    ['experiment_id', 'student_id'])

    op.create_table(
        'corpus_strategy_builds',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('corpus_id', sa.Integer(), nullable=False),
        sa.Column('strategy', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('%s')" % "', '".join(BUILD_STATUSES),
                           name='corpus_strategy_build_status'),
        sa.ForeignKeyConstraint(['corpus_id'], ['corpuses.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('corpus_id', 'strategy', name='uq_corpus_strategy_build'),
    )

    op.add_column('tests', sa.Column('experiment_id', sa.Integer(), nullable=True))
    op.add_column('tests', sa.Column('phase', sa.String(length=8), nullable=True))
    op.create_foreign_key('fk_tests_experiment', 'tests', 'experiments',
                          ['experiment_id'], ['id'], ondelete='CASCADE')
    op.create_check_constraint('test_phase', 'tests',
                               "phase IN ('%s') OR phase IS NULL" % "', '".join(TEST_PHASES))

    op.add_column('test_questions', sa.Column('topic_id', sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column('test_questions', 'topic_id')

    op.drop_constraint('test_phase', 'tests', type_='check')
    op.drop_constraint('fk_tests_experiment', 'tests', type_='foreignkey')
    op.drop_column('tests', 'phase')
    op.drop_column('tests', 'experiment_id')

    op.drop_table('corpus_strategy_builds')

    op.drop_index('ix_experiment_assignments_student', table_name='experiment_assignments')
    op.drop_index('ix_experiment_assignments_arm', table_name='experiment_assignments')
    op.drop_table('experiment_assignments')

    op.drop_table('experiments')
