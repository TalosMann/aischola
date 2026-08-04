"""sequence — order-the-steps game (Phase D-1). Uses LessonContent.sequence
(the ordered steps/events synthesis produced when the material is sequential).
The frontend shuffles and grades by the correct order; `order` is the key.
Cognitive level: sequence."""
from __future__ import annotations

from core.types import DeliveryPayload, GamePayload, LessonContent
from delivery.base import DeliveryMode


class SequenceMode(DeliveryMode):
    _name = "sequence"

    def __init__(self, cfg=None):
        pass

    @property
    def name(self) -> str:
        return self._name

    async def render(self, content: LessonContent) -> DeliveryPayload:
        # `order` = correct sequence; the client shuffles it for play and grades
        # the learner's ordering against it. Empty when the topic isn't ordered
        # (the frontend then shows the empty-state).
        return GamePayload(game="sequence",
                           data={"topic": content.topic,
                                 "order": list(content.sequence)})
