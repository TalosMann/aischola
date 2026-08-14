"""Phase 0: the three plugin surfaces exist, registries are empty, factories
fail loudly (not silently) on unregistered keys."""
import inspect

import pytest

from core.config import Config
from delivery.base import DeliveryMode
from delivery.factory import REGISTRY as DELIVERY_REGISTRY, build_delivery_mode
from pedagogy.base import PedagogyStrategy
from pedagogy.factory import REGISTRY as PEDAGOGY_REGISTRY, build_pedagogy_strategy
from rag.base import RAGStrategy
from rag.factory import REGISTRY as RAG_REGISTRY, build_rag_strategy


def test_registry_population_matches_phase():
    # All three plugin surfaces populated (RAG P2, pedagogy P6, delivery P7).
    # Per-surface "unknown key fails loudly" is covered in each conformance
    # suite; here we just assert the registries hold the expected plugins.
    assert set(RAG_REGISTRY) == {"no_rag", "vector", "cograg_safe",
                                 "cograg_official", "hyperrag"}
    assert set(PEDAGOGY_REGISTRY) == {"kolb_disability_v1"}
    assert set(DELIVERY_REGISTRY) == {"text_lesson", "audio_script",
                                      "bubble_shooter", "match_word", "fill_blanks",
                                      "sequence", "explain_back", "history_chat"}


def test_abcs_are_abstract():
    for abc in (RAGStrategy, DeliveryMode, PedagogyStrategy):
        assert inspect.isabstract(abc)
        with pytest.raises(TypeError):
            abc()  # must not be instantiable


def test_rag_strategy_matches_source_ragbackend_shape():
    """§4/§6.1: interface identical in shape to HyperScholar's RAGBackend —
    name property + these 4 async methods, so ported backends need zero
    interface changes."""
    expected = {"index", "query", "get_concept_graph", "delete_namespace"}
    methods = {m for m in RAGStrategy.__abstractmethods__} - {"name"}
    assert methods == expected
    sig = inspect.signature(RAGStrategy.query)
    assert list(sig.parameters) == ["self", "namespace", "text", "top_k"]
    assert sig.parameters["top_k"].default == 60
