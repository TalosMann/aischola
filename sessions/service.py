"""Learning-session orchestration (Phase D-2, pacing + history chat Phase H).

One synthesis per session (fast `retrieve_context` + one LLM call); every step is
materialized deterministically from that stored content — games via their
delivery mode, explanations from the script. A game step's result updates
cognitive-gated mastery and, on misses, (a) enqueues the missed Q&A for spaced
review and (b) inserts a FOCUSED re-explanation before the next activity.

Phase H: reading beats are sized to the student's pacing (words per beat,
beats per game — sessions/pacing.py), and the session records the pacing it ran
with so the next one can learn from it.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from assessment.evidence import record_and_apply
from assessment.review import enqueue_miss
from core.config import Config
from core.logging import get_logger
from core.types import LessonContent, QAPair
from db.models import LearningSession, SessionStep, StudentProfile
from delivery.factory import build_delivery_mode
from lessons.content import get_content, store_figures
from lessons.synthesis import extract_figures, synthesize_focus
from sessions.pacing import pacing_for
from sessions.personalize import personalized_order
from sessions.planner import (EXPLAIN_KINDS, GAME_KINDS, KIND_COGNITIVE,
                              build_plan, segment_script)

log = get_logger("schola.sessions")


# ── content helpers ──────────────────────────────────────────────────────────

def _lesson_content(c: dict) -> LessonContent:
    return LessonContent(
        topic=c.get("topic", ""), script=c.get("script", ""),
        qa_pairs=[QAPair(question=q.get("question", ""), answer=q.get("answer", ""),
                         distractors=list(q.get("distractors") or []))
                  for q in c.get("qa_pairs") or []],
        sequence=list(c.get("sequence") or []))


async def _build_step_content(app_state, cfg: Config, kind: str, content: dict,
                              focus: list[str] | None = None) -> dict:
    if kind == "explain_focus":
        llm = app_state.provider.llm()
        script = await synthesize_focus(llm, content.get("topic", ""),
                                        content.get("source", ""), focus or [])
        return {"kind": "explain", "script": script or content.get("script", ""),
                "focus": list(focus or [])}
    # a game / teach-the-AI: render via its delivery mode (deterministic)
    payload = await build_delivery_mode(cfg, kind).render(_lesson_content(content))
    return dataclasses.asdict(payload)


async def _materialize(app_state, cfg: Config, db: Session, session: LearningSession,
                       position: int, kind: str,
                       focus: list[str] | None = None) -> SessionStep:
    if kind == "explain":
        # progressive segment: the Nth 'explain' step shows the Nth chunk.
        segs = session.content.get("segments") or [session.content.get("script", "")]
        idx = db.scalar(select(func.count()).select_from(SessionStep)
                        .where(SessionStep.session_id == session.id,
                               SessionStep.kind == "explain")) or 0
        content = {"kind": "explain", "script": segs[min(idx, len(segs) - 1)], "seg": idx}
    else:
        content = await _build_step_content(app_state, cfg, kind, session.content, focus)
    step = SessionStep(session_id=session.id, position=position, kind=kind,
                       cognitive=KIND_COGNITIVE.get(kind, ""), content=content)
    db.add(step)
    db.flush()
    # Game steps carry their own ids so a game that talks to the server per turn
    # (history_chat) can address itself without the runner passing state around.
    if step.content.get("kind") == "game":
        step.content = {**step.content,
                        "data": {**(step.content.get("data") or {}),
                                 "session_id": session.id, "step_id": step.id}}
        db.flush()
    return step


# ── start ────────────────────────────────────────────────────────────────────

async def start_session(app_state, cfg: Config, db: Session, *, user,
                        topic_text: str, topic_id: str | None = None,
                        strategy_key: str | None = None) -> tuple[LearningSession, SessionStep]:
    # Lessons/sessions serve from the fast VECTOR tier (Phase F) — always built
    # first (ready in minutes) while any graph strategy builds in the background.
    key = strategy_key or "vector"
    # Phase J: an active experiment on this topic's corpus overrides BOTH the
    # client-supplied strategy and the vector default — a student can't opt out
    # of their assigned arm by passing a different `strategy`, which matters
    # for blinding as much as for the experiment's own data integrity.
    from experiments.assignment import resolve_strategy_for_topic
    resolved = resolve_strategy_for_topic(db, student_id=user.id, topic_id=topic_id)
    if resolved:
        key = resolved
    prof = db.get(StudentProfile, user.id)
    level = (prof.education_level if prof else "high_school") or "high_school"

    # Starting fresh abandons any dangling active session — the student moved
    # on. Deliberate (Phase H data collection): WHERE a student walks away is a
    # pacing/format signal, and "abandoned" makes it queryable.
    stale = db.execute(update(LearningSession)
                       .where(LearningSession.student_id == user.id,
                              LearningSession.status == "active")
                       .values(status="abandoned")).rowcount
    if stale:
        log.info("session.abandoned_stale", user_id=user.id, count=stale)

    # D-4: warm cache first (instant DB read); else synthesize live + backfill.
    content = await get_content(app_state, cfg, db, topic_text=topic_text,
                                topic_id=topic_id, level=level, strategy_key=key,
                                institution_id=user.institution_id)
    content = dict(content)          # own copy — we add per-session 'segments'

    # Phase H: pre-H cached rows have figures=None (never extracted). Extract
    # once from the stored source and persist, so the historical-figure game
    # knows whether this topic has anyone to talk to.
    if content.get("figures") is None and not content.get("out_of_scope"):
        content["figures"] = await extract_figures(
            app_state.provider.llm(), topic_text, content.get("source", ""))
        if content["figures"] is not None:
            store_figures(db, topic_id=topic_id, level=level, strategy=key,
                          figures=content["figures"])

    # Phase H pacing: beats sized to the student's reading, games every N beats.
    pacing = pacing_for(db, user.id, level)
    segments = segment_script(content.get("script", ""), pacing["beat_words"])
    # D-3: order the games best-fit-first for this student (cognitive easy→hard
    # until enough data).
    plan = build_plan(content,
                      order_games=lambda gs: personalized_order(db, user.id, gs),
                      beats_per_game=pacing["beats_per_game"],
                      n_segments=len(segments))
    content["segments"] = segments
    content["pacing"] = pacing

    session = LearningSession(student_id=user.id, topic_text=topic_text,
                              topic_id=topic_id, rag_strategy=key, plan=plan,
                              position=0, status="active", content=content)
    db.add(session)
    db.flush()
    step = await _materialize(app_state, cfg, db, session, 0, plan[0])
    log.info("session.started", user_id=user.id, session_id=session.id,
             topic=topic_text, plan=plan, pacing=pacing,
             cached=content.get("cached"), out_of_scope=content.get("out_of_scope"))
    return session, step


# ── advance ──────────────────────────────────────────────────────────────────

def _apply_mastery(db: Session, user, session: LearningSession, step: SessionStep) -> None:
    if not session.topic_id or not step.cognitive:
        return                    # only topic-launched sessions colour a node
    record_and_apply(db, user.id,
                     [{"topic_id": session.topic_id, "cognitive": step.cognitive,
                       "correct": step.correct, "total": step.total,
                       "title": session.topic_text,
                       "detail": {"kind": step.kind, "session_id": session.id}}],
                     source="session_step", source_id=step.id)


def _handle_missed(db: Session, user, session: LearningSession,
                   missed_answers: list) -> list[str]:
    """Match missed answers to the session's Q&A, enqueue them for spaced review,
    and return 'question (answer: X)' focus points for the re-explanation."""
    wanted = {str(a).strip().lower() for a in missed_answers if a}
    if not wanted:
        return []
    by_answer = {}
    for q in session.content.get("qa_pairs") or []:
        by_answer.setdefault(q.get("answer", "").strip().lower(), q)
    focus: list[str] = []
    for a in wanted:
        q = by_answer.get(a)
        if not q:
            continue
        enqueue_miss(db, user.id, topic_id=session.topic_id or "",
                     question=q.get("question", ""), answer=q.get("answer", ""),
                     distractors=list(q.get("distractors") or []), cognitive="recall")
        focus.append(f"{q.get('question', '')} (answer: {q.get('answer', '')})")
    return focus


async def submit_step_result(app_state, cfg: Config, db: Session, *, user,
                             session: LearningSession, step: SessionStep,
                             result: dict) -> SessionStep | None:
    now = datetime.now(timezone.utc)
    step.result = result
    step.correct = int(result.get("correct", 0))
    step.total = int(result.get("total", 0))
    step.completed_at = now

    missed_points: list[str] = []
    if step.kind in GAME_KINDS:
        _apply_mastery(db, user, session, step)
        missed_points = _handle_missed(db, user, session, result.get("missed") or [])

    # Focused re-explanation on a miss: turn the upcoming teaching beat INTO a
    # focused one; if the next step isn't an explain (e.g. straight to
    # teach-the-AI), insert a focused beat before it.
    plan = list(session.plan)
    nxt = step.position + 1
    convert = False
    if missed_points and nxt < len(plan):
        if plan[nxt] == "explain":
            convert = True
        elif plan[nxt] not in EXPLAIN_KINDS:
            plan.insert(nxt, "explain_focus")
            session.plan = plan

    session.position = nxt
    if session.position >= len(plan):
        session.status = "completed"
        session.completed_at = now
        db.flush()
        log.info("session.completed", user_id=user.id, session_id=session.id)
        return None

    next_kind = "explain_focus" if convert else plan[session.position]
    focus = missed_points if next_kind == "explain_focus" else None
    nstep = await _materialize(app_state, cfg, db, session, session.position,
                               next_kind, focus)
    db.flush()
    return nstep


# ── serialization / resume ───────────────────────────────────────────────────

def step_dict(step: SessionStep | None) -> dict | None:
    if step is None:
        return None
    return {"id": step.id, "position": step.position, "kind": step.kind,
            "cognitive": step.cognitive, "content": step.content}


def session_dict(session: LearningSession) -> dict:
    return {"id": session.id, "topic": session.topic_text,
            "topic_id": session.topic_id, "status": session.status,
            "position": session.position, "total_steps": len(session.plan),
            "out_of_scope": bool(session.content.get("out_of_scope")),
            "disclaimer": session.content.get("disclaimer")}


def current_step(db: Session, session: LearningSession) -> SessionStep | None:
    return db.scalars(
        select(SessionStep)
        .where(SessionStep.session_id == session.id,
               SessionStep.position == session.position)
        .order_by(SessionStep.id.desc())).first()
