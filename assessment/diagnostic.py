"""Phase C-2: the "general overview" placement diagnostic.

Tests a student across a corpus's fundamental (top-level) topics with a few
grounded multiple-choice questions each, then maps per-topic performance onto a
mastery level — not_learnt → beginner → intermediate → master → scholar — that
is written into the student profile. The Poincaré ball colours its nodes by
these levels.

Grounded like every generated assessment (assessment.generation): questions
come ONLY from what the corpus can ground, so a topic the corpus can't ground
yields no questions and simply stays 'not_learnt'.

Grading is done in the browser (the questions are auto-gradable MCQs) and the
tallies are submitted here — this is a low-stakes self-placement that calibrates
the student's own profile, so it is not adversarially graded server-side.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from assessment.generation import generate_questions
from core.config import Config
from core.logging import get_logger
from db.models import Corpus, CorpusTopic, StudentProfile

log = get_logger("schola.diagnostic")

# Ascending mastery ladder. Index = rank; used by the UI legend too.
MASTERY_LEVELS = ("not_learnt", "beginner", "intermediate", "master", "scholar")


def mastery_for(correct: int, total: int) -> str:
    """Map a per-topic score ratio onto the mastery ladder."""
    if total <= 0:
        return "not_learnt"
    r = correct / total
    if r <= 0:
        return "not_learnt"
    if r < 0.4:
        return "beginner"
    if r < 0.7:
        return "intermediate"
    if r < 1.0:
        return "master"
    return "scholar"


def fundamental_topics(db: Session, institution_id: int) -> list[CorpusTopic]:
    """Top-level topics of the institution's ready corpuses — the ones the ball
    shows as fundamentals and the diagnostic places a student on."""
    corpus_ids = db.scalars(
        select(Corpus.id).where(Corpus.institution_id == institution_id)
        .where(Corpus.status == "ready")).all()
    if not corpus_ids:
        return []
    return list(db.scalars(
        select(CorpusTopic)
        .where(CorpusTopic.corpus_id.in_(corpus_ids))
        .where(CorpusTopic.parent_id.is_(None))
        .order_by(CorpusTopic.corpus_id, CorpusTopic.position)).all())


async def build_diagnostic(app_state, cfg: Config, db: Session, *, user,
                           per_topic: int = 3, max_topics: int = 8) -> list[dict]:
    """One block per fundamental topic: {topic_id, title, questions:[mcq…]}.

    MCQ-only so the browser can auto-grade. `topic_id` is the structure node id
    (``t{id}``) so the ball can colour the matching node afterwards.
    """
    topics = fundamental_topics(db, user.institution_id)[:max_topics]
    blocks: list[dict] = []
    for t in topics:
        qs = await generate_questions(
            app_state, cfg, topic=t.title, institution_id=user.institution_id,
            difficulty="intermediate", num_questions=per_topic,
            strategy_key=cfg.rag.strategy, qtypes=("mcq",))
        if qs:
            blocks.append({
                "topic_id": f"t{t.id}", "title": t.title,
                "questions": [{"prompt": q["prompt"], "answer": q["answer"],
                               "options": q["options"]} for q in qs]})
    log.info("diagnostic.built", user_id=user.id, topics=len(topics),
             blocks=len(blocks))
    return blocks


def record_mastery(db: Session, user_id: int, results: list[dict]) -> dict:
    """Write per-topic mastery into the profile and fold an aggregate score into
    the assessment history (so difficulty_for adapts too). Returns the mastery
    map keyed by structure node id (``t{id}``)."""
    profile = db.get(StudentProfile, user_id)
    if profile is None:
        profile = StudentProfile(user_id=user_id)
        db.add(profile)
    # Copy-then-reassign so SQLAlchemy sees the JSONB change.
    hist = dict(profile.interaction_history or {})
    mastery = dict(hist.get("mastery", {}))
    now = datetime.now(timezone.utc).isoformat()
    agg_c = agg_t = 0
    for r in results:
        c, t = int(r.get("correct", 0)), int(r.get("total", 0))
        agg_c += c
        agg_t += t
        mastery[r["topic_id"]] = {"level": mastery_for(c, t), "correct": c,
                                  "total": t, "title": r.get("title", ""),
                                  "at": now}
    hist["mastery"] = mastery
    if agg_t:
        assessments = list(hist.get("assessments", []))
        assessments.append({"test_id": None, "origin": "diagnostic",
                            "score": float(agg_c), "max_score": float(agg_t),
                            "at": now})
        hist["assessments"] = assessments
    profile.interaction_history = hist
    db.flush()
    log.info("diagnostic.recorded", user_id=user_id, topics=len(results),
             score=agg_c, max_score=agg_t)
    return mastery
