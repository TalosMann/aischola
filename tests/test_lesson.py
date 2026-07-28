"""Phase 7 end-to-end: the §2 core-loop lesson request through the real
endpoint + pipeline (query → synthesize → adapt → render), network-free.

  - institutional tier: FakeGroundedStrategy seeded with a corpus
  - global tier: NoRAGStrategy over a FakeLLM (base LLM)
  - synthesis: ContentSynthesizer over a FakeLLM returning SYNTHESIS_JSON

Verifies: the SAME lesson renders through different modes (exit criterion at the
endpoint level); pedagogy drives mode selection when no mode is given; synthesis
is cached; out-of-scope lessons are still produced (from the flagged base LLM).
"""
from __future__ import annotations

import pytest

from core.types import Document, inst_ns
from db.models import Lesson
from lessons.synthesis import ContentSynthesizer
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import (SYNTHESIS_JSON, FakeGroundedStrategy, FakeLLM,
                          FakeProvider)

IN_SCOPE = "Tell me about mitochondria"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def lesson_env(client, student_ctx):
    """Wire fake provider (grounded + base-LLM tiers) and a fake-LLM
    synthesizer into app state; restore afterward. Returns the synth FakeLLM so
    tests can assert cache behavior."""
    orig_provider = client.app.state.provider
    orig_synth = client.app.state.synthesizer

    grounded = FakeGroundedStrategy()
    grounded.store[inst_ns(student_ctx["institution_id"])] = [
        Document(content="Mitochondria are the powerhouse of the cell; they "
                         "produce ATP.", title="cell")]
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base-llm] general answer."))
    client.app.state.provider = FakeProvider(
        by_key={"cograg_safe": grounded, "no_rag": base})

    synth_llm = FakeLLM(default=SYNTHESIS_JSON)
    client.app.state.synthesizer = ContentSynthesizer(lambda: synth_llm)

    yield synth_llm
    client.app.state.provider = orig_provider
    client.app.state.synthesizer = orig_synth


def _reset_profile(client, student_ctx, **body):
    client.put("/profiles/me", headers=_auth(student_ctx["token"]),
               json={"kolb_position": "", "modality_preference": "",
                     "declared_disabilities": [], **body})


def test_same_lesson_renders_through_bubble_shooter_and_match_word(
        client, student_ctx, lesson_env):
    tok = student_ctx["token"]

    bubble = client.post("/student/lesson",
                         json={"text": IN_SCOPE, "mode": "bubble_shooter"},
                         headers=_auth(tok))
    assert bubble.status_code == 200, bubble.text
    bb = bubble.json()
    assert bb["source"] == "institutional"
    assert bb["out_of_scope"] is False
    assert bb["mode"] == "bubble_shooter"
    assert bb["payload"]["kind"] == "game"
    assert bb["payload"]["game"] == "bubble_shooter"
    items = bb["payload"]["data"]["items"]
    assert items and items[0]["answer"] == "mitochondria"

    match = client.post("/student/lesson",
                        json={"text": IN_SCOPE, "mode": "match_word"},
                        headers=_auth(tok))
    mm = match.json()
    assert mm["mode"] == "match_word"
    assert mm["payload"]["game"] == "match_word"
    assert {"term": "mitochondria",
            "description": "What is the powerhouse of the cell?"} in \
        mm["payload"]["data"]["pairs"]


def test_synthesis_is_cached_across_identical_requests(client, student_ctx,
                                                      lesson_env):
    synth_llm = lesson_env
    tok = student_ctx["token"]
    n0 = len(synth_llm.calls)
    client.post("/student/lesson", json={"text": "photosynthesis basics",
                                         "mode": "text_lesson"}, headers=_auth(tok))
    client.post("/student/lesson", json={"text": "photosynthesis basics",
                                         "mode": "fill_blanks"}, headers=_auth(tok))
    # Same (text, strategy) → the LLM synthesis ran once; the 2nd render reused it.
    assert len(synth_llm.calls) == n0 + 1


def test_pedagogy_profile_drives_mode_when_unspecified(client, student_ctx,
                                                      lesson_env):
    tok = student_ctx["token"]
    _reset_profile(client, student_ctx, modality_preference="match_word")
    r = client.post("/student/lesson", json={"text": IN_SCOPE}, headers=_auth(tok))
    assert r.json()["mode"] == "match_word"        # from the student profile
    _reset_profile(client, student_ctx)            # restore


def test_lesson_is_persisted(client, student_ctx, lesson_env):
    tok = student_ctx["token"]
    r = client.post("/student/lesson", json={"text": IN_SCOPE, "mode": "text_lesson"},
                    headers=_auth(tok))
    assert r.status_code == 200
    with client.app.state.sessionmaker() as db:
        from sqlalchemy import select
        last = db.scalars(select(Lesson).order_by(Lesson.id.desc()).limit(1)).first()
    assert last.delivery_mode == "text_lesson"
    assert last.pedagogy_strategy == "kolb_disability_v1"
    assert last.content["topic"] == IN_SCOPE


def test_out_of_scope_lesson_uses_flagged_base_llm(client, student_ctx, lesson_env):
    tok = student_ctx["token"]
    r = client.post("/student/lesson",
                    json={"text": "Who won the 2018 World Cup?", "mode": "text_lesson"},
                    headers=_auth(tok))
    b = r.json()
    assert b["source"] == "global"
    assert b["out_of_scope"] is True
    assert b["disclaimer"]
    assert b["payload"]["kind"] == "text_lesson"


def test_unknown_mode_and_strategy_rejected(client, student_ctx, lesson_env):
    tok = student_ctx["token"]
    assert client.post("/student/lesson", json={"text": "x", "mode": "nope"},
                       headers=_auth(tok)).status_code == 400
    assert client.post("/student/lesson", json={"text": "x", "strategy": "nope"},
                       headers=_auth(tok)).status_code == 400
