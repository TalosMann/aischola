"""Deterministic test doubles for the plugin conformance suites (§3).

These are TEST FIXTURES, not product code — §11 forbids porting the testbed's
HashEmbedder/StubLLM into the product; conformance suites inject their own
doubles through the factory's injection points instead.
"""
from __future__ import annotations

import hashlib
import re

import numpy as np

from core.types import (ConceptGraph, Document, IndexResult, QueryResult,
                        SourceRef, TenantNS)
from rag.base import RAGStrategy


class FakeEmbedder:
    """Deterministic bag-of-hashed-words embedding. Texts sharing vocabulary
    land near each other in cosine space — enough to exercise retrieval
    mechanics without a model download."""

    def __init__(self, dim: int = 64):
        self.embedding_dim = dim
        self.max_token_size = 8192

    def _one(self, text: str) -> np.ndarray:
        vec = np.zeros(self.embedding_dim, dtype=np.float32)
        for tok in re.findall(r"[a-z0-9]+", text.lower()):
            h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
            sign = 1.0 if (h >> 8) % 2 == 0 else -1.0
            vec[h % self.embedding_dim] += sign
        n = np.linalg.norm(vec)
        return vec / n if n > 0 else vec

    async def __call__(self, texts: list[str]) -> np.ndarray:
        return np.stack([self._one(t) for t in texts])


# Canned replies for the vendored Cog-RAG extraction prompts (format per
# cograg/prompt.py: tuple delimiter " | ", completion "<|COMPLETE|>").
# Ordered dict: gleaning/loop prompts must match before the main extraction.
COGRAG_EXTRACTION_RESPONSES = {
    "MANY entities were missed": "<|COMPLETE|>",
    "been missed": "no",
    "Low-order Hyperedge": (
        '("Entity" | AURELIA INSTITUTE | organization | '
        'Institute that studies rare alpine mosses | founded beside the glacier)\n'
        '("Entity" | DR. ELM | person | Founder of the Aurelia Institute | '
        'works beside the glacier)\n'
        '("Low-order Hyperedge" | AURELIA INSTITUTE | DR. ELM | '
        'Dr. Elm founded the Aurelia Institute | founding | 9)\n'
        "<|COMPLETE|>"),
    'Format each theme as ("theme"': (
        '("theme" | The material describes an institute studying alpine mosses.)\n'
        '("key_entity" | AURELIA INSTITUTE | organization | '
        'Institute studying mosses | 9)\n'
        "<|COMPLETE|>"),
}


class FakeLLM:
    """Canned-response async LLM. Keys are substrings matched against the
    prompt; default reply is deliberately structure-free so extraction paths
    produce empty structures rather than fabricated ones."""

    def __init__(self, responses: dict[str, str] | None = None,
                 default: str = "none"):
        self.responses = responses or {}
        self.default = default
        self.calls: list[str] = []

    async def __call__(self, prompt, system_prompt=None, history_messages=[],
                       hashing_kv=None, **kwargs) -> str:
        self.calls.append(prompt)
        for key, resp in self.responses.items():
            if key in prompt or (system_prompt and key in system_prompt):
                return resp
        return self.default


class FakeGroundedStrategy(RAGStrategy):
    """In-memory grounded strategy for pipeline tests: stores indexed documents
    per namespace and answers ONLY from stored content (ok=False when the query
    terms aren't found). Network-free — lets the ingestion pipeline be tested
    end-to-end (upload → index → queryable) deterministically."""

    def __init__(self, mode: str = ""):
        self.store: dict[str, list[Document]] = {}
        self._mode = mode          # set "safe" to exercise chat naturalize path

    @property
    def name(self) -> str:
        return "fake_grounded"

    async def index(self, namespace: TenantNS, documents: list[Document]) -> IndexResult:
        self.store.setdefault(namespace, []).extend(documents)
        return IndexResult(namespace=namespace, documents=len(documents),
                           chunks=len(documents), backend=self.name)

    async def query(self, namespace: TenantNS, text: str, top_k: int = 60) -> QueryResult:
        docs = self.store.get(namespace, [])
        terms = {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3}
        for d in docs:
            body = d.content.lower()
            if any(t in body for t in terms):
                return QueryResult(answer=f"From the corpus: {d.content[:160]}",
                                   sources=[SourceRef(chunk_id="c0", doc_id=d.title,
                                                      excerpt=d.content[:160])],
                                   backend=self.name, namespace=namespace,
                                   mode=self._mode, ok=True)
        return QueryResult(answer="", backend=self.name, namespace=namespace,
                           mode=self._mode, ok=False)

    async def retrieve_context(self, namespace, text, top_k=8) -> str:
        """Fast-path source: concatenated content of stored docs whose text
        shares a query term (mirrors `query`'s matching, minus the pipeline)."""
        docs = self.store.get(namespace, [])
        terms = {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3}
        hits = [d.content for d in docs
                if any(t in d.content.lower() for t in terms)]
        return "\n\n".join(hits[:top_k])

    async def get_concept_graph(self, namespace, center, depth=2) -> ConceptGraph:
        return ConceptGraph(center=center)

    async def delete_namespace(self, namespace: TenantNS) -> bool:
        self.store.pop(namespace, None)
        return True


# A well-formed synthesis JSON reply for the ContentSynthesizer's prompt —
# lets the lesson pipeline run network-free.
SYNTHESIS_JSON = (
    '{"script": "Mitochondria produce most of the cell\'s ATP, its energy '
    'currency.", "qa_pairs": ['
    '{"question": "What is the powerhouse of the cell?", "answer": "mitochondria", '
    '"distractors": ["nucleus", "ribosome"]}, '
    '{"question": "What molecule stores cellular energy?", "answer": "ATP", '
    '"distractors": ["DNA", "RNA"]}]}')


class FakeProvider:
    """StrategyProvider stand-in. Either one strategy for every key, or a
    per-key map (so the institutional tier and the global/no_rag tier can be
    different fakes)."""

    def __init__(self, strategy: RAGStrategy | None = None, *,
                 by_key: dict[str, RAGStrategy] | None = None,
                 llm: "FakeLLM | None" = None):
        self._single = strategy
        self._by_key = by_key or {}
        self._llm = llm or FakeLLM()

    def get(self, key: str) -> RAGStrategy:
        if key in self._by_key:
            return self._by_key[key]
        if self._single is not None:
            return self._single
        raise ValueError(f"Unknown rag.strategy '{key}'")

    def llm(self):
        """Shared utility LLM (chat condense / synthesis) — mirrors
        StrategyProvider.llm()."""
        return self._llm

    def llm_available(self) -> bool:
        return True                              # the fake always "has" an LLM
