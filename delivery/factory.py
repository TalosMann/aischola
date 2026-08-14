"""Factory: config → wired DeliveryMode.

Registry is empty in Phase 0 — text_lesson + one game mode land in Phase 7 (§10).
`mode` overrides the config default (student prefs can override per-request, §3).
"""
from __future__ import annotations

from typing import Callable

from core.config import Config
from delivery.base import DeliveryMode


def _text_lesson(cfg):
    from delivery.modes.text_lesson import TextLessonMode
    return TextLessonMode(cfg)


def _audio_script(cfg):
    from delivery.modes.audio_script import AudioScriptMode
    return AudioScriptMode(cfg)


def _bubble_shooter(cfg):
    from delivery.modes.bubble_shooter import BubbleShooterMode
    return BubbleShooterMode(cfg)


def _match_word(cfg):
    from delivery.modes.match_word import MatchWordMode
    return MatchWordMode(cfg)


def _fill_blanks(cfg):
    from delivery.modes.fill_blanks import FillBlanksMode
    return FillBlanksMode(cfg)


def _sequence(cfg):
    from delivery.modes.sequence import SequenceMode
    return SequenceMode(cfg)


def _explain_back(cfg):
    from delivery.modes.explain_back import ExplainBackMode
    return ExplainBackMode(cfg)


def _history_chat(cfg):
    from delivery.modes.history_chat import HistoryChatMode
    return HistoryChatMode(cfg)


# Add a delivery mode / game = one line here + its module. The frontend switches
# on the DeliveryPayload; adding a game never touches the Python core (§5).
# (Spaced-repetition review is NOT a delivery mode — it's student/due-based, not
# topic-content-based; it lives behind /student/review + spaced_review.js.)
REGISTRY: dict[str, Callable[..., DeliveryMode]] = {
    "text_lesson": _text_lesson,
    "audio_script": _audio_script,
    "bubble_shooter": _bubble_shooter,
    "match_word": _match_word,
    "fill_blanks": _fill_blanks,
    "sequence": _sequence,
    "explain_back": _explain_back,
    "history_chat": _history_chat,
}


def build_delivery_mode(cfg: Config, mode: str | None = None) -> DeliveryMode:
    name = mode or cfg.delivery.default_mode
    if name not in REGISTRY:
        raise ValueError(
            f"Unknown delivery mode '{name}'. Registered: {', '.join(REGISTRY)}")
    return REGISTRY[name](cfg)


def list_modes() -> list[str]:
    """Delivery-mode keys for the picker (the delivery counterpart of the RAG
    catalog)."""
    return list(REGISTRY)
