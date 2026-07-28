"""Phase B: assessment — teacher-authored + system-generated personalized tests,
auto-grading (MC + short-answer), and the results loop.

Network-free: FakeGroundedStrategy for the corpus + a FakeLLM that returns
generation JSON and short-answer grading verdicts by prompt substring.
"""
from __future__ import annotations

import asyncio

import pytest

from assessment.generation import difficulty_for
from assessment.grading import grade_answer
from core.types import Document, inst_ns
from db.models import StudentProfile, TestQuestion
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import FakeGroundedStrategy, FakeLLM, FakeProvider

GEN_JSON = (
    '{"questions": ['
    '{"qtype": "mcq", "prompt": "What is the powerhouse of the cell?", '
    '"answer": "mitochondria", "options": ["mitochondria","nucleus","ribosome","golgi"]}, '
    '{"qtype": "short_answer", "prompt": "What molecule stores cellular energy?", '
    '"answer": "ATP"}]}')

# Keyed by prompt substring: generation vs short-answer grading.
UTIL_RESPONSES = {
    "exam questions": GEN_JSON,                       # generation prompt
    "grading a student's short answer": "correct\nWell explained.",
}


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


class _Q:  # lightweight question stand-in for grading unit tests
    def __init__(self, qtype, answer, prompt="q"):
        self.qtype, self.answer, self.prompt = qtype, answer, prompt


# ── grading units ────────────────────────────────────────────────────────────

def test_mcq_grading_is_exact_and_case_insensitive():
    q = _Q("mcq", "Mitochondria")
    assert asyncio.run(grade_answer(q, "mitochondria"))["correct"] is True
    assert asyncio.run(grade_answer(q, "nucleus"))["correct"] is False


def test_short_answer_grading_uses_llm_verdict():
    q = _Q("short_answer", "ATP")
    llm = FakeLLM(default="correct\nGood.")
    assert asyncio.run(grade_answer(q, "it is ATP", llm=llm))["awarded"] == 1.0
    llm_partial = FakeLLM(default="partial\nClose.")
    assert asyncio.run(grade_answer(q, "energy", llm=llm_partial))["awarded"] == 0.5
    assert asyncio.run(grade_answer(q, "", llm=llm))["awarded"] == 0.0  # blank


def test_difficulty_personalizes_from_history():
    assert difficulty_for({}) == "intermediate"                        # no history
    assert difficulty_for({"assessments": [{"score": 9, "max_score": 10}]}) == "hard"
    assert difficulty_for({"assessments": [{"score": 2, "max_score": 10}]}) == "easy"


# ── endpoint fixtures ─────────────────────────────────────────────────────────

@pytest.fixture()
def assess_env(client, student_ctx):
    orig = client.app.state.provider
    grounded = FakeGroundedStrategy()
    grounded.store[inst_ns(student_ctx["institution_id"])] = [
        Document(content="Mitochondria are the powerhouse of the cell and make "
                         "ATP, the energy molecule.", title="cell")]
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base-llm] answer."))
    util = FakeLLM(responses=UTIL_RESPONSES, default="incorrect\nNo.")
    client.app.state.provider = FakeProvider(
        by_key={"cograg_safe": grounded, "no_rag": base}, llm=util)
    yield
    client.app.state.provider = orig


def _profile_history(client, user_id):
    with client.app.state.sessionmaker() as db:
        p = db.get(StudentProfile, user_id)
        return dict(p.interaction_history or {}) if p else {}


# ── teacher-authored test → student takes → graded → results loop ────────────

def test_teacher_test_taken_graded_and_looped_back(client, teacher_ctx, student_ctx,
                                                  assess_env):
    # Teacher authors a mixed test.
    created = client.post("/teacher/tests", headers=_auth(teacher_ctx["token"]),
                          json={"title": "Cell Quiz", "questions": [
                              {"qtype": "mcq", "prompt": "Powerhouse of the cell?",
                               "answer": "mitochondria",
                               "options": ["mitochondria", "nucleus", "ribosome"]},
                              {"qtype": "short_answer",
                               "prompt": "What molecule stores energy?", "answer": "ATP"}]})
    assert created.status_code == 201, created.text
    test_id = created.json()["id"]

    # Student sees it and fetches it to take — WITHOUT answers leaking.
    stok = student_ctx["token"]
    listed = client.get("/student/tests", headers=_auth(stok)).json()
    assert any(t["id"] == test_id for t in listed)
    fetched = client.get(f"/student/tests/{test_id}", headers=_auth(stok)).json()
    for q in fetched["questions"]:
        assert "answer" not in q                     # never leak the answer key

    qids = [q["id"] for q in fetched["questions"]]
    result = client.post(f"/student/tests/{test_id}/attempt", headers=_auth(stok),
                         json={"answers": [{"question_id": qids[0], "response": "mitochondria"},
                                           {"question_id": qids[1], "response": "it's ATP"}]})
    assert result.status_code == 200, result.text
    r = result.json()
    assert r["score"] == 2.0 and r["max_score"] == 2.0    # both correct
    assert all(a["correct"] for a in r["answers"])

    # Results loop: teacher sees the attempt…
    tres = client.get(f"/teacher/tests/{test_id}/results",
                      headers=_auth(teacher_ctx["token"])).json()
    assert len(tres) == 1 and tres[0]["score"] == 2.0
    # …and it's written into the student profile (feeds future personalization).
    hist = _profile_history(client, _uid(client, stok))
    assert hist.get("assessments") and hist["assessments"][-1]["score"] == 2.0


def _uid(client, token):
    return client.get("/auth/me", headers=_auth(token)).json()["id"]


# ── system-generated personalized test ───────────────────────────────────────

def test_generate_personalized_test_then_take(client, student_ctx, assess_env):
    stok = student_ctx["token"]
    gen = client.post("/student/tests/generate", headers=_auth(stok),
                      json={"topic": "mitochondria", "num_questions": 2})
    assert gen.status_code == 200, gen.text
    t = gen.json()
    assert t["origin"] == "generated"
    assert len(t["questions"]) == 2
    for q in t["questions"]:
        assert "answer" not in q                     # answers not leaked

    qids = [q["id"] for q in t["questions"]]
    r = client.post(f"/student/tests/{t['id']}/attempt", headers=_auth(stok),
                    json={"answers": [{"question_id": qids[0], "response": "mitochondria"},
                                      {"question_id": qids[1], "response": "ATP"}]}).json()
    assert r["max_score"] == 2.0


def test_generation_declines_when_topic_not_in_corpus(client, student_ctx, assess_env):
    r = client.post("/student/tests/generate", headers=_auth(student_ctx["token"]),
                    json={"topic": "quantum chromodynamics"})
    # Corpus can't ground it → no fabricated test.
    assert r.status_code == 422


def test_assessment_requires_auth(client):
    assert client.get("/student/tests").status_code == 401
    assert client.post("/teacher/tests", json={"title": "x", "questions": []}
                       ).status_code == 401
