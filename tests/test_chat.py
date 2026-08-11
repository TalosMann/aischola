"""Phase A: multi-turn grounded chat, network-free.

  - institutional tier: FakeGroundedStrategy seeded with a corpus
  - global tier: NoRAGStrategy over a FakeLLM (base LLM)
  - condense: FakeProvider.llm() → a FakeLLM that rewrites the follow-up into a
    standalone, corpus-answerable question

Verifies: each turn is grounded; a referential follow-up is condensed using
history and then grounded (memory is functional); out-of-scope turns are flagged
via the base LLM; the transcript is persisted and retrievable.
"""
from __future__ import annotations

import pytest

from chat.service import CONDENSE_PROMPT
from core.types import Document, inst_ns
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import FakeGroundedStrategy, FakeLLM, FakeProvider

# The condense LLM always resolves a follow-up to this standalone question,
# which the seeded corpus can answer (so we can assert memory→condense→ground).
CONDENSED_Q = "Who founded the Meridian Conservatory?"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def chat_env(client, student_ctx):
    orig = client.app.state.provider
    grounded = FakeGroundedStrategy()
    grounded.store[inst_ns(student_ctx["institution_id"])] = [
        Document(content="The Meridian Conservatory was founded by Dr. Ilsa Varn.",
                 title="meridian")]
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base-llm] general answer."))
    condense_llm = FakeLLM(default=CONDENSED_Q)
    client.app.state.provider = FakeProvider(
        by_key={"vector": grounded, "cograg_safe": grounded, "no_rag": base},
        llm=condense_llm)
    yield condense_llm
    client.app.state.provider = orig


def test_start_conversation_without_message(client, student_ctx, chat_env):
    r = client.post("/student/chat", json={"title": "Cells"},
                    headers=_auth(student_ctx["token"]))
    assert r.status_code == 200, r.text
    assert r.json()["id"] > 0
    assert "answer" not in r.json()               # no first message → summary only


def test_first_turn_is_grounded(client, student_ctx, chat_env):
    r = client.post("/student/chat",
                    json={"text": "Who founded the Meridian Conservatory?"},
                    headers=_auth(student_ctx["token"]))
    b = r.json()
    assert b["source"] == "institutional"
    assert b["out_of_scope"] is False
    assert "Ilsa Varn" in b["answer"]
    # First turn: no history → condense LLM not invoked yet.
    assert chat_env.calls == []


def test_followup_is_condensed_from_memory_then_grounded(client, student_ctx, chat_env):
    tok = student_ctx["token"]
    start = client.post("/student/chat",
                        json={"text": "Tell me about the Meridian Conservatory"},
                        headers=_auth(tok))
    conv_id = start.json()["conversation_id"]

    # Referential follow-up — only resolvable via memory.
    r = client.post(f"/student/chat/{conv_id}/messages",
                    json={"text": "who founded it?"}, headers=_auth(tok))
    b = r.json()
    # The condense step ran (history present) and produced the standalone Q…
    assert chat_env.calls, "condense LLM was not invoked on the follow-up"
    assert CONDENSE_PROMPT.split("{")[0].strip()[:20] in chat_env.calls[-1]
    assert b["effective_query"] == CONDENSED_Q
    # …which grounded against the corpus.
    assert b["source"] == "institutional"
    assert b["out_of_scope"] is False
    assert "Ilsa Varn" in b["answer"]


def test_out_of_scope_turn_is_flagged(client, student_ctx, chat_env):
    r = client.post("/student/chat",
                    json={"text": "Who won the 2018 World Cup?"},
                    headers=_auth(student_ctx["token"]))
    b = r.json()
    # First turn, no history → routed as-is; corpus declines → flagged base LLM.
    assert b["source"] == "global"
    assert b["out_of_scope"] is True
    assert b["disclaimer"]


def test_transcript_is_persisted_and_ordered(client, student_ctx, chat_env):
    tok = student_ctx["token"]
    conv_id = client.post("/student/chat",
                          json={"text": "Who founded the Meridian Conservatory?"},
                          headers=_auth(tok)).json()["conversation_id"]
    client.post(f"/student/chat/{conv_id}/messages",
                json={"text": "who founded it?"}, headers=_auth(tok))

    convo = client.get(f"/student/chat/{conv_id}", headers=_auth(tok)).json()
    roles = [m["role"] for m in convo["messages"]]
    assert roles == ["user", "assistant", "user", "assistant"]
    assert convo["messages"][0]["content"] == "Who founded the Meridian Conservatory?"
    # assistant turns carry grounding metadata
    assert convo["messages"][1]["source"] == "institutional"


def test_cannot_access_others_conversation(client, student_ctx, teacher_ctx, chat_env):
    conv_id = client.post("/student/chat", json={"title": "mine"},
                          headers=_auth(student_ctx["token"])).json()["id"]
    # A different user (teacher) may not read it.
    r = client.get(f"/student/chat/{conv_id}", headers=_auth(teacher_ctx["token"]))
    assert r.status_code == 404


def test_chat_requires_auth(client):
    assert client.post("/student/chat", json={"text": "x"}).status_code == 401
