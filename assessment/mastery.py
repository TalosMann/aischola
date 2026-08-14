"""Cognitive-level-gated mastery (Phase D-0).

Mastery is a ladder: not_learnt < beginner < intermediate < master < scholar.
Each learning activity carries a *cognitive level*; clearing it (a passing
aggregate) unlocks the rung that level gates:

    recognition -> beginner       (pick the answer among distractors)
    recall      -> intermediate   (produce it; term/definition association)
    association -> intermediate
    sequence    -> master         (order steps / apply a procedure)
    application -> master
    production  -> scholar         (explain it back / teach it)

`gated_level` computes a topic's level from its per-cognitive tallies: the
highest rung whose gating cognitive level has a passing aggregate (a higher rung
subsumes the lower ones). `apply_results` folds new activity results into a
mastery map and only ever RAISES a topic's level (a high-water mark), so a later
weak batch never demotes earned mastery.

`mastery_for` (single ratio -> ladder) is kept for the plain placement
diagnostic (assessment/diagnostic.py), which is recognition-only but is allowed
to place across the ladder as an initial estimate; sessions then raise the level
through the cognitive gates.
"""
from __future__ import annotations

MASTERY_LEVELS = ("not_learnt", "beginner", "intermediate", "master", "scholar")
_RANK = {name: i for i, name in enumerate(MASTERY_LEVELS)}

# Cognitive level -> the ladder rung it can unlock.
COGNITIVE_RUNG = {
    "recognition": 1,   # beginner
    "recall": 2,        # intermediate
    "association": 2,
    "sequence": 3,      # master
    "application": 3,
    "production": 4,     # scholar
}

PASS_RATIO = 0.7
MIN_ATTEMPTS = 2


def rank(level: str) -> int:
    return _RANK.get(level, 0)


def level_name(rung: int) -> str:
    rung = max(0, min(len(MASTERY_LEVELS) - 1, rung))
    return MASTERY_LEVELS[rung]


def passing(correct: int, total: int) -> bool:
    """A cognitive gate is cleared with enough attempts at ≥ PASS_RATIO."""
    return total >= MIN_ATTEMPTS and correct / total >= PASS_RATIO


def mastery_for(correct: int, total: int) -> str:
    """Single-result ratio -> ladder (placement-diagnostic path)."""
    if total <= 0:
        return "not_learnt"
    r = correct / total
    if r <= 0:
        return "not_learnt"
    if r < 0.4:
        return "beginner"
    if r < 0.7:
        return "intermediate"
    if r < 1.0:
        return "master"
    return "scholar"


def gated_level(cognitive: dict) -> str:
    """Highest rung whose gating cognitive level has a passing aggregate."""
    best = 0
    for lvl, agg in (cognitive or {}).items():
        rung = COGNITIVE_RUNG.get(lvl)
        if rung and passing(int(agg.get("correct", 0)), int(agg.get("total", 0))):
            best = max(best, rung)
    return level_name(best)


def apply_placement(mastery_map: dict, results: list[dict], *, now: str) -> dict:
    """Fold PLACEMENT results (the general-overview diagnostic) into the map.

    Unlike `apply_results`, a placement sets the level outright from the ratio
    (`mastery_for`) instead of raising it through the cognitive gates — it is an
    initial estimate, so it may place a topic DOWN as well as up. The
    per-cognitive tallies still accumulate, so later gated activity builds on it.
    """
    for r in results:
        tid = r.get("topic_id")
        if not tid:
            continue
        cog = r.get("cognitive", "recognition")
        c, t = int(r.get("correct", 0)), int(r.get("total", 0))
        entry = dict(mastery_map.get(tid) or {})
        buckets = dict(entry.get("cognitive") or {})
        b = dict(buckets.get(cog) or {"correct": 0, "total": 0})
        b["correct"] += c
        b["total"] += t
        buckets[cog] = b
        entry.update({"level": mastery_for(c, t), "correct": c, "total": t,
                      "title": r.get("title", entry.get("title", "")),
                      "cognitive": buckets, "at": now})
        mastery_map[tid] = entry
    return mastery_map


def apply_results(mastery_map: dict, results: list[dict], *, now: str) -> dict:
    """Fold activity results into the mastery map, mutating and returning it.

    Each result: {topic_id, correct, total, cognitive[, title]}. Accumulates the
    per-cognitive tallies, then sets level to the higher of the existing level
    and the freshly gated level (high-water mark — never demotes).
    """
    for r in results:
        tid = r.get("topic_id")
        if not tid:
            continue
        cog = r.get("cognitive", "recognition")
        c, t = int(r.get("correct", 0)), int(r.get("total", 0))
        entry = dict(mastery_map.get(tid) or {})
        buckets = dict(entry.get("cognitive") or {})
        b = dict(buckets.get(cog) or {"correct": 0, "total": 0})
        b["correct"] += c
        b["total"] += t
        buckets[cog] = b
        entry["cognitive"] = buckets
        gated = gated_level(buckets)
        if rank(gated) >= rank(entry.get("level", "not_learnt")):
            entry["level"] = gated
        entry.setdefault("level", "not_learnt")
        if r.get("title"):
            entry["title"] = r["title"]
        entry["at"] = now
        mastery_map[tid] = entry
    return mastery_map
