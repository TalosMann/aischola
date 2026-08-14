"""Session planner — the ordered list of step kinds for a learning session.

Phase H replaces the D-2 random interleave with a research-backed default
template (citations in BUILD_NOTES Phase H):

  1. Segments are sized by WORDS (pacing.beat_words), not by game count —
     Mayer's segmenting principle; each beat reads in well under a minute.
  2. Practice follows each small step (Rosenshine P2; interpolated-testing
     research). `beats_per_game` widens the gap for students whose own data
     says they do better reading more before playing (pacing.beats_per_game).
  3. Games default to cognitive easy→hard order (recognition → association/
     recall → sequence/application) — scaffolding toward Rosenshine's high
     success rate. Personalization (D-3) still reorders once the student's own
     data exists, and its epsilon keeps exploring.
  4. Teach-the-AI (production) closes the session — independent practice last.

The coverage invariant is unchanged: ordering may REORDER the games the content
supports but never drops one, so every cognitive gate stays reachable.
"""
from __future__ import annotations

import re

from assessment.mastery import COGNITIVE_RUNG

# Game step kind -> cognitive level it exercises (gates the mastery rung).
KIND_COGNITIVE = {
    "bubble_shooter": "recognition",
    "match_word": "association",
    "fill_blanks": "recall",
    "sequence": "sequence",
    "history_chat": "application",
    "explain_back": "production",
}
GAME_KINDS = frozenset(KIND_COGNITIVE)
EXPLAIN_KINDS = frozenset({"explain", "explain_focus"})


def cognitive_order(games: list[str]) -> list[str]:
    """Deterministic easy→hard ordering by the rung each game gates (stable, so
    ties keep the supported-games insertion order)."""
    return sorted(games, key=lambda g: COGNITIVE_RUNG.get(KIND_COGNITIVE.get(g), 0))


def segment_script(script: str, beat_words: int) -> list[str]:
    """Split the explanation into reading beats of ~beat_words each.

    Paragraph-preserving greedy packing: whole paragraphs accumulate into a beat
    until the target is reached; a single paragraph over twice the target is
    split at sentence boundaries first. Always returns at least one segment."""
    s = (script or "").strip()
    if not s:
        return [s]
    paras = [p.strip() for p in re.split(r"\n\s*\n", s) if p.strip()]
    units: list[str] = []
    for p in paras:
        if len(re.findall(r"\S+", p)) > 2 * beat_words:
            units += [x.strip() for x in re.split(r"(?<=[.!?])\s+", p) if x.strip()]
        else:
            units.append(p)

    beats: list[str] = []
    cur: list[str] = []
    cur_words = 0
    for u in units:
        w = len(re.findall(r"\S+", u))
        if cur and cur_words + w > beat_words:
            beats.append("\n\n".join(cur))
            cur, cur_words = [], 0
        cur.append(u)
        cur_words += w
    if cur:
        beats.append("\n\n".join(cur))
    return beats or [s]


def supported_games(content: dict) -> list[str]:
    """Games this content can feed, in fixed insertion order (ties in the
    cognitive sort keep this order, so plans are deterministic)."""
    games: list[str] = []
    if content.get("qa_pairs"):
        games += ["bubble_shooter", "match_word", "fill_blanks"]
    if len(content.get("sequence") or []) >= 2:
        games.append("sequence")
    # Grounded persona chat needs a real figure named in the corpus material —
    # and never runs over an out-of-scope (base-LLM) source.
    if content.get("figures") and not content.get("out_of_scope"):
        games.append("history_chat")
    return games


def build_plan(content: dict, *, order_games=None, beats_per_game: int = 1,
               n_segments: int = 1) -> list[str]:
    """Interleave reading beats and games: a game after every `beats_per_game`
    explain beats, cognitive easy→hard unless `order_games` (D-3) reorders.
    Games left over when the reading runs out follow consecutively (coverage
    is never sacrificed to pacing); teach-the-AI closes a grounded session."""
    games = supported_games(content)
    games = order_games(games) if order_games is not None else cognitive_order(games)

    beats_per_game = max(1, int(beats_per_game))
    n_segments = max(1, int(n_segments))
    plan: list[str] = []
    gi = 0
    beats_since = 0
    for _ in range(n_segments):
        plan.append("explain")
        beats_since += 1
        if gi < len(games) and beats_since >= beats_per_game:
            plan.append(games[gi])
            gi += 1
            beats_since = 0
    plan += games[gi:]                    # reading exhausted → remaining games
    # Teach-the-AI needs a grounded reference to grade against; skip it for an
    # out-of-scope (base-LLM) session where grading would 422.
    if not content.get("out_of_scope"):
        plan.append("explain_back")
    return plan
