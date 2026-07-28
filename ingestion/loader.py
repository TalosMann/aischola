"""Corpus ingestion loader — ported from hyperscholar/ingestion.py (§4, §11).

Turns files on disk into lists of Document objects ready for strategy.index().
Supported: PDF (pdfplumber, text-layer; graceful on scans), TXT/MD, JSON, JSONL,
or a folder of any of those. JSON objects use the same field-name fallback chain
the source uses: content → context → text → passage → abstract.

Deviation from source: structlog instead of print() (§12).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Union

from core.logging import get_logger
from core.types import CorpusCategory, Document

log = get_logger("schola.ingestion")

# Plain-text reads (.txt/.md) and the structured JSON forms are handled inline;
# everything else goes through _EXTRACTORS (see below).
SUPPORTED = {".pdf", ".txt", ".md", ".json", ".jsonl",
             ".docx", ".pptx", ".html", ".htm", ".csv"}


def _read_pdf(path: str) -> str:
    """Extract text from a PDF via pdfplumber. Empty string if no text layer."""
    try:
        import pdfplumber
        pages = []
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    pages.append(text.strip())
        return "\n\n".join(pages)
    except Exception as e:
        log.warning("ingestion.pdf_read_failed", path=path, error=str(e))
        return ""


def _read_docx(path: str) -> str:
    """Word .docx — paragraphs + table cells (python-docx)."""
    try:
        import docx
        d = docx.Document(path)
        parts = [p.text.strip() for p in d.paragraphs if p.text.strip()]
        for table in d.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n".join(parts)
    except Exception as e:
        log.warning("ingestion.docx_read_failed", path=path, error=str(e))
        return ""


def _read_pptx(path: str) -> str:
    """PowerPoint .pptx — all shape text, slide by slide (python-pptx)."""
    try:
        from pptx import Presentation
        parts = []
        for slide in Presentation(path).slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    t = shape.text_frame.text.strip()
                    if t:
                        parts.append(t)
        return "\n".join(parts)
    except Exception as e:
        log.warning("ingestion.pptx_read_failed", path=path, error=str(e))
        return ""


def _read_html(path: str) -> str:
    """HTML — visible text with <script>/<style> stripped (stdlib parser)."""
    from html.parser import HTMLParser

    class _Strip(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts: list[str] = []
            self._skip = False

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style"):
                self._skip = True

        def handle_endtag(self, tag):
            if tag in ("script", "style"):
                self._skip = False

        def handle_data(self, data):
            if not self._skip and data.strip():
                self.parts.append(data.strip())

    try:
        p = _Strip()
        p.feed(Path(path).read_text(encoding="utf-8", errors="replace"))
        return "\n".join(p.parts)
    except Exception as e:
        log.warning("ingestion.html_read_failed", path=path, error=str(e))
        return ""


def _read_csv(path: str) -> str:
    """CSV — each row flattened to a ' | '-joined line (stdlib csv)."""
    import csv
    try:
        rows = []
        with open(path, newline="", encoding="utf-8", errors="replace") as f:
            for row in csv.reader(f):
                cells = [c.strip() for c in row if c.strip()]
                if cells:
                    rows.append(" | ".join(cells))
        return "\n".join(rows)
    except Exception as e:
        log.warning("ingestion.csv_read_failed", path=path, error=str(e))
        return ""


# ext → text extractor for binary/markup formats. Adding a document type is one
# parser + one row here (+ the SUPPORTED set above).
_EXTRACTORS = {
    ".pdf": _read_pdf, ".docx": _read_docx, ".pptx": _read_pptx,
    ".html": _read_html, ".htm": _read_html, ".csv": _read_csv,
}


def _load_file(path: str, category: CorpusCategory = "general") -> list[Document]:
    """Load a single file → list of Documents (usually one, sometimes many)."""
    p = Path(path)
    ext = p.suffix.lower()
    title = p.stem

    if ext in _EXTRACTORS:
        content = _EXTRACTORS[ext](path)
        if not content.strip():
            log.warning("ingestion.no_text_extracted", file=p.name, ext=ext)
            return []
        return [Document(content=content, title=title, category=category)]

    if ext in (".txt", ".md"):
        content = p.read_text(encoding="utf-8", errors="replace")
        return [Document(content=content, title=title, category=category)]

    if ext == ".json":
        raw = json.loads(p.read_text(encoding="utf-8"))
        return _parse_json_corpus(raw, category, source=str(p))

    if ext == ".jsonl":
        docs = []
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines()):
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            docs.extend(_parse_json_corpus(obj if isinstance(obj, list) else [obj],
                                           category, source=f"{p}:{i}"))
        return docs

    log.info("ingestion.skip_unsupported", file=p.name)
    return []


def _parse_json_corpus(raw, category: CorpusCategory, source: str) -> list[Document]:
    """Handle the various JSON shapes (field fallback: content → context → text
    → passage → abstract)."""
    docs = []

    if isinstance(raw, list) and raw and isinstance(raw[0], str):
        for i, s in enumerate(raw):
            if s.strip():
                docs.append(Document(content=s, title=f"doc_{i}", category=category))
        return docs

    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                docs.append(Document(content=item, title="", category=category))
            elif isinstance(item, dict):
                content = (item.get("content") or item.get("context") or item.get("text") or
                           item.get("passage") or item.get("abstract") or "")
                title = (item.get("title") or item.get("name") or item.get("id") or "")
                if content.strip():
                    docs.append(Document(content=content, title=str(title),
                                         category=category))
        return docs

    if isinstance(raw, dict):
        for key in ("corpus", "documents", "data", "passages", "texts"):
            if key in raw:
                return _parse_json_corpus(raw[key], category, source)
        content = (raw.get("content") or raw.get("context") or raw.get("text") or
                   raw.get("passage") or raw.get("abstract") or "")
        title = raw.get("title") or raw.get("name") or ""
        if content.strip():
            docs.append(Document(content=content, title=str(title), category=category))

    return docs


def load_corpus(source: Union[str, list[str]],
                category: CorpusCategory = "general",
                recursive: bool = False) -> list[Document]:
    """Load a corpus from a file path, folder path, or list of file paths."""
    docs: list[Document] = []

    if isinstance(source, list):
        for f in source:
            docs.extend(_load_file(f, category))
        return docs

    p = Path(source)
    if p.is_file():
        return _load_file(str(p), category)

    if p.is_dir():
        pattern = "**/*" if recursive else "*"
        for f in sorted(p.glob(pattern)):
            if f.is_file() and f.suffix.lower() in SUPPORTED:
                batch = _load_file(str(f), category)
                docs.extend(batch)
                if batch:
                    log.info("ingestion.loaded", file=f.name, docs=len(batch))
        return docs

    raise FileNotFoundError(f"Source not found: {source}")


def corpus_summary(docs: list[Document]) -> str:
    if not docs:
        return "Empty corpus."
    total_chars = sum(len(d.content) for d in docs)
    categories: dict = {}
    for d in docs:
        categories[d.category] = categories.get(d.category, 0) + 1
    cat_str = ", ".join(f"{v}x {k}" for k, v in categories.items())
    return (f"{len(docs)} document(s) - {total_chars:,} chars total "
            f"- avg {total_chars // len(docs):,} chars/doc - [{cat_str}]")
