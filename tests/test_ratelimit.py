"""Phase I: per-user rate limiting (core/ratelimit.py). Pure — no DB, no LLM;
time.monotonic() is exercised directly rather than mocked, using a real
(short) window so the window-reset path is genuinely covered, not assumed.
"""
from __future__ import annotations

import time

import pytest
from fastapi import HTTPException

from core.config import LimitsConfig
from core.ratelimit import RateLimiter


def _cfg(**over) -> LimitsConfig:
    defaults = {"llm_requests_per_window": 3, "window_seconds": 300}
    defaults.update(over)
    return LimitsConfig(**defaults)


def test_allows_up_to_the_limit_then_blocks():
    lim = RateLimiter()
    cfg = _cfg()
    for _ in range(3):
        lim.check(1, cfg)                       # 1st..3rd: fine
    with pytest.raises(HTTPException) as exc:
        lim.check(1, cfg)                       # 4th: over
    assert exc.value.status_code == 429
    assert "Retry-After" in exc.value.headers


def test_disabled_when_zero():
    lim = RateLimiter()
    cfg = _cfg(llm_requests_per_window=0)
    for _ in range(50):
        lim.check(1, cfg)                       # never raises


def test_users_are_isolated():
    lim = RateLimiter()
    cfg = _cfg()
    for _ in range(3):
        lim.check(1, cfg)
    lim.check(2, cfg)                           # a different user's own budget


def test_window_resets_after_it_elapses():
    lim = RateLimiter()
    cfg = _cfg(llm_requests_per_window=1, window_seconds=0.05)
    lim.check(1, cfg)
    with pytest.raises(HTTPException):
        lim.check(1, cfg)
    time.sleep(0.06)
    lim.check(1, cfg)                           # new window — allowed again


def test_reset_clears_one_user_or_everyone():
    lim = RateLimiter()
    cfg = _cfg(llm_requests_per_window=1)
    lim.check(1, cfg)
    lim.check(2, cfg)
    lim.reset(1)
    lim.check(1, cfg)                           # user 1 cleared
    with pytest.raises(HTTPException):
        lim.check(2, cfg)                       # user 2 untouched
    lim.reset()
    lim.check(2, cfg)                           # global reset clears everyone
