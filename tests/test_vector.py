"""The fast `vector` strategy: chunk + embed + cosine retrieval, no LLM extraction."""
from __future__ import annotations

import pytest

from core.types import Document
from rag.strategies.vector import VectorStrategy, _chunk
from tests.doubles import FakeEmbedder, FakeLLM

DOCS = [Document(content="Mitochondria are the powerhouse of the cell and make "
                         "ATP, the cell's energy currency.", title="cell")]


def _strategy(tmp_path):
    return VectorStrategy(llm_func=FakeLLM(default="grounded answer."),
                          embedder=FakeEmbedder(), working_dir=str(tmp_path))


def test_chunking_splits_long_text():
    text = " ".join(["word"] * 5000)
    chunks = _chunk(text, size=200, overlap=20)
    assert len(chunks) > 1 and all(chunks)


async def test_index_then_retrieve_and_query(tmp_path):
    s = _strategy(tmp_path)
    res = await s.index("inst_1", DOCS)
    assert res.backend == "vector" and res.chunks >= 1

    ctx = await s.retrieve_context("inst_1", "what makes ATP?", top_k=3)
    assert "itochondria" in ctx                       # grounded chunk retrieved

    q = await s.query("inst_1", "what makes ATP?")
    assert q.ok is True and q.sources                  # grounded → ok, with sources


async def test_empty_and_isolated_namespaces_are_not_ok(tmp_path):
    s = _strategy(tmp_path)
    assert (await s.query("inst_empty", "anything")).ok is False   # no corpus
    await s.index("inst_1", DOCS)
    assert (await s.query("inst_2", "what makes ATP?")).ok is False  # tenant isolation


async def test_delete_namespace(tmp_path):
    s = _strategy(tmp_path)
    await s.index("inst_1", DOCS)
    assert await s.delete_namespace("inst_1") is True
    assert (await s.query("inst_1", "what makes ATP?")).ok is False
