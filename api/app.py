"""FastAPI entrypoint.

Phase 0 surface: config load+validate at startup, structured request logging
with request IDs (§12), and a /health endpoint that proves DB connectivity
(exit criteria: boots against a real Postgres).
"""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from core.config import Config, load_config
from core.llm import BudgetExceededError
from core.logging import configure_logging, get_logger

log = get_logger("schola.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg: Config = load_config()
    configure_logging(cfg.app.log_level)
    app.state.cfg = cfg
    # LLM usage meter persists to working_dir/usage.json (survives restarts).
    from core.usage import METER
    METER.configure(cfg.working_dir)
    # pool_pre_ping so /health reflects live DB reachability, not a stale pool;
    # connect_timeout so an unreachable Postgres fails fast (a clear 503) instead
    # of hanging the request — matters when the local Docker db flaps.
    app.state.engine = create_engine(cfg.store.dsn, pool_pre_ping=True,
                                     connect_args={"connect_timeout": 5})
    app.state.sessionmaker = sessionmaker(bind=app.state.engine,
                                          expire_on_commit=False)
    # Runtime RAG picker: one provider caches strategies + shares embedder/LLM.
    # Constructed here (cheap); bge-m3/LLM build lazily on first index/query.
    from rag.factory import StrategyProvider
    app.state.provider = StrategyProvider(cfg)
    # Content synthesizer shares the provider's LLM (lazy) + caches per
    # (query_hash, strategy). Lives in app state so the cache spans requests.
    from lessons.synthesis import ContentSynthesizer
    app.state.synthesizer = ContentSynthesizer(app.state.provider.llm)
    log.info("startup", app=cfg.app.name, rag_strategy=cfg.rag.strategy,
             delivery_default=cfg.delivery.default_mode,
             pedagogy_strategy=cfg.pedagogy.strategy)
    yield
    app.state.engine.dispose()
    log.info("shutdown")


app = FastAPI(title="Schola AI", lifespan=lifespan)

from api.admin import router as admin_router  # noqa: E402
from api.auth import router as auth_router  # noqa: E402
from pathlib import Path  # noqa: E402

from fastapi.staticfiles import StaticFiles  # noqa: E402

from api.assessment import router as assessment_router  # noqa: E402
from api.chat import router as chat_router  # noqa: E402
from api.experiments import router as experiments_router  # noqa: E402
from api.feedback import router as feedback_router  # noqa: E402
from api.profiles import router as profiles_router  # noqa: E402
from api.rag import router as rag_router  # noqa: E402
from api.student import router as student_router  # noqa: E402
from api.teacher import router as teacher_router  # noqa: E402
from api.web import router as web_router  # noqa: E402

app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(rag_router)
app.include_router(teacher_router)
app.include_router(student_router)
app.include_router(profiles_router)
app.include_router(chat_router)
app.include_router(assessment_router)
app.include_router(experiments_router)
app.include_router(feedback_router)
app.include_router(web_router)

_STATIC = Path(__file__).resolve().parent.parent / "frontend" / "static"
app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


@app.middleware("http")
async def request_id_middleware(request: Request, call_next) -> Response:
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    log.info("request.start", method=request.method, path=request.url.path)
    try:
        response = await call_next(request)
    except Exception:
        log.exception("request.error", method=request.method, path=request.url.path)
        return JSONResponse({"detail": "internal error", "request_id": request_id},
                            status_code=500,
                            headers={"X-Request-ID": request_id})
    response.headers["X-Request-ID"] = request_id
    log.info("request.end", status_code=response.status_code)
    return response


@app.exception_handler(BudgetExceededError)
async def budget_exceeded_handler(request: Request, exc: BudgetExceededError):
    # Caught here (ExceptionMiddleware, inside request_id_middleware) so it
    # gets a clean 503 instead of falling through to the generic 500 handler.
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.get("/health")
def health(request: Request):
    try:
        with request.app.state.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        log.error("health.db_unreachable", error=str(exc))
        return JSONResponse({"status": "degraded", "db": "unreachable"},
                            status_code=503)
    return {"status": "ok", "db": "ok"}
