"""Phase D-3: per-student format personalization (blend + epsilon-greedy)."""
from __future__ import annotations

import uuid

import pytest

from db.models import LearningSession, SessionStep
from sessions.personalize import (MIN_SESSIONS, format_score,
                                  personalized_order)

GAMES = ["bubble_shooter", "match_word", "fill_blanks"]


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


class _RNG:
    """Deterministic: never triggers epsilon (random()=1.0), shuffle = identity."""
    def random(self):
        return 1.0

    def shuffle(self, seq):
        return None


@pytest.fixture()
def fresh_student(client, admin_token):
    """A brand-new student so completed-session counts start at zero."""
    code = client.post("/admin/access-codes", json={"role": "student"},
                       headers=_auth(admin_token)).json()["code"]
    email = f"pers.{uuid.uuid4().hex[:8]}@test.edu"
    client.post("/auth/join", json={"code": code, "email": email,
                                    "password": "personalize-pass-1"})
    tok = client.post("/auth/login", json={"email": email,
                                           "password": "personalize-pass-1"}
                      ).json()["access_token"]
    uid = client.get("/auth/me", headers=_auth(tok)).json()["id"]
    return {"token": tok, "id": uid}


def _seed(client, uid, n_sessions, steps):
    """steps: list of (kind, correct, total) applied to every seeded session."""
    with client.app.state.sessionmaker() as db:
        for _ in range(n_sessions):
            s = LearningSession(student_id=uid, topic_text="t", rag_strategy="cograg_safe",
                                plan=["explain"], position=99, status="completed", content={})
            db.add(s)
            db.flush()
            for j, (kind, c, t) in enumerate(steps):
                db.add(SessionStep(session_id=s.id, position=j, kind=kind,
                                   cognitive="", content={}, correct=c, total=t))
        db.commit()


# ── unit: the blend ──────────────────────────────────────────────────────────

def test_format_score_blends_performance_and_engagement():
    assert format_score({"correct": 4, "total": 4, "attempts": 2, "encounters": 2}) == 1.0
    # 0.6*0.5 (accuracy) + 0.4*0.5 (completion) = 0.5
    assert abs(format_score({"correct": 1, "total": 2, "attempts": 1, "encounters": 2}) - 0.5) < 1e-9
    assert format_score(None) == 0.0
    # a skipped format (never played) scores 0 on both axes
    assert format_score({"correct": 0, "total": 0, "attempts": 0, "encounters": 3}) == 0.0


# ── ordering: explore until enough data, then rank ───────────────────────────

def test_orders_are_exploratory_until_min_sessions(client, fresh_student):
    with client.app.state.sessionmaker() as db:
        order = personalized_order(db, fresh_student["id"], GAMES, rng=_RNG())
    assert set(order) == set(GAMES)                 # all games kept (gate coverage)


def test_ranks_best_fit_first_after_enough_data(client, fresh_student):
    uid = fresh_student["id"]
    # match_word: aced + always played; fill_blanks: poor + often skipped.
    _seed(client, uid, MIN_SESSIONS, [
        ("match_word", 2, 2), ("fill_blanks", 0, 2), ("bubble_shooter", 1, 2)])
    with client.app.state.sessionmaker() as db:
        order = personalized_order(db, uid, GAMES, rng=_RNG())
    assert order[0] == "match_word"                 # best fit leads
    assert order[-1] == "fill_blanks"               # worst fit last
    assert set(order) == set(GAMES)                 # still covers every gate


def test_format_fit_endpoint(client, fresh_student):
    uid = fresh_student["id"]
    _seed(client, uid, 1, [("bubble_shooter", 2, 2)])
    r = client.get("/student/format-fit", headers=_auth(fresh_student["token"])).json()
    assert r["personalizing"] is False              # only 1 session
    assert any(f["format"] == "bubble_shooter" for f in r["formats"])


def test_format_fit_requires_auth(client):
    assert client.get("/student/format-fit").status_code == 401
