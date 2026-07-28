"""NoRAGStrategy — ungrounded baseline: answer straight from the LLM, no corpus.

This is the classic "RAG vs no-RAG" comparison arm. It performs NO retrieval and
NO grounding: the answer is whatever the language model produces from its own
parametric knowledge, so it will confidently answer questions the corpus never
covered.

⚠ NOT hallucination-resistant. It is deliberately ungrounded (grounded=False in
the registry) and is excluded from the out-of-scope decline gate (§10/§12),
because declining is exactly what it does not do. Offer it as a selectable
comparison option; never as the student-facing production default.
"""
from __future__ import annotations

from typing import Callable

from core.types import (ConceptGraph, Document, IndexResult, QueryResult,
                        TenantNS)
from rag.base import RAGStrategy


class NoRAGStrategy(RAGStrategy):
    _name = "no_rag"

    def __init__(self, *, llm_func: Callable, embedder=None, working_dir: str = "."):
        # embedder/working_dir accepted for a uniform factory signature; unused —
        # No-RAG neither embeds nor persists anything.
        self._llm = llm_func

    @property
    def name(self) -> str:
        return self._name

    async def index(self, namespace: TenantNS, documents: list[Document]) -> IndexResult:
        # No retrieval index is built; report the documents seen, zero chunks.
        return IndexResult(namespace=namespace, documents=len(documents),
                           chunks=0, backend=self.name,
                           detail={"note": "no_rag builds no index"})

    async def query(self, namespace: TenantNS, text: str, top_k: int = 60) -> QueryResult:
        try:
            answer = await self._llm(text)
        except Exception as e:
            return QueryResult(answer="", backend=self.name, namespace=namespace,
                               mode="no_rag", ok=False,
                               raw={"error": f"{type(e).__name__}: {e}"})
        answer = answer or ""
        # ok reflects "the model produced text", NOT "grounded in a corpus" —
        # No-RAG has no grounding signal to offer, and never sources (§12).
        return QueryResult(answer=answer, sources=[], backend=self.name,
                           namespace=namespace, mode="no_rag",
                           ok=bool(answer.strip()))

    async def get_concept_graph(self, namespace: TenantNS, center: str,
                                depth: int = 2) -> ConceptGraph:
        return ConceptGraph(center=center)  # no structure without retrieval

    async def delete_namespace(self, namespace: TenantNS) -> bool:
        return True  # nothing persisted
