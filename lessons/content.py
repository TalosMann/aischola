"""Grounded lesson-content provider with a warm cache (Phase D-4).

`get_content` is the ONE place lesson/game content is built. It first tries the
precomputed `topic_content` cache (an instant DB read, no LLM/embedding); on a
miss it synthesizes live — retrieve grounded context → one LLM synthesis call —
and backfills the cache. Precompute (`precompute_corpus`) runs the same path
ahead of time at topic-map build, so the hot path becomes cache reads only —
the ScholaNova-style speed, but grounded in the teacher's corpus.
"""
from __future__ import annotations

import dataclasses

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import Config
from core.logging import get_logger
from core.types import QueryResult, inst_ns
from db.models import Corpus, CorpusTopic, TopicContent
from lessons.service import DISCLAIMER, LESSON_CONTEXT_K
from lessons.synthesis import query_hash

log = get_logger("schola.content")


def _tid_int(topic_id: str | None) -> int | None:
    """Structure node id 't16' → the CorpusTopic id 16 (None for free-text topics)."""
    if not topic_id or not str(topic_id).startswith("t"):
        return None
    try:
        return int(str(topic_id)[1:])
    except ValueError:
        return None


def strategy_for_topic(db: Session, topic_id: str | None) -> str | None:
    """The RAG strategy a topic's corpus was indexed with — so sessions query the
    same store the corpus was built into (Phase E). None for free-text topics."""
    tid = _tid_int(topic_id)
    if tid is None:
        return None
    topic = db.get(CorpusTopic, tid)
    if topic is None:
        return None
    corpus = db.get(Corpus, topic.corpus_id)
    return corpus.rag_strategy if corpus else None


def _lookup(db: Session, tid: int | None, level: str, strategy: str) -> TopicContent | None:
    if tid is None:
        return None
    return db.scalar(select(TopicContent).where(
        TopicContent.topic_id == tid, TopicContent.level == level,
        TopicContent.strategy == strategy))


def _from_cache(tc: TopicContent, topic_text: str) -> dict:
    return {"topic": topic_text, "script": tc.script or "",
            "qa_pairs": list(tc.qa_pairs or []), "sequence": list(tc.sequence or []),
            # None (not []) when a pre-Phase-H row was never figure-extracted —
            # the session start backfills it once (sessions/service.py).
            "figures": tc.figures,
            "source": tc.source or "", "out_of_scope": False, "disclaimer": None,
            "cached": True}


def _store(db: Session, tid: int, level: str, strategy: str, content: dict) -> None:
    existing = _lookup(db, tid, level, strategy)
    if existing:
        existing.script = content["script"]
        existing.qa_pairs = content["qa_pairs"]
        existing.sequence = content["sequence"]
        existing.figures = content.get("figures") or []
        existing.source = content["source"]
    else:
        db.add(TopicContent(topic_id=tid, level=level, strategy=strategy,
                            script=content["script"], qa_pairs=content["qa_pairs"],
                            sequence=content["sequence"],
                            figures=content.get("figures") or [],
                            source=content["source"]))
    db.flush()


def store_figures(db: Session, *, topic_id: str | None, level: str, strategy: str,
                  figures: list[dict]) -> None:
    """Persist a backfilled figure extraction onto the warm-cache row (no-op for
    free-text topics or cache misses — nothing durable to attach it to)."""
    tc = _lookup(db, _tid_int(topic_id), level, strategy)
    if tc is not None:
        tc.figures = list(figures or [])
        db.flush()


async def get_content(app_state, cfg: Config, db: Session, *, topic_text: str,
                      topic_id: str | None, level: str, strategy_key: str,
                      institution_id: int) -> dict:
    """Return grounded lesson content for a topic — from the warm cache when
    present, else synthesized live and cached (when grounded + a real topic)."""
    tid = _tid_int(topic_id)
    cached = _lookup(db, tid, level, strategy_key)
    if cached:
        return _from_cache(cached, topic_text)

    provider = app_state.provider
    namespace = inst_ns(institution_id)
    context = await provider.get(strategy_key).retrieve_context(
        namespace, topic_text, top_k=LESSON_CONTEXT_K)
    if context:
        src = QueryResult(answer=context, ok=True, namespace=namespace, mode="context")
        out_of_scope, disclaimer = False, None
    else:
        src = await provider.get("no_rag").query(namespace, topic_text)
        context, out_of_scope, disclaimer = src.answer, True, DISCLAIMER

    lc = await app_state.synthesizer.synthesize(
        topic_text, src, level=level, cache_key=(query_hash(topic_text), strategy_key, level))
    content = {"topic": topic_text, "script": lc.script,
               "qa_pairs": [dataclasses.asdict(q) for q in lc.qa_pairs],
               "sequence": list(lc.sequence), "figures": list(lc.figures),
               "source": context,
               "out_of_scope": out_of_scope, "disclaimer": disclaimer, "cached": False}
    # Backfill the warm cache — only when grounded and tied to a real, existing
    # topic node (a stale/synthetic topic_id must not FK-violate).
    if tid is not None and not out_of_scope and db.get(CorpusTopic, tid) is not None:
        _store(db, tid, level, strategy_key, content)
    return content


async def precompute_topic(app_state, cfg: Config, db: Session, *, topic: CorpusTopic,
                           level: str, strategy_key: str, institution_id: int) -> None:
    # get_content backfills topic_content as a side effect.
    await get_content(app_state, cfg, db, topic_text=topic.title,
                      topic_id=f"t{topic.id}", level=level, strategy_key=strategy_key,
                      institution_id=institution_id)


async def precompute_corpus(app_state, corpus_id: int, institution_id: int, *,
                            level: str = "high_school", strategy_key: str | None = None) -> int:
    """Warm the cache for every topic in a corpus at one level (default high
    school). Background-task target; non-fatal per topic. Returns count attempted."""
    cfg = app_state.cfg
    key = strategy_key or cfg.rag.strategy
    n = 0
    with app_state.sessionmaker() as db:
        topics = db.scalars(select(CorpusTopic)
                            .where(CorpusTopic.corpus_id == corpus_id)).all()
        for t in topics:
            try:
                await precompute_topic(app_state, cfg, db, topic=t, level=level,
                                       strategy_key=key, institution_id=institution_id)
                n += 1
            except Exception as e:
                log.warning("precompute.topic_failed", topic_id=t.id,
                            error=f"{type(e).__name__}: {e}")
        db.commit()
    log.info("precompute.done", corpus_id=corpus_id, topics=n, level=level)
    return n
