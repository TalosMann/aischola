"""phase2: shared content store (pgvector)

Revision ID: a1c2e3f40001
Revises: 07d963365573
Create Date: 2026-07-23

The §4 shared layer: content + LLM cache shared across every RAG strategy.
Ported from hyperscholar/db/schema.sql (shared schema only — strategy
structure schemas arrive if/when a PG-structured strategy is ported).
Embedding dimension fixed at bootstrap (bge-m3 → 1024); changing embedding
models requires clearing/recreating these tables (§4 documented constraint).
"""
from typing import Sequence, Union

from alembic import op

revision: str = "a1c2e3f40001"
down_revision: Union[str, None] = "07d963365573"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE SCHEMA IF NOT EXISTS shared")
    op.execute("""
        CREATE TABLE shared.kv_store (
            tenant      TEXT NOT NULL,
            ns          TEXT NOT NULL,
            id          TEXT NOT NULL,
            data        JSONB NOT NULL,
            updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant, ns, id)
        )
    """)
    op.execute("CREATE INDEX kv_store_tenant_ns ON shared.kv_store (tenant, ns)")
    op.execute("""
        CREATE TABLE shared.vectors (
            tenant      TEXT NOT NULL,
            ns          TEXT NOT NULL,
            id          TEXT NOT NULL,
            meta        JSONB NOT NULL DEFAULT '{}',
            embedding   vector(1024) NOT NULL,
            PRIMARY KEY (tenant, ns, id)
        )
    """)
    op.execute("""
        CREATE INDEX shared_vectors_hnsw ON shared.vectors
        USING hnsw (embedding vector_cosine_ops)
    """)


def downgrade() -> None:
    op.execute("DROP SCHEMA shared CASCADE")
