"""Phase D-1: spaced-repetition review queue (assessment/review.py + endpoints)."""
from __future__ import annotations

from assessment.review import (apply_review_result, due_count, due_items,
                               enqueue_miss)
from db.models import ReviewItem, StudentProfile


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


def _uid(client, token):
    return client.get("/auth/me", headers=_auth(token)).json()["id"]


# ── unit: Leitner mechanics ──────────────────────────────────────────────────

def test_enqueue_then_promote_and_reset(client, student_ctx):
    uid = _uid(client, student_ctx["token"])
    with client.app.state.sessionmaker() as db:
        it = enqueue_miss(db, uid, topic_id="t1", question="Q-review-unit?",
                          answer="A", distractors=["B", "C"], cognitive="recall")
        assert it.box == 1 and it.misses == 1
        # a correct review promotes the box (longer interval)
        apply_review_result(db, it, correct=True)
        assert it.box == 2 and it.seen == 1
        # a miss resets to box 1
        apply_review_result(db, it, correct=False)
        assert it.box == 1 and it.misses == 2
        # re-enqueue the same question doesn't duplicate
        again = enqueue_miss(db, uid, topic_id="t1", question="Q-review-unit?", answer="A")
        assert again.id == it.id
        db.rollback()


# ── endpoints ────────────────────────────────────────────────────────────────

def test_due_and_result_endpoints_apply_leitner_and_mastery(client, student_ctx):
    stok = student_ctx["token"]
    uid = _uid(client, stok)
    with client.app.state.sessionmaker() as db:
        it = ReviewItem(student_id=uid, topic_id="t777", question="What makes ATP?",
                        answer="mitochondria", distractors=["nucleus", "ribosome"],
                        cognitive="recall", box=1, misses=1, seen=0)
        db.add(it)
        db.commit()
        item_id = it.id

    due = client.get("/student/review/due", headers=_auth(stok)).json()["count"]
    assert due >= 1
    served = client.get("/student/review", headers=_auth(stok)).json()["items"]
    assert any(i["id"] == item_id for i in served)

    r = client.post("/student/review/result", headers=_auth(stok),
                    json={"results": [{"item_id": item_id, "correct": True}]})
    assert r.status_code == 200, r.text

    with client.app.state.sessionmaker() as db:
        it = db.get(ReviewItem, item_id)
        assert it.box == 2 and it.seen == 1               # promoted
        prof = db.get(StudentProfile, uid)
        # a correct recall review feeds mastery (recall gates intermediate)
        m = (prof.interaction_history or {}).get("mastery", {})
        assert m.get("t777", {}).get("cognitive", {}).get("recall", {}).get("total") == 1


def test_review_requires_auth(client):
    assert client.get("/student/review/due").status_code == 401
    assert client.post("/student/review/result", json={"results": []}).status_code == 401
