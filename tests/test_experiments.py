"""Phase J: client-level flow through the real HTTP stack — create an
experiment, confirm the background build + activation, confirm session-start
and test-generation resolve through the assigned arm, confirm pre/post tests
are correctly tagged, confirm the report endpoint shape.

TestClient runs FastAPI BackgroundTasks inline before a POST returns (same
behavior test_ingestion.py already relies on), so a status check immediately
after create_experiment_endpoint sees the FINISHED build, not "building".
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from core.types import Document, inst_ns
from db.models import Corpus, CorpusTopic, Experiment, ExperimentAssignment
from rag.strategies.no_rag import NoRAGStrategy
from tests.doubles import FakeGroundedStrategy, FakeLLM, FakeProvider

TOPIC_TITLE = "Electrical Resistance"
TOPIC_CONTENT = ("Electrical resistance opposes current flowing through a "
                 "conductor. Voltage equals current multiplied by resistance "
                 "according to fundamental circuit principles.")


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture()
def multi_strategy_provider(client):
    """Every arm backed by a fast fake — vector/cograg_safe/hyperrag all
    grounded against the same seeded content, no_rag ungrounded."""
    orig = client.app.state.provider
    grounded = FakeGroundedStrategy()
    base = NoRAGStrategy(llm_func=FakeLLM(default="[base] general answer."))
    # Topics are created directly in the DB by the fixtures below (no real
    # ingestion/structure-generation call happens in these tests) — the only
    # real LLM usage is MCQ question generation (generate_questions), so the
    # default response must match THAT shape, not generate_topics'.
    llm = FakeLLM(default='{"questions": [{"qtype": "mcq", "prompt": "p?", '
                          '"answer": "a", "options": ["a", "b", "c", "d"]}]}')
    client.app.state.provider = FakeProvider(
        by_key={"vector": grounded, "cograg_safe": grounded, "hyperrag": grounded,
               "no_rag": base}, llm=llm)
    yield grounded
    client.app.state.provider = orig


@pytest.fixture()
def ready_corpus_with_topic(client, teacher_ctx, multi_strategy_provider):
    """A ready corpus with one real topic and seeded, queryable content — built
    directly against the DB (mirrors test_structure.py's style) rather than
    through a real upload, since the fake provider is what answers queries."""
    inst = teacher_ctx["institution_id"]
    with client.app.state.sessionmaker() as db:
        corpus = Corpus(institution_id=inst, name="Circuits 101", status="ready",
                        rag_strategy="vector")
        db.add(corpus)
        db.flush()
        topic = CorpusTopic(corpus_id=corpus.id, title=TOPIC_TITLE, summary="")
        db.add(topic)
        db.commit()
        cid, tid = corpus.id, topic.id

    # build_extra_strategy_indices re-reads uploads/corpus_{id}/ from the REAL
    # filesystem (schola_runtime, shared with dev runs, not reset per test
    # session) — same hazard test_structure.py's test_rebuild_422_... already
    # documents. Clear any stray directory from an unrelated id collision, then
    # put real matching content there so the background build indexes the
    # right thing instead of whatever happened to be on disk.
    cfg = client.app.state.cfg
    uploads = Path(cfg.working_dir) / "uploads" / f"corpus_{cid}"
    shutil.rmtree(uploads, ignore_errors=True)
    uploads.mkdir(parents=True, exist_ok=True)
    (uploads / "material.txt").write_text(TOPIC_CONTENT, encoding="utf-8")

    multi_strategy_provider.store[inst_ns(inst)] = [Document(content=TOPIC_CONTENT,
                                                             title="circuits")]
    return cid, tid


def test_create_experiment_builds_and_activates(client, teacher_ctx,
                                                 ready_corpus_with_topic):
    corpus_id, _ = ready_corpus_with_topic
    tok = teacher_ctx["token"]
    r = client.post("/teacher/experiments", headers=_auth(tok),
                    json={"corpus_id": corpus_id, "name": "Strategy study",
                          "arms": ["vector", "cograg_safe", "hyperrag", "no_rag"]})
    assert r.status_code == 201, r.text
    body = r.json()
    # cograg_safe/hyperrag need building, so the CREATE response itself is
    # "building" — FastAPI serializes the response body BEFORE running
    # BackgroundTasks, so this is correct even though TestClient runs the task
    # inline moments later. A separate GET (like test_ingestion.py's upload
    # test) sees the finished state.
    assert body["status"] == "building", body

    got = client.get(f"/teacher/experiments/{body['id']}", headers=_auth(tok)).json()
    assert got["status"] == "active", got
    assert got["builds"].get("cograg_safe") == "ready"
    assert got["builds"].get("hyperrag") == "ready"


def test_create_experiment_rejects_too_few_arms(client, teacher_ctx,
                                                ready_corpus_with_topic):
    corpus_id, _ = ready_corpus_with_topic
    r = client.post("/teacher/experiments", headers=_auth(teacher_ctx["token"]),
                    json={"corpus_id": corpus_id, "name": "x", "arms": ["vector"]})
    assert r.status_code in (400, 422)   # pydantic min_length=2 or service ValueError


def test_create_experiment_rejects_unknown_arm(client, teacher_ctx,
                                               ready_corpus_with_topic):
    corpus_id, _ = ready_corpus_with_topic
    r = client.post("/teacher/experiments", headers=_auth(teacher_ctx["token"]),
                    json={"corpus_id": corpus_id, "name": "x",
                          "arms": ["vector", "not_a_real_strategy"]})
    assert r.status_code == 400
    assert "Unknown strategy" in r.json()["detail"]


def test_create_experiment_rejects_a_second_active_one_on_the_same_corpus(
        client, teacher_ctx, ready_corpus_with_topic):
    corpus_id, _ = ready_corpus_with_topic
    tok = teacher_ctx["token"]
    body = {"corpus_id": corpus_id, "name": "First", "arms": ["vector", "no_rag"]}
    assert client.post("/teacher/experiments", headers=_auth(tok),
                       json=body).status_code == 201
    r2 = client.post("/teacher/experiments", headers=_auth(tok),
                     json={**body, "name": "Second"})
    assert r2.status_code == 400          # ExperimentError -> 400 at the API layer
    assert "already has a" in r2.json()["detail"]


def test_session_start_resolves_through_the_assigned_arm(client, teacher_ctx,
                                                          student_ctx,
                                                          ready_corpus_with_topic):
    corpus_id, topic_id = ready_corpus_with_topic
    tok = teacher_ctx["token"]
    r = client.post("/teacher/experiments", headers=_auth(tok),
                    json={"corpus_id": corpus_id, "name": "Session arm test",
                          "arms": ["vector", "cograg_safe", "hyperrag", "no_rag"]})
    exp_id = r.json()["id"]
    # the inline background build already ran; a fresh GET sees it (see
    # test_create_experiment_builds_and_activates for why the POST response
    # itself still says "building").
    assert client.get(f"/teacher/experiments/{exp_id}",
                      headers=_auth(tok)).json()["status"] == "active"

    stok = student_ctx["token"]
    uid = client.get("/auth/me", headers=_auth(stok)).json()["id"]
    sr = client.post("/student/sessions", headers=_auth(stok),
                     json={"topic": TOPIC_TITLE, "topic_id": f"t{topic_id}"})
    assert sr.status_code == 200, sr.text

    with client.app.state.sessionmaker() as db:
        rows = db.query(ExperimentAssignment).filter_by(
            student_id=uid, topic_id=f"t{topic_id}").all()
        assert len(rows) == 1
        assert rows[0].arm in ("vector", "cograg_safe", "hyperrag", "no_rag")


def test_generate_test_resolves_through_the_assigned_arm(client, teacher_ctx,
                                                          student_ctx,
                                                          ready_corpus_with_topic):
    corpus_id, topic_id = ready_corpus_with_topic
    tok = teacher_ctx["token"]
    client.post("/teacher/experiments", headers=_auth(tok),
               json={"corpus_id": corpus_id, "name": "Test-gen arm",
                     "arms": ["vector", "cograg_safe"]})

    stok = student_ctx["token"]
    uid = client.get("/auth/me", headers=_auth(stok)).json()["id"]
    r = client.post("/student/tests/generate", headers=_auth(stok),
                    json={"topic": TOPIC_TITLE, "topic_id": f"t{topic_id}",
                          "num_questions": 1})
    assert r.status_code == 200, r.text

    with client.app.state.sessionmaker() as db:
        rows = db.query(ExperimentAssignment).filter_by(
            student_id=uid, topic_id=f"t{topic_id}").all()
        assert len(rows) == 1


def test_pretest_and_posttest_are_tagged_and_scoped_to_the_corpus(
        client, teacher_ctx, student_ctx, ready_corpus_with_topic):
    corpus_id, topic_id = ready_corpus_with_topic
    tok = teacher_ctx["token"]
    exp_id = client.post("/teacher/experiments", headers=_auth(tok),
                         json={"corpus_id": corpus_id, "name": "Pre/post",
                               "arms": ["vector", "no_rag"]}).json()["id"]

    stok = student_ctx["token"]
    pre = client.post(f"/student/experiments/{exp_id}/pretest", headers=_auth(stok))
    assert pre.status_code == 200, pre.text
    assert len(pre.json()["questions"]) >= 1

    post = client.post(f"/student/experiments/{exp_id}/posttest", headers=_auth(stok))
    assert post.status_code == 200, post.text

    # idempotent — a second call to the same phase returns the SAME test.
    pre_again = client.post(f"/student/experiments/{exp_id}/pretest",
                            headers=_auth(stok))
    assert pre_again.json()["id"] == pre.json()["id"]

    with client.app.state.sessionmaker() as db:
        from db.models import Test, TestQuestion
        pre_test = db.get(Test, pre.json()["id"])
        assert pre_test.experiment_id == exp_id and pre_test.phase == "pre"
        qs = db.query(TestQuestion).filter_by(test_id=pre_test.id).all()
        assert qs and all(q.topic_id == f"t{topic_id}" for q in qs)


def test_report_endpoint_returns_the_expected_shape(client, teacher_ctx,
                                                     ready_corpus_with_topic):
    corpus_id, _ = ready_corpus_with_topic
    tok = teacher_ctx["token"]
    exp_id = client.post("/teacher/experiments", headers=_auth(tok),
                         json={"corpus_id": corpus_id, "name": "Report shape",
                               "arms": ["vector", "no_rag"]}).json()["id"]
    r = client.get(f"/teacher/experiments/{exp_id}/report", headers=_auth(tok))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"n", "accuracy", "gain", "retention", "significance"}


def test_experiment_endpoints_require_auth_and_ownership(client, teacher_ctx,
                                                          ready_corpus_with_topic):
    corpus_id, _ = ready_corpus_with_topic
    assert client.post("/teacher/experiments",
                       json={"corpus_id": corpus_id, "name": "x",
                             "arms": ["vector", "no_rag"]}).status_code == 401
    assert client.get("/teacher/experiments/999999",
                      headers=_auth(teacher_ctx["token"])).status_code == 404
