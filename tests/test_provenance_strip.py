"""cograg_safe strips inline [chunk-…, rel-N] provenance from the presented
answer (it stays available structurally in QueryResult.sources)."""
from __future__ import annotations

from rag.strategies.cograg_safe.backend import _strip_provenance


def test_strips_chunk_labels_from_the_user_reported_line():
    raw = ("Based only on the source material:\n"
           "- Madame du Barry — plans to — bury enemies in the ground "
           "[chunk-3b6b92f6900d0ec65763f6b0c2968084, chunk-0478ad4a32beafb90342dd40ef4d0531]")
    out = _strip_provenance(raw)
    assert "chunk-" not in out
    assert out.endswith("bury enemies in the ground")
    assert "Based only on the source material:" in out   # framing kept


def test_strips_rel_and_mixed_provenance():
    raw = "- A — rel — B [chunk-abc123, rel-4]\n- C — rel — D [rel-2]"
    out = _strip_provenance(raw)
    assert "chunk-" not in out and "rel-2" not in out and "rel-4" not in out
    assert "- A — rel — B" in out and "- C — rel — D" in out


def test_leaves_ordinary_brackets_and_text_untouched():
    raw = "The reaction [see figure] produces ATP (adenosine triphosphate)."
    assert _strip_provenance(raw) == raw            # not a provenance bracket


def test_collapses_doubled_spaces_left_behind():
    raw = "- X — y — Z  [chunk-deadbeef]"
    assert _strip_provenance(raw) == "- X — y — Z"
