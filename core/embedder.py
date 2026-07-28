"""Embedding functions — ported from hyperscholar/core/embedder.py (§4, §11).

`BgeM3Embedder` — production: local `BAAI/bge-m3` via sentence-transformers,
device auto-detect (cuda/mps/cpu), async via run_in_executor.

Deviation from source: HashEmbedder (offline test double) is NOT ported per
§11 "do not port" — tests define their own fixtures.

Embedders expose the attributes the storage layers expect on an embedding
function: `.embedding_dim`, `.max_token_size`, and `async __call__(texts)`.
Changing embedding models requires clearing the shared content store —
dimension mismatch is silent otherwise (§4 documented constraint).
"""
from __future__ import annotations

import asyncio

import numpy as np


class BaseEmbedder:
    embedding_dim: int = 1024
    max_token_size: int = 8192

    async def __call__(self, texts: list[str]) -> np.ndarray:  # (n, dim)
        raise NotImplementedError


class BgeM3Embedder(BaseEmbedder):
    """Local bge-m3. Loaded lazily so importing this module never requires torch."""

    def __init__(self, model_name: str = "BAAI/bge-m3", device: str = "auto",
                 dim: int = 1024, max_token_size: int = 8192):
        self.model_name = model_name
        self.device = self._resolve_device(device)
        self.embedding_dim = dim
        self.max_token_size = max_token_size
        self._model = None

    @staticmethod
    def _resolve_device(device: str) -> str:
        if device != "auto":
            return device
        try:
            import torch
            if torch.cuda.is_available():
                return "cuda"
            if torch.backends.mps.is_available():
                return "mps"
        except ImportError:
            pass
        return "cpu"

    def _ensure_model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self.model_name, device=self.device)

    async def __call__(self, texts: list[str]) -> np.ndarray:
        self._ensure_model()
        loop = asyncio.get_event_loop()

        def _encode():
            return self._model.encode(
                texts, normalize_embeddings=True, convert_to_numpy=True
            )

        vecs = await loop.run_in_executor(None, _encode)
        return np.asarray(vecs, dtype=np.float32)


def build_embedder(cfg) -> BaseEmbedder:
    """cfg: core.config.EmbeddingConfig"""
    return BgeM3Embedder(model_name=cfg.model, device=cfg.device, dim=cfg.dim,
                         max_token_size=cfg.max_token_size)
