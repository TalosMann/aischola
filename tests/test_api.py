"""Phase 1 exit criteria (§10), exercised end-to-end against real Postgres:
  - institution admin can create a teacher account
  - a student can self-enroll via access code
  - role-gated endpoints reject wrong roles
Tests are ordered as one flow; module-scoped state carries tokens forward.
"""
from __future__ import annotations

import pytest

STATE: dict = {}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ─── Bootstrap ────────────────────────────────────────────────────────────────

def test_bootstrap_creates_institution_and_admin(client):
    r = client.post("/admin/bootstrap", json={
        "institution_name": "Test Academy",
        "email": "admin@test.edu", "password": "admin-pass-1"})
    assert r.status_code == 201, r.text
    STATE["institution_id"] = r.json()["institution_id"]


def test_bootstrap_refuses_second_run(client):
    r = client.post("/admin/bootstrap", json={
        "institution_name": "Evil Academy",
        "email": "evil@test.edu", "password": "evil-pass-1"})
    assert r.status_code == 409


# ─── Login ────────────────────────────────────────────────────────────────────

def test_admin_login(client):
    r = client.post("/auth/login", json={"email": "admin@test.edu",
                                         "password": "admin-pass-1"})
    assert r.status_code == 200, r.text
    STATE["admin_token"] = r.json()["access_token"]


def test_login_wrong_password_rejected(client):
    r = client.post("/auth/login", json={"email": "admin@test.edu",
                                         "password": "wrong-password"})
    assert r.status_code == 401


# ─── Exit criterion 1: admin creates a teacher account ───────────────────────

def test_admin_creates_teacher(client):
    r = client.post("/admin/teachers",
                    json={"email": "teacher@test.edu", "password": "teach-pass-1"},
                    headers=_auth(STATE["admin_token"]))
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "teacher"
    assert r.json()["institution_id"] == STATE["institution_id"]

    r = client.post("/auth/login", json={"email": "teacher@test.edu",
                                         "password": "teach-pass-1"})
    assert r.status_code == 200
    STATE["teacher_token"] = r.json()["access_token"]


# ─── Exit criterion 3: role-gated endpoints reject wrong roles ───────────────

def test_teacher_cannot_create_teacher(client):
    r = client.post("/admin/teachers",
                    json={"email": "t2@test.edu", "password": "teach-pass-2"},
                    headers=_auth(STATE["teacher_token"]))
    assert r.status_code == 403


def test_unauthenticated_rejected(client):
    assert client.post("/admin/teachers",
                       json={"email": "x@test.edu", "password": "x-pass-123"}
                       ).status_code == 401
    assert client.get("/auth/me").status_code == 401


def test_garbage_token_rejected(client):
    r = client.get("/auth/me", headers=_auth("not-a-jwt"))
    assert r.status_code == 401


# ─── Exit criterion 2: student self-enrolls via access code ──────────────────

def test_teacher_mints_student_code(client):
    r = client.post("/admin/access-codes",
                    json={"role": "student", "uses_remaining": 2},
                    headers=_auth(STATE["teacher_token"]))
    assert r.status_code == 201, r.text
    STATE["student_code"] = r.json()["code"]
    assert r.json()["uses_remaining"] == 2


def test_teacher_cannot_mint_teacher_code(client):
    r = client.post("/admin/access-codes", json={"role": "teacher"},
                    headers=_auth(STATE["teacher_token"]))
    assert r.status_code == 403


def test_student_joins_with_code(client):
    r = client.post("/auth/join", json={
        "code": STATE["student_code"],
        "email": "student@test.edu", "password": "stud-pass-1"})
    assert r.status_code == 201, r.text
    STATE["student_token"] = r.json()["access_token"]

    me = client.get("/auth/me", headers=_auth(STATE["student_token"]))
    assert me.status_code == 200
    assert me.json()["role"] == "student"
    assert me.json()["institution_id"] == STATE["institution_id"]


def test_student_cannot_use_admin_or_teacher_endpoints(client):
    for path, body in (("/admin/teachers",
                        {"email": "y@test.edu", "password": "y-pass-123"}),
                       ("/admin/access-codes", {"role": "student"})):
        r = client.post(path, json=body, headers=_auth(STATE["student_token"]))
        assert r.status_code == 403, f"{path}: {r.status_code}"


def test_code_uses_decrement_and_exhaust(client):
    # Second (last) use succeeds…
    r = client.post("/auth/join", json={
        "code": STATE["student_code"],
        "email": "student2@test.edu", "password": "stud-pass-2"})
    assert r.status_code == 201
    # …third is exhausted.
    r = client.post("/auth/join", json={
        "code": STATE["student_code"],
        "email": "student3@test.edu", "password": "stud-pass-3"})
    assert r.status_code == 400
    assert "exhausted" in r.json()["detail"].lower()


def test_unknown_code_rejected(client):
    r = client.post("/auth/join", json={
        "code": "NOPE1234", "email": "s4@test.edu", "password": "stud-pass-4"})
    assert r.status_code == 404


def test_expired_code_rejected(client):
    r = client.post("/admin/access-codes",
                    json={"role": "student",
                          "expires_at": "2020-01-01T00:00:00Z"},
                    headers=_auth(STATE["admin_token"]))
    assert r.status_code == 201
    r = client.post("/auth/join", json={
        "code": r.json()["code"],
        "email": "s5@test.edu", "password": "stud-pass-5"})
    assert r.status_code == 400
    assert "expired" in r.json()["detail"].lower()


def test_duplicate_email_rejected_on_join(client):
    r = client.post("/admin/access-codes", json={"role": "student"},
                    headers=_auth(STATE["admin_token"]))
    code = r.json()["code"]
    r = client.post("/auth/join", json={
        "code": code, "email": "student@test.edu", "password": "stud-pass-6"})
    assert r.status_code == 409


# ─── RAG strategy picker catalog (the dropdown's data source) ────────────────

def test_strategy_catalog_requires_auth(client):
    assert client.get("/rag/strategies").status_code == 401


def test_strategy_catalog_lists_selectable_pipelines(client):
    r = client.get("/rag/strategies", headers=_auth(STATE["student_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    keys = [s["key"] for s in body["strategies"]]
    assert keys == ["no_rag", "cograg_safe", "cograg_official", "hyperrag"]  # presentation order
    by_key = {s["key"]: s for s in body["strategies"]}
    # Ungrounded baseline is flagged so the UI can warn before it's picked.
    assert by_key["no_rag"]["grounded"] is False
    assert by_key["cograg_safe"]["grounded"] is True
    # Default is the grounded, gate-passing strategy — never No-RAG.
    assert body["default"] == "cograg_safe"
    assert by_key["cograg_safe"]["is_default"] is True
    assert by_key["no_rag"]["is_default"] is False
