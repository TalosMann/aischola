"""Phase D-1: sequence synthesis + explain-back / teach-the-AI grading endpoint.

Network-free: FakeGroundedStrategy holds the corpus, FakeLLM returns the
grading verdicts / follow-up keyed by prompt substring.
"""
from __future__ import annotations

import asyncio

from core.types import Document, QueryResult, inst_ns
from lessons.synthesis import ContentSynthesizer
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import FakeGroundedStrategy, FakeLLM, FakeProvider

# Keyed to the explain grader / follow-up prompts (assessment/explain.py).
EXPLAIN_LLM = {
    "grading a student's explanation": "correct\nClear and accurate.",
    "ask ONE short probing follow-up": "Why does that process need oxygen?",
}


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


# ── sequence synthesis field ──────────────────────────────────────────────────

def test_synthesis_parses_ordered_sequence():
    seq_json = ('{"script": "Photosynthesis has stages.", "qa_pairs": [], '
                '"sequence": ["Light absorption", "Water splitting", "ATP synthesis"]}')
    synth = ContentSynthesizer(lambda: FakeLLM(default=seq_json))
    content = asyncio.run(synth.synthesize(
        "photosynthesis", QueryResult(answer="grounded source text", ok=True)))
    assert content.sequence == ["Light absorption", "Water splitting", "ATP synthesis"]


def test_synthesis_sequence_defaults_empty():
    j = '{"script": "s", "qa_pairs": []}'          # no sequence key
    synth = ContentSynthesizer(lambda: FakeLLM(default=j))
    content = asyncio.run(synth.synthesize("x", QueryResult(answer="src", ok=True)))
    assert content.sequence == []


# ── explain-back / teach-the-AI grading endpoint ─────────────────────────────

def _explain_env(client, inst):
    grounded = FakeGroundedStrategy()
    grounded.store[inst_ns(inst)] = [Document(
        content="Mitochondria make ATP through respiration, which uses oxygen.",
        title="bio")]
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base] answer."))
    util = FakeLLM(responses=EXPLAIN_LLM, default="incorrect\nNo.")
    return FakeProvider(by_key={"cograg_safe": grounded, "no_rag": base}, llm=util)


def test_explain_grade_two_stages(client, student_ctx):
    stok = student_ctx["token"]
    orig = client.app.state.provider
    client.app.state.provider = _explain_env(client, student_ctx["institution_id"])
    try:
        r1 = client.post("/student/explain/grade", headers=_auth(stok),
                         json={"topic": "mitochondria", "text": "They make ATP."})
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["stage"] == 1 and d1["done"] is False and d1["followup"]
        assert d1["correct"] is True

        r2 = client.post("/student/explain/grade", headers=_auth(stok),
                         json={"topic": "mitochondria", "text": "Respiration needs it.",
                               "followup": d1["followup"]})
        d2 = r2.json()
        assert d2["stage"] == 2 and d2["done"] is True and d2["correct"] is True
    finally:
        client.app.state.provider = orig


def test_explain_grade_422_when_topic_ungrounded(client, student_ctx):
    stok = student_ctx["token"]
    orig = client.app.state.provider
    empty = FakeGroundedStrategy()               # nothing stored → nothing grounds
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base]"))
    client.app.state.provider = FakeProvider(
        by_key={"cograg_safe": empty, "no_rag": base},
        llm=FakeLLM(responses=EXPLAIN_LLM))
    try:
        r = client.post("/student/explain/grade", headers=_auth(stok),
                        json={"topic": "quantum chromodynamics", "text": "..."})
        assert r.status_code == 422
    finally:
        client.app.state.provider = orig


def test_explain_grade_requires_auth(client):
    assert client.post("/student/explain/grade",
                       json={"topic": "x", "text": "y"}).status_code == 401
