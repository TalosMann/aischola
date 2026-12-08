"""Assessment endpoints (Phase B).

Teacher: author tests, list them, view results.
Student: generate a personalized test, list/fetch available tests (WITHOUT
answers), submit an attempt (graded server-side), see the result.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_config, get_db, rate_limited, require_role
from assessment.service import (create_teacher_test, generate_personalized_test,
                               questions_of, submit_attempt, visible_test)
from core.config import Config
from db.models import (AttemptAnswer, Test, TestAttempt, User)
from rag.factory import REGISTRY

router = APIRouter(tags=["assessment"])

_LEARNER = ("student", "teacher", "institution_admin")
_TEACHER = ("teacher", "institution_admin")


# ── schemas ──────────────────────────────────────────────────────────────────

class QuestionIn(BaseModel):
    qtype: str = Field(pattern="^(mcq|short_answer)$")
    prompt: str = Field(min_length=1)
    answer: str = Field(min_length=1)
    options: list[str] = Field(default_factory=list)


class CreateTestIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    questions: list[QuestionIn] = Field(min_length=1)


class GenerateIn(BaseModel):
    topic: str = Field(min_length=1)
    # Structure-node id ("t{id}") — optional. When set and the topic belongs to
    # an active experiment, the assigned arm overrides `strategy` server-side
    # (Phase J); existing free-text-only requests are unaffected.
    topic_id: str | None = None
    num_questions: int = Field(default=5, ge=1, le=20)
    strategy: str | None = None


class QuestionForTaking(BaseModel):      # NO answer field — never leak it
    id: int
    qtype: str
    prompt: str
    options: list[str]


class TestForTaking(BaseModel):
    id: int
    title: str
    origin: str
    difficulty: str
    questions: list[QuestionForTaking]


class TestSummary(BaseModel):
    id: int
    title: str
    origin: str


class AnswerIn(BaseModel):
    question_id: int
    response: str = ""


class AttemptIn(BaseModel):
    answers: list[AnswerIn]


class GradedAnswer(BaseModel):
    question_id: int
    correct: bool
    awarded: float
    feedback: str


class AttemptResult(BaseModel):
    attempt_id: int
    test_id: int
    score: float
    max_score: float
    answers: list[GradedAnswer]


def _for_taking(test: Test, qs) -> TestForTaking:
    return TestForTaking(
        id=test.id, title=test.title, origin=test.origin, difficulty=test.difficulty,
        questions=[QuestionForTaking(id=q.id, qtype=q.qtype, prompt=q.prompt,
                                     options=list(q.options or [])) for q in qs])


# ── teacher ──────────────────────────────────────────────────────────────────

@router.post("/teacher/tests", response_model=TestSummary, status_code=201)
def author_test(body: CreateTestIn, db: Session = Depends(get_db),
                teacher: User = Depends(require_role(*_TEACHER))):
    test = create_teacher_test(db, teacher, title=body.title,
                               questions=[q.model_dump() for q in body.questions])
    return TestSummary(id=test.id, title=test.title, origin=test.origin)


@router.get("/teacher/tests/{test_id}/results", response_model=list[dict])
def test_results(test_id: int, db: Session = Depends(get_db),
                 teacher: User = Depends(require_role(*_TEACHER))):
    test = db.get(Test, test_id)
    if test is None or test.institution_id != teacher.institution_id:
        raise HTTPException(status_code=404, detail="Test not found")
    rows = db.scalars(select(TestAttempt).where(TestAttempt.test_id == test_id)
                      .order_by(TestAttempt.submitted_at.desc())).all()
    return [{"attempt_id": a.id, "student_id": a.student_id, "score": a.score,
             "max_score": a.max_score, "submitted_at": a.submitted_at.isoformat()}
            for a in rows]


# ── student ──────────────────────────────────────────────────────────────────

@router.post("/student/tests/generate", response_model=TestForTaking)
async def generate_test(body: GenerateIn, request: Request,
                        db: Session = Depends(get_db), cfg: Config = Depends(get_config),
                        user: User = Depends(rate_limited(*_LEARNER))):
    if body.strategy and body.strategy not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{body.strategy}'")
    test = await generate_personalized_test(
        request.app.state, cfg, db, student=user, topic=body.topic,
        topic_id=body.topic_id, num_questions=body.num_questions,
        strategy_key=body.strategy)
    if test is None:
        raise HTTPException(
            status_code=422,
            detail="Could not generate a grounded test — the corpus does not "
                   "cover this topic.")
    return _for_taking(test, questions_of(db, test.id))


@router.get("/student/tests", response_model=list[TestSummary])
def list_tests(db: Session = Depends(get_db),
               user: User = Depends(require_role(*_LEARNER))):
    # Teacher tests for the institution + generated tests targeted at this user.
    rows = db.scalars(
        select(Test).where(Test.institution_id == user.institution_id)
        .where((Test.target_student_id.is_(None)) |
               (Test.target_student_id == user.id))
        .order_by(Test.created_at.desc())).all()
    return [TestSummary(id=t.id, title=t.title, origin=t.origin) for t in rows]


@router.get("/student/tests/{test_id}", response_model=TestForTaking)
def get_test(test_id: int, db: Session = Depends(get_db),
             user: User = Depends(require_role(*_LEARNER))):
    test = visible_test(db, test_id, user)
    if test is None:
        raise HTTPException(status_code=404, detail="Test not found")
    return _for_taking(test, questions_of(db, test.id))


@router.post("/student/tests/{test_id}/attempt", response_model=AttemptResult)
async def take_test(test_id: int, body: AttemptIn, request: Request,
                    db: Session = Depends(get_db),
                    user: User = Depends(rate_limited(*_LEARNER))):
    test = visible_test(db, test_id, user)
    if test is None:
        raise HTTPException(status_code=404, detail="Test not found")
    responses = {a.question_id: a.response for a in body.answers}
    attempt = await submit_attempt(request.app.state, db, student=user, test=test,
                                   responses=responses)
    graded = db.scalars(select(AttemptAnswer)
                        .where(AttemptAnswer.attempt_id == attempt.id)).all()
    return AttemptResult(
        attempt_id=attempt.id, test_id=test.id, score=attempt.score,
        max_score=attempt.max_score,
        answers=[GradedAnswer(question_id=g.question_id, correct=g.correct,
                              awarded=g.awarded, feedback=g.feedback) for g in graded])
