"""DeliveryMode — transforms adapted lesson content into a presentation (§6.2).

Must not know anything about RAG strategies or pedagogy rules — it receives
fully-adapted content and renders it.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from core.types import DeliveryPayload, LessonContent


class DeliveryMode(ABC):

    @property
    @abstractmethod
    def name(self) -> str:
        """Stable identifier, e.g. 'text_lesson'."""

    @abstractmethod
    async def render(self, content: LessonContent) -> DeliveryPayload:
        """LessonContent is delivery-mode-agnostic. DeliveryPayload is a
        tagged union the frontend switches on to pick a renderer."""
