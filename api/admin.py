"""Institution-admin endpoints: bootstrap, teacher accounts, access codes."""
from __future__ import annotations

import secrets
import string
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_db, require_role
from core.logging import get_logger
from core.security import hash_password
from db.models import AccessCode, Institution, Membership, User

router = APIRouter(prefix="/admin", tags=["admin"])
log = get_logger("schola.admin")

_CODE_ALPHABET = string.ascii_uppercase + string.digits


def _mint_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))


class BootstrapRequest(BaseModel):
    institution_name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    password: str = Field(min_length=8)


class BootstrapResponse(BaseModel):
    institution_id: int
    admin_user_id: int


class CreateTeacherRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)


class UserResponse(BaseModel):
    id: int
    email: str
    role: str
    institution_id: int | None


class CreateAccessCodeRequest(BaseModel):
    role: str = Field(pattern="^(teacher|student)$")
    uses_remaining: int = Field(default=1, ge=1, le=10_000)
    expires_at: datetime | None = None


class AccessCodeResponse(BaseModel):
    code: str
    role: str
    uses_remaining: int
    expires_at: datetime | None


@router.post("/bootstrap", response_model=BootstrapResponse, status_code=201)
def bootstrap(body: BootstrapRequest, db: Session = Depends(get_db)):
    """First-run setup: create the institution + its first admin.

    Unauthenticated by design, but only while the instance is empty — the
    moment any institution exists this endpoint is permanently 409.
    """
    if db.scalar(select(Institution.id).limit(1)) is not None:
        raise HTTPException(status_code=409,
                            detail="Instance already bootstrapped")
    inst = Institution(name=body.institution_name)
    db.add(inst)
    db.flush()
    admin = User(email=body.email.lower(), role="institution_admin",
                 institution_id=inst.id,
                 password_hash=hash_password(body.password))
    db.add(admin)
    db.flush()
    db.add(Membership(user_id=admin.id, institution_id=inst.id,
                      role="institution_admin"))
    log.info("admin.bootstrap", institution_id=inst.id, admin_user_id=admin.id)
    return BootstrapResponse(institution_id=inst.id, admin_user_id=admin.id)


@router.post("/teachers", response_model=UserResponse, status_code=201)
def create_teacher(body: CreateTeacherRequest, db: Session = Depends(get_db),
                   admin: User = Depends(require_role("institution_admin"))):
    if db.scalar(select(User).where(User.email == body.email.lower())) is not None:
        raise HTTPException(status_code=409, detail="Email already registered")
    teacher = User(email=body.email.lower(), role="teacher",
                   institution_id=admin.institution_id,
                   password_hash=hash_password(body.password))
    db.add(teacher)
    db.flush()
    db.add(Membership(user_id=teacher.id, institution_id=admin.institution_id,
                      role="teacher"))
    log.info("admin.create_teacher", teacher_id=teacher.id,
             institution_id=admin.institution_id, by=admin.id)
    return UserResponse(id=teacher.id, email=teacher.email, role=teacher.role,
                        institution_id=teacher.institution_id)


@router.post("/access-codes", response_model=AccessCodeResponse, status_code=201)
def create_access_code(
    body: CreateAccessCodeRequest, db: Session = Depends(get_db),
    creator: User = Depends(require_role("institution_admin", "teacher")),
):
    # Teachers may mint student codes only; admin may mint either.
    if body.role == "teacher" and creator.role != "institution_admin":
        raise HTTPException(status_code=403,
                            detail="Only institution_admin can mint teacher codes")
    ac = AccessCode(institution_id=creator.institution_id, code=_mint_code(),
                    role=body.role, uses_remaining=body.uses_remaining,
                    expires_at=body.expires_at)
    db.add(ac)
    db.flush()
    log.info("admin.create_access_code", role=body.role, by=creator.id,
             institution_id=creator.institution_id)
    return AccessCodeResponse(code=ac.code, role=ac.role,
                              uses_remaining=ac.uses_remaining,
                              expires_at=ac.expires_at)


# ─── LLM API usage metering (calls + tokens + estimated cost) ────────────────
@router.get("/usage")
def get_usage(input_rate: float = 0.27, output_rate: float = 1.10,
              _user: User = Depends(require_role("institution_admin", "teacher"))):
    """Actual LLM usage since the last reset — calls, prompt/completion tokens,
    and an estimated USD cost. Pass input_rate/output_rate (USD per 1M tokens)
    to match your provider's real prices."""
    from core.usage import METER
    return METER.snapshot(input_rate=input_rate, output_rate=output_rate)


@router.post("/usage/reset")
def reset_usage(_user: User = Depends(require_role("institution_admin", "teacher"))):
    """Zero the meter — call this right before indexing a corpus to measure that
    corpus's exact usage."""
    from core.usage import METER
    METER.reset()
    return {"reset": True}
