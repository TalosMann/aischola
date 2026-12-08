"""The 'no LLM configured' pre-check: llm_available() reflects env keys, and an
upload of a grounded-strategy corpus fails with a clear 503 (not a silent
background 'failed') when no provider is available.
"""
from __future__ import annotations

import pytest

from core.config import LLMConfig, LLMProviderConfig
from core.llm import _is_content_filter, available_provider, llm_available


def _bad_request(body):
    import httpx
    import openai
    resp = httpx.Response(400, request=httpx.Request("POST", "http://x/v1"))
    return openai.BadRequestError("bad request", response=resp, body=body)


def test_content_filter_detection():
    # Zhipu glm content filter (code 1301) → treated as content-filtered.
    assert _is_content_filter(_bad_request(
        {"contentFilter": [{"level": 1, "role": "assistant"}],
         "error": {"code": "1301", "message": "sensitive"}})) is True
    assert _is_content_filter(_bad_request({"error": {"code": "1301"}})) is True
    # A genuine bad request (not content) must still surface.
    assert _is_content_filter(_bad_request({"error": {"code": "invalid_request"}})) is False
    # Non-400 errors are never content-filter.
    assert _is_content_filter(ValueError("nope")) is False


def _cfg():
    return LLMConfig(providers=[
        LLMProviderConfig(name="deepseek", base_url="https://api.deepseek.com/v1",
                          model="deepseek-chat", api_key_env="DEEPSEEK_API_KEY"),
        LLMProviderConfig(name="zhipu", base_url="https://x/v1",
                          model="glm-4-flash", api_key_env="ZHIPU_API_KEY")])


def test_llm_available_false_without_keys(monkeypatch):
    for k in ("DEEPSEEK_API_KEY", "SILICONFLOW_API_KEY", "ZHIPU_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert llm_available(_cfg()) is False
    assert available_provider(_cfg()) is None


def test_llm_available_true_with_a_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")
    p = available_provider(_cfg())
    assert p is not None and p.name == "zhipu"     # falls through to the set key


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


def test_upload_blocked_with_clear_503_when_no_llm(client, teacher_ctx, tmp_path,
                                                  monkeypatch):
    """No fake provider here → the real StrategyProvider is active; with no keys
    its llm_available() is False, so the grounded-strategy upload is pre-checked
    to a 503 with an actionable message (never a silent 'failed').

    llm_available() short-circuits True once StrategyProvider._llm has EVER been
    built (core/llm.py's cache, by design — see StrategyProvider.llm_available),
    so this test only means what it says if that real, session-scoped provider
    has never built one yet. Reset it explicitly rather than relying on being
    the first test anywhere in the suite to touch it — any earlier test whose
    real-provider-backed background task indexes successfully (real API keys
    are present in dev .env) would otherwise poison every test after it."""
    real_provider = client.app.state.provider
    real_provider._llm = None
    real_provider._cache = {}
    for k in ("DEEPSEEK_API_KEY", "SILICONFLOW_API_KEY", "ZHIPU_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    tok = teacher_ctx["token"]
    corpus_id = client.post("/teacher/corpuses", json={"name": "No-LLM corpus"},
                            headers=_auth(tok)).json()["id"]
    doc = tmp_path / "note.txt"
    doc.write_text("some material", encoding="utf-8")
    with doc.open("rb") as fh:
        r = client.post(f"/teacher/corpuses/{corpus_id}/documents",
                        files={"file": ("note.txt", fh, "text/plain")},
                        headers=_auth(tok))
    assert r.status_code == 503
    assert "API key" in r.json()["detail"]

    # And the corpus was NOT flipped to indexing (rejected before scheduling).
    got = client.get(f"/teacher/corpuses/{corpus_id}", headers=_auth(tok)).json()
    assert got["status"] == "ready"


def test_no_rag_upload_not_blocked_by_llm_check(client, teacher_ctx, tmp_path,
                                               monkeypatch):
    """no_rag is ungrounded (no indexing LLM) → the pre-check does not apply."""
    for k in ("DEEPSEEK_API_KEY", "SILICONFLOW_API_KEY", "ZHIPU_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    tok = teacher_ctx["token"]
    # The strategy is fixed at corpus creation now (Phase E).
    corpus_id = client.post("/teacher/corpuses",
                            json={"name": "No-RAG corpus", "rag_strategy": "no_rag"},
                            headers=_auth(tok)).json()["id"]
    doc = tmp_path / "n.txt"
    doc.write_text("material", encoding="utf-8")
    with doc.open("rb") as fh:
        r = client.post(f"/teacher/corpuses/{corpus_id}/documents",
                        files={"file": ("n.txt", fh, "text/plain")},
                        headers=_auth(tok))
    assert r.status_code == 202          # accepted; no_rag needs no LLM to index
