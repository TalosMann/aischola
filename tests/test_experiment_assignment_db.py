"""Phase J: assignment persistence + the resolve_strategy_for_topic integration
point against a real DB. The core guarantee under test: resolve_strategy_for_topic
returns None (no behavior change) for everything except a topic inside an
ACTIVE experiment, and an assignment is created exactly once and never changes.
"""
from __future__ import annotations

from experiments.assignment import get_or_create_assignment, resolve_strategy_for_topic
from db.models import Corpus, CorpusTopic, Experiment


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


def _make_corpus_and_topic(db, institution_id):
    corpus = Corpus(institution_id=institution_id, name="Exp corpus", status="ready",
                    rag_strategy="vector")
    db.add(corpus)
    db.flush()
    topic = CorpusTopic(corpus_id=corpus.id, title="Topic", summary="")
    db.add(topic)
    db.flush()
    return corpus, topic


def test_resolve_returns_none_outside_any_experiment(client, teacher_ctx, student_ctx):
    inst = teacher_ctx["institution_id"]
    with client.app.state.sessionmaker() as db:
        corpus, topic = _make_corpus_and_topic(db, inst)
        db.commit()
        resolved = resolve_strategy_for_topic(db, student_id=1, topic_id=f"t{topic.id}")
    assert resolved is None


def test_resolve_returns_none_for_a_building_experiment(client, teacher_ctx):
    inst = teacher_ctx["institution_id"]
    with client.app.state.sessionmaker() as db:
        corpus, topic = _make_corpus_and_topic(db, inst)
        exp = Experiment(corpus_id=corpus.id, name="Pending",
                         arms=["vector", "hyperrag"], status="building")
        db.add(exp)
        db.commit()
        resolved = resolve_strategy_for_topic(db, student_id=1, topic_id=f"t{topic.id}")
        db.rollback()
    assert resolved is None       # not yet active — the index may not exist


def test_resolve_assigns_once_and_stays_stable(client, teacher_ctx, student_ctx):
    inst = teacher_ctx["institution_id"]
    uid = client.get("/auth/me", headers=_auth(student_ctx["token"])).json()["id"]
    with client.app.state.sessionmaker() as db:
        corpus, topic = _make_corpus_and_topic(db, inst)
        exp = Experiment(corpus_id=corpus.id, name="Live",
                         arms=["vector", "cograg_safe", "hyperrag", "no_rag"],
                         status="active")
        db.add(exp)
        db.commit()
        tid = f"t{topic.id}"

        first = resolve_strategy_for_topic(db, student_id=uid, topic_id=tid)
        second = resolve_strategy_for_topic(db, student_id=uid, topic_id=tid)
        db.commit()
    assert first in exp.arms
    assert first == second                 # stable, not re-rolled

    with client.app.state.sessionmaker() as db:
        from db.models import ExperimentAssignment
        rows = db.query(ExperimentAssignment).filter_by(
            experiment_id=exp.id, student_id=uid, topic_id=tid).all()
        assert len(rows) == 1              # exactly one row, not one per call
        assert rows[0].arm == first
        db.rollback()


def test_get_or_create_assignment_is_idempotent(client, teacher_ctx):
    inst = teacher_ctx["institution_id"]
    with client.app.state.sessionmaker() as db:
        corpus, topic = _make_corpus_and_topic(db, inst)
        exp = Experiment(corpus_id=corpus.id, name="Idem",
                         arms=["vector", "hyperrag"], status="active")
        db.add(exp)
        db.commit()
        tid = f"t{topic.id}"

        a1 = get_or_create_assignment(db, experiment=exp, student_id=3, topic_id=tid)
        a2 = get_or_create_assignment(db, experiment=exp, student_id=3, topic_id=tid)
        db.commit()
    assert a1.id == a2.id and a1.arm == a2.arm


def test_different_topics_can_get_different_arms_same_student(client, teacher_ctx,
                                                               student_ctx):
    """Not a guarantee for any one pair, but across enough topics the per-topic
    randomization must actually vary, or the 'within-subject' design is broken."""
    inst = teacher_ctx["institution_id"]
    uid = client.get("/auth/me", headers=_auth(student_ctx["token"])).json()["id"]
    with client.app.state.sessionmaker() as db:
        corpus = Corpus(institution_id=inst, name="Many topics", status="ready",
                        rag_strategy="vector")
        db.add(corpus)
        db.flush()
        topics = []
        for i in range(12):
            t = CorpusTopic(corpus_id=corpus.id, title=f"T{i}", summary="")
            db.add(t)
            topics.append(t)
        db.flush()
        exp = Experiment(corpus_id=corpus.id, name="Spread",
                         arms=["vector", "cograg_safe", "hyperrag", "no_rag"],
                         status="active")
        db.add(exp)
        db.commit()

        arms = {resolve_strategy_for_topic(db, student_id=uid, topic_id=f"t{t.id}")
               for t in topics}
        db.commit()
    assert len(arms) > 1
