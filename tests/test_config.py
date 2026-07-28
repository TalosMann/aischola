"""Phase 0: config loads and validates (exit criteria, §10)."""
import os

import pytest

from core.config import ConfigError, _interp, load_config


def test_default_config_loads_and_validates():
    cfg = load_config()
    # Default is the grounded, gate-passing pipeline (picker offers the rest).
    assert cfg.rag.strategy == "cograg_safe"
    assert cfg.delivery.default_mode == "text_lesson"
    assert cfg.pedagogy.strategy == "kolb_disability_v1"
    assert cfg.store.dsn.startswith("postgresql")


def test_env_interpolation_default():
    assert _interp("${SCHOLA_TEST_UNSET_VAR:fallback}") == "fallback"


def test_env_interpolation_set(monkeypatch):
    monkeypatch.setenv("SCHOLA_TEST_VAR", "live-value")
    assert _interp("${SCHOLA_TEST_VAR:fallback}") == "live-value"


def test_memory_dsn_rejected(tmp_path):
    bad = tmp_path / "config.yaml"
    bad.write_text("store:\n  dsn: memory://\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="PostgreSQL"):
        load_config(bad)


def test_short_jwt_secret_rejected(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("auth:\n  jwt_secret: too-short\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="32 bytes"):
        load_config(p)


def test_vector_dim_synced_to_embedding_dim(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(
        "store:\n  dsn: postgresql+psycopg://u:p@h/db\n  vector_dim: 42\n"
        "embedding:\n  dim: 1024\n",
        encoding="utf-8")
    cfg = load_config(p)
    assert cfg.store.vector_dim == 1024
