"""Experiment creation + lifecycle (Phase J).

Creating an experiment means: validate the arms, figure out which graph
strategies the corpus doesn't already have built, kick those builds off in the
background, and sit in `building` until every arm is actually queryable —
`resolve_strategy_for_topic` refuses to route a student into an arm whose
index doesn't exist yet.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.logging import get_logger
from db.models import Corpus, CorpusStrategyBuild, Experiment
from rag.factory import GRAPH_STRATEGIES, REGISTRY, is_graph

log = get_logger("schola.experiments")

MIN_ARMS = 2


class ExperimentError(ValueError):
    """A validation failure creating/configuring an experiment — the API layer
    turns this into a 400."""


def _already_built(db: Session, corpus: Corpus, strategy: str) -> bool:
    if not is_graph(strategy):
        return True                       # vector/no_rag: nothing to build
    if strategy == corpus.rag_strategy and corpus.graph_status == "ready":
        return True                       # already the corpus's primary build
    row = db.scalar(select(CorpusStrategyBuild).where(
        CorpusStrategyBuild.corpus_id == corpus.id,
        CorpusStrategyBuild.strategy == strategy))
    return row is not None and row.status == "ready"


def missing_strategies(db: Session, corpus: Corpus, arms: list[str]) -> list[str]:
    """Graph-strategy arms that need a NEW index built for this corpus."""
    return [a for a in dict.fromkeys(arms)    # de-dupe, keep order
           if is_graph(a) and not _already_built(db, corpus, a)]


def create_experiment(db: Session, *, corpus: Corpus, name: str, arms: list[str],
                      created_by: int | None) -> tuple[Experiment, list[str]]:
    """Validate and persist a new experiment. Returns (experiment, to_build) —
    `to_build` is the list of strategies the caller must schedule indexing for
    (empty when every arm is already built, in which case the experiment is
    created directly `active`)."""
    arms = list(dict.fromkeys(arms))          # de-dupe, preserve order
    if len(arms) < MIN_ARMS:
        raise ExperimentError(f"An experiment needs at least {MIN_ARMS} distinct arms.")
    unknown = [a for a in arms if a not in REGISTRY]
    if unknown:
        raise ExperimentError(f"Unknown strategy key(s): {', '.join(unknown)}. "
                              f"Registered: {', '.join(REGISTRY)}")
    if corpus.status != "ready":
        raise ExperimentError("The corpus must be 'ready' before an experiment "
                              "can be built on it.")
    existing = db.scalar(select(Experiment).where(
        Experiment.corpus_id == corpus.id,
        Experiment.status.in_(("building", "active"))))
    if existing is not None:
        raise ExperimentError(
            f"Corpus {corpus.id} already has a {existing.status} experiment "
            f"(id {existing.id}) — pause or complete it first.")

    to_build = missing_strategies(db, corpus, arms)
    experiment = Experiment(corpus_id=corpus.id, name=name, arms=arms,
                            status="building" if to_build else "active",
                            created_by=created_by)
    db.add(experiment)
    db.flush()
    for strategy in to_build:
        db.add(CorpusStrategyBuild(corpus_id=corpus.id, strategy=strategy,
                                   status="building"))
    db.flush()
    log.info("experiment.created", experiment_id=experiment.id, corpus_id=corpus.id,
             arms=arms, to_build=to_build, status=experiment.status)
    return experiment, to_build


def maybe_activate_experiments(db: Session, corpus_id: int) -> list[int]:
    """Flip every `building` experiment on this corpus to `active` once all of
    its arms are ready. Caller commits. Returns the ids flipped (for logging —
    not required for correctness)."""
    corpus = db.get(Corpus, corpus_id)
    if corpus is None:
        return []
    building = db.scalars(select(Experiment).where(
        Experiment.corpus_id == corpus_id, Experiment.status == "building")).all()
    activated = []
    for exp in building:
        if all(_already_built(db, corpus, a) for a in exp.arms):
            exp.status = "active"
            activated.append(exp.id)
    if activated:
        db.flush()
        log.info("experiment.activated", corpus_id=corpus_id, experiment_ids=activated)
    return activated
