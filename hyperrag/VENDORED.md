# Vendored: Hyper-RAG

This package is a **vendored copy** of the upstream HyperRAG implementation
(iMoonLab / Hyper-RAG) — a hypergraph RAG engine (entities + relations stored as
hyperedges). It is copied here **unmodified** so the `hyperrag` RAG strategy
(`rag/strategies/hyperrag.py`) can wrap it, exactly as `cograg/` is vendored for
the `cograg_official` / `cograg_safe` strategies.

- **Do not edit these files.** Fixes/adaptations live in the wrapper
  (`rag/strategies/hyperrag.py`), never here — so re-vendoring a newer upstream
  is a clean copy.
- Dependencies (`hyperdb` = hypergraph-db, `nano-vectordb`, `openai`, `tiktoken`,
  `tenacity`, `numpy`, `aiohttp`) are already declared in `pyproject.toml` and
  shared with the vendored `cograg` package.
- The engine uses its own file-based storage (JsonKVStorage + NanoVectorDBStorage
  + HypergraphStorage) under a per-namespace working dir; the LLM + embedder are
  injected by the wrapper (Schola's shared providers), so no OpenAI key is needed.
