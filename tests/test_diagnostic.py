"""Phase C-2: the general-overview placement diagnostic → per-topic mastery.

Network-free: a FakeGroundedStrategy holds the corpus, a FakeLLM returns
generation JSON (keyed by the "exam questions" prompt substring), so the whole
build → answer → score → persist loop runs offline.
"""
from __future__ import annotations

import asyncio

import pytest

from assessment.diagnostic import mastery_for
from assessment.generation import _clean, _types_clause
from core.types import Document, inst_ns
from db.models import Corpus, StudentProfile
from lessons.structure import persist_topics
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import FakeGroundedStrategy, FakeLLM, FakeProvider

GEN_JSON = (
    '{"questions": ['
    '{"qtype": "mcq", "prompt": "What is the powerhouse of the cell?", '
    '"answer": "mitochondria", "options": ["mitochondria","nucleus","ribosome","golgi"]}, '
    '{"qtype": "short_answer", "prompt": "What stores energy?", "answer": "ATP"}]}')
UTIL_RESPONSES = {"exam questions": GEN_JSON}


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


# ── units ────────────────────────────────────────────────────────────────────

def test_mastery_ladder():
    assert mastery_for(0, 0) == "not_learnt"        # untested
    assert mastery_for(0, 3) == "not_learnt"        # tested, nothing right
    assert mastery_for(1, 3) == "beginner"          # 0.33
    assert mastery_for(2, 3) == "intermediate"      # 0.66
    assert mastery_for(3, 4) == "master"            # 0.75
    assert mastery_for(3, 3) == "scholar"           # 1.0


def test_generation_can_be_constrained_to_mcq():
    assert _types_clause(("mcq",)).startswith("Use only")
    assert _types_clause(("mcq", "short_answer")).startswith("Mix")
    cleaned = _clean([
        {"qtype": "mcq", "prompt": "p", "answer": "a", "options": ["a", "b", "c", "d"]},
        {"qtype": "short_answer", "prompt": "q", "answer": "x"}], ("mcq",))
    assert [c["qtype"] for c in cleaned] == ["mcq"]


# ── fixtures / helpers ────────────────────────────────────────────────────────

def _ready_corpus_with_topics(client, inst, name, topics):
    with client.app.state.sessionmaker() as db:
        c = Corpus(institution_id=inst, name=name, status="ready")
        db.add(c)
        db.flush()
        persist_topics(db, c.id, topics)
        db.commit()
        return c.id


def _provider_with(store_docs):
    grounded = FakeGroundedStrategy()
    # store keyed later by caller; return the strategy so caller sets namespace
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base] answer."))
    util = FakeLLM(responses=UTIL_RESPONSES, default="none")
    return grounded, FakeProvider(by_key={"cograg_safe": grounded, "no_rag": base},
                                  llm=util)


# ── endpoint: build diagnostic ────────────────────────────────────────────────

def test_diagnostic_builds_grounded_mcq_blocks(client, student_ctx):
    inst = student_ctx["institution_id"]
    _ready_corpus_with_topics(client, inst, "DiagBio", [
        {"title": "Cell Structure", "summary": "", "children": []},
        {"title": "Energy", "summary": "", "children": []}])

    grounded, provider = _provider_with(None)
    grounded.store[inst_ns(inst)] = [Document(
        content="Cell structure includes mitochondria that make ATP, the energy "
                "molecule.", title="bio")]
    orig = client.app.state.provider
    client.app.state.provider = provider
    try:
        r = client.post("/student/diagnostic", headers=_auth(student_ctx["token"]))
        assert r.status_code == 200, r.text
        blocks = r.json()["blocks"]
        titles = {b["title"] for b in blocks}
        assert {"Cell Structure", "Energy"} <= titles
        block = next(b for b in blocks if b["title"] == "Cell Structure")
        assert block["topic_id"].startswith("t")
        q = block["questions"][0]
        assert q["answer"] == "mitochondria" and "mitochondria" in q["options"]
    finally:
        client.app.state.provider = orig


def test_diagnostic_422_when_nothing_grounds(client, student_ctx):
    inst = student_ctx["institution_id"]
    _ready_corpus_with_topics(client, inst, "DiagUngrounded", [
        {"title": "Uncoverable Topic", "summary": "", "children": []}])
    grounded, provider = _provider_with(None)
    grounded.store[inst_ns(inst)] = []              # empty corpus → nothing grounds
    orig = client.app.state.provider
    client.app.state.provider = provider
    try:
        r = client.post("/student/diagnostic", headers=_auth(student_ctx["token"]))
        assert r.status_code == 422
    finally:
        client.app.state.provider = orig


def test_diagnostic_requires_auth(client):
    assert client.post("/student/diagnostic").status_code == 401
    assert client.get("/student/mastery").status_code == 401


# ── mastery round-trip + profile loop ─────────────────────────────────────────

def test_submit_mastery_persists_levels_and_feeds_history(client, student_ctx):
    stok = student_ctx["token"]
    uid = client.get("/auth/me", headers=_auth(stok)).json()["id"]
    results = [
        {"topic_id": "t9001", "title": "Alpha", "correct": 3, "total": 3},   # scholar
        {"topic_id": "t9002", "title": "Beta", "correct": 0, "total": 3},     # not_learnt
        {"topic_id": "t9003", "title": "Gamma", "correct": 2, "total": 3},    # intermediate
    ]
    r = client.post("/student/mastery", headers=_auth(stok),
                    json={"results": results})
    assert r.status_code == 200, r.text
    mastery = r.json()["mastery"]
    assert mastery["t9001"]["level"] == "scholar"
    assert mastery["t9002"]["level"] == "not_learnt"
    assert mastery["t9003"]["level"] == "intermediate"

    # GET reflects the same map
    got = client.get("/student/mastery", headers=_auth(stok)).json()["mastery"]
    assert got["t9001"]["level"] == "scholar"

    # aggregate score folded into assessment history (feeds difficulty_for)
    with client.app.state.sessionmaker() as db:
        hist = dict(db.get(StudentProfile, uid).interaction_history or {})
    assert hist["assessments"][-1]["origin"] == "diagnostic"
    assert hist["assessments"][-1]["score"] == 5.0          # 3 + 0 + 2
    assert hist["assessments"][-1]["max_score"] == 9.0
