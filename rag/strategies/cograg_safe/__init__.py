"""cograg_safe — zero-hallucination strategy, ported from
hyperscholar/cograg_safe/ (discovered in the testbed's registry; not in the
original spec — see BUILD_NOTES Phase 0/2).

Indexing, storage, and the concept graph delegate to the vendored Cog-RAG via
CogRAGOfficialStrategy; only QUERY is replaced with a verify-then-compose
pipeline (bind → hybrid retrieve → assert → verify R1/R2 → compose) whose
decline path is structural — §12-compliant by construction.
"""
from rag.strategies.cograg_safe.backend import CogRAGSafeStrategy

__all__ = ["CogRAGSafeStrategy"]
