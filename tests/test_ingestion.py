"""Phase 3: corpus ingestion.

Two layers:
  1. Loader unit tests — the ported parser (TXT/MD/JSON field-fallback/JSONL/PDF).
  2. Pipeline exit-criteria test — teacher uploads a PDF → status indexing→ready
     → content is queryable. Runs with a network-free FakeGroundedStrategy so
     the full upload→job→index→status path is deterministic; the real-LLM PDF
     round-trip lives in tests/live/.
"""
from __future__ import annotations

import json

import pytest

from ingestion.loader import corpus_summary, load_corpus
from tests.doubles import FakeGroundedStrategy, FakeProvider

PDF_TEXT = ("The Meridian Conservatory is a music school founded by "
            "Dr. Ilsa Varn. It teaches the glasswing harp.")


def _write_pdf(path, text: str):
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=12)
    pdf.multi_cell(0, 10, text)
    pdf.output(str(path))


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


# ─── Loader unit tests (the ported parser) ───────────────────────────────────

def test_load_txt_and_md(tmp_path):
    (tmp_path / "a.txt").write_text("alpha text", encoding="utf-8")
    (tmp_path / "b.md").write_text("# beta", encoding="utf-8")
    docs = load_corpus(str(tmp_path))
    bodies = sorted(d.content for d in docs)
    assert bodies == ["# beta", "alpha text"]


def test_load_json_field_fallback(tmp_path):
    # Each object uses a different body key from the fallback chain
    # (content → context → text → passage → abstract).
    data = [
        {"content": "c-body", "title": "t1"},
        {"context": "ctx-body"},
        {"text": "txt-body"},
        {"passage": "psg-body"},
        {"abstract": "abs-body"},
        {"nothing": "ignored"},
    ]
    p = tmp_path / "corpus.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    bodies = {d.content for d in load_corpus(str(p))}
    assert bodies == {"c-body", "ctx-body", "txt-body", "psg-body", "abs-body"}


def test_load_jsonl_and_wrapped_dict(tmp_path):
    p = tmp_path / "corpus.jsonl"
    p.write_text('{"content": "line-one"}\n\n{"text": "line-two"}\n',
                 encoding="utf-8")
    assert {d.content for d in load_corpus(str(p))} == {"line-one", "line-two"}

    wrapped = tmp_path / "wrapped.json"
    wrapped.write_text(json.dumps({"documents": [{"content": "wrapped-body"}]}),
                       encoding="utf-8")
    assert load_corpus(str(wrapped))[0].content == "wrapped-body"


def test_load_pdf(tmp_path):
    p = tmp_path / "doc.pdf"
    _write_pdf(p, PDF_TEXT)
    docs = load_corpus(str(p))
    assert len(docs) == 1
    assert "Meridian Conservatory" in docs[0].content
    assert "Ilsa Varn" in docs[0].content
    assert "document(s)" in corpus_summary(docs)


def _write_image_only_pdf(path):
    """A PDF page with ZERO text layer — just an embedded image, mirroring the
    real-world case this exists for: lecture slides exported as flat images
    (e.g. from a screen-recorded presentation) rather than from the original
    deck. fpdf2's .image() with no .cell()/.multi_cell() call produces exactly
    this: pdfplumber's extract_text() returns ''."""
    from fpdf import FPDF
    from PIL import Image
    img_path = str(path).replace(".pdf", "_src.png")
    Image.new("RGB", (200, 100), color="white").save(img_path)
    pdf = FPDF()
    pdf.add_page()
    pdf.image(img_path, x=10, y=10, w=100)
    pdf.output(str(path))


def test_load_pdf_with_no_text_layer_falls_back_to_ocr(tmp_path, monkeypatch):
    """pdfplumber gets nothing from an image-only page → ingestion.ocr.ocr_image
    is tried instead. Faked here (no real model/network) — real-OCR quality is
    a separate, manual concern, not something the fast suite should depend on."""
    import ingestion.ocr as ocr_mod

    def fake_ocr(image_bytes: bytes) -> str:
        assert isinstance(image_bytes, bytes) and image_bytes
        return "Slide 1: Reinforcement Learning overview."

    monkeypatch.setattr(ocr_mod, "ocr_image", fake_ocr)
    p = tmp_path / "slides.pdf"
    _write_image_only_pdf(p)
    docs = load_corpus(str(p))
    assert len(docs) == 1
    assert "Reinforcement Learning overview" in docs[0].content


def test_ocr_fallback_failure_stays_graceful(tmp_path, monkeypatch):
    """OCR itself failing (bad render, model error, whatever) must degrade to
    the pre-OCR behavior — empty content, no crash — never take down ingestion
    of the other files in a batch upload."""
    import ingestion.ocr as ocr_mod

    def broken_ocr(image_bytes: bytes) -> str:
        raise RuntimeError("model not loaded")

    monkeypatch.setattr(ocr_mod, "ocr_image", broken_ocr)
    p = tmp_path / "slides.pdf"
    _write_image_only_pdf(p)
    assert load_corpus(str(p)) == []


def test_text_layer_pdf_never_invokes_ocr(tmp_path, monkeypatch):
    """A normal, already-text-bearing PDF must not pay any OCR cost at all —
    the fallback only triggers below the near-empty threshold."""
    import ingestion.ocr as ocr_mod

    def must_not_be_called(image_bytes: bytes) -> str:
        raise AssertionError("ocr_image should not run when a real text layer exists")

    monkeypatch.setattr(ocr_mod, "ocr_image", must_not_be_called)
    p = tmp_path / "doc.pdf"
    _write_pdf(p, PDF_TEXT)
    docs = load_corpus(str(p))
    assert "Meridian Conservatory" in docs[0].content


def test_load_docx(tmp_path):
    import docx
    d = docx.Document()
    d.add_paragraph("The Meridian Conservatory was founded by Dr. Ilsa Varn.")
    d.add_paragraph("It teaches the glasswing harp.")
    p = tmp_path / "notes.docx"
    d.save(str(p))
    docs = load_corpus(str(p))
    assert len(docs) == 1
    assert "Ilsa Varn" in docs[0].content and "glasswing harp" in docs[0].content


def test_load_pptx(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])   # blank
    tb = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1))
    tb.text_frame.text = "Mitochondria are the powerhouse of the cell."
    p = tmp_path / "deck.pptx"
    prs.save(str(p))
    docs = load_corpus(str(p))
    assert len(docs) == 1
    assert "powerhouse of the cell" in docs[0].content


def test_load_html_strips_tags_and_scripts(tmp_path):
    p = tmp_path / "page.html"
    p.write_text("<html><head><style>.x{}</style></head><body>"
                 "<h1>Cells</h1><p>ATP stores energy.</p>"
                 "<script>console.log('ignore me')</script></body></html>",
                 encoding="utf-8")
    body = load_corpus(str(p))[0].content
    assert "Cells" in body and "ATP stores energy." in body
    assert "ignore me" not in body and "console" not in body


def test_load_csv(tmp_path):
    p = tmp_path / "terms.csv"
    p.write_text("term,definition\nmitochondria,powerhouse of the cell\n",
                 encoding="utf-8")
    body = load_corpus(str(p))[0].content
    assert "mitochondria | powerhouse of the cell" in body


def test_supported_types_include_office_and_web():
    from ingestion.loader import SUPPORTED
    assert {".docx", ".pptx", ".html", ".htm", ".csv"} <= SUPPORTED


def test_missing_source_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_corpus(str(tmp_path / "nope.txt"))


# ─── Pipeline exit criteria (§10 Phase 3) ────────────────────────────────────

@pytest.fixture()
def fake_provider(client):
    """Swap the app's real StrategyProvider for a network-free grounded fake,
    restoring it afterward."""
    original = client.app.state.provider
    strat = FakeGroundedStrategy()
    client.app.state.provider = FakeProvider(strat)
    yield strat
    client.app.state.provider = original


def test_upload_pdf_indexes_and_becomes_queryable(client, teacher_ctx, fake_provider,
                                                  tmp_path):
    token = teacher_ctx["token"]
    institution_id = teacher_ctx["institution_id"]

    # 1. Teacher creates a corpus (empty → ready).
    corpus = client.post("/teacher/corpuses", json={"name": "Music 101"},
                         headers=_auth(token))
    assert corpus.status_code == 201, corpus.text
    corpus_id = corpus.json()["id"]

    # 2. Upload a real PDF → 202, status 'indexing' at response time.
    pdf = tmp_path / "meridian.pdf"
    _write_pdf(pdf, PDF_TEXT)
    with pdf.open("rb") as fh:
        up = client.post(f"/teacher/corpuses/{corpus_id}/documents",
                         files={"file": ("meridian.pdf", fh, "application/pdf")},
                         headers=_auth(token))
    assert up.status_code == 202, up.text
    assert up.json()["status"] == "indexing"

    # 3. Background task (run by TestClient before returning) flipped it to ready.
    got = client.get(f"/teacher/corpuses/{corpus_id}", headers=_auth(token))
    assert got.status_code == 200
    assert got.json()["status"] == "ready", got.json()
    assert got.json()["document_count"] == 1

    # 4. The parsed PDF content actually reached the strategy's index for this
    #    institution's namespace — i.e. it is queryable (exit criterion).
    import asyncio
    from core.types import inst_ns
    res = asyncio.run(fake_provider.query(
        inst_ns(institution_id), "Who founded the Meridian Conservatory?"))
    assert res.ok is True
    assert "Ilsa Varn" in res.answer


def test_unsupported_file_type_rejected(client, teacher_ctx, tmp_path):
    token = teacher_ctx["token"]
    corpus_id = client.post("/teacher/corpuses", json={"name": "Bad uploads"},
                            headers=_auth(token)).json()["id"]
    bad = tmp_path / "note.exe"
    bad.write_bytes(b"\x00\x01")
    with bad.open("rb") as fh:
        r = client.post(f"/teacher/corpuses/{corpus_id}/documents",
                        files={"file": ("note.exe", fh, "application/octet-stream")},
                        headers=_auth(token))
    assert r.status_code == 415


def test_corpus_ownership_isolation(client, teacher_ctx):
    # A teacher cannot see a corpus id that doesn't belong to their institution.
    r = client.get("/teacher/corpuses/999999", headers=_auth(teacher_ctx["token"]))
    assert r.status_code == 404


def test_student_cannot_create_corpus(client, teacher_ctx):
    # Student role is gated out of the teacher surface (reuses test_api's student
    # if present; otherwise this still asserts the gate via a fresh student).
    admin = client.post("/auth/login", json={"email": "admin@test.edu",
                                             "password": "admin-pass-1"}).json()["access_token"]
    code = client.post("/admin/access-codes", json={"role": "student"},
                       headers=_auth(admin)).json()["code"]
    stud = client.post("/auth/join", json={
        "code": code, "email": "student.ingest@test.edu",
        "password": "stud-ingest-1"}).json()["access_token"]
    r = client.post("/teacher/corpuses", json={"name": "nope"}, headers=_auth(stud))
    assert r.status_code == 403