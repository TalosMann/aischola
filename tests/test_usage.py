"""LLM usage metering: calls + tokens accumulate, cost estimate, reset, persist."""
from __future__ import annotations

from core.usage import UsageMeter


def test_records_accumulate_with_cost_estimate():
    m = UsageMeter()
    m.record("deepseek-chat", 1000, 200)
    m.record("deepseek-chat", 500, 100)
    snap = m.snapshot(input_rate=0.27, output_rate=1.10)
    tot = snap["totals"]
    assert tot["calls"] == 2
    assert tot["prompt_tokens"] == 1500 and tot["completion_tokens"] == 300
    # (1500/1e6*0.27) + (300/1e6*1.10), rounded to 4dp as snapshot does
    assert snap["estimated_usd"] == round(1500 / 1e6 * 0.27 + 300 / 1e6 * 1.10, 4)
    assert "deepseek-chat" in snap["by_model"]


def test_reset_zeroes_the_meter():
    m = UsageMeter()
    m.record("m", 10, 5)
    m.reset()
    assert m.snapshot()["totals"]["calls"] == 0


def test_persist_and_resume(tmp_path):
    path = str(tmp_path / "wd")
    m = UsageMeter()
    m.configure(path)
    m.record("m", 100, 50)
    m._save()                                   # flush (record only flushes every N)
    m2 = UsageMeter()
    m2.configure(path)                          # a restart reloads the totals
    assert m2.snapshot()["totals"]["prompt_tokens"] == 100


# ── budget cap (Phase I) ──────────────────────────────────────────────────────

def test_over_budget_false_when_disabled():
    m = UsageMeter()
    m.record("deepseek-chat", 10_000_000, 10_000_000)   # huge — would trip any cap
    assert m.over_budget(0) is False
    assert m.over_budget(-5) is False


def test_over_budget_flips_once_spend_reaches_the_cap():
    m = UsageMeter()
    m.record("deepseek-chat", 1000, 200)
    spend = m.snapshot()["estimated_usd"]
    assert m.over_budget(spend + 1) is False    # still under
    assert m.over_budget(spend) is True         # at the cap
    assert m.over_budget(spend - 0.0001) is True  # over it
