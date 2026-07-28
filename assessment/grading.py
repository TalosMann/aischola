"""Grading — pluggable per question type (Phase B).

GRADERS maps a question type to a grader. Adding a type = one grader + one
registry line (the same plug-in shape as RAG/pedagogy/delivery), so grading
logic can evolve on feedback without touching test authoring or the results
loop. MCQ is deterministic; short-answer uses an LLM judge (injected → testable
offline).
"""
from __future__ import annotations

from typing import Callable

from core.logging import get_logger

log = get_logger("schola.grading")

SHORT_ANSWER_PROMPT = """You are grading a student's short answer STRICTLY against the
EXPECTED answer. Award:
- "correct" if the student's answer means the same as the expected answer
  (wording may differ),
- "partial" if it captures part of it,
- "incorrect" otherwise.
Judge only against the EXPECTED answer; do not use outside knowledge.

QUESTION: {prompt}
EXPECTED: {expected}
STUDENT: {response}

Respond with ONLY one word on the first line (correct | partial | incorrect),
then a one-sentence feedback on the second line."""


def _norm(s: str) -> str:
    return " ".join((s or "").strip().lower().split())


def grade_mcq(question, response: str, llm=None) -> dict:
    """Deterministic exact-match (case/space-insensitive) against the answer."""
    correct = _norm(response) == _norm(question.answer)
    return {"awarded": 1.0 if correct else 0.0, "correct": correct,
            "feedback": "Correct." if correct
            else f"The correct answer is: {question.answer}"}


async def grade_short_answer(question, response: str, llm=None) -> dict:
    """LLM judge vs the expected answer. Falls back to exact-match if no LLM."""
    if not (response or "").strip():
        return {"awarded": 0.0, "correct": False, "feedback": "No answer given."}
    if llm is None:
        return grade_mcq(question, response)
    verdict_raw = await llm(SHORT_ANSWER_PROMPT.format(
        prompt=question.prompt, expected=question.answer, response=response))
    lines = [ln.strip() for ln in (verdict_raw or "").splitlines() if ln.strip()]
    verdict = (lines[0].lower() if lines else "incorrect")
    feedback = lines[1] if len(lines) > 1 else ""
    awarded = 1.0 if verdict.startswith("correct") else \
        0.5 if verdict.startswith("partial") else 0.0
    return {"awarded": awarded, "correct": awarded >= 1.0,
            "feedback": feedback or f"Expected: {question.answer}"}


GRADERS: dict[str, Callable] = {
    "mcq": grade_mcq,
    "short_answer": grade_short_answer,
}


async def grade_answer(question, response: str, *, llm=None) -> dict:
    grader = GRADERS.get(question.qtype)
    if grader is None:
        raise ValueError(f"No grader for question type '{question.qtype}'")
    result = grader(question, response, llm)
    if hasattr(result, "__await__"):        # async grader (short_answer)
        result = await result
    return result
