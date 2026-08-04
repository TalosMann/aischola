"""Lesson orchestration — the §2 core-loop step 6.

query_classroom (grounded, with flagged base-LLM fallback)
  → content synthesis (LLM script + Q&A, cached)
  → pedagogy adaptation (per student profile)
  → delivery render (selected mode / game)
  → persist Query + Lesson (§7).

Takes the app state + a DB session so it is drivable from a test without HTTP.
"""
from __future__ import annotations

import dataclasses

from sqlalchemy.orm import Session

from core.config import Config
from core.logging import get_logger
from core.types import LessonContent, QueryResult, inst_ns
from db.models import Lesson, Query, User
from delivery.factory import REGISTRY as DELIVERY_REGISTRY, build_delivery_mode
from lessons.synthesis import query_hash
from pedagogy.factory import build_pedagogy_strategy
from pedagogy.profiles import load_profile

log = get_logger("schola.lessons")

DISCLAIMER = "This is outside your institution's database — please verify."
# Chunks pulled for lesson/game synthesis. Small: enough to ground a rich
# lesson, few enough to keep the single synthesis call fast.
LESSON_CONTEXT_K = 6


def select_mode(requested: str | None, meta: dict, cfg: Config) -> str:
    """Explicit request > pedagogy-chosen modality (if it maps to a registered
    mode) > config default. Keeps mode selection driven by the student profile
    when not overridden."""
    if requested:
        return requested                        # validated by the caller
    modality = meta.get("modality")
    if modality in DELIVERY_REGISTRY:
        return modality
    return cfg.delivery.default_mode


def _lesson_json(content: LessonContent) -> dict:
    return {"topic": content.topic, "script": content.script,
            "qa_pairs": [dataclasses.asdict(q) for q in content.qa_pairs],
            "sequence": list(content.sequence),
            "difficulty": content.difficulty, "meta": content.meta}


async def build_lesson(app_state, cfg: Config, db: Session, *, user: User,
                       text: str, mode: str | None = None,
                       strategy_key: str | None = None) -> dict:
    key = strategy_key or cfg.rag.strategy
    provider = app_state.provider
    namespace = inst_ns(user.institution_id)

    # 1. FAST grounded context: top-k chunks straight from the vector store — no
    #    multi-pass verification (that's chat's job). Lessons/games need speed and
    #    reliable raw material to synthesize from. Fall back to the base LLM
    #    (flagged out-of-scope) only when the corpus has nothing relevant.
    context = await provider.get(key).retrieve_context(namespace, text,
                                                       top_k=LESSON_CONTEXT_K)
    if context:
        source_result = QueryResult(answer=context, ok=True, namespace=namespace,
                                    mode="context")
        source, out_of_scope, disclaimer = "institutional", False, None
    else:
        source_result = await provider.get("no_rag").query(namespace, text)
        source, out_of_scope, disclaimer = "global", True, DISCLAIMER

    # 2. Synthesize a lesson from the context (ONE LLM call; cached per level).
    profile = load_profile(db, user.id)
    base = await app_state.synthesizer.synthesize(
        text, source_result, level=profile.education_level,
        cache_key=(query_hash(text), key, profile.education_level))

    # 3. Adapt to this student (per-student, deterministic).
    pedagogy = build_pedagogy_strategy(cfg)
    adapted = pedagogy.adapt(profile, base)

    # 4. Render through the selected delivery mode / game.
    mode_key = select_mode(mode, adapted.meta, cfg)
    payload = await build_delivery_mode(cfg, mode_key).render(adapted)

    # 5. Persist Query + Lesson (§7).
    q = Query(user_id=user.id, namespace=namespace, text=text,
              rag_strategy=key, out_of_scope=out_of_scope)
    db.add(q)
    db.flush()
    db.add(Lesson(query_id=q.id, delivery_mode=mode_key,
                  pedagogy_strategy=pedagogy.name, content=_lesson_json(adapted)))
    log.info("lesson.built", user_id=user.id, strategy=key, mode=mode_key,
             source=source, out_of_scope=out_of_scope,
             qa_pairs=len(adapted.qa_pairs))

    return {"payload": dataclasses.asdict(payload), "mode": mode_key,
            "source": source, "out_of_scope": out_of_scope,
            "disclaimer": disclaimer, "strategy": key, "topic": text,
            "grounded_ok": source_result.ok}
