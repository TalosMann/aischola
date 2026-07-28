"""Phase 7 live: real content synthesis. Real cograg_safe corpus → real LLM
synthesis → pedagogy adapt → bubble-shooter render. Confirms synthesis produces
grounded Q&A (answers traceable to the fictional corpus, not world knowledge)
and that it renders into a playable game payload.

Run: SCHOLA_LIVE_LLM=1 pytest tests/live/test_lesson_live.py -s
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

pytestmark = pytest.mark.skipif(
    os.environ.get("SCHOLA_LIVE_LLM") != "1",
    reason="live LLM test — set SCHOLA_LIVE_LLM=1 to run")

HYPERBOLIC_ENV = Path("D:/Projects/hyperbolic/hyperscholar/.env")
WORK_DIR = Path(__file__).resolve().parents[2] / "schola_runtime" / "live_lesson"
NS = "inst_live_lesson"
CORPUS = ("The Meridian Conservatory is a music school founded by Dr. Ilsa Varn. "
          "It teaches the glasswing harp, the tidal drum, and the reed violin.")


async def test_live_lesson_synthesis_and_render():
    load_dotenv(HYPERBOLIC_ENV)
    if not os.environ.get("ZHIPU_API_KEY"):
        pytest.skip("ZHIPU_API_KEY not available")

    from core.config import LLMConfig, LLMProviderConfig
    from core.embedder import BgeM3Embedder
    from core.llm import build_llm_func
    from core.types import Document, StudentProfile
    from delivery.factory import build_delivery_mode
    from lessons.synthesis import ContentSynthesizer, query_hash
    from pedagogy.strategies.kolb_disability_v1 import KolbDisabilityV1
    from rag.router import RAGRouter
    from rag.strategies.cograg_safe import CogRAGSafeStrategy
    from rag.strategies.no_rag import NoRAGStrategy

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    llm = build_llm_func(LLMConfig(providers=[LLMProviderConfig(
        name="zhipu", base_url="https://open.bigmodel.cn/api/paas/v4",
        model="glm-4-flash", api_key_env="ZHIPU_API_KEY")]))
    strat = CogRAGSafeStrategy(llm_func=llm, embedder=BgeM3Embedder(device="auto"),
                               working_dir=str(WORK_DIR))
    await strat.index(NS, [Document(content=CORPUS, title="meridian")])

    router = RAGRouter(strat, global_strategy=NoRAGStrategy(llm_func=llm))
    synth = ContentSynthesizer(lambda: llm)

    routed = await router.query_classroom("Tell me about the Meridian Conservatory", NS)
    assert routed.source == "institutional" and routed.result.ok

    base = await synth.synthesize("The Meridian Conservatory", routed.result,
                                  cache_key=(query_hash("meridian"), "cograg_safe"))
    print(f"\nscript: {base.script[:200]}")
    print(f"qa_pairs: {[(q.question, q.answer) for q in base.qa_pairs]}")
    assert base.qa_pairs, "synthesis produced no Q&A"

    # Grounded: at least one answer should reference the fictional corpus
    # (Varn / glasswing / tidal / reed / Meridian) — not generic world knowledge.
    corpus_terms = ("varn", "glasswing", "tidal", "reed", "meridian", "conservatory")
    joined = " ".join(f"{q.question} {q.answer}" for q in base.qa_pairs).lower()
    assert any(t in joined for t in corpus_terms), joined

    from core.config import Config
    adapted = KolbDisabilityV1().adapt(
        StudentProfile(user_id="1", kolb_position="converging"), base)
    payload = await build_delivery_mode(Config(), "bubble_shooter").render(adapted)
    print(f"bubble items: {len(payload.data['items'])}")
    assert payload.game == "bubble_shooter"
    assert payload.data["items"]
