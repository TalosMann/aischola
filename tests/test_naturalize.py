"""Chat naturalize: reword grounded cograg_safe answers into prose, with a
strict guard that rejects rewrites introducing ungrounded hard specifics.
"""
from __future__ import annotations

import asyncio

import pytest

from chat.service import naturalize
from core.types import Document, inst_ns
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import FakeGroundedStrategy, FakeLLM, FakeProvider

CONDENSED_Q = "Who founded the Meridian Conservatory?"


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


# ── unit: the strict guard ───────────────────────────────────────────────────

def test_naturalize_rewords_when_no_new_specifics():
    src = "- Meridian Conservatory — founded by — Dr. Ilsa Varn"
    llm = FakeLLM(default="Dr. Ilsa Varn founded the Meridian Conservatory.")
    out = asyncio.run(naturalize(llm, src))
    assert out == "Dr. Ilsa Varn founded the Meridian Conservatory."


def test_naturalize_rejects_rewrite_that_adds_a_year():
    # Source has no year; the rewrite invents "1850" → guard falls back to source.
    src = "- Meridian Conservatory — founded by — Dr. Ilsa Varn"
    llm = FakeLLM(default="In 1850, Dr. Ilsa Varn founded the Conservatory.")
    out = asyncio.run(naturalize(llm, src))
    assert out == src                       # ungrounded specific → original kept


def test_naturalize_empty_or_failed_falls_back():
    src = "- A — rel — B"
    assert asyncio.run(naturalize(FakeLLM(default=""), src)) == src


# ── integration: chat applies naturalize only on the grounded 'safe' path ────

@pytest.fixture()
def chat_env(client, student_ctx):
    orig = client.app.state.provider
    grounded = FakeGroundedStrategy(mode="safe")     # emulate cograg_safe
    grounded.store[inst_ns(student_ctx["institution_id"])] = [
        Document(content="The Meridian Conservatory was founded by Dr. Ilsa Varn.",
                 title="meridian")]
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base-llm] general answer."))
    util = FakeLLM(responses={
        "Standalone question": CONDENSED_Q,          # condense step
        "Conversational answer": "Dr. Ilsa Varn founded the Meridian Conservatory.",
    }, default="…")
    client.app.state.provider = FakeProvider(
        by_key={"vector": grounded, "cograg_safe": grounded, "no_rag": base}, llm=util)
    yield
    client.app.state.provider = orig


def test_chat_naturalizes_grounded_answer(client, student_ctx, chat_env):
    # naturalize is cograg_safe-specific (mode "safe"); pin the conversation to it
    # (chat now defaults to the fast vector tier — Phase F).
    r = client.post("/student/chat",
                    json={"text": "Who founded the Meridian Conservatory?",
                          "strategy": "cograg_safe"},
                    headers=_auth(student_ctx["token"]))
    b = r.json()
    assert b["source"] == "institutional" and b["out_of_scope"] is False
    # The terse "From the corpus: …" was reworded by the naturalize LLM.
    assert b["answer"] == "Dr. Ilsa Varn founded the Meridian Conservatory."
    assert "From the corpus:" not in b["answer"]
