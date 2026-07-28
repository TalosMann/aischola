"""RAGRouter — three-tier query strategy, ported from hyperscholar/rag/router.py
(§4, §11). Strategy-agnostic by design: it only ever calls
`strategy.query(namespace, text)`, so the routing logic is identical whichever
strategy the config selects.

Classroom: institutional DB primary → global fallback flagged out-of-scope.
Personal:  exam / research_paper → personal corpus only;
           textbook / general   → personal + global blended.
(query_personal ported per §11 even though v1's UI doesn't expose it yet.)
"""
from __future__ import annotations

from core.types import (GLOBAL_NS, CorpusCategory, QueryResult, RouterResult,
                        TenantNS)
from rag.base import RAGStrategy

OUT_OF_SCOPE_DISCLAIMER = (
    "This is outside your institution's database — please verify responses."
)

CORPUS_ONLY_CATEGORIES: set = {"exam", "research_paper"}


class RAGRouter:
    """Two-tier classroom routing.

    Institutional tier: the selected grounded strategy on the institution's
    corpus. If it declines (ok=False), the query is outside the corpus and we
    fall back to the GLOBAL BASELINE.

    Global baseline = a base LLM with no specific corpus (the `no_rag`
    strategy), passed as `global_strategy`. Its answer is always flagged
    out_of_scope=True with a disclaimer — a flagged fallback, never a silent
    hallucination (§1/§2.4). If no global_strategy is given, the router reuses
    the institutional strategy against the global namespace (legacy behavior).
    """

    def __init__(self, strategy: RAGStrategy,
                 global_strategy: RAGStrategy | None = None,
                 global_ns: TenantNS = GLOBAL_NS, min_sources: int = 1):
        self.strategy = strategy
        self.global_strategy = global_strategy
        self.global_ns = global_ns
        self.min_sources = min_sources

    def _sufficient(self, result: QueryResult) -> bool:
        # Structural signal only (§12) — never substring-matching answer text.
        return result.ok

    def _global(self) -> RAGStrategy:
        return self.global_strategy or self.strategy

    # ── Classroom mode ────────────────────────────────────────────────────────
    async def query_classroom(self, text: str, inst_ns: TenantNS,
                              top_k: int = 60) -> RouterResult:
        result = await self.strategy.query(inst_ns, text, top_k=top_k)
        if self._sufficient(result):
            return RouterResult(result=result, source="institutional",
                                out_of_scope=False)
        fallback = await self._global().query(self.global_ns, text, top_k=top_k)
        return RouterResult(result=fallback, source="global", out_of_scope=True,
                            disclaimer=OUT_OF_SCOPE_DISCLAIMER)

    # ── Personal mode ─────────────────────────────────────────────────────────
    async def query_personal(self, text: str, personal_ns: TenantNS,
                             category: CorpusCategory = "general",
                             top_k: int = 60) -> RouterResult:
        if category in CORPUS_ONLY_CATEGORIES:
            result = await self.strategy.query(personal_ns, text, top_k=top_k)
            return RouterResult(result=result, source="personal",
                                out_of_scope=not result.ok)
        personal = await self.strategy.query(personal_ns, text, top_k=top_k)
        glob = await self._global().query(self.global_ns, text, top_k=top_k)
        return RouterResult(result=self._merge(personal, glob), source="blended",
                            out_of_scope=False)

    def _merge(self, personal: QueryResult, glob: QueryResult) -> QueryResult:
        """Personal corpus leads; global supplements. If only one side answered,
        return it; if both, concatenate with the personal answer first."""
        if personal.ok and not glob.ok:
            return personal
        if glob.ok and not personal.ok:
            return glob
        if not personal.ok and not glob.ok:
            return personal
        return QueryResult(
            answer=(f"{personal.answer}\n\n— Broader context from the global "
                    f"knowledge base —\n{glob.answer}"),
            sources=personal.sources + glob.sources,
            backend=personal.backend,
            namespace=personal.namespace,
            mode=f"{personal.mode}+global",
            ok=True,
        )
