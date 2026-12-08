"""OCR fallback for PDF pages with no text layer (flattened/scanned slides).

Deliberately two tiny functions, not a class, so tests can monkeypatch
`ocr_image` directly (same pattern as `core.llm.available_provider`) instead
of needing a fake Reader object. `_get_reader()` is the only thing that talks
to easyocr/torch — nothing else in this module touches them, which is what
keeps the real model (and its first-run weight download) out of the test
suite entirely.
"""
from __future__ import annotations

from core.logging import get_logger

log = get_logger("schola.ingestion.ocr")

_reader = None


def _get_reader():
    global _reader
    if _reader is None:
        import easyocr
        _reader = easyocr.Reader(["en"], gpu=False)
    return _reader


def ocr_image(image_bytes: bytes) -> str:
    """Best-effort OCR of one rendered page image. Empty string on any failure
    — a page that can't be OCR'd degrades to no text, same as today, never a
    crash."""
    try:
        reader = _get_reader()
        results = reader.readtext(image_bytes, detail=0, paragraph=True)
        return "\n".join(r.strip() for r in results if r and r.strip())
    except Exception as e:
        log.warning("ingestion.ocr_failed", error=str(e))
        return ""


def render_page_png(pdf_path: str, page_index: int, zoom: float = 2.0) -> bytes:
    """Rasterize one PDF page to PNG bytes via PyMuPDF (no poppler/system
    binary needed). zoom=2.0 roughly doubles slide resolution before OCR,
    since clean slide text at native size is often too small for reliable
    recognition."""
    import pymupdf
    with pymupdf.open(pdf_path) as doc:
        page = doc[page_index]
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
        return pix.tobytes("png")
