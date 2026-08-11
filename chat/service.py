"""Chat orchestration (Phase A) — stricter-by-default multi-turn learning.

Each turn routes through the RAG router (grounded institutional answer, or a
flagged base-LLM fallback — never a silent hallucination). Conversation memory
does two jobs:
  1. It is persisted and returned (the transcript).
  2. Follow-up resolution: a lightweight LLM "condense" step rewrites a
     referential follow-up ("who founded it?") into a standalone question using
     recent history, so memory is functional WITHOUT loosening grounding — the
     answer still comes from the corpus via the router.

The condense step degrades gracefully: no history → use the raw message; a
failed/empty condense → fall back to the raw message.
"""
from __future__ import annotations

import dataclasses

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import Config
from core.logging import get_logger
from core.types import inst_ns
from db.models import ChatMessage, Conversation, Corpus, User
from rag.factory import is_graph
from rag.router import RAGRouter

log = get_logger("schola.chat")


def resolve_chat_strategy(db: Session, institution_id: int, cfg_default: str) -> str:
    """Default chat strategy (Phase F): the configured graph strategy only if the
    institution has a corpus whose graph has finished building; otherwise the
    always-ready fast `vector` tier — so chat works immediately while the graph
    builds in the background."""
    if is_graph(cfg_default):
        ready = db.scalar(select(Corpus.id).where(
            Corpus.institution_id == institution_id,
            Corpus.rag_strategy == cfg_default,
            Corpus.graph_status == "ready").limit(1))
        if ready:
            return cfg_default
    return "vector"

HISTORY_TURNS = 6           # recent messages fed to the condense step

NATURALIZE_PROMPT = """Rewrite the grounded answer below as a short, natural,
conversational reply for a student.
STRICT RULES:
- Use ONLY the facts, names, and relationships in the grounded answer. Add
  NOTHING new — no extra facts, dates, numbers, names, or claims.
- Drop list formatting and any bracketed citations; write flowing sentences.
- Be concise and clear.

GROUNDED ANSWER:
{answer}

Conversational answer:"""


async def naturalize(llm, answer: str) -> str:
    """Reword a grounded (already-verified) answer into prose. STRICT: reuses
    cograg_safe's deterministic specifics-checker to reject any rewrite that
    introduces a hard fact (year/number/quotation) absent from the grounded
    source — falling back to the original — so it can only reword verified
    content, never add facts."""
    from rag.strategies.cograg_safe.grounding import (build_source_index,
                                                      flagged_specifics)
    if not (answer or "").strip():
        return answer
    try:
        rewritten = (await llm(NATURALIZE_PROMPT.format(answer=answer))).strip()
    except Exception as e:
        log.warning("chat.naturalize_failed", error=f"{type(e).__name__}: {e}")
        return answer
    if not rewritten:
        return answer
    if flagged_specifics(rewritten, build_source_index(answer)):
        log.info("chat.naturalize_rejected_ungrounded_specific")
        return answer                              # rewrite drifted → keep original
    return rewritten

CONDENSE_PROMPT = """Given the conversation so far and a follow-up message, rewrite the
follow-up as a STANDALONE question that can be understood without the history
(resolve pronouns like "it"/"they" to what they refer to). If the follow-up is
already standalone, return it unchanged. Return ONLY the rewritten question, nothing else.

Conversation so far:
{history}

Follow-up: {message}

Standalone question:"""


def create_conversation(db: Session, user: User, rag_strategy: str,
                        title: str = "") -> Conversation:
    conv = Conversation(user_id=user.id, namespace=inst_ns(user.institution_id),
                        rag_strategy=rag_strategy, title=title)
    db.add(conv)
    db.flush()
    return conv


def get_owned_conversation(db: Session, conversation_id: int, user: User) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.user_id != user.id:
        return None
    return conv


def history(db: Session, conversation_id: int, limit: int | None = None) -> list[ChatMessage]:
    stmt = (select(ChatMessage).where(ChatMessage.conversation_id == conversation_id)
            .order_by(ChatMessage.id))
    msgs = list(db.scalars(stmt).all())
    return msgs[-limit:] if limit else msgs


def _render_history(msgs: list[ChatMessage]) -> str:
    return "\n".join(f"{m.role}: {m.content}" for m in msgs)


async def _condense(app_state, msgs: list[ChatMessage], message: str) -> str:
    """Rewrite a follow-up into a standalone question using recent history.
    No history → return the message unchanged."""
    if not msgs:
        return message
    try:
        llm = app_state.provider.llm()
        rewritten = await llm(CONDENSE_PROMPT.format(
            history=_render_history(msgs[-HISTORY_TURNS:]), message=message))
        rewritten = (rewritten or "").strip()
        return rewritten or message
    except Exception as e:                       # condense is best-effort
        log.warning("chat.condense_failed", error=f"{type(e).__name__}: {e}")
        return message


async def post_message(app_state, cfg: Config, db: Session, *, user: User,
                       conversation: Conversation, text: str) -> dict:
    key = conversation.rag_strategy
    prior = history(db, conversation.id)

    # Resolve the effective standalone query from memory, then ground it.
    effective = await _condense(app_state, prior, text)
    router = RAGRouter(app_state.provider.get(key),
                       global_strategy=app_state.provider.get("no_rag"),
                       min_sources=cfg.rag.min_sources)
    routed = await router.query_classroom(effective, conversation.namespace,
                                          top_k=cfg.rag.top_k)
    result = routed.result

    # Present grounded cograg_safe answers (terse relation triples) as prose.
    # Only the grounded institutional path (mode "safe") — the base-LLM fallback
    # is already conversational, and cograg_official already writes prose.
    display = result.answer
    if result.ok and result.mode == "safe":
        display = await naturalize(app_state.provider.llm(), result.answer)

    # Persist the turn (user message as typed; assistant answer + grounding).
    db.add(ChatMessage(conversation_id=conversation.id, role="user", content=text))
    sources = [dataclasses.asdict(s) for s in result.sources]
    db.add(ChatMessage(conversation_id=conversation.id, role="assistant",
                       content=display, source=routed.source,
                       out_of_scope=routed.out_of_scope, sources=sources))
    log.info("chat.turn", conversation_id=conversation.id, user_id=user.id,
             strategy=key, source=routed.source, out_of_scope=routed.out_of_scope,
             condensed=(effective != text), naturalized=(display != result.answer))

    return {"answer": display, "ok": result.ok,
            "out_of_scope": routed.out_of_scope, "source": routed.source,
            "disclaimer": routed.disclaimer, "sources": sources,
            "effective_query": effective}
