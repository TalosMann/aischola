"""history_chat — Talk-to-history game (Phase H). The student converses with a
real person named in the corpus material (e.g. Churchill for a WW2 corpus); the
figure speaks in character but STRICTLY from the grounded source, and probes the
student with grounded check questions whose answers are graded server-side.

The payload carries only the character card — the source material and grading
stay server-side (the explain_back rule: the answer key never reaches the
client). The conversation itself runs through POST
/student/sessions/{sid}/steps/{step_id}/history-turn. Cognitive level:
application."""
from __future__ import annotations

from core.types import DeliveryPayload, GamePayload, LessonContent
from delivery.base import DeliveryMode


class HistoryChatMode(DeliveryMode):
    _name = "history_chat"

    def __init__(self, cfg=None):
        pass

    @property
    def name(self) -> str:
        return self._name

    async def render(self, content: LessonContent) -> DeliveryPayload:
        figure = (content.figures or [{}])[0]
        return GamePayload(game="history_chat",
                           data={"topic": content.topic, "figure": figure})
