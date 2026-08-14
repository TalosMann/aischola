"""Phase H: pacing (sessions/pacing.py) — pure parts here; the DB-backed
measurement paths (reading_wpm, density_stats) are covered in the client tests
below them.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sessions.pacing import (BEAT_WORDS_MAX, BEAT_WORDS_MIN, DENSITIES,
                             LEVEL_WPM, MIN_ARM_GAMES, _beat_words_from_wpm,
                             pick_density, word_count)


# ── pure: beat sizing ────────────────────────────────────────────────────────

def test_beat_words_scale_with_reading_speed_and_clamp():
    assert _beat_words_from_wpm(200) == 150        # high-school default → 45s beat
    assert _beat_words_from_wpm(20) == BEAT_WORDS_MIN
    assert _beat_words_from_wpm(2000) == BEAT_WORDS_MAX


def test_level_defaults_are_ordered():
    ordered = ["kindergarten", "elementary", "middle_school", "high_school", "college"]
    speeds = [LEVEL_WPM[k] for k in ordered]
    assert speeds == sorted(speeds)                # younger → slower → smaller beats


def test_word_count():
    assert word_count("one two  three\nfour") == 4
    assert word_count("") == 0


# ── pure: density choice ─────────────────────────────────────────────────────

def _arm(games, attempts, correct, total):
    return {"games": games, "attempts": attempts, "correct": correct, "total": total}


def test_density_defaults_to_one_until_both_arms_have_data():
    assert pick_density({1: _arm(20, 20, 30, 40), 2: _arm(0, 0, 0, 0)}) == 1
    assert pick_density({1: _arm(2, 2, 4, 4), 2: _arm(2, 2, 4, 4)}) == 1


def test_density_exploits_the_better_arm():
    # arm 2: better accuracy and completion once both arms are sampled
    stats = {1: _arm(MIN_ARM_GAMES, 3, 4, 12), 2: _arm(MIN_ARM_GAMES, 6, 10, 12)}
    assert pick_density(stats) == 2


def test_density_tie_goes_to_the_research_default():
    same = {d: _arm(MIN_ARM_GAMES, 6, 9, 12) for d in DENSITIES}
    assert pick_density(same) == 1


# ── DB-backed: measurement from real step rows ───────────────────────────────

def _auth(t):
    return {"Authorization": f"Bearer {t}"}


def test_reading_speed_measured_from_explain_steps(client, student_ctx):
    from db.models import LearningSession, SessionStep
    from sessions.pacing import MIN_READ_SAMPLES, reading_wpm

    uid = client.get("/auth/me", headers=_auth(student_ctx["token"])).json()["id"]
    words = " ".join(["word"] * 100)               # 100 words per beat
    with client.app.state.sessionmaker() as db:
        s = LearningSession(student_id=uid, topic_text="pace", rag_strategy="vector",
                            plan=["explain"], position=0, status="completed",
                            content={})
        db.add(s)
        db.flush()
        t0 = datetime.now(timezone.utc)
        for i in range(MIN_READ_SAMPLES):
            db.add(SessionStep(session_id=s.id, position=i, kind="explain",
                               content={"script": words},
                               created_at=t0 + timedelta(minutes=i),
                               completed_at=t0 + timedelta(minutes=i, seconds=30)))
        db.flush()
        wpm = reading_wpm(db, uid)                 # 100 words / 30s = 200 wpm
        assert wpm is not None and abs(wpm - 200) < 1
        db.rollback()


def test_density_stats_reconstructs_cadence_from_step_order(client, student_ctx):
    from db.models import LearningSession, SessionStep
    from sessions.pacing import density_stats

    uid = client.get("/auth/me", headers=_auth(student_ctx["token"])).json()["id"]
    now = datetime.now(timezone.utc)
    layout = [("explain", 0, 0), ("bubble_shooter", 2, 2),      # 1-beat cadence
              ("explain", 0, 0), ("explain", 0, 0), ("fill_blanks", 1, 2)]  # 2-beat
    with client.app.state.sessionmaker() as db:
        s = LearningSession(student_id=uid, topic_text="cad", rag_strategy="vector",
                            plan=[k for k, *_ in layout], position=0,
                            status="completed", content={})
        db.add(s)
        db.flush()
        for i, (kind, c, t) in enumerate(layout):
            db.add(SessionStep(session_id=s.id, position=i, kind=kind,
                               content={}, correct=c, total=t, completed_at=now))
        db.flush()
        stats = density_stats(db, uid)
        assert stats[1]["games"] == 1 and stats[1]["correct"] == 2
        assert stats[2]["games"] == 1 and stats[2]["total"] == 2
        db.rollback()
