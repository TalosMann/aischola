"""Spaced-repetition review queue (Phase D-1) — Leitner boxes.

A Q&A the student misses is enqueued in box 1 (due now). A correct review
promotes it (box+1 → longer interval); a miss resets it to box 1. Sessions
(Phase D-2) enqueue misses; the spaced-review game serves what's due.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from db.models import ReviewItem

# Leitner box → days until due again. Box 1 = due immediately (this/next session).
BOX_DAYS = {1: 0, 2: 1, 3: 3, 4: 7, 5: 16}
MAX_BOX = 5


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _due_from_box(box: int, now: datetime | None = None) -> datetime:
    return (now or _now()) + timedelta(days=BOX_DAYS.get(box, 0))


def enqueue_miss(db: Session, student_id: int, *, topic_id: str, question: str,
                 answer: str, distractors: list | None = None,
                 cognitive: str = "recall") -> ReviewItem:
    """Add (or reset) a missed item so it resurfaces for review."""
    now = _now()
    existing = db.scalars(select(ReviewItem).where(
        ReviewItem.student_id == student_id,
        ReviewItem.question == question)).first()
    if existing:
        existing.box = 1
        existing.due_at = now
        existing.misses += 1
        existing.answer = answer
        if distractors is not None:
            existing.distractors = list(distractors)
        db.flush()
        return existing
    item = ReviewItem(student_id=student_id, topic_id=topic_id or "",
                      question=question, answer=answer,
                      distractors=list(distractors or []), cognitive=cognitive,
                      box=1, due_at=now, misses=1, seen=0)
    db.add(item)
    db.flush()
    return item


def due_items(db: Session, student_id: int, limit: int = 10) -> list[ReviewItem]:
    return list(db.scalars(
        select(ReviewItem)
        .where(ReviewItem.student_id == student_id, ReviewItem.due_at <= _now())
        .order_by(ReviewItem.due_at).limit(limit)).all())


def due_count(db: Session, student_id: int) -> int:
    return db.scalar(select(func.count()).select_from(ReviewItem).where(
        ReviewItem.student_id == student_id, ReviewItem.due_at <= _now())) or 0


def apply_review_result(db: Session, item: ReviewItem, correct: bool) -> ReviewItem:
    now = _now()
    item.seen += 1
    item.last_seen_at = now
    if correct:
        item.box = min(MAX_BOX, item.box + 1)
    else:
        item.box = 1
        item.misses += 1
    item.due_at = _due_from_box(item.box, now)
    db.flush()
    return item
