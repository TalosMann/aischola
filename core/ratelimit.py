"""Per-user request rate limiting (Phase I) — a fixed window held in memory.

Guards the LLM-backed endpoints against a single account running up API costs
or hammering a provider (accidentally — a retry loop in a broken client — or
deliberately). Deliberately NOT IP-based: a school sits behind a shared campus
NAT, so an IP-keyed limit would punish an entire classroom for one student.

This is a single-process, in-memory counter, matching core/usage.py's
UsageMeter in scope and honesty about its limits: correct for the one-uvicorn-
process deployment this app runs as today, but a multi-instance deployment
needs a shared store (Redis) instead — noted here rather than silently
pretended away.
"""
from __future__ import annotations

import threading
import time

from fastapi import HTTPException

from core.config import LimitsConfig


class RateLimiter:
    def __init__(self):
        self._lock = threading.Lock()
        self._windows: dict[int, tuple[float, int]] = {}   # user_id -> (window_start, count)

    def check(self, user_id: int, cfg: LimitsConfig) -> None:
        """Count this call against the user's window; raise 429 if it pushes
        them over the limit. A window resets (rather than sliding) once
        window_seconds has elapsed since it started — simple and sufficient
        for an abuse backstop, not a precise quota."""
        if cfg.llm_requests_per_window <= 0:
            return                              # 0 = disabled
        now = time.monotonic()
        with self._lock:
            start, count = self._windows.get(user_id, (now, 0))
            if now - start >= cfg.window_seconds:
                start, count = now, 0
            count += 1
            self._windows[user_id] = (start, count)
            over = count > cfg.llm_requests_per_window
        if over:
            retry_after = max(1, int(cfg.window_seconds - (now - start)))
            raise HTTPException(
                status_code=429,
                detail=f"Too many requests — try again in {retry_after}s.",
                headers={"Retry-After": str(retry_after)})

    def reset(self, user_id: int | None = None) -> None:
        """Test hook — clear one user's window, or all of them."""
        with self._lock:
            if user_id is None:
                self._windows.clear()
            else:
                self._windows.pop(user_id, None)


# Process-wide singleton — one counter shared by every rate_limited() dependency.
LIMITER = RateLimiter()
