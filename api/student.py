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

from api.deps import get_config, get_db, rate_limited, require_role
from core.config import Config
from core.logging import get_logger
from sqlalchemy import select

from assessment.diagnostic import build_diagnostic, record_mastery
from assessment.evidence import get_mastery as mastery_map
from assessment.evidence import record_and_apply
from assessment.explain import (followup_question, grade_explanation,
                                grounded_reference)
from assessment.review import apply_review_result, due_count, due_items
from core.types import SourceRef, inst_ns
from db.models import (Corpus, CorpusTopic, LearningSession, Query, ReviewItem,
                       SessionStep, User)
from delivery.factory import REGISTRY as DELIVERY_REGISTRY
from lessons.service import build_lesson
from rag.factory import REGISTRY
from rag.router import RAGRouter
from sessions.history import take_turn
from sessions.history import state as history_state
from sessions.personalize import MIN_SESSIONS, completed_sessions, format_fit
from sessions.service import (current_step, session_dict, start_session,
                              step_dict, submit_step_result)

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
    user: User = Depends(rate_limited("student", "teacher", "institution_admin")),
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
    user: User = Depends(rate_limited("student", "teacher", "institution_admin")),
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
    user: User = Depends(rate_limited("student", "teacher", "institution_admin")),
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
    # Cognitive level of the activity (Phase D-0): recognition | recall |
    # association | sequence | application | production. Gates the mastery rung.
    cognitive: str = "recognition"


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
    return {"mastery": mastery_map(db, user.id)}


# ─── Explain-back / Teach-the-AI grading (Phase D-1) ─────────────────────────
class ExplainGradeRequest(BaseModel):
    topic: str = Field(min_length=1)
    text: str = ""                       # the student's explanation / follow-up answer
    followup: str | None = None          # set on stage 2 → `text` answers this
    strategy: str | None = None


@router.post("/explain/grade", response_model=dict)
async def explain_grade(
    body: ExplainGradeRequest, request: Request, cfg: Config = Depends(get_config),
    user: User = Depends(rate_limited("student", "teacher", "institution_admin")),
):
    if user.institution_id is None:
        raise HTTPException(status_code=400, detail="User has no institution")
    key = body.strategy or cfg.rag.strategy
    if key not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{key}'")
    app_state = request.app.state
    if not app_state.provider.llm_available():
        raise HTTPException(status_code=503, detail="No language-model provider "
                            "is configured; teach-the-AI needs one.")
    reference = await grounded_reference(app_state, cfg, topic=body.topic,
                                         institution_id=user.institution_id,
                                         strategy_key=key)
    if reference is None:
        raise HTTPException(status_code=422, detail="The corpus can't ground this "
                            "topic, so the explanation can't be checked against it.")
    llm = app_state.provider.llm()
    if body.followup:                    # stage 2 — grade the follow-up answer
        graded = await grade_explanation(llm, topic=body.followup,
                                         reference=reference, answer=body.text)
        return {"stage": 2, "done": True, "followup": None, **graded}
    graded = await grade_explanation(llm, topic=body.topic, reference=reference,
                                     answer=body.text)                    # stage 1
    fu = await followup_question(llm, topic=body.topic, reference=reference)
    return {"stage": 1, "done": False, "followup": fu, **graded}


# ─── Spaced-repetition review (Phase D-1) ────────────────────────────────────
@router.get("/review/due", response_model=dict)
def review_due(db: Session = Depends(get_db),
               user: User = Depends(require_role("student", "teacher",
                                                 "institution_admin"))):
    return {"count": due_count(db, user.id)}


@router.get("/review", response_model=dict)
def review_items_due(limit: int = 10, db: Session = Depends(get_db),
                     user: User = Depends(require_role("student", "teacher",
                                                       "institution_admin"))):
    """Due review items (client-graded, like the other games)."""
    items = due_items(db, user.id, limit=limit)
    return {"items": [{"id": it.id, "topic_id": it.topic_id,
                       "question": it.question, "answer": it.answer,
                       "distractors": list(it.distractors or []),
                       "cognitive": it.cognitive} for it in items]}


class ReviewResult(BaseModel):
    item_id: int
    correct: bool = False


class ReviewSubmit(BaseModel):
    results: list[ReviewResult]


@router.post("/review/result", response_model=dict)
def review_result(body: ReviewSubmit, db: Session = Depends(get_db),
                  user: User = Depends(require_role("student", "teacher",
                                                    "institution_admin"))):
    """Apply Leitner scheduling for each reviewed item and fold the outcome into
    mastery (retention only ever raises the ladder)."""
    agg: dict[tuple, dict] = {}
    for r in body.results:
        item = db.get(ReviewItem, r.item_id)
        if item is None or item.student_id != user.id:
            continue
        apply_review_result(db, item, r.correct)
        if item.topic_id:
            k = (item.topic_id, item.cognitive)
            a = agg.setdefault(k, {"correct": 0, "total": 0})
            a["correct"] += 1 if r.correct else 0
            a["total"] += 1
    if agg:
        record_and_apply(db, user.id,
                         [{"topic_id": tid, "cognitive": cog,
                           "detail": {"retention": True}, **v}
                          for (tid, cog), v in agg.items()], source="review")
    return {"reviewed": len(body.results), "due": due_count(db, user.id)}


# ─── Adaptive learning sessions (Phase D-2) ──────────────────────────────────
class SessionStartRequest(BaseModel):
    topic: str = Field(min_length=1)
    topic_id: str | None = None          # structure node id → mastery colours the ball
    strategy: str | None = None


@router.post("/sessions", response_model=dict)
async def start_learning_session(
    body: SessionStartRequest, request: Request, cfg: Config = Depends(get_config),
    db: Session = Depends(get_db),
    user: User = Depends(rate_limited("student", "teacher", "institution_admin")),
):
    if user.institution_id is None:
        raise HTTPException(status_code=400, detail="User has no institution")
    if body.strategy and body.strategy not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{body.strategy}'")
    if not request.app.state.provider.llm_available():
        raise HTTPException(status_code=503, detail="No language-model provider "
                            "is configured; learning sessions need one.")
    session, step = await start_session(request.app.state, cfg, db, user=user,
                                        topic_text=body.topic, topic_id=body.topic_id,
                                        strategy_key=body.strategy)
    return {"session": session_dict(session), "step": step_dict(step)}


@router.get("/sessions/{session_id}", response_model=dict)
def resume_learning_session(
    session_id: int, db: Session = Depends(get_db),
    user: User = Depends(require_role("student", "teacher", "institution_admin")),
):
    session = db.get(LearningSession, session_id)
    if session is None or session.student_id != user.id:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"session": session_dict(session), "step": step_dict(current_step(db, session))}


class StepResultRequest(BaseModel):
    correct: int = 0
    total: int = 0
    missed: list[str] = []               # correct answers the student failed
    # Explicit skip (Phase H data collection): distinguishes "chose not to play"
    # from "played and scored zero" in the stored result.
    skipped: bool = False


@router.post("/sessions/{session_id}/steps/{step_id}/result", response_model=dict)
async def submit_session_step(
    session_id: int, step_id: int, body: StepResultRequest, request: Request,
    cfg: Config = Depends(get_config), db: Session = Depends(get_db),
    user: User = Depends(rate_limited("student", "teacher", "institution_admin")),
):
    session = db.get(LearningSession, session_id)
    if session is None or session.student_id != user.id:
        raise HTTPException(status_code=404, detail="Session not found")
    step = db.get(SessionStep, step_id)
    if step is None or step.session_id != session.id:
        raise HTTPException(status_code=404, detail="Step not found")
    if session.status != "active":
        return {"done": True, "session": session_dict(session)}
    nstep = await submit_step_result(request.app.state, cfg, db, user=user,
                                     session=session, step=step, result=body.model_dump())
    if nstep is None:
        return {"done": True, "session": session_dict(session)}
    return {"done": False, "step": step_dict(nstep), "session": session_dict(session)}


# ─── Historical-figure chat (Phase H) ────────────────────────────────────────
class HistoryTurnRequest(BaseModel):
    text: str = ""                       # empty on the opening call → greeting


@router.post("/sessions/{session_id}/steps/{step_id}/history-turn",
             response_model=dict)
async def history_chat_turn(
    session_id: int, step_id: int, body: HistoryTurnRequest, request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(rate_limited("student", "teacher", "institution_admin")),
):
    """One turn of the talk-to-history game. Turns are server-persisted on the
    step (the client never supplies history), the persona is grounded to the
    session's stored source, and probe answers are graded server-side."""
    session = db.get(LearningSession, session_id)
    if session is None or session.student_id != user.id:
        raise HTTPException(status_code=404, detail="Session not found")
    step = db.get(SessionStep, step_id)
    if step is None or step.session_id != session.id:
        raise HTTPException(status_code=404, detail="Step not found")
    if step.kind != "history_chat":
        raise HTTPException(status_code=400, detail="Not a history-chat step")
    if session.status != "active":
        raise HTTPException(status_code=400, detail="Session is not active")
    app_state = request.app.state
    if not app_state.provider.llm_available():
        raise HTTPException(status_code=503, detail="No language-model provider "
                            "is configured; the conversation needs one.")
    data = (step.content or {}).get("data") or {}
    figure = data.get("figure") or {}
    source = ((session.content or {}).get("source") or "").strip()
    if not figure.get("name") or not source:
        raise HTTPException(status_code=422, detail="This topic has no grounded "
                            "historical figure to talk to.")
    turns = await take_turn(app_state.provider.llm(), figure=figure,
                            topic=session.topic_text, source=source,
                            turns=data.get("turns") or [], text=body.text)
    # Reassign (not mutate) so SQLAlchemy sees the JSONB change; resume re-serves
    # the transcript with the step.
    step.content = {**step.content, "data": {**data, "turns": turns}}
    db.flush()
    return history_state(turns)


@router.get("/format-fit", response_model=dict)
def my_format_fit(
    db: Session = Depends(get_db),
    user: User = Depends(require_role("student", "teacher", "institution_admin")),
):
    """Which learning formats fit this student best (D-3), and whether there's
    enough history yet to personalize their session ordering."""
    n = completed_sessions(db, user.id)
    return {"formats": format_fit(db, user.id), "sessions": n,
            "personalizing": n >= MIN_SESSIONS}
