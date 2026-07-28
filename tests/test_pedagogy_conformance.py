"""Pedagogy strategy conformance suite (§3, §6.3) + the Phase-6 exit criterion.

Parametrized over the live pedagogy REGISTRY, so any future strategy (incl. a
later ML-driven one) is auto-held to the same contract — including the
non-negotiable priority order: disability accommodations > learning style >
modality preference (§6.3 says strategies may NOT reorder this).
"""
from __future__ import annotations

import dataclasses

import pytest

from core.config import Config
from core.types import LessonContent, SourceRef, StudentProfile
from pedagogy.base import PedagogyStrategy
from pedagogy.factory import REGISTRY, build_pedagogy_strategy

STRATEGIES = list(REGISTRY)


def _cfg(strategy: str) -> Config:
    cfg = Config()
    cfg.pedagogy = dataclasses.replace(cfg.pedagogy, strategy=strategy)
    return cfg


def _content() -> LessonContent:
    return LessonContent(topic="Photosynthesis", script="Base explanation.",
                         sources=[SourceRef(chunk_id="c1", excerpt="...")],
                         difficulty="intermediate", meta={})


# ── registry / factory mechanics ─────────────────────────────────────────────

def test_default_strategy_registered():
    assert "kolb_disability_v1" in REGISTRY


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_factory_builds_and_name_matches_key(strategy):
    inst = build_pedagogy_strategy(_cfg(strategy))
    assert isinstance(inst, PedagogyStrategy)
    assert inst.name == strategy


def test_unknown_strategy_fails_loudly():
    with pytest.raises(ValueError, match="does_not_exist"):
        build_pedagogy_strategy(_cfg("does_not_exist"))


# ── interface conformance (every registered strategy) ────────────────────────

@pytest.mark.parametrize("strategy", STRATEGIES)
def test_adapt_returns_lessoncontent_without_mutating_input(strategy):
    inst = build_pedagogy_strategy(_cfg(strategy))
    content = _content()
    original_script = content.script
    out = inst.adapt(StudentProfile(user_id="1", kolb_position="converging"),
                     content)
    assert isinstance(out, LessonContent)
    assert out.topic == content.topic          # topic preserved
    assert out.sources == content.sources      # citations preserved
    assert content.script == original_script   # input not mutated


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_empty_profile_is_safe(strategy):
    inst = build_pedagogy_strategy(_cfg(strategy))
    out = inst.adapt(StudentProfile(user_id="1"), _content())
    assert isinstance(out, LessonContent)


# ── the priority-order contract — disability > learning-style > modality ─────
# §6.3: this ordering is a product decision, not left to strategies to reorder.
# Asserted for EVERY registered strategy.

@pytest.mark.parametrize("strategy", STRATEGIES)
def test_disability_overrides_modality_preference(strategy):
    inst = build_pedagogy_strategy(_cfg(strategy))
    # Student prefers a visual/game modality but has a visual impairment: the
    # accommodation MUST win over the preference.
    profile = StudentProfile(user_id="1", modality_preference="game",
                             declared_disabilities=["visual_impairment"])
    out = inst.adapt(profile, _content())
    assert out.meta.get("modality") != "game"       # preference did not win
    assert out.meta.get("modality") == "audio"       # accommodation won


# ── Phase-6 EXIT criterion: two profiles → differently-adapted content ───────

def test_two_profiles_get_different_content():
    inst = build_pedagogy_strategy(_cfg("kolb_disability_v1"))
    content = _content()

    a = inst.adapt(StudentProfile(user_id="A", kolb_position="converging",
                                  modality_preference="game"), content)
    b = inst.adapt(StudentProfile(user_id="B", kolb_position="diverging",
                                  modality_preference="text",
                                  declared_disabilities=["dyslexia",
                                                         "visual_impairment"]),
                   content)

    # Different delivery channel: A keeps its game preference; B's visual
    # impairment forces audio.
    assert a.meta["modality"] == "game"
    assert b.meta["modality"] == "audio"
    # Different accommodations + a plain-language flag only B gets.
    assert a.meta["accommodations"] == []
    assert set(b.meta["accommodations"]) == {"dyslexia", "visual_impairment"}
    assert b.meta.get("plain_language") is True
    assert "plain_language" not in a.meta
    # Different framing text and different learning-style emphasis.
    assert a.script != b.script
    assert a.meta["kolb_emphasis"] != b.meta["kolb_emphasis"]
