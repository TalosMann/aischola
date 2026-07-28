"""Phase A live: multi-turn grounded chat with a real model. Turn 1 asks about
the corpus; turn 2 is a referential follow-up ("who founded it?") that only
resolves via memory — the real condense step must rewrite it and the answer must
stay grounded in the fictional corpus.

Run: SCHOLA_LIVE_LLM=1 pytest tests/live/test_chat_live.py -s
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
WORK_DIR = Path(__file__).resolve().parents[2] / "schola_runtime" / "live_chat"
NS = "inst_live_chat"
CORPUS = ("The Meridian Conservatory is a music school founded by Dr. Ilsa Varn. "
          "It teaches the glasswing harp.")


async def test_live_multiturn_followup_stays_grounded():
    load_dotenv(HYPERBOLIC_ENV)
    if not os.environ.get("ZHIPU_API_KEY"):
        pytest.skip("ZHIPU_API_KEY not available")

    from core.config import LLMConfig, LLMProviderConfig
    from core.embedder import BgeM3Embedder
    from core.llm import build_llm_func
    from core.types import Document
    from chat.service import CONDENSE_PROMPT, _render_history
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

    # Turn 1 (no history).
    t1 = await router.query_classroom("Tell me about the Meridian Conservatory", NS)
    assert t1.source == "institutional" and t1.result.ok

    # Turn 2: real condense of a referential follow-up, then ground it.
    fake_history = ("user: Tell me about the Meridian Conservatory\n"
                    f"assistant: {t1.result.answer[:200]}")
    standalone = (await llm(CONDENSE_PROMPT.format(history=fake_history,
                                                   message="who founded it?"))).strip()
    print(f"\ncondensed: {standalone!r}")
    assert "meridian" in standalone.lower() or "conservatory" in standalone.lower()

    t2 = await router.query_classroom(standalone, NS)
    print(f"turn2: source={t2.source} ok={t2.result.ok}: {t2.result.answer[:160]}")
    assert t2.source == "institutional"
    assert t2.result.ok
    assert "Varn" in t2.result.answer
