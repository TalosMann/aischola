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

# Depth/vocabulary the explanation is pitched at (from the student's profile).
LEVEL_AUDIENCE = {
    "kindergarten": "a 5-year-old: very simple words, very short sentences, concrete everyday examples",
    "elementary": "an 8-10 year-old: simple language and familiar examples, gentle pacing",
    "middle_school": "a 12-13 year-old: clear language with key terms briefly explained",
    "high_school": "a high-school student (15-17): clear and reasonably detailed, standard terminology",
    "college": "a college student: precise and detailed, comfortable with field-specific terminology",
}


def audience_for(level: str) -> str:
    return LEVEL_AUDIENCE.get(level or "high_school", LEVEL_AUDIENCE["high_school"])


SYNTHESIS_PROMPT = """You are a teacher creating a short lesson STRICTLY from the SOURCE below.
Use ONLY facts stated in the SOURCE — never add outside knowledge. If the SOURCE
is thin, produce a shorter lesson rather than inventing content.

Pitch the explanation for {audience}. Explain to a genuinely useful degree of
detail for that level — do NOT reduce it to one-liners; give enough to actually
understand the idea.

TOPIC: {topic}

SOURCE:
{source}

Return ONLY JSON in exactly this form:
{{
  "script": "<a clear explanation as 3-5 ordered sections from basic to more detailed, EACH a short paragraph of 2-4 sentences at the target level, SEPARATED BY A BLANK LINE, grounded in the SOURCE>",
  "qa_pairs": [
    {{"question": "<a question answerable from the SOURCE>",
      "answer": "<concise correct answer, ideally a term or short phrase>",
      "distractors": ["<plausible wrong option>", "<another>"]}}
  ],
  "sequence": ["<step or event 1>", "<step 2>", "..."],
  "figures": [{{"name": "<a real PERSON explicitly named in the SOURCE>",
               "role": "<their role in this material, one short phrase>",
               "avatar": "<one fitting emoji>"}}]
}}
Produce 3-6 qa_pairs when the SOURCE supports it; fewer if it does not.
Fill "sequence" ONLY if the SOURCE describes a genuine order (steps of a
process, chronological events); list the items IN their correct order, 3-7
items. If there is no natural order, return "sequence": [].
Fill "figures" ONLY with real historical people the SOURCE names explicitly
(up to 3, most central first) — never organizations, places, or people you
know of but the SOURCE does not name. If none, return "figures": []."""

# Weak models sometimes emit almost-valid JSON (stray braces, trailing commas).
# On a parse failure we re-ask once with this firmer instruction appended.
STRICT_SUFFIX = ("\n\nIMPORTANT: Return ONLY the JSON object and nothing else. "
                 "Ensure it is strictly valid JSON — every object and array "
                 "properly closed, no stray braces, no trailing commas, no text "
                 "before or after.")


def query_hash(text: str) -> str:
    return hashlib.md5(text.strip().lower().encode()).hexdigest()


FOCUS_PROMPT = """A student just struggled with these points about {topic}:
{missed}

Re-explain ONLY those points, clearly and simply, using ONLY the SOURCE below —
never add outside facts. 2-4 short sentences, encouraging in tone.

SOURCE:
{source}

Return plain text (no JSON, no headings)."""


async def synthesize_focus(llm, topic: str, source: str, missed: list[str]) -> str:
    """A short, grounded re-explanation targeting exactly what a student got
    wrong (Phase D-2 focused re-explanation). Empty when there's nothing to
    focus on or no source to ground it in."""
    missed = [m for m in (missed or []) if m]
    if not missed or not (source or "").strip():
        return ""
    raw = await llm(FOCUS_PROMPT.format(
        topic=topic, missed="\n".join(f"- {m}" for m in missed),
        source=source[:8000]))
    return (raw or "").strip()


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


def clean_figures(raw) -> list[dict]:
    """Validate an LLM figures list down to [{"name","role","avatar"}], ≤3.
    Anything malformed is dropped rather than guessed at."""
    out = []
    for f in (raw or [])[:3]:
        if not isinstance(f, dict):
            continue
        name = str(f.get("name") or "").strip()
        if not name:
            continue
        out.append({"name": name[:120], "role": str(f.get("role") or "").strip()[:160],
                    "avatar": str(f.get("avatar") or "🏛️").strip()[:8] or "🏛️"})
    return out


FIGURES_PROMPT = """List the real historical PEOPLE explicitly named in the SOURCE below (about
"{topic}"), up to 3, most central first. ONLY people the SOURCE names — never
organizations, places, or people you know of but the SOURCE does not mention.

SOURCE:
{source}

Return ONLY JSON: {{"figures": [{{"name": "...", "role": "<their role in this
material, one short phrase>", "avatar": "<one fitting emoji>"}}]}}
If no real person is named, return {{"figures": []}}."""


async def extract_figures(llm, topic: str, source: str) -> list[dict] | None:
    """Backfill path for pre-Phase-H cached content (fresh synthesis extracts
    figures inline). [] = extracted, none found (persisted — stops re-asking);
    None = the call failed (left unpersisted so a later session retries)."""
    if not (source or "").strip():
        return []
    try:
        raw = await llm(FIGURES_PROMPT.format(topic=topic, source=source[:8000]))
    except Exception as e:
        log.warning("figures.extract_failed", topic=topic,
                    error=f"{type(e).__name__}: {e}")
        return None
    parsed = _parse(raw)
    if parsed is None:
        log.info("figures.unparseable", topic=topic)
        return []                      # persistent parse trouble → settle on none
    return clean_figures(parsed.get("figures"))


class ContentSynthesizer:
    def __init__(self, llm_getter: Callable[[], Callable]):
        # llm_getter is zero-arg so the (possibly heavy) LLM builds lazily and
        # is shared with the RAG provider.
        self._llm_getter = llm_getter
        self._cache: dict = {}

    async def synthesize(self, topic: str, query_result: QueryResult, *,
                         difficulty: str = "intermediate",
                         level: str = "high_school",
                         cache_key: tuple | None = None) -> LessonContent:
        if cache_key is not None and cache_key in self._cache:
            return self._cache[cache_key]
        content = await self._synthesize(topic, query_result, difficulty, level)
        if cache_key is not None:
            self._cache[cache_key] = content
        return content

    async def _synthesize(self, topic, query_result, difficulty, level) -> LessonContent:
        source = (query_result.answer or "").strip()
        if not source:
            # Nothing grounded to synthesize from → empty lesson (safe).
            return LessonContent(topic=topic, script="", qa_pairs=[],
                                 sources=query_result.sources, difficulty=difficulty)
        llm = self._llm_getter()
        prompt = SYNTHESIS_PROMPT.format(topic=topic, source=source,
                                         audience=audience_for(level))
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
        sequence = [str(s).strip() for s in (parsed.get("sequence") or [])
                    if str(s).strip()]
        return LessonContent(topic=topic, script=parsed.get("script") or source,
                             qa_pairs=qa, sequence=sequence,
                             figures=clean_figures(parsed.get("figures")),
                             sources=query_result.sources, difficulty=difficulty)
