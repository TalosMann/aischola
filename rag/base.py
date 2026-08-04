"""RAGStrategy — the contract every retrieval strategy must satisfy (§6.1).

Identical in shape to HyperScholar's RAGBackend ABC: ported strategies need
zero interface changes, only production (Postgres-only) storage wiring.
The router and everything above it only ever sees this interface, so swapping
strategies is a config change, never a code change.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from core.types import ConceptGraph, Document, IndexResult, QueryResult, TenantNS


class RAGStrategy(ABC):
    """One instance serves every tenant namespace, isolated by `namespace` args."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Stable identifier, e.g. 'cograg_official'."""

    @abstractmethod
    async def index(self, namespace: TenantNS, documents: list[Document]) -> IndexResult:
        """Ensure chunks/embeddings exist in shared content, then build this
        strategy's structural overlay for the namespace."""

    @abstractmethod
    async def query(self, namespace: TenantNS, text: str, top_k: int = 60) -> QueryResult:
        """Answer using this strategy, grounded in the namespace's corpus.
        `ok=False` when no grounded answer was possible — this signal must be
        structural and trustworthy (§12), not substring-matched."""

    async def retrieve_context(self, namespace: TenantNS, text: str,
                               top_k: int = 8) -> str:
        """Raw grounded context (concatenated top-k chunk text) for FAST
        lesson/game/test synthesis — one vector query, NO verification pipeline.
        Used by lessons, question generation, and teach-the-AI references, NOT by
        chat (which keeps the strict per-claim gate via `query`). Default: no
        corpus context; corpus-backed strategies override."""
        return ""

    @abstractmethod
    async def get_concept_graph(self, namespace: TenantNS, center: str,
                                depth: int = 2) -> ConceptGraph:
        """Local concept topology around `center` — feeds the Poincaré sphere."""

    @abstractmethod
    async def delete_namespace(self, namespace: TenantNS) -> bool:
        """Remove this strategy's structure for the namespace.
        Never touches shared content chunks."""
