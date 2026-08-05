"""Ingestion service — the single background entry point (ADR 0001).

`run_ingestion` is scheduled as a FastAPI BackgroundTask after an upload. It
owns the corpus-status state machine (indexing → ready | failed) and calls the
active RAG strategy's index() for the corpus's institutional namespace. Moving
to a real task queue later = enqueue THIS function instead of scheduling it;
nothing else changes.

Deliberately synchronous-callable and dependency-light (takes plain values +
the app state), so it is drivable from a test without an HTTP layer.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from sqlalchemy import select

from core.logging import get_logger
from core.types import inst_ns
from db.models import Corpus, CorpusDocument
from ingestion.loader import load_corpus

log = get_logger("schola.ingestion.service")


def run_ingestion(app_state, corpus_id: int, source_ref: str,
                  institution_id: int, category: str = "general",
                  strategy_key: str | None = None) -> None:
    """BackgroundTask target (sync). Runs the async pipeline to completion on
    its own event loop so it is safe both as a BackgroundTask and from a test."""
    asyncio.run(_run(app_state, corpus_id, source_ref, institution_id,
                     category, strategy_key))


async def _run(app_state, corpus_id, source_ref, institution_id, category,
               strategy_key) -> None:
    sessionmaker = app_state.sessionmaker
    provider = app_state.provider
    key = strategy_key or app_state.cfg.rag.strategy
    namespace = inst_ns(institution_id)

    # Parse + index OUTSIDE the DB transaction (slow, network); the DB session
    # is opened only to flip status and record documents.
    try:
        docs = load_corpus(source_ref, category=category)
        if not docs:
            _fail(sessionmaker, corpus_id,
                  reason="no extractable text (empty or scanned file?)")
            return
        strategy = provider.get(key)
        result = await strategy.index(namespace, docs)
        _finish(sessionmaker, corpus_id, source_ref, docs=len(docs),
                chunks=result.chunks, strategy=key)
        log.info("ingestion.ready", corpus_id=corpus_id, namespace=namespace,
                 documents=len(docs), chunks=result.chunks, strategy=key)
        # Build the lesson structure (Poincaré ball feed), then warm the per-topic
        # content cache (D-4). Non-fatal: a corpus is 'ready' and queryable even
        # if structure/precompute fails.
        try:
            await _build_structure(app_state, corpus_id, docs)
            from lessons.content import precompute_corpus
            await precompute_corpus(app_state, corpus_id, institution_id,
                                    strategy_key=key)
        except Exception as e:
            log.warning("ingestion.structure_failed", corpus_id=corpus_id,
                        error=f"{type(e).__name__}: {e}")
    except Exception as e:
        log.exception("ingestion.failed", corpus_id=corpus_id,
                      error=f"{type(e).__name__}: {e}")
        _fail(sessionmaker, corpus_id, reason=f"{type(e).__name__}: {e}")


def _finish(sessionmaker, corpus_id, source_ref, *, docs, chunks, strategy):
    with sessionmaker() as db:
        corpus = db.get(Corpus, corpus_id)
        if corpus is None:
            return
        corpus.status = "ready"
        db.add(CorpusDocument(corpus_id=corpus_id, source_ref=source_ref,
                              ingested_at=datetime.now(timezone.utc)))
        db.commit()


async def _build_structure(app_state, corpus_id, docs) -> None:
    from lessons.structure import generate_topics, persist_topics
    topics = await generate_topics(app_state.provider.llm(), docs)
    if not topics:
        return
    with app_state.sessionmaker() as db:
        n = persist_topics(db, corpus_id, topics)
        db.commit()
    log.info("ingestion.structure_built", corpus_id=corpus_id, nodes=n)


def _fail(sessionmaker, corpus_id, *, reason):
    with sessionmaker() as db:
        corpus = db.get(Corpus, corpus_id)
        if corpus is None:
            return
        corpus.status = "failed"
        # settings-free: record the reason on the corpus row's name-adjacent log;
        # a dedicated column is out of §7 scope, so the reason lives in the log.
        db.commit()
    log.warning("ingestion.marked_failed", corpus_id=corpus_id, reason=reason)
