"""Session planner (Phase D-2) — decides the ordered list of step kinds for a
learning session. D-2 uses a random order over the games the synthesized content
can support, always ending with teach-the-AI (production) when the topic is
corpus-grounded. D-3 replaces the random choice with per-student blended ranking.
"""
from __future__ import annotations

import random

# Game step kind -> cognitive level it exercises (gates the mastery rung).
KIND_COGNITIVE = {
    "bubble_shooter": "recognition",
    "match_word": "association",
    "fill_blanks": "recall",
    "sequence": "sequence",
    "explain_back": "production",
}
GAME_KINDS = frozenset(KIND_COGNITIVE)
EXPLAIN_KINDS = frozenset({"explain", "explain_focus"})


def build_plan(content: dict, *, order_games=None) -> list[str]:
    """Interleave a short teaching beat before EACH game so the student never
    reads for long stretches: explain → game → explain → game → … → teach-the-AI.

    Includes every game the content can feed (all three Q&A games when qa_pairs
    exist, plus the timeline game when there's a real ordered sequence). The order
    is randomized by default; `order_games` (Phase D-3) reorders best-fit-first
    per student — it may reorder but must not drop games (cognitive-gate coverage)."""
    games: list[str] = []
    if content.get("qa_pairs"):
        games += ["bubble_shooter", "match_word", "fill_blanks"]
    if len(content.get("sequence") or []) >= 2:
        games.append("sequence")
    if order_games is not None:
        games = order_games(games)
    else:
        random.shuffle(games)

    plan: list[str] = []
    for g in games:
        plan += ["explain", g]            # a teaching beat, then the game
    if not games:
        plan = ["explain"]                # thin content: at least explain it
    # Teach-the-AI needs a grounded reference to grade against; skip it for an
    # out-of-scope (base-LLM) session where grading would 422.
    if not content.get("out_of_scope"):
        plan.append("explain_back")
    return plan
