"""Phase D-2: adaptive learning-session orchestrator (server-persisted).

Walks a full session network-free: FakeGroundedStrategy feeds retrieve_context,
a FakeLLM synthesizer returns script+Q&A, and we step through every activity —
injecting a miss to prove the focused re-explanation, spaced-review enqueue, and
cognitive-gated mastery all fire.
"""
from __future__ import annotations

import pytest

from core.types import Document, inst_ns
from db.models import LearningSession, StudentProfile
from lessons.synthesis import ContentSynthesizer
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import (SYNTHESIS_JSON, FakeGroundedStrategy, FakeLLM,
                          FakeProvider)


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture()
def session_env(client, student_ctx):
    orig_p, orig_s = client.app.state.provider, client.app.state.synthesizer
    grounded = FakeGroundedStrategy()
    grounded.store[inst_ns(student_ctx["institution_id"])] = [Document(
        content="Mitochondria are the powerhouse of the cell and make ATP.",
        title="cell")]
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base] general answer."))
    # synthesizer LLM returns script+Q&A; focus re-explanation returns prose.
    synth = FakeLLM(responses={"struggled with these points": "Recall: ATP is the "
                               "energy molecule made by mitochondria."},
                    default=SYNTHESIS_JSON)
    client.app.state.provider = FakeProvider(
        by_key={"vector": grounded, "cograg_safe": grounded, "no_rag": base}, llm=synth)
    client.app.state.synthesizer = ContentSynthesizer(lambda: synth)
    yield
    client.app.state.provider, client.app.state.synthesizer = orig_p, orig_s


def test_full_session_walk_adapts_and_scores(client, student_ctx, session_env):
    stok = student_ctx["token"]
    uid = client.get("/auth/me", headers=_auth(stok)).json()["id"]

    start = client.post("/student/sessions", headers=_auth(stok),
                        json={"topic": "mitochondria", "topic_id": "t42"})
    assert start.status_code == 200, start.text
    body = start.json()
    sid = body["session"]["id"]
    step = body["step"]
    assert step["content"]["kind"] == "explain"          # sessions open with teaching
    assert body["session"]["out_of_scope"] is False

    kinds_seen, missed_once, focus_seen, guard = [], False, False, 0
    while guard < 25:
        guard += 1
        kinds_seen.append(step["kind"])
        if step["kind"] == "explain_focus":
            focus_seen = True
        if step["kind"] in ("explain", "explain_focus"):
            payload = {"correct": 0, "total": 0, "missed": []}
        elif step["kind"] == "explain_back":
            payload = {"correct": 2, "total": 2, "missed": []}
        else:                                            # a Q&A / sequence game
            if not missed_once:
                payload = {"correct": 1, "total": 2, "missed": ["mitochondria"]}
                missed_once = True
            else:
                payload = {"correct": 2, "total": 2, "missed": []}
        r = client.post(f"/student/sessions/{sid}/steps/{step['id']}/result",
                        headers=_auth(stok), json=payload).json()
        if r.get("done"):
            break
        step = r["step"]

    assert r["done"] is True
    assert focus_seen, f"a focused re-explanation should follow a miss; saw {kinds_seen}"

    # mastery updated for the topic node (so the ball recolours)
    with client.app.state.sessionmaker() as db:
        prof = db.get(StudentProfile, uid)
        mastery = (prof.interaction_history or {}).get("mastery", {})
        assert "t42" in mastery and mastery["t42"]["cognitive"]
        sess = db.get(LearningSession, sid)
        assert sess.status == "completed"

    # the missed item was enqueued for spaced review
    assert client.get("/student/review/due", headers=_auth(stok)).json()["count"] >= 1


def test_resume_returns_current_step(client, student_ctx, session_env):
    stok = student_ctx["token"]
    start = client.post("/student/sessions", headers=_auth(stok),
                        json={"topic": "mitochondria"}).json()
    sid = start["session"]["id"]
    got = client.get(f"/student/sessions/{sid}", headers=_auth(stok)).json()
    assert got["step"]["id"] == start["step"]["id"]      # resume = same current step
    assert got["session"]["status"] == "active"


def test_session_ownership_and_auth(client, student_ctx, session_env):
    assert client.post("/student/sessions", json={"topic": "x"}).status_code == 401
    assert client.get("/student/sessions/999999",
                      headers=_auth(student_ctx["token"])).status_code == 404
