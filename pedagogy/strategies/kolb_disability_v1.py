"""kolb_disability_v1 — the first concrete PedagogyStrategy (§6.3).

Rule-based and deterministic (no LLM): it rewrites a delivery-mode-agnostic
LessonContent for one student by (in strict priority order):
  1. declared disability accommodations  — highest; may OVERRIDE modality
  2. Kolb learning-style emphasis
  3. modality preference                  — lowest

The priority order is a product/accessibility decision, NOT something a
strategy may reorder (§6.3) — the conformance suite asserts every registered
pedagogy strategy honors it.

MODULARITY: the two mapping tables below are the extension points. Adding an
accommodation or a learning-style emphasis is a data edit here; adding a whole
new *approach* (e.g. an ML-driven strategy) is a new file + one registry line —
this class is never edited for that. Disability declarations are READ only,
never written/inferred here (§12).
"""
from __future__ import annotations

from core.types import LessonContent, StudentProfile
from pedagogy.base import PedagogyStrategy

# Kolb learning-style → framing emphasis. Extend by adding rows.
KOLB_EMPHASIS: dict[str, str] = {
    "diverging": ("Lead with concrete experience and multiple perspectives; "
                  "invite reflection before abstraction."),
    "assimilating": ("Lead with concepts and logical structure; organize the "
                     "material into a clear, coherent theory."),
    "converging": ("Lead with practical application and worked examples; focus "
                   "on how to use the material to solve problems."),
    "accommodating": ("Lead with hands-on, real-world scenarios; learn by doing "
                      "and experimenting."),
}

# Declared disability → accommodation rules. `force_modality` overrides the
# student's modality preference (accessibility is non-negotiable). Extend by
# adding rows; keys are matched case-insensitively.
ACCOMMODATIONS: dict[str, dict] = {
    "dyslexia": {"plain_language": True,
                 "note": "Use short sentences, clear structure, minimal dense text."},
    "adhd": {"chunked": True,
             "note": "Break content into short focused chunks with frequent summaries."},
    "visual_impairment": {"force_modality": "audio",
                          "note": "Provide audio-narrated content and describe visuals."},
    "hearing_impairment": {"force_modality": "text",
                           "note": "Provide text/captioned content; avoid audio-only."},
}

DEFAULT_MODALITY = "text"


class KolbDisabilityV1(PedagogyStrategy):
    _name = "kolb_disability_v1"

    def __init__(self, cfg=None):
        # cfg accepted for a uniform factory signature; this strategy is
        # config-free (pure rules).
        pass

    @property
    def name(self) -> str:
        return self._name

    def adapt(self, student_profile: StudentProfile,
              content: LessonContent) -> LessonContent:
        meta = dict(content.meta)
        notes: list[str] = []

        # 3rd priority: modality preference (may be overridden below).
        modality = (student_profile.modality_preference
                    or meta.get("modality") or DEFAULT_MODALITY)

        # 2nd priority: Kolb learning-style emphasis.
        emphasis = KOLB_EMPHASIS.get((student_profile.kolb_position or "").lower())
        if emphasis:
            meta["kolb_emphasis"] = emphasis
            notes.append(emphasis)

        # 1st priority: declared disability accommodations (READ only, §12).
        applied: list[str] = []
        for declared in student_profile.declared_disabilities:
            acc = ACCOMMODATIONS.get(str(declared).lower())
            if not acc:
                continue
            applied.append(str(declared).lower())
            if acc.get("force_modality"):
                modality = acc["force_modality"]        # disability > modality pref
            if acc.get("plain_language"):
                meta["plain_language"] = True
            if acc.get("chunked"):
                meta["chunked"] = True
            notes.append(acc["note"])

        meta["modality"] = modality
        meta["accommodations"] = applied
        meta["pedagogy"] = self.name

        framing = " ".join(notes)
        script = (f"[Adapted for this learner] {framing}\n\n{content.script}"
                  if framing else content.script)

        # Return a NEW LessonContent — never mutate the input (a shared object
        # in the lesson pipeline). Pass through content fields (qa_pairs,
        # sequence) unchanged; this strategy adapts framing, not the items.
        return LessonContent(topic=content.topic, script=script,
                             qa_pairs=content.qa_pairs, sequence=content.sequence,
                             sources=content.sources,
                             difficulty=content.difficulty, meta=meta)
