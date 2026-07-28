"""PedagogyStrategy — adapts content to one student (§6.3).

Disability accommodations always take priority over learning-style routing
over modality preference — this ordering is a product decision (accessibility
is non-negotiable), not left to individual strategy implementations to reorder.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from core.types import LessonContent, StudentProfile


class PedagogyStrategy(ABC):

    @property
    @abstractmethod
    def name(self) -> str:
        """Stable identifier, e.g. 'kolb_disability_v1'."""

    @abstractmethod
    def adapt(self, student_profile: StudentProfile, content: LessonContent) -> LessonContent:
        """Return adapted content. Priority order: declared disabilities >
        kolb_position > modality_preference."""
