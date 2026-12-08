"""Experiment pre/post testing (Phase J).

Deliberately separate from the general diagnostic (not corpus-scoped) and from
`generate_personalized_test` (would resolve through the student's per-topic
arm, which is exactly wrong here — pre/post measurement has to be identical
regardless of a topic's assigned arm, or the comparison itself is confounded).
Always generates via the neutral `vector` tier for that reason. Submission is
the ordinary, unmodified `POST /student/tests/{id}/attempt` — this module only
builds the test.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from assessment.generation import generate_questions
from core.config import Config
from core.logging import get_logger
from db.models import CorpusTopic, Experiment, Test, TestQuestion, User

log = get_logger("schola.experiments")

PER_TOPIC_QUESTIONS = 3
MAX_TOPICS = 10
NEUTRAL_STRATEGY = "vector"


def existing_experiment_test(db: Session, experiment_id: int, student_id: int,
                             phase: str) -> Test | None:
    return db.scalar(select(Test).where(
        Test.experiment_id == experiment_id, Test.target_student_id == student_id,
        Test.phase == phase))


async def build_experiment_test(app_state, cfg: Config, db: Session, *,
                                student: User, experiment: Experiment,
                                phase: str) -> Test | None:
    """One test spanning every topic in the experiment's corpus (capped at
    MAX_TOPICS), generated strategy-neutrally. Idempotent per (experiment,
    student, phase) — a repeat call returns the already-built test rather than
    generating a second one."""
    existing = existing_experiment_test(db, experiment.id, student.id, phase)
    if existing is not None:
        return existing

    topics = db.scalars(select(CorpusTopic)
                        .where(CorpusTopic.corpus_id == experiment.corpus_id)
                        .order_by(CorpusTopic.parent_id.nullsfirst(),
                                  CorpusTopic.position)).all()[:MAX_TOPICS]
    specs: list[dict] = []
    for t in topics:
        qs = await generate_questions(
            app_state, cfg, topic=t.title, institution_id=student.institution_id,
            difficulty="intermediate", num_questions=PER_TOPIC_QUESTIONS,
            strategy_key=NEUTRAL_STRATEGY, qtypes=("mcq",))
        for q in qs:
            q["topic_id"] = f"t{t.id}"
        specs.extend(qs)
    if not specs:
        log.warning("experiment.test_no_grounding", experiment_id=experiment.id,
                   phase=phase)
        return None

    test = Test(institution_id=student.institution_id,
               title=f"{experiment.name} ({phase}-test)", origin="generated",
               created_by=None, target_student_id=student.id,
               rag_strategy=NEUTRAL_STRATEGY, difficulty="intermediate",
               experiment_id=experiment.id, phase=phase)
    db.add(test)
    db.flush()
    for i, q in enumerate(specs):
        db.add(TestQuestion(test_id=test.id, position=i, qtype=q["qtype"],
                            prompt=q["prompt"], answer=q["answer"],
                            options=list(q.get("options") or []),
                            topic_id=q["topic_id"]))
    db.flush()
    log.info("experiment.test_built", experiment_id=experiment.id, phase=phase,
             student_id=student.id, test_id=test.id, questions=len(specs),
             topics=len(topics))
    return test
