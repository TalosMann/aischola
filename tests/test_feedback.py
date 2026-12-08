"""Phase K: the always-available feedback widget's backend — submit, admin
list, CSV export, and the /admin/impact funding-pitch snapshot."""
from __future__ import annotations

import pytest

from db.models import Feedback


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


def test_submit_requires_rating_or_comment(client, student_ctx):
    tok = student_ctx["token"]
    r = client.post("/feedback", json={"context": "general"}, headers=_auth(tok))
    assert r.status_code == 201
    assert r.json()["ok"] is False


def test_submit_with_rating_only(client, student_ctx):
    tok = student_ctx["token"]
    r = client.post("/feedback", json={"context": "lesson", "context_id": "t1",
                                       "page": "/web/student/lesson", "rating": 4},
                    headers=_auth(tok))
    assert r.status_code == 201
    body = r.json()
    assert body["ok"] is True and body["id"]


def test_submit_rejects_bad_context_and_out_of_range_rating(client, student_ctx):
    tok = student_ctx["token"]
    r = client.post("/feedback", json={"context": "not-a-real-context", "rating": 3},
                    headers=_auth(tok))
    assert r.status_code == 422
    r = client.post("/feedback", json={"context": "general", "rating": 9},
                    headers=_auth(tok))
    assert r.status_code == 422


def test_student_cannot_list_or_export_or_see_impact(client, student_ctx):
    tok = student_ctx["token"]
    assert client.get("/admin/feedback", headers=_auth(tok)).status_code == 403
    assert client.get("/admin/feedback/export", headers=_auth(tok)).status_code == 403
    assert client.get("/admin/impact", headers=_auth(tok)).status_code == 403


def test_teacher_sees_own_institution_feedback_newest_first(client, student_ctx,
                                                             teacher_ctx):
    stok, ttok = student_ctx["token"], teacher_ctx["token"]
    client.post("/feedback", json={"context": "chat", "comment": "first"},
               headers=_auth(stok))
    client.post("/feedback", json={"context": "chat", "comment": "second"},
               headers=_auth(stok))
    rows = client.get("/admin/feedback", headers=_auth(ttok)).json()
    comments = [r["comment"] for r in rows if r["comment"] in ("first", "second")]
    # newest first → "second" appears before "first"
    assert comments.index("second") < comments.index("first")
    assert all(r["email"] == "student.query@test.edu"
              for r in rows if r["comment"] in ("first", "second"))


def test_export_is_csv_with_header(client, student_ctx, teacher_ctx):
    stok, ttok = student_ctx["token"], teacher_ctx["token"]
    client.post("/feedback", json={"context": "general", "comment": "csv-check"},
               headers=_auth(stok))
    r = client.get("/admin/feedback/export", headers=_auth(ttok))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    lines = r.text.splitlines()
    assert lines[0].split(",")[:3] == ["id", "created_at", "email"]
    assert any("csv-check" in line for line in lines[1:])


def test_impact_snapshot_counts_feedback_and_students(client, student_ctx,
                                                       teacher_ctx):
    stok, ttok = student_ctx["token"], teacher_ctx["token"]
    client.post("/feedback", json={"context": "general", "rating": 5},
               headers=_auth(stok))
    body = client.get("/admin/impact", headers=_auth(ttok)).json()
    assert body["students"] >= 1
    assert body["feedback"]["n"] >= 1
    assert body["feedback"]["avg_rating"] is not None
    assert "llm_cost_usd" in body and "llm_calls" in body
    assert "sessions" in body and "mastery_topics_reached" in body


def test_feedback_is_scoped_to_institution(client, teacher_ctx):
    """A teacher must not see feedback authored by a user of a DIFFERENT
    institution — the whole point of joining through users.institution_id.
    Uses a throwaway user/institution created directly in the DB (never
    touching the shared session-scoped student/teacher fixtures)."""
    with client.app.state.sessionmaker() as db:
        from core.security import hash_password
        from db.models import Institution, User
        other_inst = Institution(name="Other Co")
        db.add(other_inst)
        db.flush()
        other_user = User(institution_id=other_inst.id, role="student",
                          email="outsider@other.edu",
                          password_hash=hash_password("outsider-pw-1"))
        db.add(other_user)
        db.flush()
        db.add(Feedback(user_id=other_user.id, context="general",
                        context_id="", page="", rating=1, comment="other-inst"))
        db.commit()
    ttok = teacher_ctx["token"]
    rows = client.get("/admin/feedback", headers=_auth(ttok)).json()
    assert not any(r["comment"] == "other-inst" for r in rows)
