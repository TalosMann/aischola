"""Phase B live: real personalized test generation (grounded in the corpus) +
real short-answer grading, with a real model.

Run: SCHOLA_LIVE_LLM=1 pytest tests/live/test_assessment_live.py -s
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from dotenv import load_dotenv

pytestmark = pytest.mark.skipif(
    os.environ.get("SCHOLA_LIVE_LLM") != "1",
    reason="live LLM test — set SCHOLA_LIVE_LLM=1 to run")

HYPERBOLIC_ENV = Path("D:/Projects/hyperbolic/hyperscholar/.env")
WORK_DIR = Path(__file__).resolve().parents[2] / "schola_runtime" / "live_assess"
CORPUS = ("The Meridian Conservatory is a music school founded by Dr. Ilsa Varn. "
          "It teaches the glasswing harp, the tidal drum, and the reed violin.")


async def test_live_generate_and_grade():
    load_dotenv(HYPERBOLIC_ENV)
    if not os.environ.get("ZHIPU_API_KEY"):
        pytest.skip("ZHIPU_API_KEY not available")

    from assessment.generation import generate_questions
    from assessment.grading import grade_answer
    from core.config import Config, LLMConfig, LLMProviderConfig
    from core.embedder import BgeM3Embedder
    from core.llm import build_llm_func
    from core.types import Document, inst_ns
    from rag.factory import StrategyProvider

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    cfg = Config()
    cfg.working_dir = str(WORK_DIR)
    llm = build_llm_func(LLMConfig(providers=[LLMProviderConfig(
        name="zhipu", base_url="https://open.bigmodel.cn/api/paas/v4",
        model="glm-4-flash", api_key_env="ZHIPU_API_KEY")]))
    provider = StrategyProvider(cfg, llm_func=llm,
                                embedder=BgeM3Embedder(device="auto"))
    await provider.get("cograg_safe").index(inst_ns(1), [Document(content=CORPUS,
                                                                  title="meridian")])
    app_state = SimpleNamespace(provider=provider)

    questions = await generate_questions(
        app_state, cfg, topic="The Meridian Conservatory", institution_id=1,
        difficulty="intermediate", num_questions=3, strategy_key="cograg_safe")
    print(f"\ngenerated: {[(q['qtype'], q['prompt'], q['answer']) for q in questions]}")
    assert questions, "generation produced no grounded questions"

    # Grounded: at least one answer references the fictional corpus.
    terms = ("varn", "glasswing", "tidal", "reed", "meridian", "conservatory")
    joined = " ".join(f"{q['prompt']} {q['answer']}" for q in questions).lower()
    assert any(t in joined for t in terms), joined

    # Grade a short-answer question with the real LLM judge.
    sa = next((q for q in questions if q["qtype"] == "short_answer"), None)
    if sa:
        Q = SimpleNamespace(qtype="short_answer", prompt=sa["prompt"], answer=sa["answer"])
        good = await grade_answer(Q, sa["answer"], llm=llm)
        bad = await grade_answer(Q, "something entirely unrelated", llm=llm)
        print(f"grade correct={good['awarded']} wrong={bad['awarded']}")
        assert good["awarded"] >= 1.0
        assert bad["awarded"] < 1.0
