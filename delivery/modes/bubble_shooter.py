"""bubble_shooter — Q&A game: for each item the learner shoots the correct
answer bubble among distractors. Consumes LessonContent.qa_pairs; the JS bundle
(Phase 8) renders `data` and grades against `answer` via the DeliveryPayload
JSON contract only (§5 — it knows nothing about RAG/pedagogy)."""
from __future__ import annotations

from core.types import DeliveryPayload, GamePayload, LessonContent
from delivery.base import DeliveryMode


class BubbleShooterMode(DeliveryMode):
    _name = "bubble_shooter"

    def __init__(self, cfg=None):
        pass

    @property
    def name(self) -> str:
        return self._name

    async def render(self, content: LessonContent) -> DeliveryPayload:
        items = []
        for qa in content.qa_pairs:
            if not qa.answer:
                continue
            # Bubbles = correct answer + distractors, de-duped, order preserved
            # (the frontend shuffles). `answer` is the grading key.
            bubbles = list(dict.fromkeys([qa.answer, *qa.distractors]))
            items.append({"prompt": qa.question, "bubbles": bubbles,
                          "answer": qa.answer})
        return GamePayload(game="bubble_shooter",
                          data={"topic": content.topic, "items": items})
