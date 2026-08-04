"""Student-profile persistence helpers bridging the DB and the pedagogy layer.

`to_dataclass` converts the ORM row into the core.types.StudentProfile the
PedagogyStrategy.adapt() contract expects. `load_profile` fetches (or returns an
empty default for) a student. These are READ paths — declared_disabilities are
only ever written by the profile endpoints (teacher/student), never here and
never by inference (§12).
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from core.types import StudentProfile as ProfileDC
from db.models import StudentProfile as ProfileORM


def to_dataclass(user_id: int, orm: ProfileORM | None) -> ProfileDC:
    if orm is None:
        return ProfileDC(user_id=str(user_id))
    return ProfileDC(
        user_id=str(user_id),
        kolb_position=orm.kolb_position or "",
        declared_disabilities=list(orm.declared_disabilities or []),
        modality_preference=orm.modality_preference or "",
        education_level=orm.education_level or "high_school",
        interaction_history=dict(orm.interaction_history or {}),
    )


def load_profile(db: Session, user_id: int) -> ProfileDC:
    return to_dataclass(user_id, db.get(ProfileORM, user_id))
