"""Test fixtures.

API tests run against a real Postgres (§5 — never an in-memory fake): a
dedicated `schola_test` database inside the compose db container, created
fresh per test session and migrated to head via the real Alembic migrations.
"""
from __future__ import annotations

import os

# Must be set before core.config / api.app are imported anywhere below.
_TEST_DSN = "postgresql+psycopg://schola:schola@localhost:5433/schola_test"
os.environ["DATABASE_URL"] = _TEST_DSN

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text


@pytest.fixture(scope="session")
def test_database():
    """Fresh schola_test DB, migrated to head with the real migrations."""
    admin_engine = create_engine(
        "postgresql+psycopg://schola:schola@localhost:5433/postgres",
        isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text("DROP DATABASE IF EXISTS schola_test WITH (FORCE)"))
        conn.execute(text("CREATE DATABASE schola_test"))
    admin_engine.dispose()

    command.upgrade(AlembicConfig("alembic.ini"), "head")
    yield _TEST_DSN


@pytest.fixture(scope="session")
def client(test_database):
    from api.app import app
    # Context manager triggers lifespan (config load, engine, sessionmaker).
    with TestClient(app) as c:
        # student_ctx/teacher_ctx are session-scoped (one shared user for the
        # whole suite), so hundreds of tests can legitimately hit an LLM-backed
        # route for the SAME user within the same wall-clock window — traffic
        # the production rate-limit default was never meant to survive. Off by
        # default here; tests exercising the limiter itself (test_limits.py)
        # opt back in locally and restore it in their own teardown.
        c.app.state.cfg.limits.llm_requests_per_window = 0
        yield c


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def admin_token(client):
    """Idempotent admin login. Bootstraps the instance if needed (409 if
    test_api already did) so any module can request this fixture standalone."""
    client.post("/admin/bootstrap", json={
        "institution_name": "Test Academy", "email": "admin@test.edu",
        "password": "admin-pass-1"})
    r = client.post("/auth/login", json={"email": "admin@test.edu",
                                         "password": "admin-pass-1"})
    return r.json()["access_token"]


@pytest.fixture(scope="session")
def teacher_ctx(client, admin_token):
    """A ready-to-use teacher: (token, institution_id). Distinct email from
    test_api's teacher so the two never collide across run orders."""
    client.post("/admin/teachers", json={"email": "teacher.ingest@test.edu",
                                         "password": "teach-ingest-1"},
                headers=_auth(admin_token))
    tok = client.post("/auth/login", json={"email": "teacher.ingest@test.edu",
                                            "password": "teach-ingest-1"}
                      ).json()["access_token"]
    inst = client.get("/auth/me", headers=_auth(tok)).json()["institution_id"]
    return {"token": tok, "institution_id": inst}


@pytest.fixture(scope="session")
def student_ctx(client, admin_token):
    """A ready-to-use student: (token, institution_id)."""
    code = client.post("/admin/access-codes", json={"role": "student"},
                       headers=_auth(admin_token)).json()["code"]
    client.post("/auth/join", json={"code": code, "email": "student.query@test.edu",
                                    "password": "stud-query-1"})
    tok = client.post("/auth/login", json={"email": "student.query@test.edu",
                                            "password": "stud-query-1"}
                      ).json()["access_token"]
    inst = client.get("/auth/me", headers=_auth(tok)).json()["institution_id"]
    return {"token": tok, "institution_id": inst}
