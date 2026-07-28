"""match_word — match each term with its description. term = QAPair.answer,
description = QAPair.question. The frontend shuffles both columns and grades by
pairing index."""
from __future__ import annotations

from core.types import DeliveryPayload, GamePayload, LessonContent
from delivery.base import DeliveryMode


class MatchWordMode(DeliveryMode):
    _name = "match_word"

    def __init__(self, cfg=None):
        pass

    @property
    def name(self) -> str:
        return self._name

    async def render(self, content: LessonContent) -> DeliveryPayload:
        pairs = [{"term": qa.answer, "description": qa.question}
                 for qa in content.qa_pairs if qa.answer and qa.question]
        return GamePayload(game="match_word",
                          data={"topic": content.topic, "pairs": pairs})
