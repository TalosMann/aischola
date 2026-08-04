r"""CogRAGSafeStrategy — RAGStrategy adapter for the zero-hallucination pipeline.

Ported from hyperscholar/cograg_safe/backend.py
(snapshot 2026-07-23 16:22 — see BUILD_NOTES on source-repo concurrency).

Indexing, storage, and the concept graph delegate to the vendored Cog-RAG
(via CogRAGOfficialStrategy) — nothing there changes. Only QUERY is replaced:
Cog-RAG's drift-prone synthesis prompts are dead code on this path; answers go
through bind -> hybrid retrieve -> assert -> verify (R1/R2) -> compose.
The decline path is structural (`decision != "SERVE"`), never substring
matching — §12-compliant by construction.
"""
from __future__ import annotations

import os
import re
from typing import Callable

from core.types import (ConceptGraph, Document, IndexResult, QueryResult,
                        SourceRef, TenantNS)
from rag.base import RAGStrategy
from rag.strategies.cograg_official import CogRAGOfficialStrategy
from rag.strategies.cograg_safe.evidence import EvidencePack

# The composed answer embeds provenance inline as [chunk-…, rel-N] for the
# testbed; strip it for presentation — the same provenance is returned
# structurally in QueryResult.sources, so nothing is lost.
_PROVENANCE_RE = re.compile(
    r"[ \t]*\[(?:chunk-[0-9a-f]+|rel-\d+)(?:\s*,\s*(?:chunk-[0-9a-f]+|rel-\d+))*\]")


def _strip_provenance(text: str) -> str:
    cleaned = _PROVENANCE_RE.sub("", text or "")
    # tidy any doubled spaces left where an inline citation was removed
    return re.sub(r"[ \t]{2,}", " ", cleaned)
from rag.strategies.cograg_safe.pipeline import safe_answer

DECLINE_TEXT = "The source material does not contain an answer to this question."


class CogRAGSafeStrategy(RAGStrategy):
    _name = "cograg_safe"

    def __init__(self, *, llm_func: Callable, embedder,
                 working_dir: str = ".",
                 fail_markers: list[str] | None = None):
        self._llm = llm_func
        self._inner = CogRAGOfficialStrategy(
            llm_func=llm_func, embedder=embedder, working_dir=working_dir,
            fail_markers=fail_markers)
        self._working_dir = working_dir
        self._packs: dict[str, EvidencePack] = {}

    @property
    def name(self) -> str:
        return self._name

    def _pack(self, namespace: TenantNS) -> EvidencePack:
        if namespace not in self._packs:
            runtime = os.path.join(self._working_dir, "cograg_official")
            self._packs[namespace] = EvidencePack.load(runtime, namespace)
        return self._packs[namespace]

    def invalidate(self, namespace: TenantNS) -> None:
        self._packs.pop(namespace, None)

    async def index(self, namespace: TenantNS, documents: list[Document]) -> IndexResult:
        res = await self._inner.index(namespace, documents)
        self.invalidate(namespace)          # pack is stale after new content
        # Restamp: the result is served BY this strategy (adaptation from
        # source, which leaked the inner strategy's name through).
        res.backend = self.name
        return res

    async def query(self, namespace: TenantNS, text: str, top_k: int = 60) -> QueryResult:
        try:
            # Inside the guard (adaptation from source): an unindexed
            # namespace must be a structural decline, not an exception —
            # the router queries `global` unconditionally on fallback.
            pack = self._pack(namespace)
            rag = self._inner._rag(namespace)
            r = await safe_answer(pack, rag, self._llm, text)
        except Exception as e:
            return QueryResult(answer=DECLINE_TEXT, backend=self.name,
                               namespace=namespace, mode="safe", ok=False,
                               raw={"error": f"{type(e).__name__}: {e}"})
        ok = r["decision"] == "SERVE"
        sources = [SourceRef(chunk_id=cid, doc_id="", score=0.0,
                             excerpt=pack.chunks.get(cid, "")[:240])
                   for cid in r.get("evidence_chunks", [])[:5]]
        return QueryResult(answer=_strip_provenance(r["answer"]), sources=sources,
                           backend=self.name,
                           namespace=namespace, mode="safe", ok=ok,
                           raw={k: r[k] for k in
                                ("intent", "mentions", "verified_relations",
                                 "rejected_relations", "verified_facts", "dropped_facts",
                                 "n_relations_asserted", "residual_flagged")
                                if k in r})

    async def retrieve_context(self, namespace: TenantNS, text: str,
                               top_k: int = 8) -> str:
        # Fast path delegates to the vendored store (no verify pipeline). The
        # strict gate stays on `query`, used by chat.
        return await self._inner.retrieve_context(namespace, text, top_k)

    async def get_concept_graph(self, namespace: TenantNS, center: str,
                                depth: int = 2) -> ConceptGraph:
        return await self._inner.get_concept_graph(namespace, center, depth)

    async def delete_namespace(self, namespace: TenantNS) -> bool:
        self.invalidate(namespace)
        return await self._inner.delete_namespace(namespace)
