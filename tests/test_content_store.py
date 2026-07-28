"""Shared content store (§4) against real Postgres — KV + pgvector round-trips
through the actual Alembic-created schema. Single test function per class so
each shares one event loop with its asyncpg pool."""
from __future__ import annotations

import numpy as np
import pytest

from db.content_store import (PGKVStorage, PGVectorStorage, asyncpg_dsn,
                              close_pools)
from tests.doubles import FakeEmbedder


@pytest.fixture()
def dsn(test_database):
    return asyncpg_dsn(test_database)


async def test_kv_store_roundtrip(dsn):
    kv = PGKVStorage(namespace="text_chunks", tenant="inst_1", dsn=dsn)
    other = PGKVStorage(namespace="text_chunks", tenant="inst_2", dsn=dsn)
    try:
        await kv.drop()
        await kv.upsert({"c1": {"content": "alpha"}, "c2": {"content": "beta"}})
        assert sorted(await kv.all_keys()) == ["c1", "c2"]
        assert (await kv.get_by_id("c1"))["content"] == "alpha"
        assert await kv.get_by_id("missing") is None
        got = await kv.get_by_ids(["c2", "c1", "nope"])
        assert got[0]["content"] == "beta" and got[2] is None
        assert await kv.filter_keys(["c1", "c3"]) == {"c3"}
        # upsert never overwrites existing ids (content-hash idempotency)
        await kv.upsert({"c1": {"content": "CHANGED"}})
        assert (await kv.get_by_id("c1"))["content"] == "alpha"
        # tenant isolation (§4)
        assert await other.all_keys() == []
        await kv.drop()
        assert await kv.all_keys() == []
    finally:
        await close_pools()


async def test_vector_store_roundtrip(dsn):
    emb = FakeEmbedder(dim=1024)  # must match the migration's vector(1024)
    vs = PGVectorStorage(namespace="chunks", tenant="inst_1", dsn=dsn,
                         embedding_func=emb, meta_fields={"title"},
                         cosine_better_than_threshold=0.0)
    other = PGVectorStorage(namespace="chunks", tenant="inst_2", dsn=dsn,
                            embedding_func=emb)
    try:
        await vs.drop()
        await vs.upsert({
            "v1": {"content": "alpine mosses store water", "title": "mosses"},
            "v2": {"content": "the stock market closed higher", "title": "finance"},
        })
        hits = await vs.query("water stored by alpine mosses", top_k=2)
        assert hits and hits[0]["id"] == "v1"
        assert hits[0]["title"] == "mosses"
        assert isinstance(hits[0]["distance"], float)
        # tenant isolation (§4)
        assert await other.query("alpine mosses", top_k=2) == []
        # upsert DOES update vectors/meta (unlike kv)
        await vs.upsert({"v1": {"content": "alpine mosses store water",
                                "title": "renamed"}})
        hits = await vs.query("alpine mosses water", top_k=1)
        assert hits[0]["title"] == "renamed"
        await vs.drop()
    finally:
        await close_pools()
