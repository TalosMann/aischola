"""Student-profile endpoints (§6.3, §12).

Profiles hold kolb_position, modality_preference, and declared_disabilities.
Declared disabilities are WRITE-ONLY by the student themselves or a teacher/
admin in their institution, READ by the pedagogy layer, and NEVER written by
any inference/ML process — a product/ethics requirement (§12). These endpoints
are the only writers; the pedagogy layer only reads.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.deps import get_db, get_current_user, require_role
from core.logging import get_logger
from db.models import StudentProfile, User

router = APIRouter(prefix="/profiles", tags=["profiles"])
log = get_logger("schola.profiles")


EDUCATION_LEVELS = ("kindergarten", "elementary", "middle_school",
                    "high_school", "college")


class ProfileBody(BaseModel):
    kolb_position: str = Field(default="", max_length=64)
    modality_preference: str = Field(default="", max_length=64)
    declared_disabilities: list[str] = Field(default_factory=list)
    education_level: str = Field(default="high_school", max_length=32)


class ProfileResponse(BaseModel):
    user_id: int
    kolb_position: str
    modality_preference: str
    declared_disabilities: list[str]
    education_level: str


def _resp(user_id: int, p: StudentProfile | None) -> ProfileResponse:
    if p is None:
        return ProfileResponse(user_id=user_id, kolb_position="",
                               modality_preference="", declared_disabilities=[],
                               education_level="high_school")
    return ProfileResponse(user_id=user_id, kolb_position=p.kolb_position,
                           modality_preference=p.modality_preference,
                           declared_disabilities=list(p.declared_disabilities or []),
                           education_level=p.education_level or "high_school")


def _upsert(db: Session, user_id: int, body: ProfileBody) -> StudentProfile:
    p = db.get(StudentProfile, user_id)
    if p is None:
        p = StudentProfile(user_id=user_id)
        db.add(p)
    p.kolb_position = body.kolb_position
    p.modality_preference = body.modality_preference
    p.declared_disabilities = body.declared_disabilities   # declared only (§12)
    p.education_level = (body.education_level if body.education_level in EDUCATION_LEVELS
                        else "high_school")
    db.flush()
    return p


# ── student self-service ─────────────────────────────────────────────────────

@router.get("/me", response_model=ProfileResponse)
def get_my_profile(db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    return _resp(user.id, db.get(StudentProfile, user.id))


@router.put("/me", response_model=ProfileResponse)
def update_my_profile(body: ProfileBody, db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    p = _upsert(db, user.id, body)
    log.info("profile.self_updated", user_id=user.id,
             has_disabilities=bool(body.declared_disabilities))
    return _resp(user.id, p)


# ── teacher / admin managing a student in their institution ──────────────────

def _same_institution_student(db: Session, target_id: int, actor: User) -> User:
    target = db.get(User, target_id)
    if target is None or target.institution_id != actor.institution_id:
        raise HTTPException(status_code=404, detail="User not found")
    return target


@router.get("/{user_id}", response_model=ProfileResponse)
def get_student_profile(user_id: int, db: Session = Depends(get_db),
                        actor: User = Depends(require_role("teacher", "institution_admin"))):
    _same_institution_student(db, user_id, actor)
    return _resp(user_id, db.get(StudentProfile, user_id))


@router.put("/{user_id}", response_model=ProfileResponse)
def set_student_profile(user_id: int, body: ProfileBody,
                        db: Session = Depends(get_db),
                        actor: User = Depends(require_role("teacher", "institution_admin"))):
    _same_institution_student(db, user_id, actor)
    p = _upsert(db, user_id, body)
    log.info("profile.teacher_updated", user_id=user_id, by=actor.id,
             has_disabilities=bool(body.declared_disabilities))
    return _resp(user_id, p)
