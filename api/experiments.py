"""RAG-strategy learning-outcomes experiment endpoints (Phase J).

Teacher: create an experiment (kicks off any extra strategy indexing in the
background), check build status, pull the per-arm report. Student: nothing
about strategy is ever visible — the only new student-facing surface is the
pre/post test, and /student/sessions + /student/tests/generate are completely
unchanged in shape (arm resolution happens invisibly inside them).
"""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.assessment import TestForTaking, _for_taking
from api.deps import get_config, get_db, rate_limited, require_role
from assessment.service import questions_of
from core.config import Config
from core.logging import get_logger
from db.models import CorpusStrategyBuild, Experiment, User
from experiments.service import ExperimentError, create_experiment
from experiments.testing import build_experiment_test
from ingestion.service import build_extra_strategy_indices
from experiments.report import experiment_report

router = APIRouter(tags=["experiments"])
log = get_logger("schola.experiments.api")

_TEACHER = ("teacher", "institution_admin")
_LEARNER = ("student", "teacher", "institution_admin")


def _own_experiment(db: Session, experiment_id: int, user: User) -> Experiment:
    from db.models import Corpus
    exp = db.get(Experiment, experiment_id)
    if exp is None:
        raise HTTPException(status_code=404, detail="Experiment not found")
    corpus = db.get(Corpus, exp.corpus_id)
    if corpus is None or corpus.institution_id != user.institution_id:
        raise HTTPException(status_code=404, detail="Experiment not found")
    return exp


# ── teacher ────────────────────────────────────────────────────────────────

class CreateExperimentIn(BaseModel):
    corpus_id: int
    name: str = Field(min_length=1, max_length=255)
    arms: list[str] = Field(min_length=2)


class ExperimentOut(BaseModel):
    id: int
    corpus_id: int
    name: str
    arms: list[str]
    status: str
    builds: dict[str, str] = Field(default_factory=dict)   # strategy -> build status


class PatchExperimentIn(BaseModel):
    status: str = Field(pattern="^(paused|completed)$")


def _with_builds(db: Session, exp: Experiment) -> ExperimentOut:
    rows = db.query(CorpusStrategyBuild).filter_by(corpus_id=exp.corpus_id).all()
    builds = {r.strategy: r.status for r in rows if r.strategy in exp.arms}
    return ExperimentOut(id=exp.id, corpus_id=exp.corpus_id, name=exp.name,
                         arms=list(exp.arms), status=exp.status, builds=builds)


@router.post("/teacher/experiments", response_model=ExperimentOut, status_code=201)
def create_experiment_endpoint(
    body: CreateExperimentIn, request: Request, background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(rate_limited(*_TEACHER)),
):
    from db.models import Corpus
    corpus = db.get(Corpus, body.corpus_id)
    if corpus is None or corpus.institution_id != user.institution_id:
        raise HTTPException(status_code=404, detail="Corpus not found")
    try:
        experiment, to_build = create_experiment(
            db, corpus=corpus, name=body.name, arms=body.arms, created_by=user.id)
    except ExperimentError as e:
        raise HTTPException(status_code=400, detail=str(e))
    db.commit()
    if to_build:
        background.add_task(build_extra_strategy_indices, request.app.state,
                            corpus.id, user.institution_id, to_build)
    log.info("experiments.created", experiment_id=experiment.id, by=user.id,
             to_build=to_build)
    return _with_builds(db, experiment)


@router.get("/teacher/experiments/{experiment_id}", response_model=ExperimentOut)
def get_experiment(experiment_id: int, db: Session = Depends(get_db),
                   user: User = Depends(require_role(*_TEACHER))):
    return _with_builds(db, _own_experiment(db, experiment_id, user))


@router.patch("/teacher/experiments/{experiment_id}", response_model=ExperimentOut)
def patch_experiment(experiment_id: int, body: PatchExperimentIn,
                     db: Session = Depends(get_db),
                     user: User = Depends(require_role(*_TEACHER))):
    exp = _own_experiment(db, experiment_id, user)
    exp.status = body.status
    db.flush()
    log.info("experiments.status_changed", experiment_id=exp.id, status=exp.status,
             by=user.id)
    return _with_builds(db, exp)


@router.get("/teacher/experiments/{experiment_id}/report", response_model=dict)
def get_experiment_report(experiment_id: int, db: Session = Depends(get_db),
                          user: User = Depends(require_role(*_TEACHER))):
    _own_experiment(db, experiment_id, user)      # ownership check only
    return experiment_report(db, experiment_id)


# ── student ────────────────────────────────────────────────────────────────

async def _experiment_phase_test(request: Request, cfg: Config, db: Session,
                                 user: User, experiment_id: int, phase: str) -> TestForTaking:
    experiment = _own_experiment(db, experiment_id, user)
    app_state = request.app.state
    if not app_state.provider.llm_available():
        raise HTTPException(status_code=503, detail="No language-model provider "
                            "is configured; the test needs one.")
    test = await build_experiment_test(app_state, cfg, db, student=user,
                                       experiment=experiment, phase=phase)
    if test is None:
        raise HTTPException(status_code=422, detail="Could not generate a "
                            "grounded test for this experiment's corpus.")
    return _for_taking(test, questions_of(db, test.id))


@router.post("/student/experiments/{experiment_id}/pretest", response_model=TestForTaking)
async def pretest(experiment_id: int, request: Request,
                  cfg: Config = Depends(get_config), db: Session = Depends(get_db),
                  user: User = Depends(rate_limited(*_LEARNER))):
    return await _experiment_phase_test(request, cfg, db, user, experiment_id, "pre")


@router.post("/student/experiments/{experiment_id}/posttest", response_model=TestForTaking)
async def posttest(experiment_id: int, request: Request,
                   cfg: Config = Depends(get_config), db: Session = Depends(get_db),
                   user: User = Depends(rate_limited(*_LEARNER))):
    return await _experiment_phase_test(request, cfg, db, user, experiment_id, "post")
