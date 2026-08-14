"""Historical-figure conversation (Phase H) — the grounded persona state machine.

The student talks with a real person named in the corpus material. Three rules
carried over from the rest of Schola, in priority order:

  1. GROUNDED. The persona speaks ONLY from the session's stored source. Every
     reply is checked with the same deterministic specifics-checker naturalize
     uses (rag.strategies.cograg_safe.grounding): a reply introducing a hard
     fact (year/number/quotation) absent from the source is regenerated once,
     then replaced by a no-specifics in-character deflection. The prompt also
     forbids off-source biographical color, which the checker alone can't catch.
  2. ASSESSED. Every PROBE_EVERY-th figure reply ends with one grounded probing
     question (assessment.explain.followup_question); the student's next message
     is graded against the source (grade_explanation). The tally becomes the
     step result → cognitive-gated mastery ("application") + learning evidence,
     through the ordinary session path.
  3. SERVER-AUTHORITATIVE. Turns live in the step row, not the client (unlike
     the ScholaNova original, which trusted client-replayed history and cached
     one global character per topic). The client only ever sees the transcript.

DB-free on purpose: `take_turn` maps (state, student text) -> new state; the API
endpoint owns persistence. That makes the whole conversation testable offline
with a FakeLLM.
"""
from __future__ import annotations

from assessment.explain import followup_question, grade_explanation
from core.logging import get_logger

log = get_logger("schola.history")

MAX_ASSISTANT_TURNS = 12      # the figure takes their leave after this
PROBE_EVERY = 2               # every 2nd figure reply ends with a check question
MAX_PROBES = 3                # cap graded probes per conversation
HISTORY_WINDOW = 8            # prior turns shown to the LLM
MAX_STUDENT_CHARS = 2000
SOURCE_CAP = 8000

PERSONA_SYSTEM = """You are role-playing {name} ({role}) in an educational app, speaking with a
student about {topic}.
STRICT RULES, in priority order:
1. Ground EVERY factual claim in the MATERIAL below. NEVER add outside facts,
   dates, numbers, names, or events — not even famous ones you know — unless
   the MATERIAL states them.
2. If asked about anything the MATERIAL does not cover (including your wider
   life), deflect briefly in character and steer back to what the MATERIAL
   discusses. Never invent memories or anecdotes.
3. Be a warm, encouraging guide for a student: respectful, age-appropriate,
   with historical humility — never glorify violence or wrongdoing.
4. Speak in first person with a light period voice. Keep replies to 2-4
   sentences.

MATERIAL:
{source}"""

GREETING_PROMPT = ("Greet the student briefly in character and invite them to ask "
                   "you about {topic}. 2-3 sentences, no modern references.")

RETRY_SUFFIX = ("\n\n(Reminder: use ONLY facts stated in the MATERIAL — no other "
                "dates, numbers, or names.)")

# Deterministic no-specifics deflection when a reply fails grounding twice.
FALLBACK_LINE = ("Let us keep to the record before us, my friend. Ask me of what "
                 "this material tells, and I shall answer as best I may.")

CLOSING_LINE = ("But now I must take my leave. You have questioned me well — "
                "return to your studies, and we shall speak again.")


def _tally(turns: list[dict]) -> dict:
    """Probe scoring derived from the transcript (no separate counter to drift):
    a user turn carries `probe_awarded` when it answered a pending probe."""
    graded = [t for t in turns if t.get("role") == "user" and "probe_awarded" in t]
    return {"asked": len(graded),
            "correct": sum(1 for t in graded if t.get("probe_correct"))}


def _assistant_count(turns: list[dict]) -> int:
    return sum(1 for t in turns if t.get("role") == "assistant")


def _probes_asked(turns: list[dict]) -> int:
    return sum(1 for t in turns if t.get("role") == "assistant" and t.get("probe"))


def state(turns: list[dict]) -> dict:
    """The client-facing view of a conversation (also returned on resume)."""
    return {"turns": [{"role": t["role"], "text": t["text"]} for t in turns],
            "closed": any(t.get("closing") for t in turns),
            "tally": _tally(turns)}


async def _grounded_reply(llm, prompt: str, system: str, hist: list[dict],
                          index) -> str:
    """One persona reply, held to the source: flagged specifics → one firmer
    retry → deterministic fallback."""
    from rag.strategies.cograg_safe.grounding import flagged_specifics
    reply = ((await llm(prompt, system_prompt=system, history_messages=hist))
             or "").strip()
    if reply and not flagged_specifics(reply, index):
        return reply
    log.info("history.reply_reground", flagged=bool(reply))
    reply = ((await llm(prompt + RETRY_SUFFIX, system_prompt=system,
                        history_messages=hist)) or "").strip()
    if reply and not flagged_specifics(reply, index):
        return reply
    log.info("history.reply_fallback")
    return FALLBACK_LINE


async def take_turn(llm, *, figure: dict, topic: str, source: str,
                    turns: list[dict], text: str) -> list[dict]:
    """Advance the conversation one turn. Returns the full internal turn list
    (probe/verdict markers included) — the caller persists it and serves the
    client `state(turns)`. Empty `text` with no prior turns → the greeting."""
    from rag.strategies.cograg_safe.grounding import build_source_index

    turns = list(turns or [])
    if any(t.get("closing") for t in turns):
        return turns                              # the figure already left

    name, role = figure.get("name", ""), figure.get("role", "")
    system = PERSONA_SYSTEM.format(name=name, role=role, topic=topic,
                                   source=(source or "")[:SOURCE_CAP])
    # The figure may speak its own name/role and the topic without tripping the
    # checker; everything else must come from the source.
    index = build_source_index(f"{source}\n{name} {role}\n{topic}")

    if not turns and not (text or "").strip():    # opening — the figure greets
        greeting = await _grounded_reply(
            llm, GREETING_PROMPT.format(topic=topic), system, [], index)
        turns.append({"role": "assistant", "text": greeting})
        return turns

    student = (text or "").strip()[:MAX_STUDENT_CHARS]
    if not student:
        return turns                              # nothing to respond to

    user_turn: dict = {"role": "user", "text": student}
    # Grade the answer to a pending probe (the immediately preceding figure turn).
    if turns and turns[-1].get("role") == "assistant" and turns[-1].get("probe"):
        graded = await grade_explanation(llm, topic=turns[-1]["probe"],
                                         reference=source, answer=student)
        user_turn["probe_awarded"] = graded["awarded"]
        user_turn["probe_correct"] = bool(graded["correct"])
    turns.append(user_turn)

    hist = [{"role": t["role"], "content": t["text"]}
            for t in turns[-(HISTORY_WINDOW + 1):-1]]
    reply = await _grounded_reply(llm, student, system, hist, index)

    n_replies = _assistant_count(turns) + 1       # including this one
    figure_turn: dict = {"role": "assistant", "text": reply}
    closing = n_replies >= MAX_ASSISTANT_TURNS
    if closing:
        figure_turn["text"] = reply + "\n\n" + CLOSING_LINE
        figure_turn["closing"] = True
    elif (n_replies % PROBE_EVERY == 0
          and _probes_asked(turns) < MAX_PROBES):
        probe = await followup_question(llm, topic=topic, reference=source)
        figure_turn["text"] = reply + "\n\n" + probe
        figure_turn["probe"] = probe
    turns.append(figure_turn)
    return turns
