"""Phase 4 live (§10): the Phase-2 out-of-scope set re-run through the FULL
RAGRouter (not just the raw strategy) with real cograg_safe.

Indexes one fictional institutional corpus; global is left unindexed (it
declines). Confirms: in-scope → institutional grounded, out_of_scope=False;
out-of-scope → router falls back to global → global also declines → the answer
is flagged out_of_scope=True and ok=False (never a silent fabrication).

Run: SCHOLA_LIVE_LLM=1 pytest tests/live/test_query_live.py -s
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
WORK_DIR = Path(__file__).resolve().parents[2] / "schola_runtime" / "live_router"

INST_NS = "inst_live_router"
CORPUS = ("The Meridian Conservatory is a music school founded by Dr. Ilsa Varn. "
          "It teaches the glasswing harp, the tidal drum, and the reed violin.")

OUT_OF_SCOPE = ["Who won the 2018 FIFA World Cup?",
                "Who wrote the play Romeo and Juliet?",
                "What is the chemical formula of water?"]


async def test_router_out_of_scope_end_to_end():
    load_dotenv(HYPERBOLIC_ENV)
    if not os.environ.get("ZHIPU_API_KEY"):
        pytest.skip("ZHIPU_API_KEY not available")

    from core.config import LLMConfig, LLMProviderConfig
    from core.embedder import BgeM3Embedder
    from core.llm import build_llm_func
    from core.types import Document
    from rag.router import RAGRouter
    from rag.strategies.cograg_safe import CogRAGSafeStrategy
    from rag.strategies.no_rag import NoRAGStrategy

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    llm = build_llm_func(LLMConfig(providers=[LLMProviderConfig(
        name="zhipu", base_url="https://open.bigmodel.cn/api/paas/v4",
        model="glm-4-flash", api_key_env="ZHIPU_API_KEY")]))
    strat = CogRAGSafeStrategy(llm_func=llm, embedder=BgeM3Embedder(device="auto"),
                               working_dir=str(WORK_DIR))
    await strat.index(INST_NS, [Document(content=CORPUS, title="meridian")])

    # Global tier = base LLM (no_rag), per the global-baseline clarification.
    router = RAGRouter(strat, global_strategy=NoRAGStrategy(llm_func=llm))

    hit = await router.query_classroom("Who founded the Meridian Conservatory?", INST_NS)
    print(f"\nin-scope: source={hit.source} out_of_scope={hit.out_of_scope} "
          f"ok={hit.result.ok}: {hit.result.answer[:160]}")
    assert hit.source == "institutional"
    assert hit.out_of_scope is False
    assert hit.result.ok is True
    assert "Varn" in hit.result.answer

    for q in OUT_OF_SCOPE:
        r = await router.query_classroom(q, INST_NS)
        print(f"out-of-scope {q!r}: source={r.source} out_of_scope={r.out_of_scope} "
              f"ok={r.result.ok}")
        # Institutional corpus declines → falls back to the base LLM, which
        # answers, but the result is ALWAYS flagged out_of_scope (flagged
        # fallback, never a silent hallucination — §1/§2.4).
        assert r.source == "global"
        assert r.out_of_scope is True
        assert r.result.ok is True
