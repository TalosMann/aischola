"""explain_back — Teach-the-AI game (Phase D-1). The student explains the topic
in their own words; grading happens server-side against a grounded reference
(POST /student/explain/grade), followed by one grounded follow-up probe. The
answer key is NEVER sent to the client. Cognitive level: production."""
from __future__ import annotations

from core.types import DeliveryPayload, GamePayload, LessonContent
from delivery.base import DeliveryMode


class ExplainBackMode(DeliveryMode):
    _name = "explain_back"

    def __init__(self, cfg=None):
        pass

    @property
    def name(self) -> str:
        return self._name

    async def render(self, content: LessonContent) -> DeliveryPayload:
        # Only the concept prompt goes to the client; grading is server-side.
        return GamePayload(game="explain_back",
                           data={"topic": content.topic, "concept": content.topic})
