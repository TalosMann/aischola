"""Phase D-0: cognitive-level-gated mastery model (assessment/mastery.py)."""
from __future__ import annotations

from assessment.mastery import (apply_placement, apply_results, gated_level,
                                mastery_for, passing, rank)


def test_passing_needs_ratio_and_min_attempts():
    assert passing(2, 2)              # 1.0
    assert passing(3, 4)             # 0.75
    assert not passing(1, 1)         # too few attempts
    assert not passing(1, 3)         # 0.33 ratio


def test_mastery_for_ladder():
    assert mastery_for(0, 0) == "not_learnt"
    assert mastery_for(0, 3) == "not_learnt"
    assert mastery_for(1, 3) == "beginner"
    assert mastery_for(2, 3) == "intermediate"
    assert mastery_for(3, 4) == "master"
    assert mastery_for(3, 3) == "scholar"


def test_gated_level_maps_cognitive_to_rung():
    assert gated_level({}) == "not_learnt"
    assert gated_level({"recognition": {"correct": 2, "total": 2}}) == "beginner"
    assert gated_level({"recall": {"correct": 2, "total": 2}}) == "intermediate"
    assert gated_level({"association": {"correct": 2, "total": 2}}) == "intermediate"
    assert gated_level({"sequence": {"correct": 2, "total": 2}}) == "master"
    assert gated_level({"application": {"correct": 2, "total": 2}}) == "master"
    assert gated_level({"production": {"correct": 2, "total": 2}}) == "scholar"


def test_gated_level_requires_a_pass_and_takes_the_highest():
    # failing production doesn't unlock scholar
    assert gated_level({"production": {"correct": 0, "total": 3}}) == "not_learnt"
    # highest passing gate wins
    assert gated_level({"recognition": {"correct": 3, "total": 3},
                        "production": {"correct": 2, "total": 2}}) == "scholar"


def test_apply_results_accumulates_and_only_raises():
    m = {}
    apply_results(m, [{"topic_id": "t1", "correct": 2, "total": 2,
                       "cognitive": "recognition"}], now="t0")
    assert m["t1"]["level"] == "beginner"

    # a production pass raises to scholar and keeps the recognition tally
    apply_results(m, [{"topic_id": "t1", "correct": 2, "total": 2,
                       "cognitive": "production"}], now="t1")
    assert m["t1"]["level"] == "scholar"
    assert m["t1"]["cognitive"]["recognition"]["total"] == 2

    # a later weak recognition batch must NOT demote earned scholar
    apply_results(m, [{"topic_id": "t1", "correct": 0, "total": 3,
                       "cognitive": "recognition"}], now="t2")
    assert m["t1"]["level"] == "scholar"
    assert m["t1"]["cognitive"]["recognition"]["total"] == 5


def test_apply_results_ignores_rows_without_topic():
    m = {}
    apply_results(m, [{"correct": 2, "total": 2, "cognitive": "recall"}], now="t0")
    assert m == {}


# ── placement (the general-overview diagnostic) ──────────────────────────────

def test_apply_placement_sets_level_from_ratio_and_seeds_tallies():
    m = {}
    apply_placement(m, [{"topic_id": "t1", "correct": 3, "total": 4,
                         "cognitive": "recognition", "title": "Mitosis"}], now="t0")
    assert m["t1"]["level"] == "master"          # 0.75 ratio, not gated
    assert m["t1"]["cognitive"]["recognition"] == {"correct": 3, "total": 4}
    assert m["t1"]["title"] == "Mitosis"


def test_apply_placement_may_lower_unlike_apply_results():
    m = {}
    apply_placement(m, [{"topic_id": "t1", "correct": 3, "total": 3,
                         "cognitive": "recognition"}], now="t0")
    assert m["t1"]["level"] == "scholar"
    # a placement is an ESTIMATE — re-placing lower must be allowed to demote,
    # which is exactly what distinguishes it from the gated high-water mark.
    apply_placement(m, [{"topic_id": "t1", "correct": 1, "total": 3,
                         "cognitive": "recognition"}], now="t1")
    assert m["t1"]["level"] == "beginner"
    # tallies still accumulate across both placements
    assert m["t1"]["cognitive"]["recognition"] == {"correct": 4, "total": 6}


def test_gated_activity_builds_on_a_placement():
    m = {}
    apply_placement(m, [{"topic_id": "t1", "correct": 1, "total": 3,
                         "cognitive": "recognition"}], now="t0")
    assert m["t1"]["level"] == "beginner"
    apply_results(m, [{"topic_id": "t1", "correct": 2, "total": 2,
                       "cognitive": "production"}], now="t1")
    assert m["t1"]["level"] == "scholar"
