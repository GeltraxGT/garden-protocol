"""Garden Protocol: companion planting for services (simulation only)."""

from .core import (COMPANIONS, KINDS, NUTRIENTS, POLICIES, SEASONS, Bed,
                   Kind, Service, companion_score, make_beds, make_services,
                   neighbour_effect, place_binpack, place_garden,
                   place_random)
from .sim import SCENARIOS, run_benchmark, simulate

__all__ = [
    "COMPANIONS", "KINDS", "NUTRIENTS", "POLICIES", "SCENARIOS", "SEASONS",
    "Bed", "Kind", "Service", "companion_score", "make_beds",
    "make_services", "neighbour_effect", "place_binpack", "place_garden",
    "place_random", "run_benchmark", "simulate",
]
