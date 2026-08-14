"""Delivery-mode conformance suite (§3, §6.2) + Phase-7 exit criterion.

Parametrized over the live delivery REGISTRY, so any future mode/game is
auto-held to the contract: render() takes a delivery-mode-agnostic LessonContent
and returns a DeliveryPayload with a `kind` tag the frontend switches on, and
must not require anything beyond that content.

Exit criterion: the SAME LessonContent renders correctly through every mode.
"""
from __future__ import annotations

import asyncio
import dataclasses

import pytest

from core.config import Config
from core.types import (AudioScriptPayload, GamePayload, LessonContent, QAPair,
                        SourceRef, TextLessonPayload)
from delivery.base import DeliveryMode
from delivery.factory import REGISTRY, build_delivery_mode, list_modes

MODES = list(REGISTRY)


def _content() -> LessonContent:
    return LessonContent(
        topic="Cell Biology",
        script="[Adapted] Mitochondria produce most of the cell's ATP.",
        qa_pairs=[
            QAPair(question="What is the powerhouse of the cell?",
                   answer="mitochondria",
                   distractors=["nucleus", "ribosome", "golgi apparatus"]),
            QAPair(question="What molecule stores cellular energy?",
                   answer="ATP", distractors=["DNA", "RNA"]),
        ],
        sources=[SourceRef(chunk_id="c1", excerpt="Mitochondria ... ATP")],
        difficulty="intermediate", meta={"modality": "bubble_shooter"})


def test_all_requested_modes_registered():
    for key in ("text_lesson", "audio_script", "bubble_shooter", "match_word",
                "fill_blanks", "sequence", "explain_back", "history_chat"):
        assert key in REGISTRY
    assert list_modes() == MODES


@pytest.mark.parametrize("mode", MODES)
def test_factory_builds_and_name_matches_key(mode):
    inst = build_delivery_mode(Config(), mode)
    assert isinstance(inst, DeliveryMode)
    assert inst.name == mode


def test_unknown_mode_fails_loudly():
    with pytest.raises(ValueError, match="does_not_exist"):
        build_delivery_mode(Config(), "does_not_exist")


@pytest.mark.parametrize("mode", MODES)
def test_same_content_renders_through_every_mode(mode):
    """§10 Phase-7 exit: one LessonContent → valid payload for every mode."""
    payload = asyncio.run(build_delivery_mode(Config(), mode).render(_content()))
    assert dataclasses.is_dataclass(payload)
    assert getattr(payload, "kind", None)          # tagged for the frontend


# ── per-mode payload shape ───────────────────────────────────────────────────

def _render(mode: str, content: LessonContent):
    return asyncio.run(build_delivery_mode(Config(), mode).render(content))


def test_text_lesson_payload():
    p = _render("text_lesson", _content())
    assert isinstance(p, TextLessonPayload)
    assert "Mitochondria" in p.body


def test_audio_script_payload():
    p = _render("audio_script", _content())
    assert isinstance(p, AudioScriptPayload)
    assert p.script


def test_bubble_shooter_payload():
    p = _render("bubble_shooter", _content())
    assert isinstance(p, GamePayload) and p.game == "bubble_shooter"
    items = p.data["items"]
    assert len(items) == 2
    first = items[0]
    assert first["answer"] == "mitochondria"
    assert first["answer"] in first["bubbles"]         # correct answer present
    assert "nucleus" in first["bubbles"]               # distractors present


def test_match_word_payload():
    p = _render("match_word", _content())
    assert p.game == "match_word"
    pairs = p.data["pairs"]
    assert {"term": "mitochondria",
            "description": "What is the powerhouse of the cell?"} in pairs


def test_fill_blanks_payload():
    p = _render("fill_blanks", _content())
    assert p.game == "fill_blanks"
    items = p.data["items"]
    # Answers not present in the question text → trailing-blank prompt form.
    assert all(it["sentence"].endswith("_____") for it in items)
    assert items[0]["answer"] == "mitochondria"


def test_cloze_blanks_answer_in_place_when_present():
    """When the answer occurs in the question, fill_blanks blanks it in situ."""
    c = dataclasses.replace(
        _content(),
        qa_pairs=[QAPair(question="The mitochondria powers the cell.",
                         answer="mitochondria")])
    p = _render("fill_blanks", c)
    it = p.data["items"][0]
    assert it["sentence"] == "The _____ powers the cell."
    assert it["answer"] == "mitochondria"


def test_sequence_payload_carries_order():
    c = dataclasses.replace(_content(), sequence=["step one", "step two", "step three"])
    p = _render("sequence", c)
    assert p.game == "sequence"
    assert p.data["order"] == ["step one", "step two", "step three"]


def test_explain_back_payload_hides_the_answer_key():
    p = _render("explain_back", _content())
    assert p.game == "explain_back"
    assert p.data["topic"] == "Cell Biology"
    # grading is server-side — no reference / answer must leak to the client
    assert "reference" not in p.data and "answer" not in p.data


def test_history_chat_payload_carries_only_the_character_card():
    c = dataclasses.replace(
        _content(),
        figures=[{"name": "Rosalind Franklin", "role": "Crystallographer",
                  "avatar": "🔬"}])
    p = _render("history_chat", c)
    assert isinstance(p, GamePayload) and p.game == "history_chat"
    assert p.data["figure"]["name"] == "Rosalind Franklin"
    # conversation + grading are server-side — no source/reference in the payload
    assert "source" not in p.data and "reference" not in p.data


def test_history_chat_tolerates_no_figures():
    p = _render("history_chat", _content())
    assert isinstance(p, GamePayload) and p.data["figure"] == {}


def test_game_modes_tolerate_missing_qa_pairs():
    """A degenerate lesson (no Q&A / no sequence) still renders a valid (empty)
    game payload, never raises — the pipeline must degrade gracefully."""
    empty = dataclasses.replace(_content(), qa_pairs=[], sequence=[])
    for mode in ("bubble_shooter", "match_word", "fill_blanks"):
        p = _render(mode, empty)
        assert isinstance(p, GamePayload)
        key = "pairs" if mode == "match_word" else "items"
        assert p.data[key] == []
    assert _render("sequence", empty).data["order"] == []
