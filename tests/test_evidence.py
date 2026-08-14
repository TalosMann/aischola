"""Phase G: learning evidence (assessment/evidence.py).

The mastery map is a derived cache; these rows are the record. The load-bearing
property is REPLAY — `rebuild_mastery` must reproduce the live map from evidence
alone, or the cache has drifted from its source and the audit trail is a lie.
"""
from __future__ import annotations

from assessment.evidence import (evidence_for, get_mastery, rebuild_mastery,
                                 record, record_and_apply)
from db.models import StudentProfile


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


def _uid(client, token):
    return client.get("/auth/me", headers=_auth(token)).json()["id"]


def test_record_and_apply_writes_evidence_and_mastery(client, student_ctx):
    uid = _uid(client, student_ctx["token"])
    with client.app.state.sessionmaker() as db:
        mastery = record_and_apply(
            db, uid, [{"topic_id": "ev1", "cognitive": "recall", "correct": 2,
                       "total": 2, "title": "Photosynthesis"}],
            source="session_step", source_id=4242)
        assert mastery["ev1"]["level"] == "intermediate"

        rows = evidence_for(db, uid, topic_id="ev1")
        assert len(rows) == 1
        row = rows[0]
        assert (row.source, row.source_id) == ("session_step", 4242)
        assert (row.correct, row.total) == (2, 2)
        assert row.topic_title == "Photosynthesis"
        assert row.placement is False

        # the derived cache on the profile matches what was returned
        prof = db.get(StudentProfile, uid)
        assert (prof.interaction_history or {})["mastery"]["ev1"]["level"] == \
            "intermediate"
        db.rollback()


def test_record_without_apply_leaves_mastery_untouched(client, student_ctx):
    """Signal that is worth keeping but shouldn't move the ladder on its own."""
    uid = _uid(client, student_ctx["token"])
    with client.app.state.sessionmaker() as db:
        before = dict(get_mastery(db, uid))
        record(db, uid, [{"topic_id": "ev_norec", "cognitive": "recall",
                          "correct": 1, "total": 1}], source="chat")
        assert len(evidence_for(db, uid, topic_id="ev_norec")) == 1
        assert get_mastery(db, uid) == before
        db.rollback()


def test_observations_without_a_topic_are_dropped(client, student_ctx):
    uid = _uid(client, student_ctx["token"])
    with client.app.state.sessionmaker() as db:
        n_before = len(evidence_for(db, uid))
        assert record_and_apply(db, uid,
                                [{"cognitive": "recall", "correct": 1, "total": 1}],
                                source="session_step") == {}
        assert len(evidence_for(db, uid)) == n_before
        db.rollback()


def test_rebuild_reproduces_the_live_mastery_map(client, student_ctx):
    """The point of the table: replay evidence, get the same answer."""
    uid = _uid(client, student_ctx["token"])
    with client.app.state.sessionmaker() as db:
        # a placement, then gated activity that raises off it
        record_and_apply(db, uid, [{"topic_id": "ev2", "cognitive": "recognition",
                                    "correct": 1, "total": 3, "title": "Osmosis"}],
                         source="diagnostic", placement=True)
        record_and_apply(db, uid, [{"topic_id": "ev2", "cognitive": "production",
                                    "correct": 2, "total": 2, "title": "Osmosis"}],
                         source="session_step")
        live = get_mastery(db, uid)
        assert live["ev2"]["level"] == "scholar"

        replayed = rebuild_mastery(db, uid)
        assert replayed["ev2"]["level"] == live["ev2"]["level"]
        assert replayed["ev2"]["cognitive"] == live["ev2"]["cognitive"]
        db.rollback()


def test_rebuild_replays_placement_demotion_in_order(client, student_ctx):
    """A placement may lower a level; replay must honour that, not just raise."""
    uid = _uid(client, student_ctx["token"])
    with client.app.state.sessionmaker() as db:
        record_and_apply(db, uid, [{"topic_id": "ev3", "cognitive": "recognition",
                                    "correct": 3, "total": 3}],
                         source="diagnostic", placement=True)
        record_and_apply(db, uid, [{"topic_id": "ev3", "cognitive": "recognition",
                                    "correct": 1, "total": 3}],
                         source="diagnostic", placement=True)
        assert rebuild_mastery(db, uid)["ev3"]["level"] == \
            get_mastery(db, uid)["ev3"]["level"] == "beginner"
        db.rollback()


# ── the existing grading paths now leave evidence behind ─────────────────────

def test_review_endpoint_records_evidence(client, student_ctx):
    from db.models import ReviewItem
    stok = student_ctx["token"]
    uid = _uid(client, stok)
    with client.app.state.sessionmaker() as db:
        it = ReviewItem(student_id=uid, topic_id="ev_review", question="Q-evidence?",
                        answer="A", distractors=["B"], cognitive="recall",
                        box=1, misses=1, seen=0)
        db.add(it)
        db.commit()
        item_id = it.id

    r = client.post("/student/review/result", headers=_auth(stok),
                    json={"results": [{"item_id": item_id, "correct": True}]})
    assert r.status_code == 200, r.text

    with client.app.state.sessionmaker() as db:
        rows = evidence_for(db, uid, topic_id="ev_review")
        assert len(rows) == 1
        assert rows[0].source == "review"
        assert (rows[0].correct, rows[0].total) == (1, 1)


def test_diagnostic_records_placement_evidence(client, student_ctx):
    from assessment.diagnostic import record_mastery
    uid = _uid(client, student_ctx["token"])
    with client.app.state.sessionmaker() as db:
        mastery = record_mastery(db, uid, [
            {"topic_id": "ev_diag", "correct": 2, "total": 4, "title": "Diffusion"}])
        assert mastery["ev_diag"]["level"] == "intermediate"

        rows = evidence_for(db, uid, topic_id="ev_diag")
        assert len(rows) == 1 and rows[0].source == "diagnostic"
        assert rows[0].placement is True

        # the aggregate still lands in assessment history (difficulty_for reads it)
        prof = db.get(StudentProfile, uid)
        assert (prof.interaction_history or {})["assessments"][-1]["origin"] == \
            "diagnostic"
        db.rollback()
