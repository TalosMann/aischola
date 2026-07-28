"""Auth endpoints: login, access-code self-enrollment (§5), identity."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_config, get_current_user, get_db
from core.config import Config
from core.logging import get_logger
from core.security import create_access_token, hash_password, verify_password
from db.models import AccessCode, Membership, User

router = APIRouter(prefix="/auth", tags=["auth"])
log = get_logger("schola.auth")


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class JoinRequest(BaseModel):
    code: str
    email: EmailStr
    password: str = Field(min_length=8)


class MeResponse(BaseModel):
    id: int
    email: str
    role: str
    institution_id: int | None


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Session = Depends(get_db),
          cfg: Config = Depends(get_config)):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    # Same error for unknown email and wrong password — don't leak which.
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    log.info("auth.login", user_id=user.id, role=user.role)
    return TokenResponse(access_token=create_access_token(
        cfg.auth, user_id=user.id, role=user.role,
        institution_id=user.institution_id))


@router.post("/join", response_model=TokenResponse, status_code=201)
def join(body: JoinRequest, db: Session = Depends(get_db),
         cfg: Config = Depends(get_config)):
    """Access-code self-enrollment: the code determines role + institution."""
    code = db.scalar(select(AccessCode).where(AccessCode.code == body.code)
                     .with_for_update())
    if code is None:
        raise HTTPException(status_code=404, detail="Unknown access code")
    if code.uses_remaining < 1:
        raise HTTPException(status_code=400, detail="Access code exhausted")
    if code.expires_at is not None and code.expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Access code expired")
    if db.scalar(select(User).where(User.email == body.email.lower())) is not None:
        raise HTTPException(status_code=409, detail="Email already registered")

    user = User(email=body.email.lower(), role=code.role,
                institution_id=code.institution_id,
                password_hash=hash_password(body.password))
    db.add(user)
    db.flush()
    db.add(Membership(user_id=user.id, institution_id=code.institution_id,
                      role=code.role))
    code.uses_remaining -= 1
    log.info("auth.join", user_id=user.id, role=user.role,
             institution_id=code.institution_id)
    return TokenResponse(access_token=create_access_token(
        cfg.auth, user_id=user.id, role=user.role,
        institution_id=user.institution_id))


@router.get("/me", response_model=MeResponse)
def me(user: User = Depends(get_current_user)):
    return MeResponse(id=user.id, email=user.email, role=user.role,
                      institution_id=user.institution_id)
