"""Shared content store — ported from hyperscholar/storage/pg.py (§4, §11).

The §4 three-layer content model's SHARED layer: content (documents, chunks,
embeddings) and cache (LLM responses) live in one `shared` Postgres/pgvector
schema, keyed by (tenant, ns, id), shared across every RAG strategy. Strategy
structural overlays stay isolated (currently: the vendored Cog-RAG engines are
file-based; a PG-structured strategy would get its own schema + classes here).

Deviations from source:
  - Shared-layer classes only (PGKVStorage, PGVectorStorage on shared.*);
    hyperrag/hierarchical structure classes are not ported (§11 — port the
    winner, add others if ever needed).
  - Schema DDL is owned by Alembic (§5), not bootstrapped on first connect.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

import numpy as np

_POOLS: dict = {}


def _vec_literal(v) -> str:
    return "[" + ",".join(f"{float(x):.7g}" for x in np.asarray(v).ravel()) + "]"


async def get_pool(dsn: str):
    """One asyncpg pool per DSN. `dsn` must be a plain postgresql:// DSN
    (strip any SQLAlchemy driver suffix with `asyncpg_dsn`)."""
    if dsn not in _POOLS:
        import asyncpg
        _POOLS[dsn] = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=8)
    return _POOLS[dsn]


def asyncpg_dsn(sqlalchemy_dsn: str) -> str:
    """postgresql+psycopg://... → postgresql://... (asyncpg speaks libpq DSNs)."""
    scheme, _, rest = sqlalchemy_dsn.partition("://")
    return f"postgresql://{rest}"


async def close_pools() -> None:
    for pool in _POOLS.values():
        await pool.close()
    _POOLS.clear()


# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class PGKVStorage:
    """KV store on shared.kv_store: full docs / text chunks / LLM cache.
    `namespace` here is the STORAGE namespace (e.g. 'text_chunks',
    'llm_response_cache'); the tenant namespace rides in `tenant`."""
    namespace: str
    tenant: str
    dsn: str

    async def _pool(self):
        return await get_pool(self.dsn)

    async def all_keys(self) -> list[str]:
        pool = await self._pool()
        rows = await pool.fetch(
            "SELECT id FROM shared.kv_store WHERE tenant=$1 AND ns=$2",
            self.tenant, self.namespace)
        return [r["id"] for r in rows]

    async def get_by_id(self, id: str):
        pool = await self._pool()
        row = await pool.fetchrow(
            "SELECT data FROM shared.kv_store WHERE tenant=$1 AND ns=$2 AND id=$3",
            self.tenant, self.namespace, id)
        return json.loads(row["data"]) if row else None

    async def get_by_ids(self, ids: list[str], fields=None):
        pool = await self._pool()
        rows = await pool.fetch(
            "SELECT id, data FROM shared.kv_store WHERE tenant=$1 AND ns=$2 AND id = ANY($3)",
            self.tenant, self.namespace, ids)
        by_id = {r["id"]: json.loads(r["data"]) for r in rows}
        out = []
        for i in ids:
            d = by_id.get(i)
            if d is not None and fields is not None:
                d = {k: v for k, v in d.items() if k in fields}
            out.append(d)
        return out

    async def filter_keys(self, data: list[str]) -> set[str]:
        pool = await self._pool()
        rows = await pool.fetch(
            "SELECT id FROM shared.kv_store WHERE tenant=$1 AND ns=$2 AND id = ANY($3)",
            self.tenant, self.namespace, data)
        existing = {r["id"] for r in rows}
        return set(d for d in data if d not in existing)

    async def upsert(self, data: dict):
        if not data:
            return {}
        pool = await self._pool()
        new_keys = await self.filter_keys(list(data.keys()))
        left = {k: v for k, v in data.items() if k in new_keys}
        if left:
            await pool.executemany(
                """INSERT INTO shared.kv_store (tenant, ns, id, data)
                   VALUES ($1,$2,$3,$4::jsonb)
                   ON CONFLICT (tenant, ns, id) DO NOTHING""",
                [(self.tenant, self.namespace, k, json.dumps(v))
                 for k, v in left.items()])
        return left

    async def drop(self):
        pool = await self._pool()
        await pool.execute(
            "DELETE FROM shared.kv_store WHERE tenant=$1 AND ns=$2",
            self.tenant, self.namespace)


# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class PGVectorStorage:
    """Chunk vectors on shared.vectors (pgvector, cosine). Query semantics
    mirror the source: `better_than_threshold` filter, results as
    {**meta, "id", "distance"}."""
    namespace: str
    tenant: str
    dsn: str
    embedding_func: Any = None
    meta_fields: set = field(default_factory=set)
    cosine_better_than_threshold: float = 0.2
    batch: int = 8

    async def _pool(self):
        return await get_pool(self.dsn)

    async def upsert(self, data: dict[str, dict]):
        if not data:
            return []
        items = list(data.items())
        contents = [v["content"] for _, v in items]
        batches = [contents[i:i + self.batch]
                   for i in range(0, len(contents), self.batch)]
        embs = await asyncio.gather(*[self.embedding_func(b) for b in batches])
        embeddings = np.concatenate(embs)
        pool = await self._pool()
        await pool.executemany(
            """INSERT INTO shared.vectors (tenant, ns, id, meta, embedding)
               VALUES ($1,$2,$3,$4::jsonb,$5::vector)
               ON CONFLICT (tenant, ns, id)
               DO UPDATE SET meta = EXCLUDED.meta, embedding = EXCLUDED.embedding""",
            [(self.tenant, self.namespace, k,
              json.dumps({mk: v[mk] for mk in self.meta_fields if mk in v}),
              _vec_literal(vec))
             for (k, v), vec in zip(items, embeddings)])
        return [k for k, _ in items]

    async def query(self, query: str, top_k: int = 5) -> list[dict]:
        qv = (await self.embedding_func([query]))[0]
        pool = await self._pool()
        rows = await pool.fetch(
            """SELECT id, meta, 1 - (embedding <=> $3::vector) AS sim
               FROM shared.vectors
               WHERE tenant=$1 AND ns=$2
                 AND 1 - (embedding <=> $3::vector) > $4
               ORDER BY embedding <=> $3::vector
               LIMIT $5""",
            self.tenant, self.namespace, _vec_literal(qv),
            self.cosine_better_than_threshold, top_k)
        return [
            {**json.loads(r["meta"]), "id": r["id"], "distance": float(r["sim"])}
            for r in rows
        ]

    async def drop(self):
        pool = await self._pool()
        await pool.execute(
            "DELETE FROM shared.vectors WHERE tenant=$1 AND ns=$2",
            self.tenant, self.namespace)
