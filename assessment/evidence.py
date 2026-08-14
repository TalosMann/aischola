"""Learning evidence (Phase G) — the append-only record behind mastery.

The mastery map on ``StudentProfile.interaction_history`` is a *derived cache*:
per-topic cognitive tallies plus a ladder level, kept there so colouring the
Poincaré ball is one row read. It is lossy — running totals, no observations.
This module stores the observations, one row per graded activity.

What that buys:
  - **Replay.** `PASS_RATIO`/`COGNITIVE_RUNG` can change and every existing
    student's mastery can be recomputed (`rebuild_mastery`) instead of being
    stranded on the rules that happened to be live when they studied.
  - **Audit.** "Which activities made this topic 'master'?" is answerable.
  - **Somewhere for misconceptions to live** once the graders start naming them.

`record_and_apply` is the ONLY writer of the mastery cache. The three call sites
(sessions, spaced review, placement diagnostic) each used to do their own
read-modify-write of the same JSONB blob, so two concurrent submissions for one
student could each read the pre-state and the second would overwrite the first's
tallies. This takes ``SELECT … FOR UPDATE`` on the profile row first, so those
writes serialize. (A profile that does not exist *yet* is still a narrow race —
the loser gets a duplicate-key error rather than silently losing data, which is
the trade we want.)
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from assessment.mastery import apply_placement, apply_results
from core.logging import get_logger
from db.models import LearningEvidence, StudentProfile

log = get_logger("schola.evidence")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def locked_profile(db: Session, student_id: int) -> StudentProfile:
    """The student's profile with its row locked for the rest of the transaction.
    Created (unlocked — nothing to lock yet) if this is their first activity.

    Anything doing a read-modify-write of `interaction_history` must go through
    this, not `db.get(StudentProfile, …)`, or it can lose a concurrent update.
    """
    profile = db.scalars(select(StudentProfile)
                         .where(StudentProfile.user_id == student_id)
                         .with_for_update()).first()
    if profile is None:
        profile = StudentProfile(user_id=student_id)
        db.add(profile)
        db.flush()
    return profile


def get_mastery(db: Session, student_id: int) -> dict:
    """The derived per-topic mastery map (what colours the Poincaré ball)."""
    profile = db.get(StudentProfile, student_id)
    return (profile.interaction_history or {}).get("mastery", {}) if profile else {}


def record(db: Session, student_id: int, observations: list[dict], *,
           source: str, source_id: int | None = None,
           placement: bool = False) -> list[LearningEvidence]:
    """Append evidence rows WITHOUT touching mastery.

    For observations that are real learning signal but shouldn't move the ladder
    on their own (e.g. a chat turn). Each observation:
    ``{topic_id, cognitive, correct, total[, title, misconception, detail]}``.
    """
    rows = []
    for o in observations:
        if not o.get("topic_id"):
            continue                      # un-anchored activity colours no node
        row = LearningEvidence(
            student_id=student_id, topic_id=str(o["topic_id"]),
            topic_title=str(o.get("title") or "")[:255],
            cognitive=str(o.get("cognitive") or ""),
            source=source, source_id=source_id,
            correct=int(o.get("correct", 0)), total=int(o.get("total", 0)),
            placement=placement, misconception=str(o.get("misconception") or ""),
            detail=dict(o.get("detail") or {}))
        db.add(row)
        rows.append(row)
    if rows:
        db.flush()
    return rows


def record_and_apply(db: Session, student_id: int, observations: list[dict], *,
                     source: str, source_id: int | None = None,
                     placement: bool = False) -> dict:
    """Record evidence and fold it into the derived mastery cache. Returns the
    updated mastery map (also persisted on the profile).

    `placement=True` uses the diagnostic's ratio-based semantics (may lower a
    level); otherwise the cognitive gates apply and a level only ever rises.
    """
    observations = [o for o in observations if o.get("topic_id")]
    if not observations:
        return {}
    record(db, student_id, observations, source=source, source_id=source_id,
           placement=placement)

    profile = locked_profile(db, student_id)
    hist = dict(profile.interaction_history or {})   # copy-then-reassign so
    mastery = dict(hist.get("mastery", {}))          # SQLAlchemy sees the change
    apply = apply_placement if placement else apply_results
    apply(mastery, observations, now=_now_iso())
    hist["mastery"] = mastery
    profile.interaction_history = hist
    db.flush()
    log.info("evidence.recorded", student_id=student_id, source=source,
             observations=len(observations), placement=placement)
    return mastery


def evidence_for(db: Session, student_id: int, *, topic_id: str | None = None,
                 limit: int | None = None) -> list[LearningEvidence]:
    """This student's evidence, oldest first (replay/audit order)."""
    stmt = (select(LearningEvidence)
            .where(LearningEvidence.student_id == student_id)
            .order_by(LearningEvidence.id))
    if topic_id:
        stmt = stmt.where(LearningEvidence.topic_id == topic_id)
    if limit:
        stmt = stmt.limit(limit)
    return list(db.scalars(stmt).all())


def rebuild_mastery(db: Session, student_id: int, *, persist: bool = False) -> dict:
    """Recompute the mastery map from scratch by replaying every evidence row.

    The payoff for storing evidence: change the mastery formula and this returns
    what each student's map *would* be under the new rules. Applied row by row in
    id order, using each row's own timestamp, so placement/gated ordering is
    faithful to what actually happened.

    Only meaningful for activity recorded since Phase G — nothing was backfilled,
    so `persist=True` on a long-standing student would DISCARD their pre-Phase-G
    mastery. Callers that persist must know that; it defaults to off.
    """
    mastery: dict = {}
    for row in evidence_for(db, student_id):
        obs = [{"topic_id": row.topic_id, "cognitive": row.cognitive,
                "correct": row.correct, "total": row.total,
                "title": row.topic_title}]
        at = row.created_at.isoformat() if row.created_at else _now_iso()
        (apply_placement if row.placement else apply_results)(mastery, obs, now=at)
    if persist:
        profile = locked_profile(db, student_id)
        hist = dict(profile.interaction_history or {})
        hist["mastery"] = mastery
        profile.interaction_history = hist
        db.flush()
        log.info("evidence.mastery_rebuilt", student_id=student_id,
                 topics=len(mastery))
    return mastery
