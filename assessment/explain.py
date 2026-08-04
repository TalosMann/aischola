"""Explain-back / Teach-the-AI grading (Phase D-1).

The student explains a concept in their own words; we grade the explanation
STRICTLY against a grounded reference (the corpus's answer for the topic), then
ask ONE probing follow-up (also grounded) and grade that. Cognitive level:
production — the top rung of the mastery ladder.

Grounding: the reference is the RAG router's institutional answer; if the corpus
can't ground the topic we don't fabricate a reference (caller returns 422). The
follow-up is generated only from that reference, so it can't wander off-corpus.
Reuses the verdict format of assessment.grading.grade_short_answer.
"""
from __future__ import annotations

from core.logging import get_logger
from core.types import inst_ns

log = get_logger("schola.explain")

GRADE_PROMPT = """You are grading a student's explanation of a concept STRICTLY against the
REFERENCE below. Judge only against the REFERENCE — never use outside knowledge.
Award:
- "correct" if the explanation captures the REFERENCE's key points accurately,
- "partial" if it captures some but misses or muddles key points,
- "incorrect" if it is wrong or off-topic.

CONCEPT: {topic}
REFERENCE:
{reference}
STUDENT EXPLANATION:
{answer}

Respond with ONLY one word on the first line (correct | partial | incorrect),
then one sentence of specific, encouraging feedback on the second line."""

FOLLOWUP_PROMPT = """You are a tutor. Based ONLY on the REFERENCE below, ask ONE short probing
follow-up question that checks whether the student truly understands the concept
(a "why" or "how", not a trivial recall). Use only facts in the REFERENCE.

CONCEPT: {topic}
REFERENCE:
{reference}

Return ONLY the question, one line, no preamble."""


async def grounded_reference(app_state, cfg, *, topic: str, institution_id: int,
                             strategy_key: str) -> str | None:
    """Fast grounded reference (top-k corpus chunks) to grade an explanation
    against — no verification pipeline. None when the corpus can't ground it."""
    context = await app_state.provider.get(strategy_key).retrieve_context(
        inst_ns(institution_id), topic, top_k=6)
    return context.strip() or None


def _verdict(raw: str) -> dict:
    lines = [ln.strip() for ln in (raw or "").splitlines() if ln.strip()]
    verdict = (lines[0].lower() if lines else "incorrect")
    feedback = lines[1] if len(lines) > 1 else ""
    awarded = 1.0 if verdict.startswith("correct") else \
        0.5 if verdict.startswith("partial") else 0.0
    return {"awarded": awarded, "correct": awarded >= 1.0,
            "feedback": feedback or "See the material and try to be more specific."}


async def grade_explanation(llm, *, topic: str, reference: str, answer: str) -> dict:
    if not (answer or "").strip():
        return {"awarded": 0.0, "correct": False,
                "feedback": "Give it a try — explain the idea in your own words."}
    raw = await llm(GRADE_PROMPT.format(topic=topic, reference=reference, answer=answer))
    return _verdict(raw)


async def followup_question(llm, *, topic: str, reference: str) -> str:
    raw = await llm(FOLLOWUP_PROMPT.format(topic=topic, reference=reference))
    line = next((ln.strip() for ln in (raw or "").splitlines() if ln.strip()), "")
    return line or f"Can you explain why {topic} matters?"
