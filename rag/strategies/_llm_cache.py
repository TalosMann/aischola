"""Persistent, incremental LLM response cache for indexing (Phase E hardening).

The vendored engines (cograg, hyperrag) only flush their KV stores at the END of
`ainsert`, so a crash mid-extraction loses everything and a re-index redoes every
LLM call. This wraps the injected LLM func with an on-disk **append-only JSONL**
cache that persists EACH response the moment it returns:

  - crash-durable: whatever was computed is already on disk (flushed per entry);
  - resumable: a re-index replays the same deterministic extraction prompts, and
    every prompt already computed returns instantly from the cache — so it
    continues from where the previous run stopped, only doing the remainder.

Keyed on the FULL call context (prompt + system_prompt + history), because the
engines' gleaning uses a fixed continue-prompt whose meaning depends on the
per-chunk history — keying on the prompt alone would collide across chunks.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from typing import Callable

from core.logging import get_logger

log = get_logger("schola.llm_cache")


class PersistentLLMCache:
    def __init__(self, path: str):
        self._path = path
        self._lock = asyncio.Lock()
        self._mem: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self._path):
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                        self._mem[rec["k"]] = rec["v"]
                    except Exception:
                        continue        # tolerate a torn last line from a crash
        except Exception as e:
            log.warning("llm_cache.load_failed", path=self._path, error=str(e))
        if self._mem:
            log.info("llm_cache.resumed", path=self._path, entries=len(self._mem))

    @staticmethod
    def key(prompt, system_prompt, history) -> str:
        blob = json.dumps([prompt, system_prompt, history], sort_keys=True,
                          default=str, ensure_ascii=False)
        return hashlib.md5(blob.encode("utf-8", "ignore")).hexdigest()

    def get(self, k: str):
        return self._mem.get(k)

    async def put(self, k: str, v: str) -> None:
        self._mem[k] = v
        line = json.dumps({"k": k, "v": v}, ensure_ascii=False)
        async with self._lock:
            os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
            # open→write→close per entry flushes to the OS immediately, so a
            # process crash (e.g. an uncaught extraction error) keeps progress.
            with open(self._path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def __len__(self) -> int:
        return len(self._mem)


def caching_llm_adapter(llm_func: Callable, cache_path: str) -> Callable:
    """Wrap the shared LLM func with a persistent cache, in the shape the vendored
    engines call (prompt, system_prompt, history_messages, hashing_kv, **kw).
    Forwards system_prompt + history (the engines' gleaning needs the history —
    the old adapter dropped it) and does its OWN durable caching, so `hashing_kv`
    is intentionally ignored."""
    cache = PersistentLLMCache(cache_path)

    async def _adapter(prompt, system_prompt=None, history_messages=None,
                       hashing_kv=None, **kw) -> str:
        history_messages = history_messages or []
        k = cache.key(prompt, system_prompt, history_messages)
        hit = cache.get(k)
        if hit is not None:
            return hit
        result = await llm_func(prompt, system_prompt=system_prompt,
                                history_messages=history_messages) or ""
        await cache.put(k, result)
        return result

    _adapter.cache = cache          # exposed for tests / introspection
    return _adapter
