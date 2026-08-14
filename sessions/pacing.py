"""Phase H — pacing: how much a student reads before practice, per student.

Research anchors (full citations in BUILD_NOTES Phase H):
  - Rosenshine (2012), Principles of Instruction: present new material in SMALL
    STEPS with student practice after each step; obtain a high success rate.
  - Mayer, segmenting principle: learner-paced short segments beat one
    continuous block.
  - Szpunar, Khan & Schacter (2013): interpolated questions between short
    lecture segments (~5 min) reduce mind wandering and improve retention.
  - Adjunct-question research: questions placed AFTER a text segment aid
    retention more than before/none.

Two pacing knobs, both derived from the student's own recorded behaviour (no
new schema — computed from SessionStep timestamps and stored plans, the same
derive-on-read approach as personalize.py):

  beat_words      target words per "explain" beat. Default sizes a beat to
                  ~TARGET_READ_SECONDS at the education level's typical silent
                  reading speed; once the student has enough measured explain
                  steps, their OWN reading speed replaces the default.
  beats_per_game  explain beats between games. Research default is 1 (practice
                  after every small step). A slice of sessions explores 2 so the
                  data can say per student which cadence actually works better
                  (some students want a game after every paragraph, others want
                  to read a whole subtopic first — the point of Phase H).
"""
from __future__ import annotations

import random
import re
import statistics

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import LearningSession, SessionStep

# A beat should take well under a minute to read — squarely inside the
# "small step" band and far below Szpunar's ~5-minute interpolation ceiling.
TARGET_READ_SECONDS = 45

# Typical silent-reading words/minute by education level (defaults until the
# student's own measured speed takes over).
LEVEL_WPM = {
    "kindergarten": 60,
    "elementary": 110,
    "middle_school": 160,
    "high_school": 200,
    "college": 240,
}
BEAT_WORDS_MIN, BEAT_WORDS_MAX = 60, 260

# Reading-speed measurement guards.
MIN_READ_SAMPLES = 6          # measured explain steps before trusting own speed
DWELL_MIN_S, DWELL_MAX_S = 5, 600   # outside → tab-switch / walk-away noise
MIN_BEAT_WORDS_SAMPLE = 20    # tiny beats measure noise, not reading

# Density (beats between games): explore vs exploit, like personalize.py.
DENSITIES = (1, 2)
DENSITY_EXPLORE = 0.2         # this share of sessions tries the non-chosen arm
MIN_ARM_GAMES = 6             # graded games per arm before exploiting the data
PERF_WEIGHT, ENGAGE_WEIGHT = 0.6, 0.4   # same blend as personalize.format_score


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def _beat_words_from_wpm(wpm: float) -> int:
    """Words a beat should hold so it reads in ~TARGET_READ_SECONDS."""
    words = int(wpm * TARGET_READ_SECONDS / 60)
    return max(BEAT_WORDS_MIN, min(BEAT_WORDS_MAX, words))


def reading_wpm(db: Session, student_id: int) -> float | None:
    """Median measured reading speed from completed explain beats (words in the
    shown script over created→completed dwell). None until enough clean samples."""
    rows = db.execute(
        select(SessionStep.content, SessionStep.created_at, SessionStep.completed_at)
        .join(LearningSession, SessionStep.session_id == LearningSession.id)
        .where(LearningSession.student_id == student_id,
               SessionStep.kind.in_(["explain", "explain_focus"]),
               SessionStep.completed_at.isnot(None))).all()
    rates = []
    for content, created, completed in rows:
        words = word_count((content or {}).get("script", ""))
        dwell = (completed - created).total_seconds()
        if words >= MIN_BEAT_WORDS_SAMPLE and DWELL_MIN_S <= dwell <= DWELL_MAX_S:
            rates.append(words / (dwell / 60.0))
    if len(rates) < MIN_READ_SAMPLES:
        return None
    return float(statistics.median(rates))


def beat_words_for(db: Session, student_id: int, education_level: str) -> tuple[int, bool]:
    """(target words per beat, measured?) — the student's measured speed once
    there's enough data, else the education-level default."""
    wpm = reading_wpm(db, student_id)
    if wpm is not None:
        return _beat_words_from_wpm(wpm), True
    default = LEVEL_WPM.get(education_level or "high_school",
                            LEVEL_WPM["high_school"])
    return _beat_words_from_wpm(default), False


def density_stats(db: Session, student_id: int) -> dict[int, dict]:
    """Per-density tallies from this student's history: for each game step, how
    many consecutive explain beats immediately preceded it (1 vs 2+), and how it
    went. Reconstructed by walking each session's steps in order — the stored
    rows already reflect any mid-session plan mutation (focus insertions)."""
    from sessions.planner import EXPLAIN_KINDS, GAME_KINDS
    rows = db.execute(
        select(SessionStep.session_id, SessionStep.position, SessionStep.kind,
               SessionStep.correct, SessionStep.total)
        .join(LearningSession, SessionStep.session_id == LearningSession.id)
        .where(LearningSession.student_id == student_id,
               SessionStep.completed_at.isnot(None))
        .order_by(SessionStep.session_id, SessionStep.position, SessionStep.id)).all()
    stats = {d: {"games": 0, "attempts": 0, "correct": 0, "total": 0}
             for d in DENSITIES}
    streak = 0
    last_session = None
    for session_id, _pos, kind, correct, total in rows:
        if session_id != last_session:
            streak, last_session = 0, session_id
        if kind in EXPLAIN_KINDS:
            streak += 1
            continue
        if kind in GAME_KINDS and streak > 0:
            arm = 1 if streak == 1 else 2
            s = stats[arm]
            s["games"] += 1
            s["attempts"] += 1 if total > 0 else 0
            s["correct"] += correct
            s["total"] += total
        streak = 0
    return stats


def _arm_score(s: dict) -> float:
    acc = s["correct"] / s["total"] if s["total"] else 0.0
    completion = s["attempts"] / s["games"] if s["games"] else 0.0
    return PERF_WEIGHT * acc + ENGAGE_WEIGHT * completion


def pick_density(stats: dict[int, dict]) -> int:
    """Exploit the better-scoring arm once both have enough graded games;
    until then (or on a tie) the research default: practice after every beat."""
    if all(stats.get(d, {}).get("games", 0) >= MIN_ARM_GAMES for d in DENSITIES):
        best = max(DENSITIES, key=lambda d: _arm_score(stats[d]))
        if _arm_score(stats[best]) > _arm_score(stats[1]) or best == 1:
            return best
    return 1


def beats_per_game_for(db: Session, student_id: int, *, rng=random) -> int:
    """Density for this session: epsilon-explore the other arm so the per-student
    cadence data exists; otherwise the picked (or default) density."""
    stats = density_stats(db, student_id)
    chosen = pick_density(stats)
    if rng.random() < DENSITY_EXPLORE:
        others = [d for d in DENSITIES if d != chosen]
        return rng.choice(others)
    return chosen


def pacing_for(db: Session, student_id: int, education_level: str, *,
               rng=random) -> dict:
    """The pacing decision for one session — stored into session.content so
    every session records the pacing it actually ran with (analysis needs it)."""
    beat_words, measured = beat_words_for(db, student_id, education_level)
    return {"beat_words": beat_words, "beats_per_game":
            beats_per_game_for(db, student_id, rng=rng), "measured": measured}
