"""Phase E hardening: persistent, incremental LLM cache (crash-durable + resumable)."""
from __future__ import annotations

import asyncio

from rag.strategies._llm_cache import PersistentLLMCache, caching_llm_adapter


def test_cache_persists_each_entry_and_reloads(tmp_path):
    path = str(tmp_path / "cache.jsonl")
    c = PersistentLLMCache(path)
    assert c.get("k") is None
    asyncio.run(c.put(PersistentLLMCache.key("p", None, []), "answer"))
    # a fresh instance (as a re-index would create) resumes from disk
    c2 = PersistentLLMCache(path)
    assert c2.get(PersistentLLMCache.key("p", None, [])) == "answer"
    assert len(c2) == 1


def test_key_distinguishes_history():
    k1 = PersistentLLMCache.key("continue", None, [{"role": "user", "content": "chunk A"}])
    k2 = PersistentLLMCache.key("continue", None, [{"role": "user", "content": "chunk B"}])
    assert k1 != k2                      # same prompt, different chunk history → distinct


def test_adapter_caches_and_a_reindex_skips_llm_calls(tmp_path):
    path = str(tmp_path / "c.jsonl")
    calls = {"n": 0}

    async def llm(prompt, system_prompt=None, history_messages=None):
        calls["n"] += 1
        return "R:" + prompt

    async def run():
        a = caching_llm_adapter(llm, path)
        assert await a("hello") == "R:hello"
        assert await a("hello") == "R:hello"        # cached — no 2nd call
        assert calls["n"] == 1
        # a NEW adapter over the same path (a re-index) resumes: no LLM call
        b = caching_llm_adapter(llm, path)
        assert await b("hello") == "R:hello"
        assert calls["n"] == 1

    asyncio.run(run())


def test_adapter_caches_content_filtered_empty(tmp_path):
    """A content-filtered chunk (empty result) is cached too, so a re-index
    doesn't re-hit the filter."""
    path = str(tmp_path / "c.jsonl")
    calls = {"n": 0}

    async def llm(prompt, system_prompt=None, history_messages=None):
        calls["n"] += 1
        return ""                        # as core.llm returns on a content filter

    async def run():
        a = caching_llm_adapter(llm, path)
        assert await a("bad") == ""
        assert await a("bad") == ""
        assert calls["n"] == 1

    asyncio.run(run())
