"""Config loader — one YAML file selects all three plugin surfaces (§3).

Mirrors hyperscholar/core/config.py's ${VAR:default} interpolation pattern.
Deliberate deviations from the source:
  - Postgres-only: a memory:// DSN is a validation error (§5).
  - No fail_markers: refusal detection must be structural, never
    substring-matching (§12).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

_ENV_RE = re.compile(r"\$\{([A-Z0-9_]+)(?::([^}]*))?\}")

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"


def _interp(value):
    """${VAR} / ${VAR:default} environment interpolation, recursively."""
    if isinstance(value, str):
        def sub(m):
            return os.environ.get(m.group(1), m.group(2) if m.group(2) is not None else "")
        return _ENV_RE.sub(sub, value)
    if isinstance(value, dict):
        return {k: _interp(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_interp(v) for v in value]
    return value


class ConfigError(ValueError):
    """Raised when config is structurally invalid. Fail at startup, not mid-request."""


@dataclass
class AppConfig:
    name: str = "schola-ai"
    log_level: str = "INFO"


@dataclass
class StoreConfig:
    dsn: str = "postgresql+psycopg://schola:schola@localhost:5432/schola"
    vector_dim: int = 1024


@dataclass
class RAGConfig:
    strategy: str = "cograg_official"
    top_k: int = 60
    min_sources: int = 1


@dataclass
class DeliveryConfig:
    default_mode: str = "text_lesson"


@dataclass
class PedagogyConfig:
    strategy: str = "kolb_disability_v1"


@dataclass
class EmbeddingConfig:
    model: str = "BAAI/bge-m3"
    dim: int = 1024
    device: str = "auto"
    batch_size: int = 8
    max_token_size: int = 8192


@dataclass
class LLMProviderConfig:
    name: str = "deepseek"
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-chat"
    api_key_env: str = "DEEPSEEK_API_KEY"


@dataclass
class LLMConfig:
    providers: list[LLMProviderConfig] = field(default_factory=list)


@dataclass
class AuthConfig:
    jwt_secret: str = "dev-only-secret-0000000000000000-change-in-production"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60


@dataclass
class LimitsConfig:
    """Abuse/cost guardrails (Phase I) — every field is opt-out via 0, so an
    existing deployment that hasn't set these keeps today's unlimited behavior
    until it deliberately turns a limit on."""
    # Per-user requests to an LLM-backed endpoint per window; 0 disables.
    llm_requests_per_window: int = 20
    window_seconds: int = 300
    # Hard cap on upload size; 0 disables.
    upload_max_mb: int = 25
    # Cumulative estimated spend (core.usage.UsageMeter, same estimate
    # /admin/usage reports) since the last reset before new LLM calls are
    # refused; 0 disables. Not a calendar-day cap — it tracks the same
    # since-last-reset window /admin/usage already shows.
    budget_usd: float = 0.0


@dataclass
class Config:
    app: AppConfig = field(default_factory=AppConfig)
    store: StoreConfig = field(default_factory=StoreConfig)
    rag: RAGConfig = field(default_factory=RAGConfig)
    delivery: DeliveryConfig = field(default_factory=DeliveryConfig)
    pedagogy: PedagogyConfig = field(default_factory=PedagogyConfig)
    embedding: EmbeddingConfig = field(default_factory=EmbeddingConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    auth: AuthConfig = field(default_factory=AuthConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    # Runtime working dir: vendored RAG engine index files + uploaded corpus
    # files live here (the strategies use file storage, not Postgres — §5's
    # Postgres-only applies to the shared content layer, Phase 2 note).
    working_dir: str = "./schola_runtime"
    # Strategy-runtime state (file-based indexes of vendored engines).
    working_dir: str = "./schola_runtime"


def _validate(cfg: Config) -> Config:
    if not cfg.store.dsn.startswith(("postgresql://", "postgresql+")):
        raise ConfigError(
            f"store.dsn must be a PostgreSQL DSN (got '{cfg.store.dsn[:24]}…'). "
            "memory:// is testbed-only and not supported in Schola AI (§5).")
    for label, value in (("rag.strategy", cfg.rag.strategy),
                         ("delivery.default_mode", cfg.delivery.default_mode),
                         ("pedagogy.strategy", cfg.pedagogy.strategy)):
        if not value or not isinstance(value, str):
            raise ConfigError(f"{label} must be a non-empty string.")
    if cfg.store.vector_dim != cfg.embedding.dim:
        # keep dims in sync: vector store dimension must equal embedder output
        cfg.store.vector_dim = cfg.embedding.dim
    if len(cfg.auth.jwt_secret.encode()) < 32:
        raise ConfigError(
            "auth.jwt_secret must be at least 32 bytes for HS256 (RFC 7518). "
            "Generate one: python -c \"import secrets; print(secrets.token_urlsafe(48))\"")
    return cfg


def load_config(path: str | Path | None = None) -> Config:
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    raw = {}
    if p.exists():
        raw = _interp(yaml.safe_load(p.read_text(encoding="utf-8")) or {})

    raw_llm = dict(raw.get("llm", {}))
    providers = [LLMProviderConfig(**pr) for pr in raw_llm.pop("providers", [])]

    cfg = Config(
        app=AppConfig(**raw.get("app", {})),
        store=StoreConfig(**raw.get("store", {})),
        rag=RAGConfig(**raw.get("rag", {})),
        delivery=DeliveryConfig(**raw.get("delivery", {})),
        pedagogy=PedagogyConfig(**raw.get("pedagogy", {})),
        embedding=EmbeddingConfig(**raw.get("embedding", {})),
        llm=LLMConfig(providers=providers),
        auth=AuthConfig(**raw.get("auth", {})),
        limits=LimitsConfig(**raw.get("limits", {})),
        working_dir=str((p.parent / str(raw.get("working_dir", "./schola_runtime"))
                         .lstrip("./")).resolve()),
    )
    return _validate(cfg)
