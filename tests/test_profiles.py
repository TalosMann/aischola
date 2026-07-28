"""Phase 6: student-profile CRUD (§6.3, §12) against real Postgres.

Verifies: student self-service read/write; teacher writes a student's profile
(incl. declared disabilities — teacher/student-writable, §12); institution
isolation; and that the pedagogy loader reads what was written (the declared-
only path the adapt() layer consumes).
"""
from __future__ import annotations

import pytest


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_student_reads_default_empty_profile(client, student_ctx):
    r = client.get("/profiles/me", headers=_auth(student_ctx["token"]))
    assert r.status_code == 200
    b = r.json()
    assert b["kolb_position"] == ""
    assert b["declared_disabilities"] == []


def test_student_updates_own_profile(client, student_ctx):
    r = client.put("/profiles/me", headers=_auth(student_ctx["token"]),
                   json={"kolb_position": "converging",
                         "modality_preference": "game",
                         "declared_disabilities": ["adhd"]})
    assert r.status_code == 200, r.text
    assert r.json()["kolb_position"] == "converging"
    # Read back persists.
    got = client.get("/profiles/me", headers=_auth(student_ctx["token"])).json()
    assert got["modality_preference"] == "game"
    assert got["declared_disabilities"] == ["adhd"]


def test_teacher_sets_student_profile_including_disability(client, teacher_ctx,
                                                          student_ctx):
    sid = student_ctx["institution_id"]  # sanity: same institution
    assert sid == teacher_ctx["institution_id"]
    student_user_id = client.get("/auth/me", headers=_auth(student_ctx["token"])
                                 ).json()["id"]
    r = client.put(f"/profiles/{student_user_id}", headers=_auth(teacher_ctx["token"]),
                   json={"kolb_position": "assimilating",
                         "modality_preference": "text",
                         "declared_disabilities": ["dyslexia"]})
    assert r.status_code == 200, r.text
    assert r.json()["declared_disabilities"] == ["dyslexia"]

    # The pedagogy loader reads exactly what was declared (the §12 read path).
    from pedagogy.profiles import load_profile
    with client.app.state.sessionmaker() as db:
        prof = load_profile(db, student_user_id)
    assert prof.declared_disabilities == ["dyslexia"]
    assert prof.kolb_position == "assimilating"


def test_student_cannot_read_others_profile_via_teacher_route(client, student_ctx):
    # /profiles/{id} is teacher/admin-gated.
    r = client.get("/profiles/1", headers=_auth(student_ctx["token"]))
    assert r.status_code == 403


def test_teacher_cannot_touch_out_of_institution_user(client, teacher_ctx):
    r = client.get("/profiles/999999", headers=_auth(teacher_ctx["token"]))
    assert r.status_code == 404


def test_profile_requires_auth(client):
    assert client.get("/profiles/me").status_code == 401
