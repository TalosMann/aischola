"""Phase H: talk-to-history game.

Pure tests drive sessions/history.take_turn (DB-free by design) with a FakeLLM
and the REAL deterministic grounding checker — the load-bearing properties are
that the persona cannot smuggle ungrounded specifics to the student, probes are
asked and graded on schedule, and the transcript is server-authoritative.
Client tests then cover the endpoint wiring (persistence, ownership, 4xx).
"""
from __future__ import annotations

import asyncio

import pytest

from sessions.history import (CLOSING_LINE, FALLBACK_LINE, MAX_ASSISTANT_TURNS,
                              MAX_PROBES, state, take_turn)
from tests.doubles import FakeLLM

SOURCE = ("Winston Churchill led Britain during the war as Prime Minister. "
          "His speeches rallied the nation to stand firm against invasion.")
FIGURE = {"name": "Winston Churchill", "role": "Prime Minister", "avatar": "🎩"}

GROUNDED_REPLIES = {
    "Greet the student": "Good day to you, young scholar. Ask what you will of me.",
    "ask ONE short probing": "Why did my speeches matter to the nation?",
    "grading a student's explanation": "correct\nWell reasoned.",
}


def _turn(llm, turns, text):
    return asyncio.run(take_turn(llm, figure=FIGURE, topic="Churchill and the war",
                                 source=SOURCE, turns=turns, text=text))


def test_greeting_opens_the_conversation():
    llm = FakeLLM(responses=GROUNDED_REPLIES,
                  default="We stood firm in those days, as the record tells.")
    turns = _turn(llm, [], "")
    assert len(turns) == 1 and turns[0]["role"] == "assistant"
    assert "scholar" in turns[0]["text"]


def test_probe_asked_on_schedule_and_graded():
    llm = FakeLLM(responses=GROUNDED_REPLIES,
                  default="We stood firm in those days, as the record tells.")
    turns = _turn(llm, [], "")                       # greeting (reply #1)
    turns = _turn(llm, turns, "Why did Britain stand firm?")   # reply #2 → probe
    assert turns[-1].get("probe")
    assert turns[-1]["text"].endswith("Why did my speeches matter to the nation?")
    turns = _turn(llm, turns, "They rallied the nation.")      # graded answer
    graded = [t for t in turns if "probe_awarded" in t]
    assert len(graded) == 1 and graded[0]["probe_correct"] is True
    assert state(turns)["tally"] == {"asked": 1, "correct": 1}


def test_ungrounded_specifics_fall_back_to_the_deflection():
    """A persona reply inventing a year absent from the source must never reach
    the student — the REAL checker flags it twice, then the deflection serves."""
    llm = FakeLLM(responses={**GROUNDED_REPLIES},
                  default="In 1940 we endured the hardest days.")   # 1940 ∉ SOURCE
    turns = _turn(llm, [], "")
    turns = _turn(llm, turns, "What happened?")
    reply = [t for t in turns if t["role"] == "assistant"][-1]
    assert FALLBACK_LINE in reply["text"]
    assert "1940" not in reply["text"]


def test_probe_count_is_capped():
    llm = FakeLLM(responses=GROUNDED_REPLIES,
                  default="We stood firm in those days, as the record tells.")
    turns = _turn(llm, [], "")
    for i in range(9):
        turns = _turn(llm, turns, f"tell me more ({i})")
    assert sum(1 for t in turns if t.get("probe")) <= MAX_PROBES


def test_conversation_closes_at_the_turn_cap():
    llm = FakeLLM(responses=GROUNDED_REPLIES,
                  default="We stood firm in those days, as the record tells.")
    turns = _turn(llm, [], "")
    for i in range(MAX_ASSISTANT_TURNS + 3):
        turns = _turn(llm, turns, f"and then? ({i})")
    assert state(turns)["closed"] is True
    closing = [t for t in turns if t.get("closing")]
    assert len(closing) == 1 and CLOSING_LINE in closing[0]["text"]
    n_replies = sum(1 for t in turns if t["role"] == "assistant")
    assert n_replies == MAX_ASSISTANT_TURNS          # extra sends were no-ops


def test_student_text_is_capped_not_truncated_midturn():
    llm = FakeLLM(responses=GROUNDED_REPLIES, default="As the record tells.")
    turns = _turn(llm, [], "")
    turns = _turn(llm, turns, "x" * 5000)
    user = [t for t in turns if t["role"] == "user"][-1]
    assert len(user["text"]) == 2000


# ── endpoint wiring (client) ─────────────────────────────────────────────────

def _auth(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture()
def history_step(client, student_ctx):
    """A session parked on a history_chat step, with a grounded source stored."""
    from db.models import LearningSession, SessionStep
    from tests.doubles import FakeProvider
    uid = client.get("/auth/me", headers=_auth(student_ctx["token"])).json()["id"]
    orig = client.app.state.provider
    client.app.state.provider = FakeProvider(
        llm=FakeLLM(responses=GROUNDED_REPLIES,
                    default="We stood firm in those days, as the record tells."))
    with client.app.state.sessionmaker() as db:
        s = LearningSession(student_id=uid, topic_text="Churchill",
                            rag_strategy="vector", plan=["history_chat"],
                            position=0, status="active",
                            content={"source": SOURCE, "script": ""})
        db.add(s)
        db.flush()
        step = SessionStep(session_id=s.id, position=0, kind="history_chat",
                           cognitive="application",
                           content={"kind": "game", "game": "history_chat",
                                    "data": {"figure": FIGURE}})
        db.add(step)
        db.commit()
        ids = (s.id, step.id)
    yield ids
    client.app.state.provider = orig


def test_turn_endpoint_persists_transcript(client, student_ctx, history_step):
    sid, stid = history_step
    stok = student_ctx["token"]
    url = f"/student/sessions/{sid}/steps/{stid}/history-turn"

    r = client.post(url, headers=_auth(stok), json={"text": ""})
    assert r.status_code == 200, r.text
    assert r.json()["turns"][0]["role"] == "assistant"

    r = client.post(url, headers=_auth(stok), json={"text": "Why stand firm?"})
    body = r.json()
    assert len(body["turns"]) == 3                   # greeting, student, reply
    assert body["closed"] is False

    # server-side persistence: the transcript survives on the step row
    from db.models import SessionStep
    with client.app.state.sessionmaker() as db:
        step = db.get(SessionStep, stid)
        assert len(step.content["data"]["turns"]) == 3


def test_turn_endpoint_rejects_wrong_step_and_stranger(client, student_ctx,
                                                       teacher_ctx, history_step):
    sid, stid = history_step
    assert client.post(f"/student/sessions/{sid}/steps/{stid}/history-turn",
                       json={"text": "hi"}).status_code == 401
    # another user's session is invisible
    r = client.post(f"/student/sessions/{sid}/steps/{stid}/history-turn",
                    headers=_auth(teacher_ctx["token"]), json={"text": "hi"})
    assert r.status_code == 404
