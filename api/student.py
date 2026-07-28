"""Student endpoints — classroom query (§10 Phase 4).

query_classroom routes through the RAGRouter: institutional namespace first,
global fallback flagged out_of_scope (§4). The strategy is chosen at request
time from the runtime picker (defaulting to config); the router only ever sees
the structural `ok` signal (§12). Every query is recorded in `queries` (§7).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.deps import get_config, get_db, require_role
from core.config import Config
from core.logging import get_logger
from sqlalchemy import select

from assessment.diagnostic import build_diagnostic, record_mastery
from core.types import SourceRef, inst_ns
from db.models import Corpus, CorpusTopic, Query, StudentProfile, User
from delivery.factory import REGISTRY as DELIVERY_REGISTRY
from lessons.service import build_lesson
from rag.factory import REGISTRY
from rag.router import RAGRouter

router = APIRouter(prefix="/student", tags=["student"])
log = get_logger("schola.student")


class QueryRequest(BaseModel):
    text: str = Field(min_length=1)
    strategy: str | None = None   # picker selection; None → config default


class SourceRow(BaseModel):
    chunk_id: str
    doc_id: str
    score: float
    excerpt: str


class QueryResponse(BaseModel):
    answer: str
    ok: bool
    out_of_scope: bool
    source: str                    # institutional | global
    disclaimer: str | None
    strategy: str
    sources: list[SourceRow]


def _rows(sources: list[SourceRef]) -> list[SourceRow]:
    return [SourceRow(chunk_id=s.chunk_id, doc_id=s.doc_id, score=s.score,
                      excerpt=s.excerpt) for s in sources]


@router.post("/query", response_model=QueryResponse)
async def query_classroom(
    body: QueryRequest, request: Request,
    db: Session = Depends(get_db), cfg: Config = Depends(get_config),
    user: User = Depends(require_role("student", "teacher", "institution_admin")),
):
    if user.institution_id is None:
        raise HTTPException(status_code=400, detail="User has no institution")
    key = body.strategy or cfg.rag.strategy
    if key not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{key}'")

    namespace = inst_ns(user.institution_id)
    provider = request.app.state.provider
    # Institutional tier = selected grounded strategy; global fallback tier =
    # base LLM (no_rag). The fallback answer is always flagged out_of_scope.
    strategy = provider.get(key)
    global_strategy = provider.get("no_rag")
    result = await RAGRouter(strategy, global_strategy=global_strategy,
                             min_sources=cfg.rag.min_sources) \
        .query_classroom(body.text, namespace, top_k=cfg.rag.top_k)

    # Record the query (§7). out_of_scope captures the fallback-to-global case.
    db.add(Query(user_id=user.id, namespace=namespace, text=body.text,
                 rag_strategy=key, out_of_scope=result.out_of_scope))
    log.info("student.query", user_id=user.id, namespace=namespace, strategy=key,
             source=result.source, out_of_scope=result.out_of_scope,
             ok=result.result.ok)

    return QueryResponse(
        answer=result.result.answer, ok=result.result.ok,
        out_of_scope=result.out_of_scope, source=result.source,
        disclaimer=result.disclaimer, strategy=key,
        sources=_rows(result.result.sources))


class LessonRequest(BaseModel):
    text: str = Field(min_length=1)             # topic / question for the lesson
    mode: str | None = None                     # delivery mode / game; None → profile/default
    strategy: str | None = None                 # RAG pipeline; None → config default


class LessonResponse(BaseModel):
    topic: str
    mode: str
    strategy: str
    source: str
    out_of_scope: bool
    disclaimer: str | None
    grounded_ok: bool
    payload: dict                               # DeliveryPayload (tagged by `kind`)


@router.post("/lesson", response_model=LessonResponse)
async def request_lesson(
    body: LessonRequest, request: Request,
    db: Session = Depends(get_db), cfg: Config = Depends(get_config),
    user: User = Depends(require_role("student", "teacher", "institution_admin")),
):
    if user.institution_id is None:
        raise HTTPException(status_code=400, detail="User has no institution")
    if body.strategy and body.strategy not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{body.strategy}'")
    if body.mode and body.mode not in DELIVERY_REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown delivery mode '{body.mode}'")
    result = await build_lesson(request.app.state, cfg, db, user=user,
                                text=body.text, mode=body.mode,
                                strategy_key=body.strategy)
    return LessonResponse(**result)


class StructureNode(BaseModel):
    id: str
    parent: str | None
    title: str
    summary: str
    kind: str                     # "corpus" | "topic"


@router.get("/structure", response_model=dict)
def corpus_structure(db: Session = Depends(get_db),
                     user: User = Depends(require_role("student", "teacher",
                                                       "institution_admin"))):
    """The lesson structure across the institution's ready corpuses — nodes with
    parent links, for the Poincaré ball. Corpus nodes group their topic trees;
    topic nodes carry the title a click turns into a lesson."""
    corpuses = db.scalars(
        select(Corpus).where(Corpus.institution_id == user.institution_id)
        .where(Corpus.status == "ready").order_by(Corpus.created_at)).all()
    nodes: list[dict] = []
    for c in corpuses:
        nodes.append({"id": f"c{c.id}", "parent": None, "title": c.name,
                      "summary": "", "kind": "corpus"})
        topics = db.scalars(select(CorpusTopic)
                            .where(CorpusTopic.corpus_id == c.id)
                            .order_by(CorpusTopic.parent_id.nullsfirst(),
                                      CorpusTopic.position)).all()
        for t in topics:
            parent = f"t{t.parent_id}" if t.parent_id else f"c{c.id}"
            nodes.append({"id": f"t{t.id}", "parent": parent, "title": t.title,
                          "summary": t.summary, "kind": "topic"})
    return {"nodes": nodes}


# ─── General-overview diagnostic → per-topic mastery (Phase C-2) ──────────────
class DiagnosticResponse(BaseModel):
    blocks: list[dict]                 # [{topic_id, title, questions:[{prompt,answer,options}]}]


@router.post("/diagnostic", response_model=DiagnosticResponse)
async def start_diagnostic(
    request: Request, db: Session = Depends(get_db), cfg: Config = Depends(get_config),
    user: User = Depends(require_role("student", "teacher", "institution_admin")),
):
    """Build a placement test across the corpus's fundamental topics. Runs LLM
    generation per topic, so it can take a little while."""
    if user.institution_id is None:
        raise HTTPException(status_code=400, detail="User has no institution")
    if not request.app.state.provider.llm_available():
        raise HTTPException(status_code=503, detail="No language-model provider "
                            "is configured; the diagnostic needs one.")
    blocks = await build_diagnostic(request.app.state, cfg, db, user=user)
    if not blocks:
        raise HTTPException(status_code=422, detail="No diagnostic could be built "
                            "— the corpus has no topic map yet, or its topics "
                            "couldn't be grounded. Ask a teacher to build the "
                            "topic map first.")
    return DiagnosticResponse(blocks=blocks)


class MasteryResult(BaseModel):
    topic_id: str
    title: str = ""
    correct: int = 0
    total: int = 0


class MasterySubmit(BaseModel):
    results: list[MasteryResult]


@router.post("/mastery", response_model=dict)
def submit_mastery(
    body: MasterySubmit, db: Session = Depends(get_db),
    user: User = Depends(require_role("student", "teacher", "institution_admin")),
):
    """Persist per-topic mastery from a finished diagnostic (see diagnostic.py
    for the trust model)."""
    mastery = record_mastery(db, user.id, [r.model_dump() for r in body.results])
    return {"mastery": mastery}


@router.get("/mastery", response_model=dict)
def get_mastery(
    db: Session = Depends(get_db),
    user: User = Depends(require_role("student", "teacher", "institution_admin")),
):
    """Current per-topic mastery map (for colouring the ball on page load)."""
    profile = db.get(StudentProfile, user.id)
    m = (profile.interaction_history or {}).get("mastery", {}) if profile else {}
    return {"mastery": m}
