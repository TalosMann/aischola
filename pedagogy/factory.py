"""Factory: config → wired PedagogyStrategy.

Registry is empty in Phase 0 — kolb_disability_v1 lands in Phase 6 (§10).
"""
from __future__ import annotations

from typing import Callable

from core.config import Config
from pedagogy.base import PedagogyStrategy


def _build_kolb_disability_v1(cfg: Config) -> PedagogyStrategy:
    from pedagogy.strategies.kolb_disability_v1 import KolbDisabilityV1
    return KolbDisabilityV1(cfg)


# Add a pedagogy approach = one line here + its module. Nothing above the
# factory names a concrete class.
REGISTRY: dict[str, Callable[..., PedagogyStrategy]] = {
    "kolb_disability_v1": _build_kolb_disability_v1,
}


def build_pedagogy_strategy(cfg: Config) -> PedagogyStrategy:
    name = cfg.pedagogy.strategy
    if name not in REGISTRY:
        raise ValueError(
            f"Unknown pedagogy.strategy '{name}'. "
            f"Registered: {', '.join(sorted(REGISTRY))}")
    return REGISTRY[name](cfg)
