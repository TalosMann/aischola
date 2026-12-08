"""Assessment orchestration (Phase B): author / generate / take / grade,
and the results loop back to the teacher and the student profile.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from assessment.evidence import locked_profile
from assessment.generation import difficulty_for, generate_questions
from assessment.grading import grade_answer
from core.config import Config
from core.logging import get_logger
from db.models import (AttemptAnswer, StudentProfile, Test, TestAttempt,
                      TestQuestion, User)

log = get_logger("schola.assessment")


def create_teacher_test(db: Session, teacher: User, *, title: str,
                        questions: list[dict]) -> Test:
    test = Test(institution_id=teacher.institution_id, title=title,
                origin="teacher", created_by=teacher.id)
    db.add(test)
    db.flush()
    _add_questions(db, test.id, questions)
    log.info("assessment.teacher_test_created", test_id=test.id, by=teacher.id,
             n=len(questions))
    return test


async def generate_personalized_test(app_state, cfg: Config, db: Session, *,
                                     student: User, topic: str,
                                     topic_id: str | None = None,
                                     num_questions: int = 5,
                                     strategy_key: str | None = None) -> Test | None:
    key = strategy_key or cfg.rag.strategy
    # Phase J: same override as sessions/service.py::start_session — an active
    # experiment on this topic wins over both the caller's strategy_key and the
    # config default, so a generated test can't leak outside the student's
    # assigned arm.
    if topic_id:
        from experiments.assignment import resolve_strategy_for_topic
        resolved = resolve_strategy_for_topic(db, student_id=student.id,
                                              topic_id=topic_id)
        if resolved:
            key = resolved
    profile = db.get(StudentProfile, student.id)
    difficulty = difficulty_for(profile.interaction_history if profile else {})

    specs = await generate_questions(
        app_state, cfg, topic=topic, institution_id=student.institution_id,
        difficulty=difficulty, num_questions=num_questions, strategy_key=key)
    if not specs:
        return None                              # corpus couldn't ground the topic

    test = Test(institution_id=student.institution_id,
                title=f"Personalized: {topic}", origin="generated",
                created_by=None, target_student_id=student.id,
                rag_strategy=key, difficulty=difficulty)
    db.add(test)
    db.flush()
    _add_questions(db, test.id, specs)
    log.info("assessment.generated_test", test_id=test.id, student_id=student.id,
             difficulty=difficulty, n=len(specs))
    return test


def _add_questions(db: Session, test_id: int, questions: list[dict]) -> None:
    for i, q in enumerate(questions):
        db.add(TestQuestion(test_id=test_id, position=i, qtype=q["qtype"],
                            prompt=q["prompt"], answer=q["answer"],
                            options=list(q.get("options") or [])))


def questions_of(db: Session, test_id: int) -> list[TestQuestion]:
    return list(db.scalars(select(TestQuestion)
                           .where(TestQuestion.test_id == test_id)
                           .order_by(TestQuestion.position)).all())


def visible_test(db: Session, test_id: int, user: User) -> Test | None:
    """A test is visible to a student if it's a teacher test in their
    institution, or a generated test targeted at them."""
    test = db.get(Test, test_id)
    if test is None or test.institution_id != user.institution_id:
        return None
    if test.target_student_id is not None and test.target_student_id != user.id:
        return None
    return test


async def submit_attempt(app_state, db: Session, *, student: User, test: Test,
                         responses: dict[int, str]) -> TestAttempt:
    """Grade each answer, store the attempt, and fold the result into the
    student's profile interaction_history (the learn→test→adapt loop)."""
    llm = app_state.provider.llm()
    questions = questions_of(db, test.id)
    attempt = TestAttempt(test_id=test.id, student_id=student.id,
                          score=0.0, max_score=float(len(questions)))
    db.add(attempt)
    db.flush()

    total = 0.0
    for q in questions:
        graded = await grade_answer(q, responses.get(q.id, ""), llm=llm)
        total += graded["awarded"]
        db.add(AttemptAnswer(attempt_id=attempt.id, question_id=q.id,
                            response=responses.get(q.id, ""),
                            awarded=graded["awarded"], correct=graded["correct"],
                            feedback=graded["feedback"]))
    attempt.score = total
    _record_in_profile(db, student.id, test, attempt)
    log.info("assessment.attempt_graded", test_id=test.id, student_id=student.id,
             score=total, max_score=attempt.max_score)
    return attempt


def _record_in_profile(db: Session, student_id: int, test: Test,
                       attempt: TestAttempt) -> None:
    profile = locked_profile(db, student_id)
    # Copy-then-reassign so SQLAlchemy sees the JSONB change.
    hist = dict(profile.interaction_history or {})
    assessments = list(hist.get("assessments", []))
    assessments.append({"test_id": test.id, "origin": test.origin,
                        "score": attempt.score, "max_score": attempt.max_score,
                        "at": datetime.now(timezone.utc).isoformat()})
    hist["assessments"] = assessments
    profile.interaction_history = hist
    db.flush()
