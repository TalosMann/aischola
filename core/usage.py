"""LLM API-usage metering — calls + tokens, so real usage can be measured and
costed (true up the budget estimate against an actual corpus index).

Process-wide and thread-safe (background ingestion runs on its own loop/thread).
The aggregate is persisted to working_dir/usage.json so an hours-long index
survives a restart. Cache hits (the persistent wrapper cache) never reach the
LLM, so they're correctly never counted here.

Workflow: POST /admin/usage/reset before an index → run it → GET /admin/usage
for exact calls/tokens/cost for that corpus.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone

from core.logging import get_logger

log = get_logger("schola.usage")

# Default cost estimate — deepseek-chat, standard rates (verify current at
# platform.deepseek.com/pricing; off-peak + cache hits are cheaper).
DEFAULT_INPUT_USD_PER_M = 0.27
DEFAULT_OUTPUT_USD_PER_M = 1.10

_FLUSH_EVERY = 50


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class UsageMeter:
    def __init__(self):
        self._lock = threading.Lock()
        self._path: str | None = None
        self._since = _now()
        self._by_model: dict[str, dict] = {}
        self._n = 0

    def configure(self, working_dir: str) -> None:
        self._path = os.path.join(working_dir, "usage.json")
        self._load()

    @staticmethod
    def _blank() -> dict:
        return {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
                "cached_prompt_tokens": 0}

    def record(self, model: str, prompt_tokens, completion_tokens,
               cached_prompt_tokens=0) -> None:
        flush = False
        with self._lock:
            m = self._by_model.setdefault(model or "?", self._blank())
            m["calls"] += 1
            m["prompt_tokens"] += int(prompt_tokens or 0)
            m["completion_tokens"] += int(completion_tokens or 0)
            m["cached_prompt_tokens"] += int(cached_prompt_tokens or 0)
            self._n += 1
            flush = (self._n % _FLUSH_EVERY == 0)
        if flush:
            self._save()

    def snapshot(self, input_rate: float = DEFAULT_INPUT_USD_PER_M,
                 output_rate: float = DEFAULT_OUTPUT_USD_PER_M) -> dict:
        with self._lock:
            models = {k: dict(v) for k, v in self._by_model.items()}
            since = self._since
        tot = self._blank()
        for v in models.values():
            for k in tot:
                tot[k] += v[k]
        est = (tot["prompt_tokens"] / 1e6) * input_rate + \
              (tot["completion_tokens"] / 1e6) * output_rate
        return {"since": since, "totals": tot, "by_model": models,
                "estimated_usd": round(est, 4),
                "rates_usd_per_million": {"input": input_rate, "output": output_rate},
                "note": "cache hits are not counted (never hit the LLM); rates are "
                        "deepseek-chat defaults — pass real rates to adjust."}

    def over_budget(self, budget_usd: float) -> bool:
        """True once estimated spend since the last reset reaches budget_usd.
        0 (or negative) disables the cap — the same estimate /admin/usage shows,
        so a teacher watching that page sees exactly why calls started failing."""
        if budget_usd <= 0:
            return False
        return self.snapshot()["estimated_usd"] >= budget_usd

    def reset(self) -> None:
        with self._lock:
            self._by_model = {}
            self._n = 0
            self._since = _now()
        self._save()

    def _save(self) -> None:
        if not self._path:
            return
        try:
            with self._lock:
                data = {"since": self._since, "by_model": self._by_model}
            os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self._path)
        except Exception as e:
            log.warning("usage.save_failed", error=str(e))

    def _load(self) -> None:
        if not self._path or not os.path.exists(self._path):
            return
        try:
            with open(self._path, encoding="utf-8") as f:
                data = json.load(f)
            self._by_model = data.get("by_model", {}) or {}
            self._since = data.get("since", self._since)
        except Exception as e:
            log.warning("usage.load_failed", error=str(e))


# Process-wide singleton — recorded into by core.llm, read via /admin/usage.
METER = UsageMeter()
