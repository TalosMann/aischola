"""Phase H: the research-backed session template (sessions/planner.py).

Pure — no DB, no LLM. The properties under test ARE the template: word-sized
reading beats, practice after every beats_per_game beats, cognitive easy→hard
default order, full game coverage, teach-the-AI closing a grounded session.
"""
from __future__ import annotations

from sessions.planner import (EXPLAIN_KINDS, GAME_KINDS, KIND_COGNITIVE,
                              build_plan, cognitive_order, segment_script,
                              supported_games)

FULL = {"qa_pairs": [{"question": "q", "answer": "a"}],
        "sequence": ["one", "two", "three"],
        "figures": [{"name": "Winston Churchill", "role": "PM", "avatar": "🎩"}]}


def _words(n: int) -> str:
    return " ".join(f"w{i}" for i in range(n))


# ── segmentation ─────────────────────────────────────────────────────────────

def test_segments_pack_paragraphs_to_target_words():
    script = "\n\n".join([_words(50), _words(50), _words(50), _words(50)])
    segs = segment_script(script, beat_words=100)
    assert len(segs) == 2                          # two 100-word beats
    assert all("\n\n" in s for s in segs)          # paragraphs preserved


def test_segments_split_an_oversized_paragraph_at_sentences():
    para = ". ".join(f"sentence {_words(20)}" for _ in range(10)) + "."
    segs = segment_script(para, beat_words=80)     # one 210-word paragraph
    assert len(segs) >= 2
    assert " ".join(segs).split() == para.split()  # nothing lost


def test_segments_never_empty():
    assert segment_script("", 120) == [""]
    assert segment_script("short.", 120) == ["short."]


# ── ordering ─────────────────────────────────────────────────────────────────

def test_cognitive_order_is_easy_to_hard_and_stable():
    games = supported_games(FULL)
    assert cognitive_order(games) == [
        "bubble_shooter",              # recognition (rung 1)
        "match_word", "fill_blanks",   # association/recall (rung 2, stable tie)
        "sequence", "history_chat",    # sequence/application (rung 3, stable tie)
    ]


# ── plan shape ───────────────────────────────────────────────────────────────

def test_default_plan_interleaves_practice_after_every_beat():
    plan = build_plan(FULL, n_segments=5, beats_per_game=1)
    assert plan[0] == "explain"                    # sessions open with teaching
    assert plan[-1] == "explain_back"              # production closes it
    # every game follows exactly one explain beat
    for i, kind in enumerate(plan[:-1]):
        if kind in GAME_KINDS:
            assert plan[i - 1] == "explain"
    games_in_plan = [k for k in plan if k in GAME_KINDS and k != "explain_back"]
    assert games_in_plan == cognitive_order(supported_games(FULL))


def test_density_two_reads_two_beats_before_each_game():
    plan = build_plan(FULL, n_segments=10, beats_per_game=2)
    first_game = next(i for i, k in enumerate(plan) if k in GAME_KINDS)
    assert plan[:first_game] == ["explain", "explain"]


def test_thin_reading_never_drops_games():
    """Coverage beats pacing: when reading runs out, remaining games still play."""
    plan = build_plan(FULL, n_segments=1, beats_per_game=1)
    for g in supported_games(FULL):
        assert g in plan
    assert plan.count("explain") == 1


def test_out_of_scope_drops_grounded_only_games():
    c = dict(FULL, out_of_scope=True)
    plan = build_plan(c, n_segments=2)
    assert "explain_back" not in plan              # grading would 422
    assert "history_chat" not in plan              # persona needs grounding
    assert "bubble_shooter" in plan                # client-graded games remain


def test_no_figures_no_history_chat():
    c = {"qa_pairs": FULL["qa_pairs"], "figures": []}
    assert "history_chat" not in build_plan(c, n_segments=2)


def test_history_chat_gates_the_application_rung():
    assert KIND_COGNITIVE["history_chat"] == "application"
    assert "history_chat" in GAME_KINDS
    assert EXPLAIN_KINDS == {"explain", "explain_focus"}
