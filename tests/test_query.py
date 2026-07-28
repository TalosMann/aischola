"""Phase 4: classroom query layer (§10), reflecting the global-baseline
clarification: the fallback tier is a BASE LLM (no_rag), not an empty corpus.

Two-tier routing, exercised end-to-end through the real router + endpoint with
network-free fakes:
  - institutional tier: FakeGroundedStrategy seeded with the corpus
  - global tier: real NoRAGStrategy driven by a FakeLLM (always answers)

Exit criteria:
  - in-scope → grounded institutional answer, out_of_scope=False
  - outside the corpus → base-LLM answer, ALWAYS flagged out_of_scope=True with
    a disclaimer (a flagged fallback — never a silent hallucination, §1/§2.4)
  - every query is recorded in the queries table
"""
from __future__ import annotations

import pytest

from core.types import Document, inst_ns
from db.models import Query
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import FakeGroundedStrategy, FakeLLM, FakeProvider

BASE_LLM_MARKER = "[base-llm]"

# The Phase-2 out-of-scope set — none are in the institutional corpus.
OUT_OF_SCOPE = ["Who won the 2018 FIFA World Cup?",
                "Who wrote the play Romeo and Juliet?",
                "What is the chemical formula of water?"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def seeded_provider(client, student_ctx):
    """Institutional tier = grounded fake seeded with a corpus; global tier =
    real NoRAGStrategy over a FakeLLM (base LLM, always answers). Restored after."""
    original = client.app.state.provider
    grounded = FakeGroundedStrategy()
    grounded.store[inst_ns(student_ctx["institution_id"])] = [
        Document(content=("The Meridian Conservatory is a music school founded "
                          "by Dr. Ilsa Varn."), title="meridian")]
    base = NoRAGStrategy(llm_func=FakeLLM(default=f"{BASE_LLM_MARKER} a general answer."))
    client.app.state.provider = FakeProvider(
        by_key={"cograg_safe": grounded, "no_rag": base})
    yield grounded
    client.app.state.provider = original


def test_in_scope_query_is_grounded_institutional(client, student_ctx, seeded_provider):
    r = client.post("/student/query",
                    json={"text": "Who founded the Meridian Conservatory?"},
                    headers=_auth(student_ctx["token"]))
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["ok"] is True
    assert b["out_of_scope"] is False
    assert b["source"] == "institutional"
    assert "Ilsa Varn" in b["answer"]
    assert BASE_LLM_MARKER not in b["answer"]      # NOT the base LLM
    assert b["disclaimer"] is None
    assert b["sources"]


@pytest.mark.parametrize("question", OUT_OF_SCOPE)
def test_out_of_scope_falls_back_to_flagged_base_llm(client, student_ctx,
                                                    seeded_provider, question):
    """Outside the institutional corpus → base-LLM answer, ALWAYS flagged
    out_of_scope with a disclaimer (§1/§2.4 flagged fallback)."""
    r = client.post("/student/query", json={"text": question},
                    headers=_auth(student_ctx["token"]))
    b = r.json()
    assert b["source"] == "global"
    assert b["out_of_scope"] is True
    assert b["disclaimer"]                          # UI must surface the flag
    assert b["ok"] is True                          # base LLM answered
    assert BASE_LLM_MARKER in b["answer"]           # served by the base LLM
    assert b["sources"] == []                       # ungrounded → no citations


def test_query_is_recorded_with_flag(client, student_ctx, seeded_provider):
    client.post("/student/query",
                json={"text": "Who founded the Meridian Conservatory?"},
                headers=_auth(student_ctx["token"]))
    client.post("/student/query", json={"text": "Who won the 2018 FIFA World Cup?"},
                headers=_auth(student_ctx["token"]))
    rows = _recent_queries(client, 2)
    flags = {q.text: q.out_of_scope for q in rows}
    assert flags["Who founded the Meridian Conservatory?"] is False
    assert flags["Who won the 2018 FIFA World Cup?"] is True
    assert all(q.rag_strategy for q in rows)


def test_query_requires_auth(client):
    assert client.post("/student/query", json={"text": "x"}).status_code == 401


def test_unknown_strategy_rejected(client, student_ctx, seeded_provider):
    r = client.post("/student/query",
                    json={"text": "anything", "strategy": "does_not_exist"},
                    headers=_auth(student_ctx["token"]))
    assert r.status_code == 400


# ── helpers: read the queries table directly ────────────────────────────────

def _recent_queries(client, n: int):
    with client.app.state.sessionmaker() as db:
        from sqlalchemy import select
        return list(db.scalars(select(Query).order_by(Query.id.desc()).limit(n)).all())
