"""phaseH topic_content.figures

Real people named in a topic's source, for the historical-figure chat game.
NULL (the default existing rows get) means "never extracted" — the next session
start on that topic backfills it once; [] means "extracted, none named".

Revision ID: b5e9c4d7a1f2
Revises: a4d8e2f19c07
Create Date: 2026-08-13 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'b5e9c4d7a1f2'
down_revision: Union[str, None] = 'a4d8e2f19c07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('topic_content',
                  sa.Column('figures', postgresql.JSONB(astext_type=sa.Text()),
                            nullable=True))


def downgrade() -> None:
    op.drop_column('topic_content', 'figures')
