"""Chat endpoints (Phase A) — multi-turn grounded learning.

POST /student/chat                      → start a conversation (optional 1st message)
POST /student/chat/{id}/messages        → send a turn, get a grounded answer
GET  /student/chat/{id}                 → full transcript
GET  /student/chat                      → list my conversations
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_config, get_db, rate_limited, require_role
from chat.service import (create_conversation, get_owned_conversation, history,
                          resolve_chat_strategy,
                         post_message)
from core.config import Config
from db.models import Conversation, User
from rag.factory import REGISTRY

router = APIRouter(prefix="/student/chat", tags=["chat"])

_LEARNER_ROLES = ("student", "teacher", "institution_admin")


class StartRequest(BaseModel):
    strategy: str | None = None
    title: str = Field(default="", max_length=255)
    text: str | None = None                    # optional first message


class MessageRequest(BaseModel):
    text: str = Field(min_length=1)


class TurnResponse(BaseModel):
    conversation_id: int
    answer: str
    ok: bool
    out_of_scope: bool
    source: str
    disclaimer: str | None
    sources: list[dict]
    effective_query: str                       # the grounded (condensed) question


class MessageOut(BaseModel):
    role: str
    content: str
    out_of_scope: bool
    source: str | None
    sources: list[dict]


class ConversationOut(BaseModel):
    id: int
    title: str
    rag_strategy: str
    messages: list[MessageOut]


class ConversationSummary(BaseModel):
    id: int
    title: str
    rag_strategy: str


def _msgs_out(msgs) -> list[MessageOut]:
    return [MessageOut(role=m.role, content=m.content, out_of_scope=m.out_of_scope,
                       source=m.source, sources=list(m.sources or [])) for m in msgs]


@router.post("", response_model=TurnResponse | ConversationSummary)
async def start(body: StartRequest, request: Request,
                db: Session = Depends(get_db), cfg: Config = Depends(get_config),
                user: User = Depends(rate_limited(*_LEARNER_ROLES))):
    if user.institution_id is None:
        raise HTTPException(status_code=400, detail="User has no institution")
    # Default (Phase F): use the configured graph strategy only once a corpus's
    # graph has finished building; until then serve chat from the fast vector
    # tier. An explicit picker choice still wins.
    key = body.strategy or resolve_chat_strategy(db, user.institution_id, cfg.rag.strategy)
    if key not in REGISTRY:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{key}'")
    conv = create_conversation(db, user, rag_strategy=key, title=body.title)
    if body.text:
        result = await post_message(request.app.state, cfg, db, user=user,
                                    conversation=conv, text=body.text)
        return TurnResponse(conversation_id=conv.id, **result)
    return ConversationSummary(id=conv.id, title=conv.title, rag_strategy=conv.rag_strategy)


@router.post("/{conversation_id}/messages", response_model=TurnResponse)
async def send_message(conversation_id: int, body: MessageRequest, request: Request,
                       db: Session = Depends(get_db), cfg: Config = Depends(get_config),
                       user: User = Depends(rate_limited(*_LEARNER_ROLES))):
    conv = get_owned_conversation(db, conversation_id, user)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    result = await post_message(request.app.state, cfg, db, user=user,
                                conversation=conv, text=body.text)
    return TurnResponse(conversation_id=conv.id, **result)


@router.get("/{conversation_id}", response_model=ConversationOut)
def get_conversation(conversation_id: int, db: Session = Depends(get_db),
                     user: User = Depends(require_role(*_LEARNER_ROLES))):
    conv = get_owned_conversation(db, conversation_id, user)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return ConversationOut(id=conv.id, title=conv.title,
                           rag_strategy=conv.rag_strategy,
                           messages=_msgs_out(history(db, conv.id)))


@router.get("", response_model=list[ConversationSummary])
def list_conversations(db: Session = Depends(get_db),
                       user: User = Depends(require_role(*_LEARNER_ROLES))):
    rows = db.scalars(select(Conversation).where(Conversation.user_id == user.id)
                      .order_by(Conversation.created_at.desc())).all()
    return [ConversationSummary(id=c.id, title=c.title, rag_strategy=c.rag_strategy)
            for c in rows]
