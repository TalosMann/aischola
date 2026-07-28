"""Server-rendered UI (§8) — Jinja2 pages + cookie login.

Design: GET pages render current data server-side (read-only). Mutations
(upload, chat, lesson, generate/take test, profile, create corpus/test/codes)
reuse the JSON API via same-origin fetch (the HttpOnly cookie authenticates
those calls) — so there is ONE implementation of each action, not two.
Teacher UI and student UI are separate template trees so either can be
restyled/replaced independently (ADR 0002 modularity).
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import COOKIE_NAME, get_config, get_db
from core.config import Config
from core.security import (TokenError, create_access_token, decode_access_token,
                          hash_password, verify_password)
from db.models import (Conversation, Corpus, Institution, Membership, Test,
                      TestAttempt, User)

router = APIRouter(tags=["web"])
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent
                                          / "frontend" / "templates"))


def _user(request: Request, db: Session, cfg: Config) -> User | None:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    try:
        payload = decode_access_token(cfg.auth, token)
    except TokenError:
        return None
    return db.get(User, int(payload["sub"]))


def _set_cookie(resp: RedirectResponse, cfg: Config, user: User) -> RedirectResponse:
    token = create_access_token(cfg.auth, user_id=user.id, role=user.role,
                                institution_id=user.institution_id)
    resp.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax",
                    max_age=cfg.auth.access_token_minutes * 60)
    return resp


def _home_for(user: User) -> str:
    return "/web/teacher" if user.role in ("teacher", "institution_admin") \
        else "/web/student"


# ── auth / onboarding ─────────────────────────────────────────────────────────

@router.get("/")
def root():
    return RedirectResponse("/web", status_code=307)


@router.get("/web", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_db),
          cfg: Config = Depends(get_config)):
    user = _user(request, db, cfg)
    if user is None:
        return RedirectResponse("/web/login", status_code=303)
    return RedirectResponse(_home_for(user), status_code=303)


@router.get("/web/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    bootstrapped = db.scalar(select(Institution.id).limit(1)) is not None
    return templates.TemplateResponse(request, "login.html",
                                      {"bootstrapped": bootstrapped})


@router.post("/web/login")
def login(request: Request, email: str = Form(...), password: str = Form(...),
          db: Session = Depends(get_db), cfg: Config = Depends(get_config)):
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(request, "login.html",
                                          {"error": "Invalid credentials",
                                           "bootstrapped": True}, status_code=401)
    return _set_cookie(RedirectResponse(_home_for(user), status_code=303), cfg, user)


@router.get("/web/logout")
def logout():
    resp = RedirectResponse("/web/login", status_code=303)
    resp.delete_cookie(COOKIE_NAME)
    return resp


@router.post("/web/bootstrap")
def bootstrap(request: Request, institution_name: str = Form(...),
              email: str = Form(...), password: str = Form(...),
              db: Session = Depends(get_db), cfg: Config = Depends(get_config)):
    if db.scalar(select(Institution.id).limit(1)) is not None:
        return RedirectResponse("/web/login", status_code=303)
    inst = Institution(name=institution_name)
    db.add(inst)
    db.flush()
    admin = User(email=email.lower(), role="institution_admin",
                 institution_id=inst.id, password_hash=hash_password(password))
    db.add(admin)
    db.flush()
    db.add(Membership(user_id=admin.id, institution_id=inst.id,
                      role="institution_admin"))
    db.commit()
    return _set_cookie(RedirectResponse("/web/teacher", status_code=303), cfg, admin)


@router.post("/web/join")
def join(request: Request, code: str = Form(...), email: str = Form(...),
         password: str = Form(...), db: Session = Depends(get_db),
         cfg: Config = Depends(get_config)):
    from db.models import AccessCode
    from datetime import datetime, timezone
    ac = db.scalar(select(AccessCode).where(AccessCode.code == code).with_for_update())
    err = None
    if ac is None:
        err = "Unknown access code"
    elif ac.uses_remaining < 1:
        err = "Access code exhausted"
    elif ac.expires_at is not None and ac.expires_at <= datetime.now(timezone.utc):
        err = "Access code expired"
    elif db.scalar(select(User).where(User.email == email.lower())):
        err = "Email already registered"
    if err:
        return templates.TemplateResponse(request, "login.html",
                                          {"error": err, "bootstrapped": True},
                                          status_code=400)
    user = User(email=email.lower(), role=ac.role, institution_id=ac.institution_id,
                password_hash=hash_password(password))
    db.add(user)
    db.flush()
    db.add(Membership(user_id=user.id, institution_id=ac.institution_id, role=ac.role))
    ac.uses_remaining -= 1
    db.commit()
    return _set_cookie(RedirectResponse(_home_for(user), status_code=303), cfg, user)


# ── teacher ───────────────────────────────────────────────────────────────────

def _require(request, db, cfg, roles):
    user = _user(request, db, cfg)
    if user is None:
        return None, RedirectResponse("/web/login", status_code=303)
    if user.role not in roles:
        return None, RedirectResponse(_home_for(user), status_code=303)
    return user, None


@router.get("/web/teacher", response_class=HTMLResponse)
def teacher_home(request: Request, db: Session = Depends(get_db),
                 cfg: Config = Depends(get_config)):
    user, redirect = _require(request, db, cfg, ("teacher", "institution_admin"))
    if redirect:
        return redirect
    corpuses = db.scalars(select(Corpus)
                          .where(Corpus.institution_id == user.institution_id)
                          .order_by(Corpus.created_at.desc())).all()
    tests = db.scalars(select(Test)
                       .where(Test.institution_id == user.institution_id)
                       .where(Test.origin == "teacher")
                       .order_by(Test.created_at.desc())).all()
    llm_ready = request.app.state.provider.llm_available()
    return templates.TemplateResponse(request, "teacher.html",
                                      {"user": user, "corpuses": corpuses,
                                       "tests": tests, "llm_ready": llm_ready})


@router.get("/web/teacher/tests/{test_id}/results", response_class=HTMLResponse)
def teacher_results(test_id: int, request: Request, db: Session = Depends(get_db),
                    cfg: Config = Depends(get_config)):
    user, redirect = _require(request, db, cfg, ("teacher", "institution_admin"))
    if redirect:
        return redirect
    test = db.get(Test, test_id)
    if test is None or test.institution_id != user.institution_id:
        return RedirectResponse("/web/teacher", status_code=303)
    attempts = db.scalars(select(TestAttempt).where(TestAttempt.test_id == test_id)
                          .order_by(TestAttempt.submitted_at.desc())).all()
    return templates.TemplateResponse(request, "teacher_results.html",
                                      {"user": user, "test": test, "attempts": attempts})


# ── student ───────────────────────────────────────────────────────────────────

@router.get("/web/student", response_class=HTMLResponse)
def student_home(request: Request, db: Session = Depends(get_db),
                 cfg: Config = Depends(get_config)):
    user, redirect = _require(request, db, cfg, ("student", "teacher", "institution_admin"))
    if redirect:
        return redirect
    convos = db.scalars(select(Conversation).where(Conversation.user_id == user.id)
                        .order_by(Conversation.created_at.desc())).all()
    tests = db.scalars(
        select(Test).where(Test.institution_id == user.institution_id)
        .where((Test.target_student_id.is_(None)) | (Test.target_student_id == user.id))
        .order_by(Test.created_at.desc())).all()
    return templates.TemplateResponse(request, "student.html",
                                      {"user": user, "conversations": convos,
                                       "tests": tests})


@router.get("/web/student/chat", response_class=HTMLResponse)
def student_chat(request: Request, db: Session = Depends(get_db),
                 cfg: Config = Depends(get_config)):
    user, redirect = _require(request, db, cfg, ("student", "teacher", "institution_admin"))
    if redirect:
        return redirect
    return templates.TemplateResponse(request, "chat.html", {"user": user})


@router.get("/web/student/lesson", response_class=HTMLResponse)
def student_lesson(request: Request, db: Session = Depends(get_db),
                   cfg: Config = Depends(get_config)):
    user, redirect = _require(request, db, cfg, ("student", "teacher", "institution_admin"))
    if redirect:
        return redirect
    return templates.TemplateResponse(request, "lesson.html", {"user": user})


@router.get("/web/student/tests", response_class=HTMLResponse)
def student_tests(request: Request, db: Session = Depends(get_db),
                  cfg: Config = Depends(get_config)):
    user, redirect = _require(request, db, cfg, ("student", "teacher", "institution_admin"))
    if redirect:
        return redirect
    tests = db.scalars(
        select(Test).where(Test.institution_id == user.institution_id)
        .where((Test.target_student_id.is_(None)) | (Test.target_student_id == user.id))
        .order_by(Test.created_at.desc())).all()
    return templates.TemplateResponse(request, "tests.html",
                                      {"user": user, "tests": tests})


@router.get("/web/student/tests/{test_id}", response_class=HTMLResponse)
def student_take_test(test_id: int, request: Request, db: Session = Depends(get_db),
                      cfg: Config = Depends(get_config)):
    user, redirect = _require(request, db, cfg, ("student", "teacher", "institution_admin"))
    if redirect:
        return redirect
    return templates.TemplateResponse(request, "take_test.html",
                                      {"user": user, "test_id": test_id})


@router.get("/web/student/profile", response_class=HTMLResponse)
def student_profile(request: Request, db: Session = Depends(get_db),
                    cfg: Config = Depends(get_config)):
    user, redirect = _require(request, db, cfg, ("student", "teacher", "institution_admin"))
    if redirect:
        return redirect
    return templates.TemplateResponse(request, "profile.html", {"user": user})
