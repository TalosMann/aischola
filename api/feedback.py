"""Feedback endpoints (Phase K — friends/beta test launch).

POST /feedback            any authenticated user — the always-available widget
GET  /admin/feedback      teacher/admin — their institution's feedback, newest first
GET  /admin/feedback/export   same, as CSV (paste straight into a deck/sheet)
GET  /admin/impact        a funding-pitch-shaped snapshot: usage counts, mastery
                          distribution, LLM cost, feedback ratings — all reusing
                          existing data, nothing new tracked just for this.
"""
from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import get_db, require_role
from core.logging import get_logger
from db.models import Feedback, LearningSession, StudentProfile, User

router = APIRouter(tags=["feedback"])
log = get_logger("schola.feedback")

_TEACHER = ("teacher", "institution_admin")
_ANY = ("student", "teacher", "institution_admin")


class FeedbackIn(BaseModel):
    context: str = Field(default="general",
                         pattern="^(general|chat|lesson|session|diagnostic|"
                                 "assessment|history_chat)$")
    context_id: str = Field(default="", max_length=64)
    page: str = Field(default="", max_length=255)
    rating: int | None = Field(default=None, ge=1, le=5)
    comment: str = Field(default="", max_length=4000)


class FeedbackOut(BaseModel):
    id: int
    user_id: int
    email: str
    context: str
    context_id: str
    page: str
    rating: int | None
    comment: str
    created_at: str


@router.post("/feedback", response_model=dict, status_code=201)
def submit_feedback(body: FeedbackIn, db: Session = Depends(get_db),
                    user: User = Depends(require_role(*_ANY))):
    if not body.comment.strip() and body.rating is None:
        return {"ok": False, "detail": "Give a rating or a comment."}
    row = Feedback(user_id=user.id, context=body.context,
                   context_id=body.context_id, page=body.page,
                   rating=body.rating, comment=body.comment.strip())
    db.add(row)
    db.flush()
    log.info("feedback.submitted", user_id=user.id, context=body.context,
             rating=body.rating, has_comment=bool(body.comment.strip()))
    return {"ok": True, "id": row.id}


def _institution_feedback(db: Session, institution_id: int):
    return (select(Feedback, User.email)
            .join(User, Feedback.user_id == User.id)
            .where(User.institution_id == institution_id)
            .order_by(Feedback.created_at.desc()))


@router.get("/admin/feedback", response_model=list[FeedbackOut])
def list_feedback(db: Session = Depends(get_db),
                  user: User = Depends(require_role(*_TEACHER))):
    rows = db.execute(_institution_feedback(db, user.institution_id)).all()
    return [FeedbackOut(id=f.id, user_id=f.user_id, email=email, context=f.context,
                        context_id=f.context_id, page=f.page, rating=f.rating,
                        comment=f.comment, created_at=f.created_at.isoformat())
           for f, email in rows]


@router.get("/admin/feedback/export")
def export_feedback(db: Session = Depends(get_db),
                    user: User = Depends(require_role(*_TEACHER))):
    rows = db.execute(_institution_feedback(db, user.institution_id)).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "created_at", "email", "context", "context_id", "page",
               "rating", "comment"])
    for f, email in rows:
        w.writerow([f.id, f.created_at.isoformat(), email, f.context, f.context_id,
                   f.page, f.rating if f.rating is not None else "", f.comment])
    return Response(content=buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition":
                            'attachment; filename="feedback.csv"'})


@router.get("/admin/impact", response_model=dict)
def impact_snapshot(db: Session = Depends(get_db),
                    user: User = Depends(require_role(*_TEACHER))):
    """Everything here already exists somewhere else — this just assembles
    the numbers a funding conversation actually wants in one call instead of
    five."""
    inst = user.institution_id

    n_students = db.scalar(select(func.count()).select_from(User)
                           .where(User.institution_id == inst,
                                 User.role == "student")) or 0

    sessions_q = (select(func.count(), LearningSession.status)
                 .join(User, LearningSession.student_id == User.id)
                 .where(User.institution_id == inst)
                 .group_by(LearningSession.status))
    session_counts = {status: n for n, status in db.execute(sessions_q).all()}
    total_sessions = sum(session_counts.values())
    completed = session_counts.get("completed", 0)

    mastery_rows = db.execute(
        select(StudentProfile.interaction_history)
        .join(User, StudentProfile.user_id == User.id)
        .where(User.institution_id == inst)).all()
    mastery_counts: dict[str, int] = {}
    for (hist,) in mastery_rows:
        for topic in (hist or {}).get("mastery", {}).values():
            level = topic.get("level", "not_learnt")
            mastery_counts[level] = mastery_counts.get(level, 0) + 1

    fb_rows = db.execute(select(Feedback.rating)
                        .join(User, Feedback.user_id == User.id)
                        .where(User.institution_id == inst)).all()
    ratings = [r for (r,) in fb_rows if r is not None]
    n_feedback = len(fb_rows)

    from core.usage import METER
    usage = METER.snapshot()

    return {
        "students": n_students,
        "sessions": {"total": total_sessions, "completed": completed,
                    "completion_rate": round(completed / total_sessions, 3)
                    if total_sessions else None},
        "mastery_topics_reached": mastery_counts,
        "feedback": {"n": n_feedback,
                    "avg_rating": round(sum(ratings) / len(ratings), 2)
                    if ratings else None},
        "llm_cost_usd": usage["estimated_usd"],
        "llm_calls": usage["totals"]["calls"],
    }
