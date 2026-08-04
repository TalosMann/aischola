"""phaseD education_level on student_profiles

Revision ID: d9f3a1b7c2e5
Revises: c8e2f1a4d6b9
Create Date: 2026-07-28 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd9f3a1b7c2e5'
down_revision: Union[str, None] = 'c8e2f1a4d6b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('student_profiles',
                  sa.Column('education_level', sa.String(length=32),
                            server_default='high_school', nullable=False))


def downgrade() -> None:
    op.drop_column('student_profiles', 'education_level')
