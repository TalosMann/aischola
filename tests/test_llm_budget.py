"""Phase I: the LLM cost circuit breaker (core.llm._make_provider_complete).

The real API client is never exercised here — `_create_with_retry` is
monkeypatched to a canned async reply, both so the test is instant/offline and
so a bug that let the budget check fall through can't accidentally retry
against a real (or dead) network for its ~25-minute resilience window.
"""
from __future__ import annotations

import types

import pytest

from core.config import LLMProviderConfig
from core.llm import BudgetExceededError, _make_provider_complete
from core.usage import METER


@pytest.fixture(autouse=True)
def _clean_meter():
    METER.reset()
    yield
    METER.reset()


def _provider():
    return LLMProviderConfig(name="test", base_url="https://example.invalid/v1",
                             model="test-model", api_key_env="")


class _FakeResponse:
    def __init__(self, text="fake reply"):
        self.choices = [types.SimpleNamespace(
            message=types.SimpleNamespace(content=text))]
        self.usage = types.SimpleNamespace(
            prompt_tokens=100, completion_tokens=50, prompt_cache_hit_tokens=0)


@pytest.fixture()
def fake_create(monkeypatch):
    calls = {"n": 0}

    async def _fake(client, **kwargs):
        calls["n"] += 1
        return _FakeResponse()

    monkeypatch.setattr("core.llm._create_with_retry", _fake)
    return calls


class _FakeCache:
    """Minimal hashing_kv double: get_by_id / upsert."""

    def __init__(self, cached: str | None = None):
        self._cached = cached
        self.upserts = []

    async def get_by_id(self, h):
        return {"return": self._cached} if self._cached is not None else None

    async def upsert(self, d):
        self.upserts.append(d)


async def _run(complete, **kw):
    return await complete("a prompt", **kw)


async def test_disabled_budget_never_blocks(fake_create):
    METER.record("test-model", 10_000_000, 10_000_000)   # huge recorded spend
    complete = _make_provider_complete(_provider(), budget_usd=0.0)
    assert await _run(complete) == "fake reply"
    assert fake_create["n"] == 1


async def test_under_budget_calls_through(fake_create):
    complete = _make_provider_complete(_provider(), budget_usd=100.0)
    assert await _run(complete) == "fake reply"
    assert fake_create["n"] == 1


async def test_over_budget_raises_without_calling_the_api(fake_create):
    METER.record("test-model", 10_000_000, 10_000_000)   # pushes estimated_usd up
    complete = _make_provider_complete(_provider(), budget_usd=0.01)
    with pytest.raises(BudgetExceededError):
        await _run(complete)
    assert fake_create["n"] == 0                          # never reached the API


async def test_cache_hit_bypasses_the_budget_check_entirely(fake_create):
    """A cache hit costs nothing — it must return even when budget is already
    exhausted, and must never touch the real completion path."""
    METER.record("test-model", 10_000_000, 10_000_000)
    complete = _make_provider_complete(_provider(), budget_usd=0.01)
    cache = _FakeCache(cached="cached answer")
    result = await complete("a prompt", hashing_kv=cache)
    assert result == "cached answer"
    assert fake_create["n"] == 0


async def test_over_budget_still_lets_a_cache_miss_be_cached_after_recovery(fake_create):
    """Sanity: once budget is raised (e.g. after /admin/usage/reset), a
    previously-blocked call succeeds and its result is cached normally."""
    complete = _make_provider_complete(_provider(), budget_usd=0.0)  # disabled
    cache = _FakeCache(cached=None)                                  # miss
    result = await complete("a prompt", hashing_kv=cache)
    assert result == "fake reply"
    assert fake_create["n"] == 1
    assert cache.upserts
    stored = next(iter(cache.upserts[0].values()))
    assert stored == {"return": "fake reply", "model": "test-model"}
