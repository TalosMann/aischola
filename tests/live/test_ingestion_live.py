"""Phase 3 live end-to-end (§10): a REAL PDF → real loader → real cograg_safe
index → real query. Proves 'teacher uploads a PDF ... content is queryable'
against the actual RAG engine, not the fake used in the fast suite.

Run: SCHOLA_LIVE_LLM=1 pytest tests/live/test_ingestion_live.py -s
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
WORK_DIR = Path(__file__).resolve().parents[2] / "schola_runtime" / "live_ingest"

PDF_TEXT = (
    "The Meridian Conservatory is a music school in the Vale of Brenn. "
    "It was founded by Dr. Ilsa Varn, a luthier. The Conservatory teaches "
    "three instruments: the glasswing harp, the tidal drum, and the reed violin."
)


def _write_pdf(path: Path, text: str):
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=12)
    pdf.multi_cell(0, 10, text)
    pdf.output(str(path))


async def test_live_pdf_ingest_and_query():
    load_dotenv(HYPERBOLIC_ENV)
    if not os.environ.get("ZHIPU_API_KEY"):
        pytest.skip("ZHIPU_API_KEY not available")

    from core.config import LLMConfig, LLMProviderConfig
    from core.embedder import BgeM3Embedder
    from core.llm import build_llm_func
    from ingestion.loader import load_corpus
    from rag.strategies.cograg_safe import CogRAGSafeStrategy

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    pdf = WORK_DIR / "meridian.pdf"
    _write_pdf(pdf, PDF_TEXT)

    # 1. Real PDF → Documents via the ported loader.
    docs = load_corpus(str(pdf))
    assert docs and "Ilsa Varn" in docs[0].content

    llm = build_llm_func(LLMConfig(providers=[LLMProviderConfig(
        name="zhipu", base_url="https://open.bigmodel.cn/api/paas/v4",
        model="glm-4-flash", api_key_env="ZHIPU_API_KEY")]))
    strat = CogRAGSafeStrategy(llm_func=llm, embedder=BgeM3Embedder(device="auto"),
                               working_dir=str(WORK_DIR))

    # 2. Real index of the PDF-derived docs.
    idx = await strat.index("inst_live_ingest", docs)
    assert idx.chunks >= 1

    # 3. In-scope query is grounded from the PDF; out-of-scope declines.
    hit = await strat.query("inst_live_ingest", "Who founded the Meridian Conservatory?")
    print(f"\nin-scope ok={hit.ok}: {hit.answer[:200]}")
    assert hit.ok is True
    assert "Varn" in hit.answer

    miss = await strat.query("inst_live_ingest", "What is the capital of France?")
    print(f"out-of-scope ok={miss.ok}: {miss.answer[:120]}")
    assert miss.ok is False
