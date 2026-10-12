"""FastAPI dependencies: DB session, current user, role gates."""
from __future__ import annotations

from typing import Iterator

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from core.config import Config
from core.security import TokenError, decode_access_token
from db.models import User

_bearer = HTTPBearer(auto_error=False)


def get_config(request: Request) -> Config:
    return request.app.state.cfg


def get_db(request: Request) -> Iterator[Session]:
    session: Session = request.app.state.sessionmaker()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


COOKIE_NAME = "access_token"


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
    cfg: Config = Depends(get_config),
) -> User:
    # Token from the Authorization header (API/tests) OR an HttpOnly cookie
    # (browser, same-origin) — one auth path for both the JSON API and the UI.
    token = creds.credentials if creds is not None else request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = decode_access_token(cfg.auth, token)
    except TokenError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = db.get(User, int(payload["sub"]))
    if user is None:
        raise HTTPException(status_code=401, detail="User no longer exists")
    return user


def require_role(*roles: str):
    """Endpoint gate: 401 if unauthenticated, 403 if wrong role."""
    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(
                status_code=403,
                detail=f"Requires role: {', '.join(roles)}")
        return user
    return dependency


def rate_limited(*roles: str):
    """Like require_role, plus a per-user rate-limit check (core.ratelimit) —
    the drop-in swap for any endpoint that calls an LLM, so an abusable route
    is one dependency change, not a bespoke check per handler."""
    role_dep = require_role(*roles)

    def dependency(user: User = Depends(role_dep), cfg: Config = Depends(get_config)) -> User:
        from core.ratelimit import LIMITER
        LIMITER.check(user.id, cfg.limits)
        return user
    return dependency
