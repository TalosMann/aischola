"""Phase D-3 — per-student format personalization.

Blends performance + engagement per game format from the student's own session
history, then (once there's enough data) orders a session's games best-fit-first
with epsilon-greedy exploration. Cognitive-gate coverage is preserved: ordering
only REORDERS the games the content already supports — it never drops a format,
so every cognitive level a session can exercise stays present.

  score(format) = 0.6 * accuracy + 0.4 * completion
    accuracy   = correct / total   (how well they do in it)
    completion = played / encountered   (how often they engage vs skip)
"""
from __future__ import annotations

import random

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from db.models import LearningSession, SessionStep
from sessions.planner import GAME_KINDS, cognitive_order

PERF_WEIGHT = 0.6
ENGAGE_WEIGHT = 0.4
MIN_SESSIONS = 3        # explore-only until this many completed sessions
EPSILON = 0.2           # keep exploring occasionally even once personalized


def completed_sessions(db: Session, student_id: int) -> int:
    return db.scalar(
        select(func.count()).select_from(LearningSession)
        .where(LearningSession.student_id == student_id,
               LearningSession.status == "completed")) or 0


def format_stats(db: Session, student_id: int) -> dict[str, dict]:
    """Per-format tallies across the student's session steps."""
    played = case((SessionStep.total > 0, 1), else_=0)
    rows = db.execute(
        select(SessionStep.kind,
               func.count().label("encounters"),
               func.coalesce(func.sum(played), 0).label("attempts"),
               func.coalesce(func.sum(SessionStep.correct), 0).label("correct"),
               func.coalesce(func.sum(SessionStep.total), 0).label("total"))
        .join(LearningSession, SessionStep.session_id == LearningSession.id)
        .where(LearningSession.student_id == student_id,
               SessionStep.kind.in_(list(GAME_KINDS)))
        .group_by(SessionStep.kind)).all()
    return {r.kind: {"encounters": int(r.encounters), "attempts": int(r.attempts),
                     "correct": int(r.correct), "total": int(r.total)} for r in rows}


def format_score(stat: dict | None) -> float:
    if not stat:
        return 0.0
    acc = stat["correct"] / stat["total"] if stat["total"] else 0.0
    completion = stat["attempts"] / stat["encounters"] if stat["encounters"] else 0.0
    return PERF_WEIGHT * acc + ENGAGE_WEIGHT * completion


def format_fit(db: Session, student_id: int) -> list[dict]:
    """Ranked format-fit readout (best first) for the student/teacher."""
    stats = format_stats(db, student_id)
    out = [{"format": k, "score": round(format_score(v), 3), **v}
           for k, v in stats.items()]
    out.sort(key=lambda r: r["score"], reverse=True)
    return out


def personalized_order(db: Session, student_id: int, games: list[str], *,
                       rng=random) -> list[str]:
    """Order the supported games best-fit-first once there's enough data.
    Before that, the research default: cognitive easy→hard (Phase H — scaffolds
    toward a high success rate instead of a random walk). An epsilon roll still
    shuffles either way, so preference data keeps accumulating unbiased."""
    games = list(games)
    if rng.random() < EPSILON:
        rng.shuffle(games)
        return games
    if completed_sessions(db, student_id) < MIN_SESSIONS:
        return cognitive_order(games)
    stats = format_stats(db, student_id)
    return sorted(games, key=lambda g: format_score(stats.get(g)), reverse=True)
