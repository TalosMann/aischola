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


def test_generate_topics_samples_every_document_not_just_the_first(monkeypatch):
    """Regression: a plain concatenate-until-cutoff would silently drop every
    document past whichever ones fill max_chars first. For a real multi-file
    course corpus, file order (alphabetical, from load_corpus) routinely does
    NOT match lecture/week order, so a greedy cutoff could build the whole
    topic map from the wrong end of the course. Each document must contribute
    SOMETHING to the material the LLM sees, regardless of total document count
    or a small max_chars budget."""
    import lessons.structure as structure_mod
    monkeypatch.setattr(structure_mod, "MAX_MATERIAL_CHARS", 100)
    llm = FakeLLM(default=STRUCTURE_JSON)
    docs = [Document(content=f"UNIQUE_MARKER_{i} " + "filler " * 50)
           for i in range(10)]
    asyncio.run(generate_topics(llm, docs, max_chars=100))
    sent = llm.calls[0]
    missing = [i for i in range(10) if f"UNIQUE_MARKER_{i}" not in sent]
    assert missing == [], f"documents {missing} never made it into the prompt"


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


def test_persist_topics_never_wipes_an_existing_tree_on_empty_result(client, teacher_ctx):
    """Regression: a regeneration that comes back empty (unparseable/failed LLM
    output) must be a no-op, never a destructive replace — found via a real
    end-to-end run where a rebuild's transient LLM hiccup silently wiped an
    already-good, hours-in-the-making topic tree down to zero."""
    tok = teacher_ctx["token"]
    corpus_id = client.post("/teacher/corpuses", json={"name": "Protect me"},
                            headers=_auth(tok)).json()["id"]
    with client.app.state.sessionmaker() as db:
        n = persist_topics(db, corpus_id,
                           [{"title": "Keep", "summary": "", "children": []}])
        db.commit()
    assert n == 1

    with client.app.state.sessionmaker() as db:
        wrote = persist_topics(db, corpus_id, [])   # the failure-mode input
        db.commit()
        remaining = db.query(CorpusTopic).filter_by(corpus_id=corpus_id).all()
    assert wrote == 0
    assert [t.title for t in remaining] == ["Keep"]      # untouched, not wiped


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


def test_rebuild_422_on_empty_regeneration_leaves_the_existing_tree_intact(
        client, teacher_ctx, student_ctx):
    """The endpoint-level counterpart to
    test_persist_topics_never_wipes_an_existing_tree_on_empty_result: a teacher
    re-clicking 'rebuild' into a transient LLM failure must get a clear 422,
    and the corpus's existing topic map must still be there afterward —
    exactly the scenario a real run hit (glm-4-flash returned unparseable
    output on a rebuild of an already-97-topic corpus, silently zeroing it)."""
    from pathlib import Path
    from tests.doubles import FakeLLM, FakeProvider

    tok = teacher_ctx["token"]
    corpus_id = client.post("/teacher/corpuses", json={"name": "Flaky rebuild"},
                            headers=_auth(tok)).json()["id"]
    cfg = client.app.state.cfg
    up = Path(cfg.working_dir) / "uploads" / f"corpus_{corpus_id}"
    up.mkdir(parents=True, exist_ok=True)
    (up / "material.txt").write_text("Cells contain mitochondria that make ATP.",
                                     encoding="utf-8")

    orig = client.app.state.provider
    # First call: a good LLM builds the real tree.
    client.app.state.provider = FakeProvider(llm=FakeLLM(default=STRUCTURE_JSON))
    try:
        r1 = client.post(f"/teacher/corpuses/{corpus_id}/structure", headers=_auth(tok))
        assert r1.status_code == 200 and r1.json()["topics"] == 3

        # Second call: the LLM flakes (unparseable output) on a rebuild attempt.
        client.app.state.provider = FakeProvider(llm=FakeLLM(default="not json"))
        r2 = client.post(f"/teacher/corpuses/{corpus_id}/structure", headers=_auth(tok))
        assert r2.status_code == 422, r2.text
        assert "untouched" in r2.json()["detail"]

        # The ORIGINAL tree must still be there — not wiped by the failed rebuild.
        body = client.get("/student/structure", headers=_auth(student_ctx["token"])).json()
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
