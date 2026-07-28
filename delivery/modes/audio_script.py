"""audio_script — narration script (accessibility: the target for the
visual-impairment accommodation's force_modality='audio', §6.3). Produces the
script for TTS; actual audio rendering is a frontend/runtime concern."""
from __future__ import annotations

from core.types import AudioScriptPayload, DeliveryPayload, LessonContent
from delivery.base import DeliveryMode


class AudioScriptMode(DeliveryMode):
    _name = "audio_script"

    def __init__(self, cfg=None):
        pass

    @property
    def name(self) -> str:
        return self._name

    async def render(self, content: LessonContent) -> DeliveryPayload:
        return AudioScriptPayload(script=content.script)
