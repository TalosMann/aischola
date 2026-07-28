"""fill_blanks — cloze game. If the answer occurs in the question text, blank it
there (a real cloze sentence); otherwise present the question as a prompt with a
trailing blank. Deterministic — no LLM."""
from __future__ import annotations

from core.types import DeliveryPayload, GamePayload, LessonContent, QAPair
from delivery.base import DeliveryMode

BLANK = "_____"


class FillBlanksMode(DeliveryMode):
    _name = "fill_blanks"

    def __init__(self, cfg=None):
        pass

    @property
    def name(self) -> str:
        return self._name

    def _cloze(self, qa: QAPair) -> tuple[str, str]:
        answer = (qa.answer or "").strip()
        question = qa.question or ""
        if answer and answer.lower() in question.lower():
            i = question.lower().find(answer.lower())
            return question[:i] + BLANK + question[i + len(answer):], answer
        return (f"{question} {BLANK}".strip(), answer)

    async def render(self, content: LessonContent) -> DeliveryPayload:
        items = []
        for qa in content.qa_pairs:
            if not qa.answer:
                continue
            sentence, answer = self._cloze(qa)
            items.append({"sentence": sentence, "answer": answer})
        return GamePayload(game="fill_blanks",
                          data={"topic": content.topic, "items": items})
