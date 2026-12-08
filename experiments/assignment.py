"""Stable random arm assignment (Phase J).

The whole experiment design rests on one property: a (student, topic) pair
gets exactly one arm, decided the first time it's needed and never changed.
`pick_arm` is pure (no DB, no stored RNG state) so the randomization itself is
trivially unit-testable; `resolve_strategy_for_topic` is the ONLY integration
point callers touch — it returns None for every topic outside an active
experiment, so every existing non-experiment code path is unaffected by this
module's mere presence.
"""
from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.logging import get_logger
from db.models import CorpusTopic, Experiment, ExperimentAssignment

log = get_logger("schola.experiments")


def pick_arm(*, experiment_id: int, student_id: int, topic_id: str,
            arms: list[str]) -> str:
    """Deterministic for a given (experiment, student, topic) — same inputs
    always hash to the same arm, independent of call order or DB state. Each
    (student, topic) pair is an independent draw (no shared seed across
    pairs), which is what balances topic difficulty and student ability across
    arms in expectation."""
    key = f"{experiment_id}:{student_id}:{topic_id}".encode()
    h = int(hashlib.sha256(key).hexdigest()[:8], 16)
    return arms[h % len(arms)]


def _tid_int(topic_id: str | None) -> int | None:
    """Structure node id 't16' -> the CorpusTopic id 16 (mirrors
    lessons/content.py::_tid_int — None for free-text topics)."""
    if not topic_id or not str(topic_id).startswith("t"):
        return None
    try:
        return int(str(topic_id)[1:])
    except ValueError:
        return None


def get_or_create_assignment(db: Session, *, experiment: Experiment,
                             student_id: int, topic_id: str) -> ExperimentAssignment:
    """Lookup-or-create on the (experiment, student, topic) unique constraint.

    Uses a SAVEPOINT (db.begin_nested), not a bare rollback, on the rare
    concurrent double-insert: this runs INSIDE a caller's larger transaction
    (e.g. start_session, before the LearningSession/SessionStep rows exist) —
    a bare rollback would discard those too, a savepoint only unwinds this
    insert."""
    existing = db.scalar(select(ExperimentAssignment).where(
        ExperimentAssignment.experiment_id == experiment.id,
        ExperimentAssignment.student_id == student_id,
        ExperimentAssignment.topic_id == topic_id))
    if existing is not None:
        return existing

    arm = pick_arm(experiment_id=experiment.id, student_id=student_id,
                   topic_id=topic_id, arms=list(experiment.arms))
    row = ExperimentAssignment(experiment_id=experiment.id, student_id=student_id,
                               topic_id=topic_id, arm=arm)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        row = db.scalar(select(ExperimentAssignment).where(
            ExperimentAssignment.experiment_id == experiment.id,
            ExperimentAssignment.student_id == student_id,
            ExperimentAssignment.topic_id == topic_id))
        if row is None:
            raise      # genuinely unexpected — not the race we caught for
    else:
        log.info("experiment.assigned", experiment_id=experiment.id,
                 student_id=student_id, topic_id=topic_id, arm=arm)
    return row


def resolve_strategy_for_topic(db: Session, *, student_id: int,
                               topic_id: str | None) -> str | None:
    """The single integration point every call site uses. Returns None (do
    whatever you'd normally do) unless `topic_id` belongs to a corpus with an
    `active` experiment — in which case it resolves (creating on first
    exposure) and returns the assigned arm's strategy key.

    A `building` experiment's topics also resolve to None: its extra strategy
    indices aren't ready yet, so routing a student into one would 404/error
    against a non-existent index."""
    tid = _tid_int(topic_id)
    if tid is None:
        return None
    experiment = db.scalar(
        select(Experiment)
        .join(CorpusTopic, CorpusTopic.corpus_id == Experiment.corpus_id)
        .where(CorpusTopic.id == tid, Experiment.status == "active"))
    if experiment is None:
        return None
    assignment = get_or_create_assignment(db, experiment=experiment,
                                          student_id=student_id, topic_id=topic_id)
    return assignment.arm
