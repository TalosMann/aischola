"""Per-arm outcome reporting (Phase J).

Every metric here joins through `experiment_assignments` on
`(student_id, topic_id)` — the one join pattern the whole data model exists to
make trivial. Row sets are fetched flat with plain SQLAlchemy Core selects and
aggregated in Python (matching this codebase's existing taste — see
sessions/pacing.py's density_stats — over a deeply nested SQL query); at
one-experiment scale (one institution, one corpus, bounded students×topics)
this is both simpler and plenty fast.

No scipy/statsmodels dependency exists in this project and this doesn't
justify adding one — `_welch_t`/`_two_sided_p` below are a small, explicitly
documented approximation (no degrees-of-freedom correction), not a precise
Student's t p-value.
"""
from __future__ import annotations

import math
import statistics

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import (AttemptAnswer, ExperimentAssignment, LearningEvidence,
                      ReviewItem, Test, TestAttempt, TestQuestion)

RETAINED_BOX = 3     # ReviewItem.box >= this = "survived >=2 successful reviews"
SIGNIFICANT_T = 1.96


def _assignments(db: Session, experiment_id: int) -> list[ExperimentAssignment]:
    return list(db.scalars(select(ExperimentAssignment)
                           .where(ExperimentAssignment.experiment_id == experiment_id)).all())


def _n_by_arm(assignments: list[ExperimentAssignment]) -> dict[str, int]:
    out: dict[str, int] = {}
    for a in assignments:
        out[a.arm] = out.get(a.arm, 0) + 1
    return out


def _accuracy_by_arm(db: Session, assignments: list[ExperimentAssignment]) -> dict[str, dict]:
    if not assignments:
        return {}
    student_ids = {a.student_id for a in assignments}
    topic_ids = {a.topic_id for a in assignments}
    rows = db.execute(
        select(LearningEvidence.student_id, LearningEvidence.topic_id,
              LearningEvidence.correct, LearningEvidence.total)
        .where(LearningEvidence.student_id.in_(student_ids),
              LearningEvidence.topic_id.in_(topic_ids))).all()
    tallies: dict[tuple, list[int]] = {}
    for r in rows:
        key = (r.student_id, r.topic_id)
        c, t = tallies.setdefault(key, [0, 0])
        tallies[key] = [c + r.correct, t + r.total]
    by_arm: dict[str, list[float]] = {}
    for a in assignments:
        ct = tallies.get((a.student_id, a.topic_id))
        if ct and ct[1] > 0:
            by_arm.setdefault(a.arm, []).append(ct[0] / ct[1])
    return {arm: _summary(v, mean_key="mean_accuracy") for arm, v in by_arm.items()}


def _topic_scores(db: Session, experiment_id: int, phase: str) -> dict[tuple, float]:
    """Per-(student_id, topic_id) accuracy from one phase's pre/post test
    answers (MCQ-only, so SUM(awarded)/COUNT(*) is exactly the accuracy ratio)."""
    rows = db.execute(
        select(TestAttempt.student_id, TestQuestion.topic_id,
              AttemptAnswer.awarded)
        .select_from(AttemptAnswer)
        .join(TestQuestion, AttemptAnswer.question_id == TestQuestion.id)
        .join(TestAttempt, AttemptAnswer.attempt_id == TestAttempt.id)
        .join(Test, TestAttempt.test_id == Test.id)
        .where(Test.experiment_id == experiment_id, Test.phase == phase,
              TestQuestion.topic_id.isnot(None))).all()
    tallies: dict[tuple, list[float]] = {}
    for r in rows:
        tallies.setdefault((r.student_id, r.topic_id), []).append(r.awarded)
    return {k: sum(v) / len(v) for k, v in tallies.items() if v}


def _gain_by_arm(db: Session, experiment_id: int,
                 assignments: list[ExperimentAssignment]) -> dict[str, dict]:
    pre = _topic_scores(db, experiment_id, "pre")
    post = _topic_scores(db, experiment_id, "post")
    by_arm: dict[str, list[float]] = {}
    for a in assignments:
        key = (a.student_id, a.topic_id)
        if key in pre and key in post:
            by_arm.setdefault(a.arm, []).append(post[key] - pre[key])
    return {arm: _summary(v, mean_key="mean_gain") for arm, v in by_arm.items()}


def _retention_by_arm(db: Session, assignments: list[ExperimentAssignment]) -> dict[str, dict]:
    if not assignments:
        return {}
    student_ids = {a.student_id for a in assignments}
    topic_ids = {a.topic_id for a in assignments}
    rows = db.execute(
        select(ReviewItem.student_id, ReviewItem.topic_id, ReviewItem.box)
        .where(ReviewItem.student_id.in_(student_ids),
              ReviewItem.topic_id.in_(topic_ids))).all()
    boxes: dict[tuple, list[int]] = {}
    for r in rows:
        boxes.setdefault((r.student_id, r.topic_id), []).append(r.box)
    by_arm: dict[str, list[float]] = {}
    for a in assignments:
        bs = boxes.get((a.student_id, a.topic_id))
        if bs:
            by_arm.setdefault(a.arm, []).append(sum(bs) / len(bs))
    out = {}
    for arm, v in by_arm.items():
        out[arm] = _summary(v, mean_key="mean_box")
        out[arm]["retained_fraction"] = (sum(1 for b in v if b >= RETAINED_BOX) / len(v)
                                         if v else None)
    return out


def _summary(values: list[float], *, mean_key: str = "mean") -> dict:
    n = len(values)
    return {"n": n, mean_key: statistics.mean(values) if n else None,
            "stdev": statistics.stdev(values) if n > 1 else 0.0}


def _welch_t(a: dict, b: dict, mean_key: str) -> float | None:
    na, nb = a.get("n", 0), b.get("n", 0)
    if na < 2 or nb < 2:
        return None
    se = math.sqrt((a["stdev"] ** 2) / na + (b["stdev"] ** 2) / nb)
    if se == 0:
        return None
    return (a[mean_key] - b[mean_key]) / se


def _two_sided_p(t: float) -> float:
    """Normal-CDF approximation of a two-sided p-value — NOT a precise
    Student's t (no degrees-of-freedom correction). Good enough for a flag,
    not a publication-grade statistic."""
    return 2 * (1 - 0.5 * (1 + math.erf(abs(t) / math.sqrt(2))))


def _pairwise_significance(by_arm: dict[str, dict], mean_key: str = "mean") -> dict:
    arms = sorted(by_arm)
    out = {}
    for i, a in enumerate(arms):
        for b in arms[i + 1:]:
            t = _welch_t(by_arm[a], by_arm[b], mean_key)
            out[f"{a}_vs_{b}"] = ({"t": None, "p_approx": None, "significant": False}
                                  if t is None else
                                  {"t": round(t, 3), "p_approx": round(_two_sided_p(t), 4),
                                   "significant": abs(t) > SIGNIFICANT_T})
    return out


def experiment_report(db: Session, experiment_id: int) -> dict:
    assignments = _assignments(db, experiment_id)
    accuracy = _accuracy_by_arm(db, assignments)
    return {
        "n": _n_by_arm(assignments),
        "accuracy": accuracy,
        "gain": _gain_by_arm(db, experiment_id, assignments),
        "retention": _retention_by_arm(db, assignments),
        "significance": _pairwise_significance(accuracy, mean_key="mean_accuracy"),
    }
