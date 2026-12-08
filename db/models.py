"""SQLAlchemy models — the full §7 application schema.

Notes:
  - The `shared.*` content schema and per-strategy structure schemas are NOT
    here — they belong to the ported storage layer and land in Phase 2.
  - `memberships` exists alongside users.institution_id (multi-tenant-ready,
    §5): v1 writes one membership row per user, the UI never exposes more.
  - Roles/statuses are VARCHAR + CHECK (native_enum=False) so adding a value
    is an ALTER, not a type migration.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (Boolean, CheckConstraint, DateTime, Enum, ForeignKey,
                        Integer, String, Text, UniqueConstraint)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


ROLES = ("institution_admin", "teacher", "student")
CORPUS_STATUSES = ("indexing", "ready", "failed")
SUBMISSION_STATUSES = ("pending", "approved", "rejected")
CHAT_ROLES = ("user", "assistant")
QUESTION_TYPES = ("mcq", "short_answer")
TEST_ORIGINS = ("teacher", "generated")
# Where a LearningEvidence row came from. VARCHAR + CHECK, so adding a surface
# (e.g. "chat") is an ALTER, not a type migration.
EVIDENCE_SOURCES = ("session_step", "review", "diagnostic", "test_attempt",
                    "explain_back", "chat")
# Phase J — RAG-strategy learning-outcomes experiments.
EXPERIMENT_STATUSES = ("building", "active", "paused", "completed", "failed")
TEST_PHASES = ("pre", "post")
BUILD_STATUSES = ("building", "ready", "failed")


class Base(DeclarativeBase):
    pass


class Institution(Base):
    __tablename__ = "institutions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)
    settings: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    institution_id: Mapped[int | None] = mapped_column(
        ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True)
    role: Mapped[str] = mapped_column(
        Enum(*ROLES, name="user_role", native_enum=False), nullable=False)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    # OPEN (§13): OAuth/SSO not built in v1; this column keeps it un-precluded.
    auth_provider: Mapped[str] = mapped_column(String(32), default="local",
                                               nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


class AccessCode(Base):
    __tablename__ = "access_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    role: Mapped[str] = mapped_column(
        Enum(*ROLES, name="access_code_role", native_enum=False), nullable=False)
    uses_remaining: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                        nullable=True)

    __table_args__ = (CheckConstraint("uses_remaining >= 0",
                                      name="ck_access_codes_uses_nonneg"),)


class Membership(Base):
    __tablename__ = "memberships"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(
        Enum(*ROLES, name="membership_role", native_enum=False), nullable=False)


class Corpus(Base):
    __tablename__ = "corpuses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        Enum(*CORPUS_STATUSES, name="corpus_status", native_enum=False),
        default="indexing", nullable=False)
    # The RAG strategy this corpus is indexed with (Phase E). Two-phase (Phase F):
    # a fast `vector` index is always built first (usable immediately); if this is
    # a graph strategy it ALSO builds in the background — `graph_status` tracks it.
    rag_strategy: Mapped[str] = mapped_column(String(64), default="cograg_safe",
                                              nullable=False)
    # none (vector-only) | building | ready | failed  — the background graph build.
    graph_status: Mapped[str] = mapped_column(String(16), default="none",
                                              nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


class CorpusDocument(Base):
    __tablename__ = "corpus_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    corpus_id: Mapped[int] = mapped_column(
        ForeignKey("corpuses.id", ondelete="CASCADE"), nullable=False)
    source_ref: Mapped[str] = mapped_column(Text, nullable=False)
    ingested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                         nullable=True)


class CorpusTopic(Base):
    """A node in a corpus's generated lesson structure (a topic tree). Feeds the
    Poincaré ball. Generated when the corpus finishes indexing; regenerated
    (replaced) on each successful ingest."""
    __tablename__ = "corpus_topics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    corpus_id: Mapped[int] = mapped_column(
        ForeignKey("corpuses.id", ondelete="CASCADE"), nullable=False)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("corpus_topics.id", ondelete="CASCADE"), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


class TopicContent(Base):
    """Precomputed grounded lesson content per (topic, level, strategy) — the
    warm cache (Phase D-4). Filled at topic-map build (background); sessions/games
    serve from here instantly and fall back to live synthesis, which backfills
    this table, on a miss. Rows cascade away when a topic is replaced on rebuild."""
    __tablename__ = "topic_content"
    __test__ = False

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(
        ForeignKey("corpus_topics.id", ondelete="CASCADE"), nullable=False)
    level: Mapped[str] = mapped_column(String(32), nullable=False)     # education level
    strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    script: Mapped[str] = mapped_column(Text, default="", nullable=False)
    qa_pairs: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    sequence: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    # Real people named in the source (historical-figure chat, Phase H).
    # NULL = never extracted (pre-H row → backfilled at next session start);
    # [] = extracted, none named.
    figures: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    source: Mapped[str] = mapped_column(Text, default="", nullable=False)  # retrieved context
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("topic_id", "level", "strategy",
                                       name="uq_topic_content"),)


class CorpusSubmission(Base):
    __tablename__ = "corpus_submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    corpus_id: Mapped[int] = mapped_column(
        ForeignKey("corpuses.id", ondelete="CASCADE"), nullable=False)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    doc_ref: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Enum(*SUBMISSION_STATUSES, name="submission_status", native_enum=False),
        default="pending", nullable=False)
    reviewed_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                         nullable=True)


class StudentProfile(Base):
    __tablename__ = "student_profiles"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    kolb_position: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    # Declared only — teacher/student-written, NEVER inferred (§12).
    declared_disabilities: Mapped[list] = mapped_column(JSONB, default=list,
                                                        nullable=False)
    modality_preference: Mapped[str] = mapped_column(String(64), default="",
                                                     nullable=False)
    # Depth/vocabulary level for explanations (Phase D): kindergarten →
    # elementary → middle_school → high_school (default) → college.
    education_level: Mapped[str] = mapped_column(String(32), default="high_school",
                                                 nullable=False)
    interaction_history: Mapped[dict] = mapped_column(JSONB, default=dict,
                                                      nullable=False)


class Query(Base):
    __tablename__ = "queries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    namespace: Mapped[str] = mapped_column(String(64), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    rag_strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    out_of_scope: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


class Lesson(Base):
    __tablename__ = "lessons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    query_id: Mapped[int] = mapped_column(
        ForeignKey("queries.id", ondelete="CASCADE"), nullable=False)
    delivery_mode: Mapped[str] = mapped_column(String(64), nullable=False)
    pedagogy_strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


# ─── Chat (Phase A — multi-turn grounded learning) ───────────────────────────
class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    namespace: Mapped[str] = mapped_column(String(64), nullable=False)
    rag_strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(
        Enum(*CHAT_ROLES, name="chat_role", native_enum=False), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # assistant-turn grounding metadata (null/default for user turns)
    source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    out_of_scope: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sources: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


# ─── Assessment (Phase B — teacher + system-generated tests, grading) ────────
class Test(Base):
    __tablename__ = "tests"
    __test__ = False        # not a pytest test class (name-prefix collision)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    origin: Mapped[str] = mapped_column(
        Enum(*TEST_ORIGINS, name="test_origin", native_enum=False), nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # Set for a system-generated personalized test targeted at one student;
    # NULL for a teacher test available to the whole institution.
    target_student_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    rag_strategy: Mapped[str | None] = mapped_column(String(64), nullable=True)
    difficulty: Mapped[str] = mapped_column(String(32), default="intermediate",
                                            nullable=False)
    # Set only for an experiment pre/post test (Phase J); NULL for every other
    # test — additive, zero behavior change for existing rows.
    experiment_id: Mapped[int | None] = mapped_column(
        ForeignKey("experiments.id", ondelete="CASCADE"), nullable=True)
    phase: Mapped[str | None] = mapped_column(
        Enum(*TEST_PHASES, name="test_phase", native_enum=False), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


class TestQuestion(Base):
    __tablename__ = "test_questions"
    __test__ = False

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    test_id: Mapped[int] = mapped_column(
        ForeignKey("tests.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    qtype: Mapped[str] = mapped_column(
        Enum(*QUESTION_TYPES, name="question_type", native_enum=False), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)      # expected answer
    options: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)  # mcq choices
    # Structure-node id ("t{id}") this question targets — set only for an
    # experiment pre/post test (Phase J), so AttemptAnswer → TestQuestion.topic_id
    # → TestAttempt can be sliced per topic for per-arm gain. Not an FK — same
    # pattern as ReviewItem.topic_id (outlives the topic it was asked about).
    topic_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class TestAttempt(Base):
    __tablename__ = "test_attempts"
    __test__ = False

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    test_id: Mapped[int] = mapped_column(
        ForeignKey("tests.id", ondelete="CASCADE"), nullable=False)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    score: Mapped[float] = mapped_column(default=0.0, nullable=False)
    max_score: Mapped[float] = mapped_column(default=0.0, nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                   default=_utcnow, nullable=False)


class AttemptAnswer(Base):
    __tablename__ = "attempt_answers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    attempt_id: Mapped[int] = mapped_column(
        ForeignKey("test_attempts.id", ondelete="CASCADE"), nullable=False)
    question_id: Mapped[int] = mapped_column(
        ForeignKey("test_questions.id", ondelete="CASCADE"), nullable=False)
    response: Mapped[str] = mapped_column(Text, default="", nullable=False)
    awarded: Mapped[float] = mapped_column(default=0.0, nullable=False)
    correct: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    feedback: Mapped[str] = mapped_column(Text, default="", nullable=False)


# ─── Spaced-repetition review queue (Phase D-1) ──────────────────────────────
class ReviewItem(Base):
    """A Q&A the student got wrong, scheduled for spaced review (Leitner boxes).
    A correct review promotes the box (longer interval); a miss resets to box 1.
    `topic_id` matches the Poincaré structure node id (e.g. "t123")."""
    __tablename__ = "review_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    topic_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    distractors: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    cognitive: Mapped[str] = mapped_column(String(32), default="recall", nullable=False)
    box: Mapped[int] = mapped_column(Integer, default=1, nullable=False)     # Leitner 1..5
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                             default=_utcnow, nullable=False)
    misses: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    seen: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                          nullable=True)


# ─── Adaptive learning sessions (Phase D-2) ──────────────────────────────────
SESSION_STATUSES = ("active", "completed", "abandoned")


class LearningSession(Base):
    """An interleaved learn→game→adapt session for one concept. Synthesized ONCE
    (content held here); each step is materialized from it. `plan` is the ordered
    list of step kinds; a focused re-explanation may be inserted on misses."""
    __tablename__ = "learning_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    topic_text: Mapped[str] = mapped_column(String(255), nullable=False)
    topic_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # structure node id
    rag_strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    plan: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)   # ordered step kinds
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(
        Enum(*SESSION_STATUSES, name="session_status", native_enum=False),
        default="active", nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)  # LessonContent + source
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                          nullable=True)


class SessionStep(Base):
    __tablename__ = "session_steps"
    __test__ = False        # not a pytest class

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("learning_sessions.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)   # explain | <game> | explain_focus
    cognitive: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)   # what the frontend renders
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)            # {correct,total,missed}
    correct: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                          nullable=True)


# ─── Learning evidence (Phase G) ─────────────────────────────────────────────
class LearningEvidence(Base):
    """One immutable observation of what a student demonstrated on one topic.

    The mastery map on StudentProfile.interaction_history is a derived CACHE of
    these rows (fast to read for colouring the ball); this table is the record.
    Append-only — never updated, never deleted while the student exists — so
    mastery can be replayed under a changed formula and any level is auditable.

    `placement` marks a ratio-based initial estimate (the general-overview
    diagnostic), which sets a level outright rather than folding into the
    cognitive gates; see assessment/evidence.py::rebuild_mastery.
    """
    __tablename__ = "learning_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    topic_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    topic_title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    cognitive: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    source: Mapped[str] = mapped_column(
        Enum(*EVIDENCE_SOURCES, name="evidence_source", native_enum=False),
        nullable=False)
    # Row id in the source table (session_steps / review_items / test_attempts).
    # Not an FK: evidence outlives the activity it came from.
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    correct: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    placement: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Named misconception, when the grader could identify one (Phase G-2).
    misconception: Mapped[str] = mapped_column(Text, default="", nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


# ─── RAG-strategy learning-outcomes experiments (Phase J) ────────────────────
class Experiment(Base):
    """A randomized within-subject comparison of RAG strategies on one corpus's
    content. `arms` is immutable once created — assignments are persisted, not
    recomputed, so editing the arm list after assignments exist would make
    pick_arm's indexing inconsistent between old and new assignments."""
    __tablename__ = "experiments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    corpus_id: Mapped[int] = mapped_column(
        ForeignKey("corpuses.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    arms: Mapped[list] = mapped_column(JSONB, nullable=False)   # ordered strategy keys
    status: Mapped[str] = mapped_column(
        Enum(*EXPERIMENT_STATUSES, name="experiment_status", native_enum=False),
        default="building", nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)


class ExperimentAssignment(Base):
    """Stable, per-(student, topic) random arm assignment — created once on
    first exposure, never changed. `topic_id` is the structure-node string
    ("t{CorpusTopic.id}"), the same form LearningEvidence/ReviewItem already
    use, so every outcome measure joins back to this table on
    (student_id, topic_id) without any translation."""
    __tablename__ = "experiment_assignments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    experiment_id: Mapped[int] = mapped_column(
        ForeignKey("experiments.id", ondelete="CASCADE"), nullable=False)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    topic_id: Mapped[str] = mapped_column(String(64), nullable=False)
    arm: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("experiment_id", "student_id", "topic_id",
                                       name="uq_experiment_assignment"),)


class CorpusStrategyBuild(Base):
    """Tracks EXTRA strategy indices built against a corpus for an experiment,
    beyond the one primary build Corpus.graph_status already tracks. Corpus
    itself is never touched by this — every non-experiment corpus/chat path is
    unaffected."""
    __tablename__ = "corpus_strategy_builds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    corpus_id: Mapped[int] = mapped_column(
        ForeignKey("corpuses.id", ondelete="CASCADE"), nullable=False)
    strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        Enum(*BUILD_STATUSES, name="corpus_strategy_build_status", native_enum=False),
        default="building", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("corpus_id", "strategy",
                                       name="uq_corpus_strategy_build"),)


# ─── Feedback (Phase K — friends/beta test) ──────────────────────────────────
FEEDBACK_CONTEXTS = ("general", "chat", "lesson", "session", "diagnostic",
                    "assessment", "history_chat")


class Feedback(Base):
    """A piece of structured feedback from a beta user — always-available
    widget, not tied to any one feature. `context`/`context_id` are a loose,
    non-FK pointer (a topic id, session id, conversation id as a plain string)
    so feedback outlives whatever it was about; `page` is the URL path the
    user was on, for when context isn't explicit."""
    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    context: Mapped[str] = mapped_column(
        Enum(*FEEDBACK_CONTEXTS, name="feedback_context", native_enum=False),
        default="general", nullable=False)
    context_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    page: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    # 1-5, or NULL for a comment-only submission (no forced rating).
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 default=_utcnow, nullable=False)

    __table_args__ = (CheckConstraint("rating IS NULL OR (rating BETWEEN 1 AND 5)",
                                      name="ck_feedback_rating_range"),)
