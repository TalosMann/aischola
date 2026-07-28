"""text_lesson — plain server-rendered text lesson (the CRUD/HTMX surface, §5)."""
from __future__ import annotations

from core.types import DeliveryPayload, LessonContent, TextLessonPayload
from delivery.base import DeliveryMode


class TextLessonMode(DeliveryMode):
    _name = "text_lesson"

    def __init__(self, cfg=None):
        pass

    @property
    def name(self) -> str:
        return self._name

    async def render(self, content: LessonContent) -> DeliveryPayload:
        return TextLessonPayload(body=content.script)
