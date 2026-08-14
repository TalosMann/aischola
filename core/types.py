"""Core datatypes shared across Schola AI.

Retrieval types (Document → RouterResult) are ported verbatim from
hyperscholar/core/types.py — they are the contract the ported RAG backends
already satisfy (§4: zero interface changes). Lesson/delivery/pedagogy types
(LessonContent → StudentProfile) are new, per §6.2/§6.3.

Deliberately small, dependency-free dataclasses so every module can import
them without pulling in heavy deps.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Optional, Union

# ─── Tenancy (§4) ─────────────────────────────────────────────────────────────
# A tenant namespace partitions every content/structure row.
#   global            → curated baseline
#   inst_{id}         → institutional
#   personal_{uid}    → personal
TenantNS = str

GLOBAL_NS: TenantNS = "global"


def inst_ns(institution_id: str | int) -> TenantNS:
    return f"inst_{institution_id}"


def personal_ns(user_id: str | int) -> TenantNS:
    return f"personal_{user_id}"


# ─── Documents / corpus ──────────────────────────────────────────────────────
CorpusCategory = Literal["exam", "research_paper", "textbook", "general"]


@dataclass
class Document:
    content: str
    title: str = ""
    category: CorpusCategory = "general"
    meta: dict = field(default_factory=dict)


# ─── Retrieval results ───────────────────────────────────────────────────────
@dataclass
class SourceRef:
    """Traceability: where an answer came from."""
    chunk_id: str
    doc_id: str = ""
    score: float = 0.0
    excerpt: str = ""


@dataclass
class QueryResult:
    answer: str
    sources: list[SourceRef] = field(default_factory=list)
    backend: str = ""
    namespace: TenantNS = ""
    mode: str = ""
    ok: bool = True              # False → backend judged it had no grounded answer
    raw: Any = None


@dataclass
class IndexResult:
    namespace: TenantNS
    documents: int
    chunks: int
    backend: str
    detail: dict = field(default_factory=dict)


# ─── Concept graph (Poincaré sphere feed) ────────────────────────────────────
@dataclass
class ConceptNode:
    id: str
    label: str
    summary: str = ""
    level: int = 0               # 0 = center; +n broader; -n more specific
    is_center: bool = False


@dataclass
class ConceptEdge:
    source: str
    target: str
    label: str = ""


@dataclass
class ConceptGraph:
    center: str
    nodes: list[ConceptNode] = field(default_factory=list)
    edges: list[ConceptEdge] = field(default_factory=list)


# ─── Router output ───────────────────────────────────────────────────────────
RouterSource = Literal["institutional", "global", "personal", "blended"]


@dataclass
class RouterResult:
    result: QueryResult
    source: RouterSource
    out_of_scope: bool = False
    # UI renders when out_of_scope:
    # "This is outside your institution's database — please verify."
    disclaimer: Optional[str] = None


# ─── Lesson content (§6.2 — delivery-mode-agnostic) ──────────────────────────
@dataclass
class QAPair:
    question: str
    answer: str
    distractors: list[str] = field(default_factory=list)


@dataclass
class LessonContent:
    topic: str
    script: str
    qa_pairs: list[QAPair] = field(default_factory=list)
    # Ordered steps/events when the material is procedural/sequential (feeds the
    # Sequence/Timeline game). Empty when the topic isn't naturally ordered.
    sequence: list[str] = field(default_factory=list)
    # Real people explicitly named in the SOURCE (feeds the historical-figure
    # chat game): [{"name", "role", "avatar"}]. Empty when none are named.
    figures: list[dict] = field(default_factory=list)
    sources: list[SourceRef] = field(default_factory=list)
    difficulty: str = "intermediate"
    meta: dict = field(default_factory=dict)


# ─── Delivery payloads (§6.2 — tagged union the frontend switches on) ────────
@dataclass
class TextLessonPayload:
    body: str
    kind: Literal["text_lesson"] = "text_lesson"


@dataclass
class AudioScriptPayload:
    script: str
    kind: Literal["audio_script"] = "audio_script"


@dataclass
class QuizPayload:
    questions: list[QAPair]
    kind: Literal["quiz"] = "quiz"


@dataclass
class GamePayload:
    game: str                    # registry key of the JS bundle to load
    data: dict = field(default_factory=dict)
    kind: Literal["game"] = "game"


DeliveryPayload = Union[TextLessonPayload, AudioScriptPayload, QuizPayload, GamePayload]


# ─── Student profile (§6.3) ──────────────────────────────────────────────────
@dataclass
class StudentProfile:
    user_id: str
    kolb_position: str = ""
    # Declared only — teacher- or student-written, NEVER inferred (§12).
    declared_disabilities: list[str] = field(default_factory=list)
    modality_preference: str = ""
    education_level: str = "high_school"
    interaction_history: dict = field(default_factory=dict)
