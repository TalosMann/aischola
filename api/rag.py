"""RAG picker endpoints — the data behind the runtime strategy dropdown/table.

v1 exposes the catalog (GET /rag/strategies); wiring a selected strategy into
the query path is Phase 4. Any authenticated user may read the catalog; the
`grounded` flag lets the UI warn before an ungrounded pipeline is chosen.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from api.deps import get_config, get_current_user
from core.config import Config
from db.models import User
from rag.factory import list_strategies

router = APIRouter(prefix="/rag", tags=["rag"])


class StrategyRow(BaseModel):
    key: str
    display_name: str
    grounded: bool
    description: str
    is_default: bool


class StrategyCatalog(BaseModel):
    default: str
    strategies: list[StrategyRow]


@router.get("/strategies", response_model=StrategyCatalog)
def strategies(_user: User = Depends(get_current_user),
               cfg: Config = Depends(get_config)):
    default = cfg.rag.strategy
    rows = [StrategyRow(key=s.key, display_name=s.display_name,
                        grounded=s.grounded, description=s.description,
                        is_default=(s.key == default))
            for s in list_strategies()]
    return StrategyCatalog(default=default, strategies=rows)
