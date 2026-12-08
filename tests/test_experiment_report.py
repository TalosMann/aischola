"""Phase J: experiment_report()'s arithmetic, against hand-seeded rows with
known expected numbers — the one place exact-number assertions matter, since
the SQL/aggregation is otherwise opaque. Everything is seeded directly against
the DB (no HTTP, no LLM) to keep the expected numbers simple to verify by hand.
"""
from __future__ import annotations

from datetime import datetime, timezone

from experiments.report import experiment_report
from db.models import (AttemptAnswer, Corpus, CorpusTopic, Experiment,
                      ExperimentAssignment, LearningEvidence, ReviewItem, Test,
                      TestAttempt, TestQuestion)


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


def test_report_shape_is_empty_but_well_formed_with_no_assignments(client, teacher_ctx):
    inst = teacher_ctx["institution_id"]
    with client.app.state.sessionmaker() as db:
        corpus = Corpus(institution_id=inst, name="Empty", status="ready",
                        rag_strategy="vector")
        db.add(corpus)
        db.flush()
        exp = Experiment(corpus_id=corpus.id, name="Empty exp",
                         arms=["vector", "no_rag"], status="active")
        db.add(exp)
        db.commit()
        report = experiment_report(db, exp.id)
    assert report == {"n": {}, "accuracy": {}, "gain": {}, "retention": {},
                      "significance": {}}


def test_n_and_accuracy_arithmetic(client, teacher_ctx, student_ctx):
    inst = teacher_ctx["institution_id"]
    uid = client.get("/auth/me", headers=_auth(student_ctx["token"])).json()["id"]
    with client.app.state.sessionmaker() as db:
        corpus = Corpus(institution_id=inst, name="Arith", status="ready",
                        rag_strategy="vector")
        db.add(corpus)
        db.flush()
        t1 = CorpusTopic(corpus_id=corpus.id, title="T1", summary="")
        t2 = CorpusTopic(corpus_id=corpus.id, title="T2", summary="")
        db.add_all([t1, t2])
        db.flush()
        exp = Experiment(corpus_id=corpus.id, name="Arith exp",
                         arms=["vector", "hyperrag"], status="active")
        db.add(exp)
        db.flush()

        # vector arm: t1 (3/4 = 0.75), hyperrag arm: t2 (1/2 = 0.5)
        db.add(ExperimentAssignment(experiment_id=exp.id, student_id=uid,
                                    topic_id=f"t{t1.id}", arm="vector"))
        db.add(ExperimentAssignment(experiment_id=exp.id, student_id=uid,
                                    topic_id=f"t{t2.id}", arm="hyperrag"))
        db.add(LearningEvidence(student_id=uid, topic_id=f"t{t1.id}",
                                cognitive="recall", source="session_step",
                                correct=3, total=4))
        db.add(LearningEvidence(student_id=uid, topic_id=f"t{t2.id}",
                                cognitive="recall", source="session_step",
                                correct=1, total=2))
        db.commit()
        report = experiment_report(db, exp.id)

    assert report["n"] == {"vector": 1, "hyperrag": 1}
    assert report["accuracy"]["vector"]["n"] == 1
    assert abs(report["accuracy"]["vector"]["mean_accuracy"] - 0.75) < 1e-9
    assert abs(report["accuracy"]["hyperrag"]["mean_accuracy"] - 0.5) < 1e-9
    # n=1 per arm -> stdev is 0.0 (not undefined) and no significance (n<2 per arm)
    assert report["accuracy"]["vector"]["stdev"] == 0.0
    assert report["significance"]["hyperrag_vs_vector"]["significant"] is False
    assert report["significance"]["hyperrag_vs_vector"]["t"] is None


def test_accuracy_averages_per_topic_ratio_not_raw_totals(client, teacher_ctx,
                                                          student_ctx):
    """One hyperactive student (lots of attempts on one topic) must not drown
    out another student's single topic within the same arm — the metric is
    the MEAN of per-(student,topic) ratios, not SUM(correct)/SUM(total)."""
    inst = teacher_ctx["institution_id"]
    uid1 = client.get("/auth/me", headers=_auth(student_ctx["token"])).json()["id"]
    with client.app.state.sessionmaker() as db:
        from db.models import AccessCode, User
        from core.security import hash_password
        from assessment.evidence import locked_profile
        # a second student, created directly (admin_token's bootstrap already
        # used up student_ctx's email) — avoids needing a second fixture.
        u2 = User(email="second.student@test.edu", role="student",
                 institution_id=inst, password_hash=hash_password("pw12345678"))
        db.add(u2)
        db.flush()
        uid2 = u2.id

        corpus = Corpus(institution_id=inst, name="Weighting", status="ready",
                        rag_strategy="vector")
        db.add(corpus)
        db.flush()
        t1 = CorpusTopic(corpus_id=corpus.id, title="T1", summary="")
        db.add(t1)
        db.flush()
        exp = Experiment(corpus_id=corpus.id, name="Weighting exp",
                         arms=["vector", "no_rag"], status="active")
        db.add(exp)
        db.flush()

        db.add(ExperimentAssignment(experiment_id=exp.id, student_id=uid1,
                                    topic_id=f"t{t1.id}", arm="vector"))
        db.add(ExperimentAssignment(experiment_id=exp.id, student_id=uid2,
                                    topic_id=f"t{t1.id}", arm="vector"))
        # student 1: 100/100 across many evidence rows (hyperactive, perfect)
        db.add(LearningEvidence(student_id=uid1, topic_id=f"t{t1.id}",
                                cognitive="recall", source="session_step",
                                correct=100, total=100))
        # student 2: 0/2 (one weak pair)
        db.add(LearningEvidence(student_id=uid2, topic_id=f"t{t1.id}",
                                cognitive="recall", source="session_step",
                                correct=0, total=2))
        db.commit()
        report = experiment_report(db, exp.id)

    # per-student ratios are 1.0 and 0.0 -> mean 0.5, NOT (100/102) = 0.98
    assert report["accuracy"]["vector"]["n"] == 2
    assert abs(report["accuracy"]["vector"]["mean_accuracy"] - 0.5) < 1e-9


def test_gain_and_retention_arithmetic(client, teacher_ctx, student_ctx):
    inst = teacher_ctx["institution_id"]
    uid = client.get("/auth/me", headers=_auth(student_ctx["token"])).json()["id"]
    with client.app.state.sessionmaker() as db:
        corpus = Corpus(institution_id=inst, name="Gain", status="ready",
                        rag_strategy="vector")
        db.add(corpus)
        db.flush()
        t1 = CorpusTopic(corpus_id=corpus.id, title="T1", summary="")
        db.add(t1)
        db.flush()
        tid = f"t{t1.id}"
        exp = Experiment(corpus_id=corpus.id, name="Gain exp",
                         arms=["vector", "no_rag"], status="active")
        db.add(exp)
        db.flush()
        db.add(ExperimentAssignment(experiment_id=exp.id, student_id=uid,
                                    topic_id=tid, arm="vector"))

        pre_test = Test(institution_id=inst, title="pre", origin="generated",
                        target_student_id=uid, rag_strategy="vector",
                        experiment_id=exp.id, phase="pre")
        post_test = Test(institution_id=inst, title="post", origin="generated",
                         target_student_id=uid, rag_strategy="vector",
                         experiment_id=exp.id, phase="post")
        db.add_all([pre_test, post_test])
        db.flush()
        pre_q = TestQuestion(test_id=pre_test.id, position=0, qtype="mcq",
                             prompt="p", answer="a", options=["a", "b"], topic_id=tid)
        post_q = TestQuestion(test_id=post_test.id, position=0, qtype="mcq",
                              prompt="p", answer="a", options=["a", "b"], topic_id=tid)
        db.add_all([pre_q, post_q])
        db.flush()
        pre_attempt = TestAttempt(test_id=pre_test.id, student_id=uid,
                                  score=0.0, max_score=1.0)
        post_attempt = TestAttempt(test_id=post_test.id, student_id=uid,
                                   score=1.0, max_score=1.0)
        db.add_all([pre_attempt, post_attempt])
        db.flush()
        db.add(AttemptAnswer(attempt_id=pre_attempt.id, question_id=pre_q.id,
                             response="b", awarded=0.0, correct=False))
        db.add(AttemptAnswer(attempt_id=post_attempt.id, question_id=post_q.id,
                             response="a", awarded=1.0, correct=True))

        # retention: box 4 (>= RETAINED_BOX=3) for this (student, topic)
        db.add(ReviewItem(student_id=uid, topic_id=tid, question="q", answer="a",
                          box=4, due_at=datetime.now(timezone.utc)))
        db.commit()
        report = experiment_report(db, exp.id)

    assert report["gain"]["vector"]["n"] == 1
    assert abs(report["gain"]["vector"]["mean_gain"] - 1.0) < 1e-9   # 1.0 - 0.0
    assert report["retention"]["vector"]["n"] == 1
    assert report["retention"]["vector"]["mean_box"] == 4
    assert report["retention"]["vector"]["retained_fraction"] == 1.0
