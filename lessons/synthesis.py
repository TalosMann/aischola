"""Content synthesis (§10 Phase 7): turn a grounded RAG answer into a
delivery-mode-agnostic LessonContent (an explanatory script + Q&A items) via
the LLM, grounded STRICTLY in the retrieved answer so synthesis can't
re-introduce hallucination downstream of the RAG gate.

Cached per (query_hash, rag_strategy) — the expensive LLM step. Cache is
in-memory for v1 (ADR 0003); the key intentionally excludes student_id because
synthesis is student-agnostic (pedagogy adaptation, which IS per-student, is a
cheap deterministic step downstream).
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Callable

from core.logging import get_logger
from core.types import LessonContent, QAPair, QueryResult

log = get_logger("schola.synthesis")

SYNTHESIS_PROMPT = """You are a teacher creating a short lesson STRICTLY from the SOURCE below.
Use ONLY facts stated in the SOURCE — never add outside knowledge. If the SOURCE
is thin, produce a shorter lesson rather than inventing content.

TOPIC: {topic}

SOURCE:
{source}

Return ONLY JSON in exactly this form:
{{
  "script": "<a clear 1-3 paragraph explanation of the topic, grounded in the SOURCE>",
  "qa_pairs": [
    {{"question": "<a question answerable from the SOURCE>",
      "answer": "<concise correct answer, ideally a term or short phrase>",
      "distractors": ["<plausible wrong option>", "<another>"]}}
  ]
}}
Produce 3-6 qa_pairs when the SOURCE supports it; fewer if it does not."""

# Weak models sometimes emit almost-valid JSON (stray braces, trailing commas).
# On a parse failure we re-ask once with this firmer instruction appended.
STRICT_SUFFIX = ("\n\nIMPORTANT: Return ONLY the JSON object and nothing else. "
                 "Ensure it is strictly valid JSON — every object and array "
                 "properly closed, no stray braces, no trailing commas, no text "
                 "before or after.")


def query_hash(text: str) -> str:
    return hashlib.md5(text.strip().lower().encode()).hexdigest()


def _parse(raw: str) -> dict | None:
    if not raw:
        return None
    m = re.search(r"\{.*\}", raw.replace("```json", "").replace("```", ""), re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


class ContentSynthesizer:
    def __init__(self, llm_getter: Callable[[], Callable]):
        # llm_getter is zero-arg so the (possibly heavy) LLM builds lazily and
        # is shared with the RAG provider.
        self._llm_getter = llm_getter
        self._cache: dict = {}

    async def synthesize(self, topic: str, query_result: QueryResult, *,
                         difficulty: str = "intermediate",
                         cache_key: tuple | None = None) -> LessonContent:
        if cache_key is not None and cache_key in self._cache:
            return self._cache[cache_key]
        content = await self._synthesize(topic, query_result, difficulty)
        if cache_key is not None:
            self._cache[cache_key] = content
        return content

    async def _synthesize(self, topic, query_result, difficulty) -> LessonContent:
        source = (query_result.answer or "").strip()
        if not source:
            # Nothing grounded to synthesize from → empty lesson (safe).
            return LessonContent(topic=topic, script="", qa_pairs=[],
                                 sources=query_result.sources, difficulty=difficulty)
        llm = self._llm_getter()
        prompt = SYNTHESIS_PROMPT.format(topic=topic, source=source)
        raw = await llm(prompt)
        parsed = _parse(raw)
        if parsed is None:
            # Weak-model JSON flakiness — re-ask once, firmly, before degrading.
            log.info("synthesis.reparse_retry", topic=topic)
            parsed = _parse(await llm(prompt + STRICT_SUFFIX))
        if parsed is None:
            log.warning("synthesis.unparseable_llm_output", topic=topic)
            # Graceful degrade: the grounded answer is the lesson, no Q&A.
            return LessonContent(topic=topic, script=source, qa_pairs=[],
                                 sources=query_result.sources, difficulty=difficulty)
        qa = [QAPair(question=q.get("question", ""), answer=q.get("answer", ""),
                     distractors=list(q.get("distractors") or []))
              for q in (parsed.get("qa_pairs") or [])
              if q.get("question") and q.get("answer")]
        return LessonContent(topic=topic, script=parsed.get("script") or source,
                             qa_pairs=qa, sources=query_result.sources,
                             difficulty=difficulty)
