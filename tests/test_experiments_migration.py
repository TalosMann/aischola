"""Phase J: migration DDL smoke check — mirrors test_factories.py's lockstep-
assertion rigor. tests/conftest.py's `test_database` fixture already runs
`alembic upgrade head` against a fresh real Postgres for the whole suite; this
just asserts the new shapes actually landed.
"""
from __future__ import annotations

from sqlalchemy import inspect


def test_new_tables_and_columns_exist(client):
    insp = inspect(client.app.state.engine)
    tables = set(insp.get_table_names())
    assert {"experiments", "experiment_assignments", "corpus_strategy_builds"} <= tables

    assignment_cols = {c["name"] for c in insp.get_columns("experiment_assignments")}
    assert {"experiment_id", "student_id", "topic_id", "arm"} <= assignment_cols

    experiment_cols = {c["name"] for c in insp.get_columns("experiments")}
    assert {"corpus_id", "arms", "status", "created_by"} <= experiment_cols

    build_cols = {c["name"] for c in insp.get_columns("corpus_strategy_builds")}
    assert {"corpus_id", "strategy", "status"} <= build_cols

    test_cols = {c["name"] for c in insp.get_columns("tests")}
    assert {"experiment_id", "phase"} <= test_cols

    question_cols = {c["name"] for c in insp.get_columns("test_questions")}
    assert "topic_id" in question_cols


def test_unique_constraints_present():
    """Direct from db/models.py — the stability guarantee and the build-dedup
    guarantee both depend on these actually existing in the DB, not just in
    the ORM layer."""
    from db.models import CorpusStrategyBuild, ExperimentAssignment
    assignment_uc = {tuple(c.columns.keys()) for c in
                     ExperimentAssignment.__table__.constraints
                     if c.__class__.__name__ == "UniqueConstraint"}
    assert ("experiment_id", "student_id", "topic_id") in assignment_uc

    build_uc = {tuple(c.columns.keys()) for c in
               CorpusStrategyBuild.__table__.constraints
               if c.__class__.__name__ == "UniqueConstraint"}
    assert ("corpus_id", "strategy") in build_uc
