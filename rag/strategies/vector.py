"""VectorStrategy — plain vector RAG: chunk + embed + cosine top-k retrieval.

The fast tier. Unlike cograg/hyperrag it does **no LLM entity/relation
extraction**, so indexing is just chunking + bge-m3 embedding — minutes, not
hours. It's fully grounded and implements the whole RAGStrategy contract, so
lessons/games/sessions/structure/diagnostic (which all use `retrieve_context`)
AND chat (a grounded top-k → compose `query`) work immediately. The only thing it
lacks vs the graph strategies is multi-hop hypergraph reasoning in chat.

Store: one nano-vectordb file per namespace under working_dir/vector/<ns>/, the
same file-storage pattern as the vendored engines.
"""
from __future__ import annotations

import hashlib
import os
import shutil
from typing import Callable

import numpy as np

from core.logging import get_logger
from core.types import (ConceptGraph, Document, IndexResult, QueryResult,
                        SourceRef, TenantNS)
from rag.base import RAGStrategy

log = get_logger("schola.vector")

_ENC = None


def _enc():
    global _ENC
    if _ENC is None:
        import tiktoken
        _ENC = tiktoken.get_encoding("cl100k_base")
    return _ENC


def _chunk(text: str, size: int = 1024, overlap: int = 96) -> list[str]:
    toks = _enc().encode(text or "")
    out, i = [], 0
    while i < len(toks):
        out.append(_enc().decode(toks[i:i + size]).strip())
        if i + size >= len(toks):
            break
        i += size - overlap
    return [c for c in out if c]


FAIL = "The corpus does not contain information to answer that."

ANSWER_PROMPT = """Answer the QUESTION using ONLY the CONTEXT below. Do not use outside
knowledge. If the CONTEXT does not contain the answer, reply EXACTLY: {fail}

CONTEXT:
{context}

QUESTION: {question}"""


class VectorStrategy(RAGStrategy):
    _name = "vector"

    def __init__(self, *, llm_func: Callable, embedder, working_dir: str = ".",
                 top_k: int = 8):
        self._llm = llm_func
        self._embedder = embedder
        self._working_dir = working_dir
        self._top_k = top_k
        self._dbs: dict[str, object] = {}

    @property
    def name(self) -> str:
        return self._name

    def _db(self, namespace: TenantNS):
        if namespace not in self._dbs:
            from nano_vectordb import NanoVectorDB
            d = os.path.join(self._working_dir, self._name, namespace)
            os.makedirs(d, exist_ok=True)
            self._dbs[namespace] = NanoVectorDB(
                self._embedder.embedding_dim,
                storage_file=os.path.join(d, "vdb_chunks.json"))
        return self._dbs[namespace]

    async def _embed(self, texts: list[str]) -> np.ndarray:
        rows = []
        for i in range(0, len(texts), 256):
            rows.append(np.asarray(await self._embedder(texts[i:i + 256]),
                                   dtype=np.float32))
        return np.vstack(rows) if rows else np.zeros((0, self._embedder.embedding_dim),
                                                     dtype=np.float32)

    async def index(self, namespace: TenantNS, documents: list[Document]) -> IndexResult:
        db = self._db(namespace)
        chunks, docs = [], []
        for doc in documents:
            for ch in _chunk(doc.content):
                chunks.append(ch)
                docs.append(doc.title or "")
        if chunks:
            vecs = await self._embed(chunks)
            db.upsert([{"__id__": hashlib.md5((namespace + c).encode("utf-8", "ignore")).hexdigest(),
                        "__vector__": v, "content": c, "doc": d}
                       for c, v, d in zip(chunks, vecs, docs)])
            db.save()
        log.info("vector.indexed", namespace=namespace, documents=len(documents),
                 chunks=len(chunks))
        return IndexResult(namespace=namespace, documents=len(documents),
                           chunks=len(chunks), backend=self.name)

    async def _search(self, namespace: TenantNS, text: str, top_k: int) -> list[dict]:
        try:
            db = self._db(namespace)
            qv = (await self._embed([text]))[0]
            return db.query(qv, top_k=top_k) or []
        except Exception:
            return []

    async def retrieve_context(self, namespace: TenantNS, text: str,
                               top_k: int = 8) -> str:
        hits = await self._search(namespace, text, top_k)
        return "\n\n".join((h.get("content") or "").strip()
                           for h in hits if h.get("content")).strip()

    async def query(self, namespace: TenantNS, text: str, top_k: int = 60) -> QueryResult:
        hits = await self._search(namespace, text, min(top_k, 12))
        if not hits:                              # no corpus support → structural ok=False
            return QueryResult(answer="", backend=self.name, namespace=namespace,
                               mode="vector", ok=False)
        context = "\n\n".join((h.get("content") or "") for h in hits)[:12000]
        answer = (await self._llm(ANSWER_PROMPT.format(context=context, question=text,
                                                       fail=FAIL)) or "").strip()
        ok = bool(answer) and FAIL not in answer
        sources = [SourceRef(chunk_id=h["__id__"], doc_id=h.get("doc", ""),
                             score=float(h.get("__metrics__", 0.0)),
                             excerpt=(h.get("content") or "")[:240]) for h in hits[:5]]
        return QueryResult(answer=answer, sources=sources, backend=self.name,
                           namespace=namespace, mode="vector", ok=ok)

    async def get_concept_graph(self, namespace: TenantNS, center: str,
                                depth: int = 2) -> ConceptGraph:
        # No entity graph in the fast tier (that's what the graph strategies add).
        return ConceptGraph(center=center)

    async def delete_namespace(self, namespace: TenantNS) -> bool:
        self._dbs.pop(namespace, None)
        shutil.rmtree(os.path.join(self._working_dir, self._name, namespace),
                      ignore_errors=True)
        return True
