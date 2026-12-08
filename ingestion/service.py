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
from pathlib import Path

from core.logging import get_logger
from core.types import inst_ns
from db.models import Corpus, CorpusDocument, CorpusStrategyBuild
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
    from rag.factory import is_graph
    try:
        docs = load_corpus(source_ref, category=category)
        if not docs:
            _fail(sessionmaker, corpus_id,
                  reason="no extractable text (empty or scanned file?)")
            return

        # ── Phase 1 (fast): a plain vector index → corpus usable in minutes ──
        # (no_rag is ungrounded, nothing to index.)
        chunks = 0
        if key != "no_rag":
            chunks = (await provider.get("vector").index(namespace, docs)).chunks
        _finish(sessionmaker, corpus_id, source_ref, docs=len(docs),
                chunks=chunks, strategy=key)
        log.info("ingestion.ready", corpus_id=corpus_id, namespace=namespace,
                 documents=len(docs), chunks=chunks, strategy=key)

        # Topic map + warm cache off the vector tier (retrieval is vector). Non-
        # fatal: the corpus is 'ready' and usable even if these fail.
        try:
            await _build_structure(app_state, corpus_id, docs)
            from lessons.content import precompute_corpus
            await precompute_corpus(app_state, corpus_id, institution_id,
                                    strategy_key="vector")
        except Exception as e:
            log.warning("ingestion.structure_failed", corpus_id=corpus_id,
                        error=f"{type(e).__name__}: {e}")

        # ── Phase 2 (slow, background): build the graph if a graph strategy ──
        # Runs in this same task AFTER the corpus is already 'ready', so the graph
        # builds while students use the vector tier. Crash-durable + resumable
        # (persistent LLM cache); a content-filtered chunk no longer aborts it.
        if is_graph(key):
            _set_graph_status(sessionmaker, corpus_id, "building")
            try:
                gres = await provider.get(key).index(namespace, docs)
                _set_graph_status(sessionmaker, corpus_id, "ready")
                log.info("ingestion.graph_ready", corpus_id=corpus_id,
                         strategy=key, chunks=gres.chunks)
            except Exception as e:
                _set_graph_status(sessionmaker, corpus_id, "failed")
                log.warning("ingestion.graph_failed", corpus_id=corpus_id,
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


def _set_graph_status(sessionmaker, corpus_id, status: str) -> None:
    with sessionmaker() as db:
        corpus = db.get(Corpus, corpus_id)
        if corpus is None:
            return
        corpus.graph_status = status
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


# ── extra strategy indices for an experiment (Phase J) ───────────────────────

def build_extra_strategy_indices(app_state, corpus_id: int, institution_id: int,
                                 strategies: list[str]) -> None:
    """BackgroundTask target (sync), mirrors run_ingestion's shape. Builds each
    of `strategies` against the corpus's ALREADY-uploaded files — no re-upload,
    no change to the corpus's own primary rag_strategy/graph_status. Scheduled
    from experiments/service.py::create_experiment via api/experiments.py."""
    asyncio.run(_build_extra(app_state, corpus_id, institution_id, strategies))


async def _build_extra(app_state, corpus_id, institution_id, strategies) -> None:
    sessionmaker, provider, cfg = (app_state.sessionmaker, app_state.provider,
                                   app_state.cfg)
    namespace = inst_ns(institution_id)
    uploads = Path(cfg.working_dir) / "uploads" / f"corpus_{corpus_id}"
    docs = load_corpus(str(uploads))
    for key in strategies:
        if not docs:
            _set_build_status(sessionmaker, corpus_id, key, "failed")
            continue
        _set_build_status(sessionmaker, corpus_id, key, "building")
        try:
            gres = await provider.get(key).index(namespace, docs)
            _set_build_status(sessionmaker, corpus_id, key, "ready")
            log.info("ingestion.extra_strategy_ready", corpus_id=corpus_id,
                     strategy=key, chunks=gres.chunks)
        except Exception as e:
            _set_build_status(sessionmaker, corpus_id, key, "failed")
            log.warning("ingestion.extra_strategy_failed", corpus_id=corpus_id,
                       strategy=key, error=f"{type(e).__name__}: {e}")

    from experiments.service import maybe_activate_experiments
    with sessionmaker() as db:
        maybe_activate_experiments(db, corpus_id)
        db.commit()


def _set_build_status(sessionmaker, corpus_id: int, strategy: str, status: str) -> None:
    with sessionmaker() as db:
        row = db.query(CorpusStrategyBuild).filter_by(
            corpus_id=corpus_id, strategy=strategy).one_or_none()
        if row is None:
            row = CorpusStrategyBuild(corpus_id=corpus_id, strategy=strategy,
                                      status=status)
            db.add(row)
        else:
            row.status = status
            row.updated_at = datetime.now(timezone.utc)
        db.commit()
