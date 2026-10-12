"""Phase I: abuse/cost guardrails exercised through the real HTTP stack —
upload size rejection and the rate limiter's 429 on the actual dependency
chain (api.deps.rate_limited). Unit coverage for the pieces themselves lives
in test_ratelimit.py, test_usage.py, and test_llm_budget.py; this file is
about the wiring: does swapping require_role → rate_limited on a live route
actually produce a 429, and does the upload cap actually reject a request.
"""
from __future__ import annotations

import pytest

from tests.doubles import FakeGroundedStrategy, FakeProvider


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


# ── rate limiting (api/deps.rate_limited) ─────────────────────────────────────

@pytest.fixture()
def tiny_rate_limit(client):
    """Shrink the window to 2 requests for this test only. The client and its
    student/teacher users are session-scoped (conftest.py), so teardown resets
    the LIMITER globally — leaving leftover counts would spuriously 429 later,
    unrelated tests that share the same student_ctx/teacher_ctx user."""
    from core.ratelimit import LIMITER
    cfg = client.app.state.cfg
    orig = (cfg.limits.llm_requests_per_window, cfg.limits.window_seconds)
    cfg.limits.llm_requests_per_window = 2
    cfg.limits.window_seconds = 300
    LIMITER.reset()
    yield
    cfg.limits.llm_requests_per_window, cfg.limits.window_seconds = orig
    LIMITER.reset()


@pytest.fixture()
def fake_query_provider(client):
    orig = client.app.state.provider
    client.app.state.provider = FakeProvider(FakeGroundedStrategy())
    yield
    client.app.state.provider = orig


def test_llm_backed_route_429s_after_the_window(client, student_ctx, tiny_rate_limit,
                                                fake_query_provider):
    tok = student_ctx["token"]
    body = {"text": "what is the powerhouse of the cell?"}
    r1 = client.post("/student/query", json=body, headers=_auth(tok))
    r2 = client.post("/student/query", json=body, headers=_auth(tok))
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text

    r3 = client.post("/student/query", json=body, headers=_auth(tok))
    assert r3.status_code == 429, r3.text
    assert "Retry-After" in r3.headers


def test_rate_limit_is_per_user_not_global(client, student_ctx, teacher_ctx,
                                           tiny_rate_limit, fake_query_provider):
    """A different user's own window is untouched by another user's usage —
    the limiter must key by user id, never a shared/global counter."""
    body = {"text": "what is the powerhouse of the cell?"}
    stok, ttok = student_ctx["token"], teacher_ctx["token"]
    client.post("/student/query", json=body, headers=_auth(stok))
    client.post("/student/query", json=body, headers=_auth(stok))
    assert client.post("/student/query", json=body,
                       headers=_auth(stok)).status_code == 429
    # the teacher's own budget is untouched by the student's usage
    assert client.post("/student/query", json=body,
                       headers=_auth(ttok)).status_code == 200


def test_disabled_rate_limit_never_429s(client, student_ctx, fake_query_provider):
    from core.ratelimit import LIMITER
    cfg = client.app.state.cfg
    orig = cfg.limits.llm_requests_per_window
    cfg.limits.llm_requests_per_window = 0
    LIMITER.reset()
    try:
        tok = student_ctx["token"]
        body = {"text": "what is the powerhouse of the cell?"}
        for _ in range(10):
            assert client.post("/student/query", json=body,
                               headers=_auth(tok)).status_code == 200
    finally:
        cfg.limits.llm_requests_per_window = orig
        LIMITER.reset()


# ── upload size cap (api/teacher.upload_document) ─────────────────────────────

@pytest.fixture()
def tiny_upload_limit(client):
    cfg = client.app.state.cfg
    orig = cfg.limits.upload_max_mb
    cfg.limits.upload_max_mb = 1
    yield
    cfg.limits.upload_max_mb = orig


def test_oversized_upload_rejected_and_corpus_untouched(client, teacher_ctx,
                                                        tiny_upload_limit, tmp_path):
    tok = teacher_ctx["token"]
    corpus_id = client.post("/teacher/corpuses", json={"name": "Big uploads"},
                            headers=_auth(tok)).json()["id"]
    big = tmp_path / "big.txt"
    big.write_bytes(b"x" * (2 * 1024 * 1024))          # 2 MB > the 1 MB cap
    with big.open("rb") as fh:
        r = client.post(f"/teacher/corpuses/{corpus_id}/documents",
                        files={"file": ("big.txt", fh, "text/plain")},
                        headers=_auth(tok))
    assert r.status_code == 413, r.text
    assert "1 MB" in r.json()["detail"]

    # rejected before any side effect — status/doc-count unchanged
    got = client.get(f"/teacher/corpuses/{corpus_id}", headers=_auth(tok)).json()
    assert got["status"] == "ready"
    assert got["document_count"] == 0


def test_upload_under_the_cap_still_succeeds(client, teacher_ctx, tiny_upload_limit,
                                             fake_query_provider, tmp_path):
    tok = teacher_ctx["token"]
    corpus_id = client.post("/teacher/corpuses", json={"name": "Small uploads"},
                            headers=_auth(tok)).json()["id"]
    small = tmp_path / "small.txt"
    small.write_text("A small note well under the cap.", encoding="utf-8")
    with small.open("rb") as fh:
        r = client.post(f"/teacher/corpuses/{corpus_id}/documents",
                        files={"file": ("small.txt", fh, "text/plain")},
                        headers=_auth(tok))
    assert r.status_code == 202, r.text


def test_disabled_upload_limit_allows_any_size(client, teacher_ctx,
                                              fake_query_provider, tmp_path):
    cfg = client.app.state.cfg
    orig = cfg.limits.upload_max_mb
    cfg.limits.upload_max_mb = 0
    try:
        tok = teacher_ctx["token"]
        corpus_id = client.post("/teacher/corpuses", json={"name": "Unbounded"},
                                headers=_auth(tok)).json()["id"]
        f = tmp_path / "note.txt"
        f.write_bytes(b"y" * (2 * 1024 * 1024))
        with f.open("rb") as fh:
            r = client.post(f"/teacher/corpuses/{corpus_id}/documents",
                            files={"file": ("note.txt", fh, "text/plain")},
                            headers=_auth(tok))
        assert r.status_code == 202, r.text
    finally:
        cfg.limits.upload_max_mb = orig
