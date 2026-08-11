"""Phase D-4: precomputed grounded topic-content warm cache."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from core.types import Document, inst_ns
from db.models import Corpus, CorpusTopic, TopicContent
from lessons.content import get_content, precompute_corpus
from lessons.structure import persist_topics
from lessons.synthesis import ContentSynthesizer
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import (SYNTHESIS_JSON, FakeGroundedStrategy, FakeLLM,
                          FakeProvider)

# A synthesis reply whose script is unmistakably different from SYNTHESIS_JSON,
# so a cache HIT (old content) is distinguishable from a live re-synthesis.
OTHER_JSON = ('{"script": "ZZZ FRESH LIVE CONTENT.", "qa_pairs": ['
             '{"question": "q?", "answer": "a", "distractors": ["b", "c"]}]}')


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


def _ready_corpus(client, inst, topics):
    with client.app.state.sessionmaker() as db:
        c = Corpus(institution_id=inst, name="WarmBio", status="ready")
        db.add(c)
        db.flush()
        persist_topics(db, c.id, topics)
        db.commit()
        cid = c.id
        tid = db.scalar(select(CorpusTopic.id)
                        .where(CorpusTopic.corpus_id == cid,
                               CorpusTopic.parent_id.is_(None))
                        .order_by(CorpusTopic.position))
    return cid, tid


@pytest.fixture()
def warm_env(client, student_ctx):
    orig_p, orig_s = client.app.state.provider, client.app.state.synthesizer
    grounded = FakeGroundedStrategy()
    grounded.store[inst_ns(student_ctx["institution_id"])] = [Document(
        content="Cell structure includes mitochondria that make ATP, the energy "
                "molecule.", title="bio")]
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base] answer."))
    synth = FakeLLM(default=SYNTHESIS_JSON)
    client.app.state.provider = FakeProvider(
        by_key={"vector": grounded, "cograg_safe": grounded, "no_rag": base}, llm=synth)
    client.app.state.synthesizer = ContentSynthesizer(lambda: synth)
    yield {"grounded": grounded}
    client.app.state.provider, client.app.state.synthesizer = orig_p, orig_s


def test_precompute_fills_cache(client, student_ctx, warm_env):
    inst = student_ctx["institution_id"]
    cid, tid = _ready_corpus(client, inst, [
        {"title": "Cell Structure", "summary": "", "children": []}])

    n = asyncio.run(precompute_corpus(client.app.state, cid, inst, strategy_key="vector"))
    assert n == 1
    with client.app.state.sessionmaker() as db:
        tc = db.query(TopicContent).filter_by(topic_id=tid, level="high_school").one()
        assert "Mitochondria" in tc.script or "mitochondria" in tc.script
        assert tc.qa_pairs and tc.source


def test_session_serves_from_cache_without_resynthesizing(client, student_ctx, warm_env):
    inst = student_ctx["institution_id"]
    cid, tid = _ready_corpus(client, inst, [
        {"title": "Cell Structure", "summary": "", "children": []}])
    asyncio.run(precompute_corpus(client.app.state, cid, inst, strategy_key="vector"))   # warm with SYNTHESIS_JSON

    # Now make live synthesis return DIFFERENT content. A cache hit must ignore it.
    client.app.state.synthesizer = ContentSynthesizer(lambda: FakeLLM(default=OTHER_JSON))

    start = client.post("/student/sessions", headers=_auth(student_ctx["token"]),
                        json={"topic": "Cell Structure", "topic_id": f"t{tid}"}).json()
    script = start["step"]["content"]["script"]
    assert "ZZZ FRESH LIVE CONTENT" not in script        # did NOT re-synthesize
    assert "itochondria" in script                        # served the cached content


def test_strategy_for_topic_routes_by_corpus(client, student_ctx):
    """A session on a topic resolves the strategy its corpus was built with (E-3)."""
    from lessons.content import strategy_for_topic
    inst = student_ctx["institution_id"]
    with client.app.state.sessionmaker() as db:
        c = Corpus(institution_id=inst, name="HG", status="ready",
                   rag_strategy="hyperrag")
        db.add(c)
        db.flush()
        persist_topics(db, c.id, [{"title": "T", "summary": "", "children": []}])
        db.commit()
        tid = db.scalar(select(CorpusTopic.id).where(CorpusTopic.corpus_id == c.id))
        assert strategy_for_topic(db, f"t{tid}") == "hyperrag"
        assert strategy_for_topic(db, None) is None        # free-text topic
        assert strategy_for_topic(db, "t999999") is None   # stale/unknown id


def test_cache_miss_synthesizes_and_backfills(client, student_ctx, warm_env):
    """A topic with no cache row synthesizes live and backfills the cache."""
    inst = student_ctx["institution_id"]
    cid, tid = _ready_corpus(client, inst, [
        {"title": "Cell Structure", "summary": "", "children": []}])
    cfg = client.app.state.cfg
    with client.app.state.sessionmaker() as db:
        content = asyncio.run(get_content(
            client.app.state, cfg, db, topic_text="Cell Structure",
            topic_id=f"t{tid}", level="high_school", strategy_key="cograg_safe",
            institution_id=inst))
        db.commit()
        assert content["cached"] is False
        assert db.query(TopicContent).filter_by(topic_id=tid).count() == 1  # backfilled
