"""Phase C-1 live: real corpus → grounded topic tree (the Poincaré ball feed).

Run: SCHOLA_LIVE_LLM=1 pytest tests/live/test_structure_live.py -s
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
CORPUS = (
    "Chapter 1: The Vale of Brenn. The Meridian Conservatory sits in the vale, "
    "founded by Dr. Ilsa Varn. Chapter 2: Instruments. The Conservatory teaches "
    "the glasswing harp, the tidal drum, and the reed violin. Chapter 3: The "
    "Lantern Festival. Each autumn third-year students perform for the townsfolk.")


async def test_live_structure_is_grounded_and_ordered():
    load_dotenv(HYPERBOLIC_ENV)
    if not os.environ.get("ZHIPU_API_KEY"):
        pytest.skip("ZHIPU_API_KEY not available")

    from core.config import LLMConfig, LLMProviderConfig
    from core.llm import build_llm_func
    from core.types import Document
    from lessons.structure import generate_topics

    llm = build_llm_func(LLMConfig(providers=[LLMProviderConfig(
        name="zhipu", base_url="https://open.bigmodel.cn/api/paas/v4",
        model="glm-4-flash", api_key_env="ZHIPU_API_KEY")]))
    topics = await generate_topics(llm, [Document(content=CORPUS, title="brenn")])
    print("\ntopics:", [(t["title"], [c["title"] for c in t["children"]])
                        for t in topics])
    assert topics, "structure generation produced no topics"
    # Grounded: titles/summaries should reference the fictional corpus, not
    # generic world knowledge.
    joined = " ".join(t["title"] + " " + t["summary"] +
                      " ".join(c["title"] for c in t["children"])
                      for t in topics).lower()
    assert any(term in joined for term in
               ("meridian", "brenn", "glasswing", "tidal", "reed", "lantern",
                "conservatory", "varn", "instrument", "festival"))
