"""Phase C-1: corpus lesson structure generation + persistence + the
/student/structure endpoint that feeds the Poincaré ball."""
from __future__ import annotations

import asyncio

import pytest

from core.types import Document
from db.models import Corpus, CorpusTopic
from lessons.structure import generate_topics, persist_topics
from tests.doubles import FakeLLM

STRUCTURE_JSON = (
    '{"topics": ['
    '{"title": "Cell Structure", "summary": "The parts of a cell.", '
    '"children": [{"title": "Mitochondria", "summary": "The powerhouse."}]}, '
    '{"title": "Energy", "summary": "How cells make ATP.", "children": []}]}')


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


# ── generation ───────────────────────────────────────────────────────────────

def test_generate_topics_builds_a_tree():
    llm = FakeLLM(default=STRUCTURE_JSON)
    topics = asyncio.run(generate_topics(
        llm, [Document(content="Cells contain mitochondria which make ATP.")]))
    assert [t["title"] for t in topics] == ["Cell Structure", "Energy"]
    assert topics[0]["children"][0]["title"] == "Mitochondria"


def test_generate_topics_empty_on_unparseable():
    llm = FakeLLM(default="not json at all")
    topics = asyncio.run(generate_topics(llm, [Document(content="x y z")]))
    assert topics == []


def test_generate_topics_empty_material():
    topics = asyncio.run(generate_topics(FakeLLM(default=STRUCTURE_JSON), []))
    assert topics == []


# ── persistence + endpoint ───────────────────────────────────────────────────

def test_persist_and_serve_structure(client, teacher_ctx, student_ctx):
    # A ready corpus with a persisted topic tree in the student's institution.
    inst = student_ctx["institution_id"]
    with client.app.state.sessionmaker() as db:
        c = Corpus(institution_id=inst, name="Biology", status="ready")
        db.add(c)
        db.flush()
        topics = [{"title": "Cell Structure", "summary": "parts",
                   "children": [{"title": "Mitochondria", "summary": "atp"}]},
                  {"title": "Energy", "summary": "atp", "children": []}]
        n = persist_topics(db, c.id, topics)
        db.commit()
        cid = c.id
    assert n == 3

    body = client.get("/student/structure", headers=_auth(student_ctx["token"])).json()
    nodes = body["nodes"]
    ids = {n["id"] for n in nodes}
    assert f"c{cid}" in ids                       # corpus node present
    by_title = {n["title"]: n for n in nodes}
    assert by_title["Cell Structure"]["parent"] == f"c{cid}"     # topic under corpus
    # subtopic parented to its topic
    mito = by_title["Mitochondria"]
    assert mito["parent"] == by_title["Cell Structure"]["id"]
    assert mito["kind"] == "topic"

    # re-persist replaces (no duplicates)
    with client.app.state.sessionmaker() as db:
        persist_topics(db, cid, [{"title": "Only", "summary": "", "children": []}])
        db.commit()
        remaining = db.query(CorpusTopic).filter_by(corpus_id=cid).count()
    assert remaining == 1


def test_structure_only_includes_ready_corpuses(client, teacher_ctx, student_ctx):
    inst = student_ctx["institution_id"]
    with client.app.state.sessionmaker() as db:
        indexing = Corpus(institution_id=inst, name="Draft", status="indexing")
        db.add(indexing)
        db.flush()
        persist_topics(db, indexing.id, [{"title": "Hidden", "summary": "",
                                          "children": []}])
        db.commit()
    body = client.get("/student/structure", headers=_auth(student_ctx["token"])).json()
    assert "Hidden" not in {n["title"] for n in body["nodes"]}


def test_structure_requires_auth(client):
    assert client.get("/student/structure").status_code == 401


def test_teacher_can_rebuild_structure_from_uploaded_files(client, teacher_ctx,
                                                          student_ctx):
    """The on-demand rebuild: for a corpus whose files are on disk (e.g. indexed
    before structure generation existed), a teacher can build the topic map
    without re-uploading."""
    from pathlib import Path
    from tests.doubles import FakeLLM, FakeProvider

    tok = teacher_ctx["token"]
    corpus_id = client.post("/teacher/corpuses", json={"name": "Rebuild me"},
                            headers=_auth(tok)).json()["id"]

    # Place a source file where uploads live (as an earlier upload would have).
    cfg = client.app.state.cfg
    up = Path(cfg.working_dir) / "uploads" / f"corpus_{corpus_id}"
    up.mkdir(parents=True, exist_ok=True)
    (up / "material.txt").write_text("Cells contain mitochondria that make ATP.",
                                     encoding="utf-8")

    # Fake LLM returns a structure; provider reports an LLM is available.
    orig = client.app.state.provider
    client.app.state.provider = FakeProvider(llm=FakeLLM(default=STRUCTURE_JSON))
    try:
        r = client.post(f"/teacher/corpuses/{corpus_id}/structure", headers=_auth(tok))
        assert r.status_code == 200, r.text
        assert r.json()["topics"] == 3            # 2 topics + 1 subtopic

        # Now the student's Poincaré feed shows the topics under this corpus.
        body = client.get("/student/structure",
                          headers=_auth(student_ctx["token"])).json()
        titles = {n["title"] for n in body["nodes"]}
        assert {"Cell Structure", "Energy", "Mitochondria"} <= titles
    finally:
        client.app.state.provider = orig


def test_rebuild_422_when_no_files_on_disk(client, teacher_ctx):
    import shutil
    from pathlib import Path
    from tests.doubles import FakeLLM, FakeProvider
    tok = teacher_ctx["token"]
    corpus_id = client.post("/teacher/corpuses", json={"name": "Empty"},
                            headers=_auth(tok)).json()["id"]
    # Ensure no stale uploads dir for this id (they persist across test runs
    # while the test DB is recreated, so ids can collide with old directories).
    cfg = client.app.state.cfg
    shutil.rmtree(Path(cfg.working_dir) / "uploads" / f"corpus_{corpus_id}",
                  ignore_errors=True)
    orig = client.app.state.provider
    client.app.state.provider = FakeProvider(llm=FakeLLM(default=STRUCTURE_JSON))
    try:
        r = client.post(f"/teacher/corpuses/{corpus_id}/structure", headers=_auth(tok))
        assert r.status_code == 422
    finally:
        client.app.state.provider = orig


def test_lessons_page_includes_poincare(client, student_ctx):
    client.cookies.clear()
    client.post("/web/login", data={"email": "student.query@test.edu",
                                    "password": "stud-query-1"})
    r = client.get("/web/student/lesson")
    assert 'id="poincare"' in r.text
    assert "poincare.js" in r.text
    client.cookies.clear()
