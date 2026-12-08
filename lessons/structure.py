"""Corpus lesson structure (Phase C-1): turn an uploaded corpus into a tree of
topics for the Poincaré ball. Generated when a corpus finishes indexing.

Grounded in the actual uploaded text (not world knowledge). Ordering: if the
material is sequential / has a table of contents, topics follow that order;
otherwise they're organized thematically. Two levels deep.
"""
from __future__ import annotations

import json
import re

from sqlalchemy import delete
from sqlalchemy.orm import Session

from core.logging import get_logger
from db.models import CorpusTopic

log = get_logger("schola.structure")

MAX_MATERIAL_CHARS = 40000

STRUCTURE_PROMPT = """You are organizing course material into a learning structure for students.
Analyze the MATERIAL and produce a tree of topics.

Rules:
- If the material is sequential or has a table of contents, order the topics
  CHRONOLOGICALLY, as they appear. Otherwise organize them THEMATICALLY.
- At most two levels deep. Aim for 4-10 top-level topics; each may have a few
  subtopics.
- Each topic has a short title (2-5 words) and a one-sentence summary grounded
  in the material. Use ONLY the material — do not invent topics not present.

MATERIAL:
{material}

Return ONLY valid JSON:
{{"topics": [
  {{"title": "...", "summary": "...", "children": [
    {{"title": "...", "summary": "..."}}
  ]}}
]}}"""

STRICT = ("\n\nIMPORTANT: return ONLY the JSON object, strictly valid — properly "
          "closed braces/brackets, no trailing commas, no text before or after.")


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


def _clean(topics_raw: list) -> list[dict]:
    out = []
    for t in topics_raw or []:
        title = (t.get("title") or "").strip()
        if not title:
            continue
        children = []
        for c in (t.get("children") or []):
            ct = (c.get("title") or "").strip()
            if ct:
                children.append({"title": ct[:255],
                                 "summary": (c.get("summary") or "").strip()})
        out.append({"title": title[:255], "summary": (t.get("summary") or "").strip(),
                    "children": children[:8]})
    return out[:12]


async def generate_topics(llm, documents, max_chars: int = MAX_MATERIAL_CHARS) -> list[dict]:
    """Builds the MATERIAL the LLM sees from a PROPORTIONAL slice of every
    document, not a greedy concatenate-until-cutoff. A straight concat would
    silently drop every document past whichever ones fill the budget first —
    for a real multi-file course corpus, `load_corpus`'s alphabetical file
    order rarely matches lecture/week order (e.g. "L10_..." sorts before
    "Lecture1_..."), so a greedy cutoff could build the whole topic map from
    the wrong end of the course and never see the rest. Each document still
    keeps its own self-identifying header (every real slide deck here opens
    with its own "Week N: ..." title), so the LLM can still reorder
    chronologically per the prompt even when fed out of file order."""
    if not documents:
        return []
    # per_doc's floor deliberately can push the total over max_chars when
    # there are many documents — a final blanket `[:max_chars]` truncation
    # would undo that floor and silently re-introduce the dropped-document
    # bug for exactly the many-small-documents case the floor exists for. A
    # soft budget that guarantees coverage beats a hard one that doesn't.
    per_doc = max(max_chars // len(documents), 400)
    material = "\n\n".join((d.content or "")[:per_doc] for d in documents).strip()
    if not material:
        return []
    prompt = STRUCTURE_PROMPT.format(material=material)
    parsed = _parse(await llm(prompt)) or _parse(await llm(prompt + STRICT))
    if parsed is None:
        log.warning("structure.unparseable")
        return []
    return _clean(parsed.get("topics", []))


def persist_topics(db: Session, corpus_id: int, topics: list[dict]) -> int:
    """Replace the corpus's topic tree. Returns the number of nodes written.

    Refuses to touch the DB when `topics` is empty: an empty result is always
    a generation failure (unparseable/empty LLM output), never a legitimate
    "this corpus truly has zero topics" — a corpus with real uploaded content
    should never land there. Without this guard, a transient failure on a
    RE-build would silently wipe an already-good tree via the unconditional
    delete below. Callers that want a loud failure instead of a quiet no-op
    (e.g. a teacher-triggered rebuild) should check `generate_topics`'s result
    themselves before calling this."""
    if not topics:
        return 0
    db.execute(delete(CorpusTopic).where(CorpusTopic.corpus_id == corpus_id))
    n = 0
    for i, t in enumerate(topics):
        parent = CorpusTopic(corpus_id=corpus_id, parent_id=None, position=i,
                             title=t["title"], summary=t["summary"])
        db.add(parent)
        db.flush()
        n += 1
        for j, c in enumerate(t.get("children", [])):
            db.add(CorpusTopic(corpus_id=corpus_id, parent_id=parent.id,
                              position=j, title=c["title"], summary=c["summary"]))
            n += 1
    db.flush()
    return n
