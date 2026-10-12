"""Teacher endpoints — corpus management + document upload → background ingest.

Upload returns 202 with status `indexing`; a FastAPI BackgroundTask (ADR 0001)
runs `ingestion.service.run_ingestion`, which flips the corpus to `ready` (or
`failed`) and calls the active RAG strategy's index(). The HTTP request never
blocks on chunk/embed/extract (§5).
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import (APIRouter, BackgroundTasks, Depends, File, Form,
                     HTTPException, Request, UploadFile)
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import get_config, get_db, rate_limited, require_role
from core.config import Config
from core.logging import get_logger
from db.models import Corpus, CorpusDocument, User
from ingestion.loader import SUPPORTED, load_corpus
from ingestion.service import run_ingestion
from lessons.content import precompute_corpus
from lessons.structure import generate_topics, persist_topics
from rag.factory import REGISTRY, is_grounded

router = APIRouter(prefix="/teacher", tags=["teacher"])
log = get_logger("schola.teacher")


class CreateCorpusRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    rag_strategy: str | None = None       # None → the config default


class CorpusResponse(BaseModel):
    id: int
    name: str
    status: str
    document_count: int
    rag_strategy: str
    graph_status: str          # none | building | ready | failed (background graph)


class UploadResponse(BaseModel):
    corpus_id: int
    status: str
    source_ref: str


def _own_corpus(db: Session, corpus_id: int, user: User) -> Corpus:
    corpus = db.get(Corpus, corpus_id)
    if corpus is None or corpus.institution_id != user.institution_id:
        # 404 (not 403) so a teacher can't probe other institutions' corpus ids.
        raise HTTPException(status_code=404, detail="Corpus not found")
    return corpus


def _doc_count(db: Session, corpus_id: int) -> int:
    return db.scalar(select(func.count()).select_from(CorpusDocument)
                     .where(CorpusDocument.corpus_id == corpus_id)) or 0


def _corpus_resp(db: Session, c: Corpus) -> CorpusResponse:
    return CorpusResponse(id=c.id, name=c.name, status=c.status,
                          document_count=_doc_count(db, c.id),
                          rag_strategy=c.rag_strategy, graph_status=c.graph_status)


@router.post("/corpuses", response_model=CorpusResponse, status_code=201)
def create_corpus(body: CreateCorpusRequest, db: Session = Depends(get_db),
                  cfg: Config = Depends(get_config),
                  user: User = Depends(require_role("teacher", "institution_admin"))):
    key = body.rag_strategy or cfg.rag.strategy
    if key not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{key}'. "
                            f"Choose one of: {', '.join(REGISTRY)}")
    corpus = Corpus(institution_id=user.institution_id, name=body.name,
                    status="ready", rag_strategy=key)   # empty but queryable
    db.add(corpus)
    db.flush()
    log.info("teacher.corpus_created", corpus_id=corpus.id, strategy=key,
             institution_id=user.institution_id, by=user.id)
    return _corpus_resp(db, corpus)


@router.get("/corpuses", response_model=list[CorpusResponse])
def list_corpuses(db: Session = Depends(get_db),
                  user: User = Depends(require_role("teacher", "institution_admin"))):
    rows = db.scalars(select(Corpus)
                      .where(Corpus.institution_id == user.institution_id)
                      .order_by(Corpus.created_at)).all()
    return [_corpus_resp(db, c) for c in rows]


@router.get("/corpuses/{corpus_id}", response_model=CorpusResponse)
def get_corpus(corpus_id: int, db: Session = Depends(get_db),
               user: User = Depends(require_role("teacher", "institution_admin"))):
    return _corpus_resp(db, _own_corpus(db, corpus_id, user))


async def _read_bounded(file: UploadFile, max_mb: int) -> bytes:
    """Read an upload in chunks, aborting the moment it exceeds max_mb —
    never buffers more than one chunk past the limit, so a hostile Content-
    Length (or none at all, e.g. chunked transfer-encoding) can't force an
    unbounded read into memory. 0 disables the cap."""
    if max_mb <= 0:
        return await file.read()
    limit = max_mb * 1024 * 1024
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413,
                                detail=f"File too large — max {max_mb} MB.")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/corpuses/{corpus_id}/documents", response_model=UploadResponse,
             status_code=202)
async def upload_document(
    corpus_id: int, request: Request, background: BackgroundTasks,
    file: UploadFile = File(...), category: str = Form("general"),
    db: Session = Depends(get_db), cfg: Config = Depends(get_config),
    user: User = Depends(rate_limited("teacher", "institution_admin")),
):
    corpus = _own_corpus(db, corpus_id, user)

    ext = Path(file.filename or "").suffix.lower()
    if ext not in SUPPORTED:
        raise HTTPException(status_code=415,
                            detail=f"Unsupported file type '{ext}'. "
                                   f"Supported: {', '.join(sorted(SUPPORTED))}")
    # The corpus's strategy is chosen at creation and fixed — so index and query
    # always hit the same store (Phase E).
    key = corpus.rag_strategy
    if key not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{key}'")

    # Pre-check: a grounded strategy needs an LLM to index. Fail loudly NOW with
    # a clear message rather than accepting the file and silently marking the
    # corpus 'failed' in the background.
    if is_grounded(key) and not request.app.state.provider.llm_available():
        raise HTTPException(
            status_code=503,
            detail="No language-model provider is configured, so the corpus "
                   "can't be indexed. Set an API key (ZHIPU_API_KEY, "
                   "DEEPSEEK_API_KEY, or SILICONFLOW_API_KEY) in the server "
                   "environment and restart, then upload again.")

    # Fast rejection when the client sends an honest Content-Length; the
    # chunked read below is the real guard (a missing/spoofed header still
    # can't force an unbounded read).
    declared = request.headers.get("content-length")
    if (cfg.limits.upload_max_mb > 0 and declared
            and int(declared) > cfg.limits.upload_max_mb * 1024 * 1024):
        raise HTTPException(status_code=413,
                            detail=f"File too large — max {cfg.limits.upload_max_mb} MB.")

    # Persist the upload under the instance working dir; basename only (no
    # path traversal from the client-supplied filename).
    safe_name = os.path.basename(file.filename or "upload") or "upload"
    dest_dir = Path(cfg.working_dir) / "uploads" / f"corpus_{corpus_id}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe_name
    dest.write_bytes(await _read_bounded(file, cfg.limits.upload_max_mb))

    corpus.status = "indexing"
    db.flush()
    # Commit BEFORE scheduling so the background task (own session) sees
    # 'indexing'; get_db commits on request exit, background runs after.
    db.commit()

    background.add_task(run_ingestion, request.app.state, corpus_id,
                        str(dest), user.institution_id, category, key)
    log.info("teacher.document_uploaded", corpus_id=corpus_id,
             file=safe_name, strategy=key, by=user.id)
    return UploadResponse(corpus_id=corpus_id, status="indexing",
                          source_ref=str(dest))


@router.post("/corpuses/{corpus_id}/reindex", response_model=UploadResponse,
             status_code=202)
async def reindex_corpus(
    corpus_id: int, request: Request, background: BackgroundTasks,
    db: Session = Depends(get_db), cfg: Config = Depends(get_config),
    user: User = Depends(rate_limited("teacher", "institution_admin")),
):
    """Re-run indexing over the corpus's already-uploaded files (no re-upload).
    Resumes cheaply — the persistent LLM cache means every extraction call from
    a previous run returns instantly, so it continues from where it stopped."""
    corpus = _own_corpus(db, corpus_id, user)
    key = corpus.rag_strategy
    if is_grounded(key) and not request.app.state.provider.llm_available():
        raise HTTPException(status_code=503,
                            detail="No language-model provider is configured; "
                                   "set an API key and restart, then re-index.")
    uploads = Path(cfg.working_dir) / "uploads" / f"corpus_{corpus_id}"
    if not uploads.exists() or not any(uploads.iterdir()):
        raise HTTPException(status_code=422,
                            detail="No uploaded files on disk to re-index.")
    corpus.status = "indexing"
    db.commit()
    background.add_task(run_ingestion, request.app.state, corpus_id,
                        str(uploads), user.institution_id, "general", key)
    log.info("teacher.reindex", corpus_id=corpus_id, strategy=key, by=user.id)
    return UploadResponse(corpus_id=corpus_id, status="indexing",
                          source_ref=str(uploads))


class StructureBuildResponse(BaseModel):
    corpus_id: int
    topics: int


@router.post("/corpuses/{corpus_id}/structure", response_model=StructureBuildResponse)
async def build_structure(corpus_id: int, request: Request, background: BackgroundTasks,
                          db: Session = Depends(get_db), cfg: Config = Depends(get_config),
                          user: User = Depends(rate_limited("teacher", "institution_admin"))):
    """(Re)build the lesson structure (Poincaré topic map) for an existing
    corpus from its uploaded files — no re-index needed. Handy for corpuses
    uploaded before structure generation existed, or to regenerate. After the
    topics are saved, warms the per-topic content cache in the background (D-4)
    so sessions/games load instantly."""
    corpus = _own_corpus(db, corpus_id, user)
    if not request.app.state.provider.llm_available():
        raise HTTPException(status_code=503,
                            detail="No language-model provider is configured; "
                                   "structure generation needs one.")
    uploads = Path(cfg.working_dir) / "uploads" / f"corpus_{corpus_id}"
    if not uploads.exists():
        raise HTTPException(status_code=422,
                            detail="No uploaded source files found on disk for "
                                   "this corpus — upload a document first.")
    docs = load_corpus(str(uploads))
    if not docs:
        raise HTTPException(status_code=422,
                            detail="No readable content in the corpus's files.")
    topics = await generate_topics(request.app.state.provider.llm(), docs)
    if not topics:
        # Never destructively replace an existing (possibly good) topic tree
        # with nothing just because this regeneration attempt came back empty
        # (unparseable LLM output, a transient hiccup, etc.) — persist_topics
        # itself refuses this too, but failing loudly here means the teacher
        # who clicked "rebuild" gets a clear error instead of a silent no-op.
        raise HTTPException(status_code=422,
                            detail="Couldn't generate a topic structure from this "
                                   "corpus's material — try again. Any existing "
                                   "topic map was left untouched.")
    n = persist_topics(db, corpus_id, topics)
    db.commit()          # commit so the background precompute sees the topics
    background.add_task(precompute_corpus, request.app.state, corpus_id,
                        user.institution_id, strategy_key="vector")
    log.info("teacher.structure_built", corpus_id=corpus_id, nodes=n, by=user.id)
    return StructureBuildResponse(corpus_id=corpus_id, topics=n)
