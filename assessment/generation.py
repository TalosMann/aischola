"""Personalized test generation (Phase B).

Generates a test STRICTLY from the corpus (grounded), personalized to the
student: difficulty is derived from their recent assessment history (in the
profile's interaction_history), so tests get harder/easier as the student
performs. Topic focus from weak areas is a future refinement (noted).

Grounding: the topic is routed through the RAG router first; questions are
generated from that grounded answer, so a generated test can't ask about
material outside the corpus. If the corpus can't ground the topic, generation
returns no questions (caller surfaces that) rather than inventing content.
"""
from __future__ import annotations

import json
import re

from core.logging import get_logger
from core.types import inst_ns
from rag.router import RAGRouter

log = get_logger("schola.assessment.gen")

GEN_PROMPT = """Create {n} exam questions STRICTLY from the SOURCE below, at {difficulty}
difficulty. Use ONLY facts in the SOURCE — never outside knowledge. {types}

TOPIC: {topic}

SOURCE:
{source}

Return ONLY valid JSON:
{{"questions": [
  {{"qtype": "mcq", "prompt": "...", "answer": "...", "options": ["...","...","...","..."]}},
  {{"qtype": "short_answer", "prompt": "...", "answer": "..."}}
]}}"""

STRICT = ("\n\nIMPORTANT: return ONLY the JSON object, strictly valid — properly "
          "closed braces/brackets, no trailing commas, no text before or after.")

_TYPE_CLAUSES = {
    "mcq": 'multiple-choice ("mcq", with 4 options, one exactly matching the answer)',
    "short_answer": 'short-answer ("short_answer")',
}


def _types_clause(qtypes: tuple[str, ...]) -> str:
    parts = [_TYPE_CLAUSES[k] for k in ("mcq", "short_answer") if k in qtypes]
    if len(parts) == 1:
        return "Use only " + parts[0] + "."
    return "Mix " + " and ".join(parts) + "."


def difficulty_for(interaction_history: dict) -> str:
    """Personalization signal: mean of the last few assessment ratios."""
    hist = (interaction_history or {}).get("assessments", [])
    ratios = [a["score"] / a["max_score"] for a in hist[-3:]
              if a.get("max_score")]
    if not ratios:
        return "intermediate"
    avg = sum(ratios) / len(ratios)
    return "hard" if avg >= 0.8 else "easy" if avg <= 0.4 else "intermediate"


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


def _clean(questions_raw: list, allowed: tuple[str, ...] = ("mcq", "short_answer")) -> list[dict]:
    out = []
    for q in questions_raw or []:
        qtype = q.get("qtype")
        prompt = (q.get("prompt") or "").strip()
        answer = (q.get("answer") or "").strip()
        if qtype not in allowed or not prompt or not answer:
            continue
        options = [str(o) for o in (q.get("options") or [])] if qtype == "mcq" else []
        if qtype == "mcq":
            if answer not in options:            # ensure the answer is selectable
                options = [answer, *options][:4] if options else [answer]
            options = list(dict.fromkeys(options))   # de-dupe
        out.append({"qtype": qtype, "prompt": prompt, "answer": answer,
                    "options": options})
    return out


async def generate_questions(app_state, cfg, *, topic: str, institution_id: int,
                             difficulty: str, num_questions: int,
                             strategy_key: str,
                             qtypes: tuple[str, ...] = ("mcq", "short_answer")
                             ) -> list[dict]:
    provider = app_state.provider
    router = RAGRouter(provider.get(strategy_key),
                       global_strategy=provider.get("no_rag"),
                       min_sources=cfg.rag.min_sources)
    routed = await router.query_classroom(topic, inst_ns(institution_id),
                                           top_k=cfg.rag.top_k)
    # Generate ONLY from an institutionally-grounded answer — never from the
    # base-LLM fallback (a test must be about the corpus).
    if routed.out_of_scope or not routed.result.ok or not routed.result.answer.strip():
        log.info("assessment.gen_no_grounding", topic=topic)
        return []
    llm = provider.llm()
    prompt = GEN_PROMPT.format(n=num_questions, difficulty=difficulty, topic=topic,
                               source=routed.result.answer, types=_types_clause(qtypes))
    parsed = _parse(await llm(prompt)) or _parse(await llm(prompt + STRICT))
    if parsed is None:
        log.warning("assessment.gen_unparseable", topic=topic)
        return []
    return _clean(parsed.get("questions", []), qtypes)[:num_questions]
