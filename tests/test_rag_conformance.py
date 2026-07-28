"""RAG strategy interface conformance suite (§3, §6.1).

Every registered strategy must pass every test here before it counts as
"wired in" (§12). Parametrized over the live REGISTRY, so a future strategy
added to rag/factory.py is automatically held to the same contract —
this suite IS the plug-in contract.

Runs with deterministic doubles (no network, no model downloads); the live
out-of-scope gate (tests/live/) covers real-LLM behavior per §10 Phase 2.
"""
from __future__ import annotations

import dataclasses

import pytest

from core.config import Config
from core.types import ConceptGraph, Document, IndexResult, QueryResult
from rag.base import RAGStrategy
from rag.factory import (REGISTRY, STRATEGY_INFO, StrategyProvider, build_by_key,
                        build_rag_strategy, is_grounded, list_strategies)
from tests.doubles import COGRAG_EXTRACTION_RESPONSES, FakeEmbedder, FakeLLM

STRATEGIES = list(REGISTRY)
GROUNDED = [k for k in REGISTRY if is_grounded(k)]

DOCS = [
    Document(content=("The Aurelia Institute studies rare alpine mosses. "
                      "Dr. Elm founded the institute beside the glacier."),
             title="aurelia"),
    Document(content=("Alpine mosses store water in specialized cells. "
                      "The institute catalogues them every spring."),
             title="mosses"),
]


def _cfg(tmp_path, strategy: str) -> Config:
    cfg = Config()
    cfg.rag = dataclasses.replace(cfg.rag, strategy=strategy)
    cfg.working_dir = str(tmp_path)
    return cfg


def _build(tmp_path, strategy: str) -> RAGStrategy:
    return build_rag_strategy(
        _cfg(tmp_path, strategy),
        llm_func=FakeLLM(COGRAG_EXTRACTION_RESPONSES), embedder=FakeEmbedder())


# ─── Registry / factory mechanics (the pluggability contract) ────────────────

def test_registry_and_picker_metadata_in_lockstep():
    assert set(REGISTRY) == set(STRATEGY_INFO)
    assert {"no_rag", "cograg_safe", "cograg_official"} <= set(REGISTRY)


def test_list_strategies_feeds_the_picker():
    rows = list_strategies()
    assert [r.key for r in rows] == list(REGISTRY)      # presentation order
    by_key = {r.key: r for r in rows}
    assert by_key["no_rag"].grounded is False           # ungrounded baseline flagged
    assert by_key["cograg_safe"].grounded is True
    assert all(r.display_name and r.description for r in rows)


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_factory_builds_and_name_matches_key(tmp_path, strategy):
    inst = _build(tmp_path, strategy)
    assert isinstance(inst, RAGStrategy)
    assert inst.name == strategy


def test_config_switch_swaps_concrete_class(tmp_path):
    """THE pluggability proof: same code path, different config key,
    different concrete strategy — nothing above the factory changed."""
    types = {s: type(_build(tmp_path / s, s)).__name__ for s in STRATEGIES}
    assert len(set(types.values())) == len(STRATEGIES)


def test_unknown_strategy_fails_loudly_naming_options(tmp_path):
    with pytest.raises(ValueError) as e:
        build_rag_strategy(_cfg(tmp_path, "does_not_exist"))
    for s in STRATEGIES:
        assert s in str(e.value)


def test_provider_caches_and_switches(tmp_path):
    """The runtime-picker mechanism: build-once-per-key, and flipping keys
    yields distinct strategies from one shared provider."""
    cfg = _cfg(tmp_path, "cograg_safe")
    provider = StrategyProvider(cfg, llm_func=FakeLLM(COGRAG_EXTRACTION_RESPONSES),
                                embedder=FakeEmbedder())
    a = provider.get("no_rag")
    b = provider.get("cograg_safe")
    assert a.name == "no_rag" and b.name == "cograg_safe"
    assert provider.get("no_rag") is a          # cached, not rebuilt
    with pytest.raises(ValueError):
        provider.get("nope")


# ─── Interface conformance — EVERY registered strategy, grounded or not ──────

@pytest.mark.parametrize("strategy", STRATEGIES)
async def test_index_returns_index_result(tmp_path, strategy):
    inst = _build(tmp_path, strategy)
    res = await inst.index("inst_1", DOCS)
    assert isinstance(res, IndexResult)
    assert res.namespace == "inst_1"
    assert res.documents == len(DOCS)
    assert res.backend == strategy


@pytest.mark.parametrize("strategy", STRATEGIES)
async def test_query_returns_query_result(tmp_path, strategy):
    inst = _build(tmp_path, strategy)
    res = await inst.query("inst_1", "Who founded the Aurelia Institute?")
    assert isinstance(res, QueryResult)
    assert res.backend == strategy
    assert res.namespace == "inst_1"
    assert isinstance(res.ok, bool)


@pytest.mark.parametrize("strategy", STRATEGIES)
async def test_concept_graph_shape(tmp_path, strategy):
    inst = _build(tmp_path, strategy)
    await inst.index("inst_1", DOCS)
    g = await inst.get_concept_graph("inst_1", "Aurelia Institute")
    assert isinstance(g, ConceptGraph)  # may be empty with a fake LLM


@pytest.mark.parametrize("strategy", STRATEGIES)
async def test_delete_namespace(tmp_path, strategy):
    inst = _build(tmp_path, strategy)
    await inst.index("inst_1", DOCS)
    assert await inst.delete_namespace("inst_1") is True


# ─── Grounding conformance — ONLY strategies that claim grounded=True ────────
# (No-RAG is deliberately excluded: it is ungrounded by design and answers
# everything, which is exactly why it must never be the production default.)

@pytest.mark.parametrize("strategy", GROUNDED)
async def test_grounded_index_produces_chunks(tmp_path, strategy):
    inst = _build(tmp_path, strategy)
    res = await inst.index("inst_1", DOCS)
    assert res.chunks >= 1


@pytest.mark.parametrize("strategy", GROUNDED)
async def test_grounded_empty_namespace_is_not_ok(tmp_path, strategy):
    """No corpus → no grounded answer → ok must be False, structurally.
    The mechanical floor of the hallucination gate (§12)."""
    inst = _build(tmp_path, strategy)
    res = await inst.query("inst_empty", "Who founded the Aurelia Institute?")
    assert res.ok is False


@pytest.mark.parametrize("strategy", GROUNDED)
async def test_grounded_namespace_isolation(tmp_path, strategy):
    """Content indexed in inst_1 must be invisible from inst_2 (§4 tenancy)."""
    inst = _build(tmp_path, strategy)
    await inst.index("inst_1", DOCS)
    res = await inst.query("inst_2", "Who founded the Aurelia Institute?")
    assert res.ok is False


async def test_no_rag_is_ungrounded_and_answers_anything(tmp_path):
    """The baseline's defining behavior — and the reason it's gated out of
    grounding conformance: it answers with no corpus at all."""
    inst = _build(tmp_path, "no_rag")
    res = await inst.query("inst_empty", "Who won the 2018 World Cup?")
    assert res.ok is True
    assert res.sources == []
    assert is_grounded("no_rag") is False


# ─── Router uses only the structural signal (§12) ────────────────────────────

async def test_router_out_of_scope_flag(tmp_path):
    """Router falls back to global and flags out_of_scope when the
    institutional query is not ok — using result.ok only, never answer text."""
    from rag.router import OUT_OF_SCOPE_DISCLAIMER, RAGRouter

    class Scripted(RAGStrategy):
        @property
        def name(self):
            return "scripted"

        async def index(self, namespace, documents):
            return IndexResult(namespace=namespace, documents=0, chunks=0,
                               backend="scripted")

        async def query(self, namespace, text, top_k=60):
            return QueryResult(answer=f"from-{namespace}", ok=(namespace == "global"),
                               backend="scripted", namespace=namespace)

        async def get_concept_graph(self, namespace, center, depth=2):
            return ConceptGraph(center=center)

        async def delete_namespace(self, namespace):
            return True

    router = RAGRouter(Scripted())
    r = await router.query_classroom("anything", "inst_1")
    assert r.out_of_scope is True
    assert r.source == "global"
    assert r.disclaimer == OUT_OF_SCOPE_DISCLAIMER
    assert r.result.answer == "from-global"
