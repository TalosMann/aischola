"""Phase J: pure randomization logic (experiments/assignment.py::pick_arm).
No DB — the whole point is that assignment is a deterministic hash, not
something that needs a database to reason about.
"""
from __future__ import annotations

import statistics

from experiments.assignment import pick_arm

ARMS = ["vector", "cograg_safe", "hyperrag", "no_rag"]


def test_deterministic_for_fixed_inputs():
    a = pick_arm(experiment_id=1, student_id=42, topic_id="t7", arms=ARMS)
    b = pick_arm(experiment_id=1, student_id=42, topic_id="t7", arms=ARMS)
    assert a == b
    assert a in ARMS


def test_varies_across_students_and_topics():
    # not a hard guarantee for any single pair, but across many pairs the
    # assignment must not be constant — a stuck hash would be a real bug.
    seen = {pick_arm(experiment_id=1, student_id=s, topic_id=f"t{t}", arms=ARMS)
           for s in range(30) for t in range(30)}
    assert len(seen) > 1


def test_different_experiments_can_assign_the_same_pair_differently():
    a = pick_arm(experiment_id=1, student_id=1, topic_id="t1", arms=ARMS)
    b = pick_arm(experiment_id=2, student_id=1, topic_id="t1", arms=ARMS)
    # not asserting they differ (could coincide) — asserting the experiment_id
    # is actually part of the hash input, i.e. at least one of many pairs differs.
    diffs = [pick_arm(experiment_id=1, student_id=1, topic_id=f"t{i}", arms=ARMS) !=
            pick_arm(experiment_id=2, student_id=1, topic_id=f"t{i}", arms=ARMS)
            for i in range(50)]
    assert any(diffs)


def test_roughly_uniform_across_many_pairs():
    counts = {arm: 0 for arm in ARMS}
    n = 2000
    for i in range(n):
        arm = pick_arm(experiment_id=1, student_id=i, topic_id=f"t{i * 7 % 101}",
                       arms=ARMS)
        counts[arm] += 1
    # generous tolerance — this is a sanity check on the hash, not a precise
    # statistical test. Expected ~500 each; allow wide drift before flagging.
    expected = n / len(ARMS)
    for arm, c in counts.items():
        assert abs(c - expected) < expected * 0.35, (arm, c, expected)


def test_single_arm_always_wins():
    assert pick_arm(experiment_id=1, student_id=1, topic_id="t1", arms=["vector"]) \
        == "vector"


def test_stdev_of_distribution_is_small_relative_to_mean():
    counts = {arm: 0 for arm in ARMS}
    for i in range(1000):
        counts[pick_arm(experiment_id=5, student_id=i, topic_id="t1", arms=ARMS)] += 1
    # fixed topic_id, varying student_id — still should spread across arms
    assert statistics.stdev(counts.values()) < (1000 / len(ARMS)) * 0.5
