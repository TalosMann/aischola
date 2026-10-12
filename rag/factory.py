"""Factory + registry for the RAG strategy plugin surface (§3).

The one-line strategy swap lives here. Adding a strategy is one REGISTRY line
plus one STRATEGY_INFO line; nothing above the factory ever names a concrete
class. `list_strategies()` feeds the runtime picker (the dropdown/table);
`StrategyProvider` builds each selected strategy once and caches it, sharing a
single embedder + LLM across all of them so switching at runtime is cheap.

Builders import lazily so app startup never loads torch/vendored engines —
strategies are constructed only when actually requested.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from core.config import Config
from rag.base import RAGStrategy


# ── builders ──────────────────────────────────────────────────────────────────

def _build_no_rag(cfg: Config, *, llm_func=None, embedder=None) -> RAGStrategy:
    from rag.strategies.no_rag import NoRAGStrategy
    if llm_func is None:
        from core.llm import build_llm_func
        llm_func = build_llm_func(cfg.llm, budget_usd=cfg.limits.budget_usd)
    return NoRAGStrategy(llm_func=llm_func)  # no embedder needed


def _build_cograg_safe(cfg: Config, *, llm_func=None, embedder=None) -> RAGStrategy:
    from rag.strategies.cograg_safe import CogRAGSafeStrategy
    llm_func, embedder = _common(cfg, llm_func, embedder)
    return CogRAGSafeStrategy(llm_func=llm_func, embedder=embedder,
                              working_dir=cfg.working_dir)


def _build_cograg_official(cfg: Config, *, llm_func=None, embedder=None) -> RAGStrategy:
    from rag.strategies.cograg_official import CogRAGOfficialStrategy
    llm_func, embedder = _common(cfg, llm_func, embedder)
    return CogRAGOfficialStrategy(llm_func=llm_func, embedder=embedder,
                                  working_dir=cfg.working_dir)


def _build_vector(cfg: Config, *, llm_func=None, embedder=None) -> RAGStrategy:
    from rag.strategies.vector import VectorStrategy
    llm_func, embedder = _common(cfg, llm_func, embedder)
    return VectorStrategy(llm_func=llm_func, embedder=embedder,
                          working_dir=cfg.working_dir, top_k=cfg.rag.top_k)


def _build_hyperrag(cfg: Config, *, llm_func=None, embedder=None) -> RAGStrategy:
    from rag.strategies.hyperrag import HyperRAGStrategy
    llm_func, embedder = _common(cfg, llm_func, embedder)
    return HyperRAGStrategy(llm_func=llm_func, embedder=embedder,
                            working_dir=cfg.working_dir)


def _common(cfg: Config, llm_func, embedder):
    if embedder is None:
        from core.embedder import build_embedder
        embedder = build_embedder(cfg.embedding)
    if llm_func is None:
        from core.llm import build_llm_func
        llm_func = build_llm_func(cfg.llm, budget_usd=cfg.limits.budget_usd)
    return llm_func, embedder


# ── registry + picker metadata ────────────────────────────────────────────────

@dataclass(frozen=True)
class StrategyInfo:
    key: str
    display_name: str
    grounded: bool          # False → ungrounded baseline, NOT hallucination-resistant
    description: str


# Order here is the order the picker/table presents.
REGISTRY: dict[str, Callable[..., RAGStrategy]] = {
    "no_rag": _build_no_rag,
    "vector": _build_vector,
    "cograg_safe": _build_cograg_safe,
    "cograg_official": _build_cograg_official,
    "hyperrag": _build_hyperrag,
}

STRATEGY_INFO: dict[str, StrategyInfo] = {
    "no_rag": StrategyInfo(
        key="no_rag", display_name="No-RAG", grounded=False,
        description=("Answers directly from the language model with no corpus "
                     "retrieval. Ungrounded comparison baseline — NOT "
                     "hallucination-resistant; may fabricate. Not for the "
                     "student-facing default.")),
    "vector": StrategyInfo(
        key="vector", display_name="Vector (fast)", grounded=True,
        description=("Plain vector RAG: chunk + embed + cosine retrieval, no LLM "
                     "entity extraction — so it indexes in MINUTES and is usable "
                     "immediately. Grounded top-k retrieval; lacks the multi-hop "
                     "graph reasoning the Cog-RAG/HyperRAG strategies add in chat.")),
    "cograg_safe": StrategyInfo(
        key="cograg_safe", display_name="Cog-RAG (Safe)", grounded=True,
        description=("Cog-RAG retrieval with verify-then-compose grounding: "
                     "declines when the corpus does not support an answer. "
                     "The recommended grounded default.")),
    "cograg_official": StrategyInfo(
        key="cograg_official", display_name="Cog-RAG (Official)", grounded=True,
        description=("The unmodified official Cog-RAG. Strong retrieval, but on "
                     "weaker models it may answer out-of-scope questions from "
                     "world knowledge — select for comparison, verify grounding "
                     "before production use.")),
    "hyperrag": StrategyInfo(
        key="hyperrag", display_name="HyperRAG", grounded=True,
        description=("Hypergraph RAG (iMoonLab/Hyper-RAG): entities and relations "
                     "stored as hyperedges for high-order retrieval. Like Cog-RAG "
                     "(Official), its refusal is engine-phrasing-based — verify "
                     "grounding before production use.")),
}

# Keep the two tables in lockstep — a strategy without picker metadata (or vice
# versa) is a wiring bug; the factory test asserts this holds.
assert set(REGISTRY) == set(STRATEGY_INFO), "REGISTRY / STRATEGY_INFO out of sync"


def list_strategies() -> list[StrategyInfo]:
    """Rows for the runtime picker, in presentation order."""
    return [STRATEGY_INFO[k] for k in REGISTRY]


def is_grounded(key: str) -> bool:
    return STRATEGY_INFO[key].grounded


# Grounded strategies that build an LLM-extracted graph (the slow, background
# tier). `vector` is grounded but graph-free (the fast tier); `no_rag` is
# ungrounded. Used by two-phase ingestion (Phase F).
GRAPH_STRATEGIES = frozenset({"cograg_safe", "cograg_official", "hyperrag"})


def is_graph(key: str) -> bool:
    return key in GRAPH_STRATEGIES


# ── construction ──────────────────────────────────────────────────────────────

def build_rag_strategy(cfg: Config, *, llm_func=None, embedder=None) -> RAGStrategy:
    """Build the strategy named by cfg.rag.strategy (the default selection).
    `llm_func` / `embedder` injection points exist for conformance tests;
    production callers pass config only. For runtime picking, use a
    StrategyProvider instead of calling this per request."""
    return build_by_key(cfg, cfg.rag.strategy, llm_func=llm_func, embedder=embedder)


def build_by_key(cfg: Config, key: str, *, llm_func=None, embedder=None) -> RAGStrategy:
    if key not in REGISTRY:
        raise ValueError(
            f"Unknown rag.strategy '{key}'. "
            f"Registered: {', '.join(REGISTRY)}")
    return REGISTRY[key](cfg, llm_func=llm_func, embedder=embedder)


def build_router(cfg: Config, *, llm_func=None, embedder=None):
    from rag.router import RAGRouter
    strategy = build_rag_strategy(cfg, llm_func=llm_func, embedder=embedder)
    return RAGRouter(strategy, min_sources=cfg.rag.min_sources)


class StrategyProvider:
    """Runtime strategy switcher. Builds each requested strategy once and caches
    it, sharing one embedder + one LLM across all grounded strategies so
    flipping the picker doesn't reload bge-m3. Lives in app state (Phase 4)."""

    def __init__(self, cfg: Config, *, llm_func=None, embedder=None):
        self._cfg = cfg
        self._llm = llm_func
        self._embedder = embedder
        self._cache: dict[str, RAGStrategy] = {}

    def _llm_func(self):
        if self._llm is None:
            from core.llm import build_llm_func
            self._llm = build_llm_func(self._cfg.llm,
                                       budget_usd=self._cfg.limits.budget_usd)
        return self._llm

    def _embedder_func(self):
        if self._embedder is None:
            from core.embedder import build_embedder
            self._embedder = build_embedder(self._cfg.embedding)
        return self._embedder

    def llm(self):
        """The shared LLM func — reused by content synthesis so the whole
        request path shares one client/cache."""
        return self._llm_func()

    def llm_available(self) -> bool:
        """Can this provider actually reach an LLM? Used to pre-check work that
        needs one (corpus indexing) before starting it."""
        if self._llm is not None:
            return True
        from core.llm import llm_available as _avail
        return _avail(self._cfg.llm)

    def get(self, key: str) -> RAGStrategy:
        if key not in REGISTRY:
            raise ValueError(
                f"Unknown rag.strategy '{key}'. Registered: {', '.join(REGISTRY)}")
        if key not in self._cache:
            embedder = self._embedder_func() if is_grounded(key) else None
            self._cache[key] = REGISTRY[key](
                self._cfg, llm_func=self._llm_func(), embedder=embedder)
        return self._cache[key]
