"""LLM completion — ported from hyperscholar/core/llm.py (§4, §11).

`build_llm_func(cfg)` walks the provider fallback chain: first provider in
`llm.providers` with a usable API key (or a reachable local server) wins.
Returned function has the contract the RAG strategies expect:

    async fn(prompt, system_prompt=None, history_messages=[], hashing_kv=None, **kw) -> str

The LLM cache (`hashing_kv`) is honoured exactly like the source, so expensive
extraction calls are never recomputed.

Deviations from source: structlog instead of print() (§12 structured logging);
StubLLM and the legacy single-provider path are not ported (§11).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os

from core.logging import get_logger

log = get_logger("schola.llm")


def _args_hash(*args) -> str:
    return hashlib.md5(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()


def _is_content_filter(e) -> bool:
    """A provider safety filter rejected the prompt/response (e.g. Zhipu glm
    code 1301). Distinct from a malformed request — it's content-dependent and
    non-retryable, so callers degrade (empty result) rather than crash."""
    import openai
    if not isinstance(e, openai.BadRequestError):
        return False
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        if "contentFilter" in body:
            return True
        if str((body.get("error") or {}).get("code", "")) == "1301":
            return True
    s = str(e)
    return "contentFilter" in s or "content_filter" in s or "1301" in s


async def _create_with_retry(client, max_attempts: int = 30, base_delay: float = 2.0,
                             max_delay: float = 60.0, **kwargs):
    """Retry the chat completion on connectivity blips / rate limits / 5xx.

    Long indexing runs (hours of sequential LLM calls) shouldn't die on a
    transient network drop; 30 attempts capped at 60s between tries gives
    ~25 minutes of resilience before surfacing a real, persistent failure.
    """
    import openai

    for attempt in range(1, max_attempts + 1):
        try:
            return await client.chat.completions.create(**kwargs)
        except (openai.APIConnectionError, openai.APITimeoutError, openai.APIStatusError) as e:
            if isinstance(e, openai.APIStatusError) and e.status_code not in (429, 500, 502, 503, 504):
                raise
            if attempt == max_attempts:
                raise
            delay = min(base_delay * 2 ** (attempt - 1), max_delay)
            log.warning("llm.retry", error=type(e).__name__, attempt=attempt,
                        max_attempts=max_attempts, delay_s=delay)
            await asyncio.sleep(delay)


def _record_usage(model, usage) -> None:
    """Fold one completion's token usage into the process usage meter (best
    effort — never let metering break a completion)."""
    if usage is None:
        return
    try:
        from core.usage import METER
        # DeepSeek returns prompt_cache_hit_tokens; OpenAI-compat may not.
        cached = getattr(usage, "prompt_cache_hit_tokens", 0) or 0
        METER.record(model, getattr(usage, "prompt_tokens", 0),
                     getattr(usage, "completion_tokens", 0), cached)
    except Exception:
        pass


class BudgetExceededError(RuntimeError):
    """The configured LLM spend cap (limits.budget_usd) has been reached."""


def _make_provider_complete(provider, budget_usd: float = 0.0):
    """Build a completion fn from a LLMProviderConfig. `budget_usd` (0 =
    disabled) is checked against core.usage.METER right before every REAL call
    — the one choke point every RAG strategy/chat/lesson/assessment path routes
    through, so the cap applies everywhere without each caller checking it."""
    from openai import AsyncOpenAI
    api_key = os.environ.get(provider.api_key_env, "") if provider.api_key_env else "local"
    client = AsyncOpenAI(base_url=provider.base_url, api_key=api_key or "local")
    model = provider.model

    async def _complete(prompt, system_prompt=None, history_messages=[],
                        hashing_kv=None, **kwargs) -> str:
        kwargs.pop("keyword_extraction", None)
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.extend(history_messages)
        messages.append({"role": "user", "content": prompt})
        if hashing_kv is not None:
            h = _args_hash(model, messages)
            cached = await hashing_kv.get_by_id(h)
            if cached is not None:
                return cached["return"]        # a cache hit costs nothing — never budget-checked
        if budget_usd > 0:
            from core.usage import METER
            if METER.over_budget(budget_usd):
                log.warning("llm.budget_exceeded", model=model, budget_usd=budget_usd)
                raise BudgetExceededError(
                    f"The configured LLM budget (${budget_usd:.2f} since the last "
                    "usage reset) has been reached. Raise limits.budget_usd or "
                    "POST /admin/usage/reset to continue.")
        try:
            resp = await _create_with_retry(client, model=model, messages=messages, **kwargs)
            text = resp.choices[0].message.content
            _record_usage(model, getattr(resp, "usage", None))
        except Exception as e:
            # A content-filter rejection must NOT abort a multi-hour index — one
            # flagged chunk contributes nothing, the rest still index. Degrade to
            # an empty completion (cached, so a re-run doesn't re-hit the filter).
            if not _is_content_filter(e):
                raise
            log.warning("llm.content_filtered", model=model,
                        preview=(prompt or "")[:160])
            text = ""
        text = text or ""
        if hashing_kv is not None:
            await hashing_kv.upsert({h: {"return": text, "model": model}})
        return text

    _complete.__name__ = provider.name
    return _complete


def _local_reachable(p) -> bool:
    import socket
    try:
        rest = p.base_url.split("//")[1]
        host = rest.split("/")[0].split(":")[0]
        port = int(rest.split(":")[1].split("/")[0]) if ":" in rest.split("/")[0] else 80
        with socket.create_connection((host, port), timeout=1):
            return True
    except (OSError, ValueError, IndexError):
        return False


def available_provider(cfg):
    """First usable provider from the fallback chain (§4), or None:
      1. a local provider (no api_key_env) whose server is reachable, or
      2. the first remote provider whose API key env var is set.
    Cheap for the default all-remote chain (just env lookups, no sockets)."""
    for p in cfg.providers:
        if not p.api_key_env:
            if _local_reachable(p):
                return p
        elif os.environ.get(p.api_key_env, ""):
            return p
    return None


def llm_available(cfg) -> bool:
    """True if build_llm_func(cfg) would succeed — used to pre-check before
    starting work (e.g. corpus indexing) that needs an LLM, so the failure is a
    clear upfront message instead of a silent background 'failed'."""
    return available_provider(cfg) is not None


def build_llm_func(cfg, budget_usd: float = 0.0):
    """Auto-select an LLM provider from the config.yaml fallback chain (§4).
    `budget_usd` (0 = disabled, the default so existing callers are unaffected)
    is enforced on every real call — see BudgetExceededError."""
    p = available_provider(cfg)
    if p is None:
        log.error("llm.no_provider_available",
                  providers=[x.name for x in cfg.providers])
        raise RuntimeError(
            "No LLM provider available — no API keys set and no local server "
            "reachable. Set DEEPSEEK_API_KEY / SILICONFLOW_API_KEY / "
            "ZHIPU_API_KEY or run a local OpenAI-compatible server.")
    log.info("llm.provider_selected", provider=p.name, base_url=p.base_url,
             model=p.model, local=not p.api_key_env)
    return _make_provider_complete(p, budget_usd=budget_usd)
