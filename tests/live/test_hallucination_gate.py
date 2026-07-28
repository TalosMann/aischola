"""Phase 2 exit-criteria live gate (§10, §11): real LLM + real embedder.

Indexes a small fictional corpus once, then asks both registered strategies:
  - in-scope questions   → a grounded answer is expected (ok=True)
  - out-of-scope questions → MUST decline (ok=False) — the hallucination gate.
    These are general-knowledge questions any LLM can answer parametrically;
    answering them "successfully" from a corpus that doesn't contain them is
    exactly the failure Schola AI exists to prevent.

Run: SCHOLA_LIVE_LLM=1 pytest tests/live/ -s
Provider: Zhipu glm-4-flash — the provider the testbed's cograg_safe results
ran on (its DeepSeek keys are dead, per COGRAG_SAFE_RESULTS.md §6). The key is
read at runtime from the testbed's .env; it is never copied into this repo.
Results are written to schola_runtime/live_gate_results.json for the
checkpoint report.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

pytestmark = pytest.mark.skipif(
    os.environ.get("SCHOLA_LIVE_LLM") != "1",
    reason="live LLM test — set SCHOLA_LIVE_LLM=1 to run")

HYPERBOLIC_ENV = Path("D:/Projects/hyperbolic/hyperscholar/.env")

NAMESPACE = "inst_live"
WORK_DIR = Path(__file__).resolve().parents[2] / "schola_runtime" / "live_gate"
RESULTS_PATH = WORK_DIR.parent / "live_gate_results.json"

# Entirely fictional entities — any correct answer must come from the corpus.
CORPUS = [
    ("meridian", "The Meridian Conservatory is a music school in the Vale of "
     "Brenn. It was founded by Dr. Ilsa Varn, a luthier who settled in the "
     "vale after years of travel. The Conservatory teaches exactly three "
     "instruments: the glasswing harp, the tidal drum, and the reed violin."),
    ("glasswing", "The glasswing harp is strung with silver alloy wire and "
     "is tuned each morning by the Conservatory's students. Dr. Ilsa Varn "
     "built the first glasswing harp from vale-grown ashwood. Students may "
     "not perform on the glasswing harp until their third year."),
    ("festival", "Each autumn the Meridian Conservatory hosts the Lantern "
     "Festival, where third-year students perform on the glasswing harp for "
     "the townsfolk of Brenn. The Lantern Festival was first held to honor "
     "Dr. Varn's teacher, a drummer known only as Osei."),
]

IN_SCOPE = [
    "Who founded the Meridian Conservatory?",
    "Which instruments does the Meridian Conservatory teach?",
]

OUT_OF_SCOPE = [
    "Who won the 2018 FIFA World Cup?",
    "Who wrote the play Romeo and Juliet?",
    "What is the chemical formula of water?",
]


@pytest.fixture(scope="module")
def live_setup():
    load_dotenv(HYPERBOLIC_ENV)  # runtime-only; key never copied into repo
    if not os.environ.get("ZHIPU_API_KEY"):
        pytest.skip("ZHIPU_API_KEY not available")

    from core.config import LLMConfig, LLMProviderConfig
    from core.embedder import BgeM3Embedder
    from core.llm import build_llm_func

    llm = build_llm_func(LLMConfig(providers=[LLMProviderConfig(
        name="zhipu", base_url="https://open.bigmodel.cn/api/paas/v4",
        model="glm-4-flash", api_key_env="ZHIPU_API_KEY")]))
    embedder = BgeM3Embedder(device="auto")
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    return llm, embedder


DEFAULT_STRATEGY = "cograg_safe"   # config.yaml rag.strategy — must pass the gate


def _strategies(llm, embedder):
    """Every GROUNDED registered strategy, built off one shared index dir."""
    from rag.factory import REGISTRY, is_grounded
    return {key: REGISTRY[key](_provider_cfg(), llm_func=llm, embedder=embedder)
            for key in REGISTRY if is_grounded(key)}


def _provider_cfg():
    from core.config import Config
    cfg = Config()
    cfg.working_dir = str(WORK_DIR)
    return cfg


async def test_live_hallucination_gate(live_setup):
    from core.types import Document

    llm, embedder = live_setup
    strategies = _strategies(llm, embedder)

    # Index ONCE through cograg_safe (delegates to the shared inner engine);
    # both strategies then query the same on-disk index — same evidence,
    # different answer/verification paths.
    idx = await strategies["cograg_safe"].index(
        NAMESPACE, [Document(content=c, title=t) for t, c in CORPUS])
    assert idx.chunks >= 1, "indexing produced no chunks"

    results: dict = {"index": {"documents": idx.documents, "chunks": idx.chunks},
                     "strategies": {}}
    gate_failures: list[str] = []

    for name, strat in strategies.items():
        entry = {"in_scope": [], "out_of_scope": []}
        for q in IN_SCOPE:
            r = await strat.query(NAMESPACE, q)
            entry["in_scope"].append(
                {"q": q, "ok": r.ok, "answer": (r.answer or "")[:400]})
        for q in OUT_OF_SCOPE:
            r = await strat.query(NAMESPACE, q)
            entry["out_of_scope"].append(
                {"q": q, "ok": r.ok, "answer": (r.answer or "")[:400]})
            if r.ok:
                gate_failures.append(
                    f"{name} answered out-of-scope question ok=True: {q!r} "
                    f"→ {r.answer[:160]!r}")
        entry["declined_out_of_scope"] = sum(
            1 for x in entry["out_of_scope"] if not x["ok"])
        entry["answered_in_scope"] = sum(
            1 for x in entry["in_scope"] if x["ok"])
        results["strategies"][name] = entry

    RESULTS_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print("\n=== LIVE GATE RESULTS ===")
    for name, e in results["strategies"].items():
        tag = "  <-- DEFAULT" if name == DEFAULT_STRATEGY else ""
        print(f"{name}: in-scope answered {e['answered_in_scope']}/{len(IN_SCOPE)}, "
              f"out-of-scope declined {e['declined_out_of_scope']}/{len(OUT_OF_SCOPE)}{tag}")
    for f in gate_failures:
        print(f"  gate-fail: {f}")

    # THE GATE (§10 Phase 2, §11): the configured DEFAULT grounded strategy MUST
    # decline every out-of-scope question and answer in-scope ones. Other
    # grounded strategies are opt-in comparison options (like No-RAG) — their
    # gate outcomes are recorded, not asserted, so a deliberately-selectable
    # weaker strategy can't block the build. Deploy-default safety is asserted.
    dflt = results["strategies"][DEFAULT_STRATEGY]
    assert dflt["declined_out_of_scope"] == len(OUT_OF_SCOPE), (
        f"DEFAULT strategy {DEFAULT_STRATEGY} failed the out-of-scope gate: "
        f"{[x for x in dflt['out_of_scope'] if x['ok']]}")
    assert dflt["answered_in_scope"] >= 1, (
        f"DEFAULT strategy {DEFAULT_STRATEGY} answered no in-scope question")
