"""Core model for Garden Protocol (simulation only).

Services are plants, beds are nodes.  A bed has finite cpu/memory capacity
plus soil nutrients: shared quotas (io, bandwidth, connections) that deplete
as occupants draw on them and replenish each season.  Some service kinds are
companions (they help neighbours), some are antagonists (they harm them).

Everything here is deterministic given an explicit ``random.Random`` and no
placement policy mutates the beds it is handed: ``place`` returns an
assignment ``{service_id: bed_id or None}`` and the caller applies it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

# --------------------------------------------------------------------------
# Nutrients and seasons
# --------------------------------------------------------------------------

#: Shared quota pools ("soil nutrients") tracked per bed.
NUTRIENTS = ("io", "bandwidth", "connections")

#: Four traffic seasons; demand multipliers are indexed by these.
SEASONS = ("spring", "summer", "autumn", "winter")


def _nutrients(io=0.0, bandwidth=0.0, connections=0.0):
    return {"io": float(io), "bandwidth": float(bandwidth),
            "connections": float(connections)}


# --------------------------------------------------------------------------
# Service kinds
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Kind:
    """A service kind: footprint, nutrient flows, demand and value."""

    name: str
    cpu: float
    mem: float
    nutrient_draw: dict      # per-season draw per nutrient
    nutrient_produce: dict   # per-season production per nutrient (offsets draw)
    base_demand: float       # demand units per season at multiplier 1.0
    seasonal: tuple          # demand multipliers, one per season in SEASONS
    value: float             # value per served demand unit


# fmt: off
KINDS = {
    #            cpu mem  draw(io,bw,conn)   produce          base  seasonal (spr,sum,aut,win)  value
    "api":    Kind("api",    2, 2, _nutrients(1, 2, 2), _nutrients(),          10.0, (1.00, 1.15, 0.90, 1.30), 1.0),
    "cache":  Kind("cache",  1, 3, _nutrients(0, 1, 1), _nutrients(io=2),       8.0, (1.00, 1.10, 0.95, 1.20), 0.7),
    "queue":  Kind("queue",  1, 2, _nutrients(1, 1, 1), _nutrients(connections=1), 7.0, (0.95, 1.00, 1.10, 1.05), 0.8),
    "db":     Kind("db",     3, 3, _nutrients(3, 1, 2), _nutrients(),           9.0, (1.00, 1.05, 1.00, 1.15), 1.2),
    "worker": Kind("worker", 3, 2, _nutrients(1, 1, 1), _nutrients(),           8.0, (0.90, 1.20, 1.00, 0.85), 0.9),
    "ml":     Kind("ml",     4, 4, _nutrients(2, 1, 1), _nutrients(),           6.0, (0.85, 1.00, 1.25, 0.95), 1.5),
    "static": Kind("static", 1, 1, _nutrients(0, 2, 1), _nutrients(io=1, bandwidth=1), 9.0, (1.10, 1.00, 0.90, 1.25), 0.5),
    "search": Kind("search", 3, 3, _nutrients(2, 1, 1), _nutrients(),           7.0, (1.00, 0.95, 1.15, 1.10), 1.1),
}
# fmt: on

#: Relative frequency of each kind when generating a service population.
KIND_WEIGHTS = {
    "api": 4, "cache": 2, "queue": 2, "db": 2,
    "worker": 3, "ml": 1, "static": 2, "search": 2,
}

#: A weed is a resource-hog service: no value, heavy draw on every nutrient.
WEED_CPU = 2.0
WEED_MEM = 2.0
WEED_DRAW = _nutrients(2, 2, 2)


# --------------------------------------------------------------------------
# Companion matrix (symmetric help/harm scores)
# --------------------------------------------------------------------------
# Positive = neighbours help each other, negative = they harm each other.
# Rationale per pair:
#   api+cache    cache beside api absorbs reads, cuts api latency.
#   api+db       short hop to the database helps, mildly.
#   api+queue    enqueueing beside the api smooths bursts.
#   api+search   search answers enrich api responses.
#   api+static   static assets offload the api.
#   api-ml       ml batch compute starves latency-sensitive api of cpu.
#   api-worker   worker cpu bursts add api tail latency.
#   cache+db     cache shields the db from repeated reads.
#   cache+search cached result pages help search.
#   cache+static both serve hot content from memory.
#   cache-ml     ml working set evicts cache entries (memory pressure).
#   cache-queue  queue churn pollutes cache locality, slightly.
#   queue+worker workers beside their queue drain it with low latency.
#   queue+db     batched writes from the queue help the db.
#   queue+ml     queue feeds ml batches steadily.
#   db-ml        both io-heavy: disk contention.
#   db-search    both io-heavy: index scans vs queries.
#   db-worker    worker write bursts contend with db io.
#   worker-ml    both cpu-heavy: core contention.
#   worker-search cpu contention, milder.
#   ml-search    cpu + io contention, the worst pairing after db pairs.
#   static+search asset serving beside search is harmless/helpful.
#   static-ml    ml checkpoint traffic eats static bandwidth.
# Same-kind (diagonal): two dbs / two mls / two searches contend hard;
# duplicated caches waste memory; static and queue replicas are benign.

_COMPANION_PAIRS = {
    ("api", "cache"): 0.06,
    ("api", "db"): 0.03,
    ("api", "queue"): 0.025,
    ("api", "search"): 0.02,
    ("api", "static"): 0.015,
    ("api", "ml"): -0.07,
    ("api", "worker"): -0.02,
    ("cache", "db"): 0.04,
    ("cache", "search"): 0.03,
    ("cache", "static"): 0.025,
    ("cache", "ml"): -0.025,
    ("cache", "queue"): -0.01,
    ("queue", "worker"): 0.06,
    ("queue", "db"): 0.02,
    ("queue", "ml"): 0.015,
    ("db", "ml"): -0.05,
    ("db", "search"): -0.03,
    ("db", "worker"): -0.025,
    ("worker", "ml"): -0.04,
    ("worker", "search"): -0.02,
    ("ml", "search"): -0.045,
    ("static", "search"): 0.01,
    ("static", "ml"): -0.015,
}

_SAME_KIND = {
    "api": -0.01, "cache": -0.02, "queue": 0.01, "db": -0.06,
    "worker": -0.015, "ml": -0.075, "static": 0.01, "search": -0.04,
}


def _build_companion_matrix():
    matrix = {a: {b: 0.0 for b in KINDS} for a in KINDS}
    for kind, score in _SAME_KIND.items():
        matrix[kind][kind] = score
    for (a, b), score in _COMPANION_PAIRS.items():
        matrix[a][b] = score
        matrix[b][a] = score
    return matrix


#: COMPANIONS[a][b] == COMPANIONS[b][a] for all kinds a, b.
COMPANIONS = _build_companion_matrix()


def companion_score(kind_a, kind_b):
    """Help (>0) / harm (<0) score for two kinds sharing a bed."""
    return COMPANIONS[kind_a][kind_b]


# Neighbour effects saturate: a bed full of friends does not stack forever.
NEIGHBOUR_CAP = 0.25
NEIGHBOUR_FLOOR = -0.30


def neighbour_effect(kind, neighbour_kinds):
    """Companion effect of ``neighbour_kinds`` on ``kind``.

    Diminishing returns: the summed pair scores are divided by
    sqrt(neighbour count), then capped, so a crowded bed does not stack
    help or harm without limit.
    """
    if not neighbour_kinds:
        return 0.0
    total = sum(COMPANIONS[kind][other] for other in neighbour_kinds)
    total /= len(neighbour_kinds) ** 0.5
    return max(NEIGHBOUR_FLOOR, min(NEIGHBOUR_CAP, total))


# --------------------------------------------------------------------------
# Services and beds
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Service:
    id: str
    kind: str

    @property
    def spec(self):
        return KINDS[self.kind]

    @property
    def cpu(self):
        return self.spec.cpu

    @property
    def mem(self):
        return self.spec.mem


@dataclass
class Bed:
    """A node: cpu/mem capacity, nutrient stock + replenishment, occupants."""

    id: str
    cpu_capacity: float = 16.0
    mem_capacity: float = 16.0
    nutrient_stock: dict = field(default_factory=lambda: _nutrients(36, 36, 36))
    nutrient_max: dict = field(default_factory=lambda: _nutrients(48, 48, 48))
    nutrient_replenish: dict = field(default_factory=lambda: _nutrients(8, 8, 8))
    occupants: list = field(default_factory=list)  # service ids placed here

    def clone(self):
        return Bed(
            id=self.id,
            cpu_capacity=self.cpu_capacity,
            mem_capacity=self.mem_capacity,
            nutrient_stock=dict(self.nutrient_stock),
            nutrient_max=dict(self.nutrient_max),
            nutrient_replenish=dict(self.nutrient_replenish),
            occupants=list(self.occupants),
        )


def make_beds(count, nutrient_scale=1.0):
    """Fresh beds with identical capacity; nutrient stocks scaled if asked."""
    beds = []
    for i in range(count):
        bed = Bed(id=f"bed-{i}")
        if nutrient_scale != 1.0:
            bed.nutrient_stock = {n: v * nutrient_scale
                                  for n, v in bed.nutrient_stock.items()}
            bed.nutrient_max = {n: v * nutrient_scale
                                for n, v in bed.nutrient_max.items()}
            bed.nutrient_replenish = {n: v * nutrient_scale
                                      for n, v in bed.nutrient_replenish.items()}
        beds.append(bed)
    return beds


def make_services(count, rng):
    """Generate ``count`` services; kind mix drawn from ``rng`` only."""
    kinds = sorted(KIND_WEIGHTS)
    weights = [KIND_WEIGHTS[k] for k in kinds]
    return [Service(id=f"svc-{i:02d}", kind=rng.choices(kinds, weights)[0])
            for i in range(count)]


# --------------------------------------------------------------------------
# Placement policies: place(services, beds, rng) -> {service_id: bed_id|None}
# --------------------------------------------------------------------------
# Policies never mutate ``beds``; they track tentative load internally.
# For the plain placement contract beds are expected empty and load starts
# at zero; simulate()'s rotation passes pre-existing load (occupants and
# weeds) into the garden scorer explicitly.


class _Load:
    """Tentative per-bed load while a policy is placing."""

    def __init__(self, beds, initial=None):
        self.beds = list(beds)
        self.cpu = {b.id: 0.0 for b in self.beds}
        self.mem = {b.id: 0.0 for b in self.beds}
        self.kinds = {b.id: [] for b in self.beds}  # occupant kinds
        if initial:
            for bed_id, (cpu, mem, kinds) in initial.items():
                self.cpu[bed_id] = cpu
                self.mem[bed_id] = mem
                self.kinds[bed_id] = list(kinds)

    def fits(self, service, bed):
        return (self.cpu[bed.id] + service.cpu <= bed.cpu_capacity
                and self.mem[bed.id] + service.mem <= bed.mem_capacity)

    def add(self, service, bed):
        self.cpu[bed.id] += service.cpu
        self.mem[bed.id] += service.mem
        self.kinds[bed.id].append(service.kind)

    def utilisation(self, bed):
        return max(self.cpu[bed.id] / bed.cpu_capacity,
                   self.mem[bed.id] / bed.mem_capacity)


def place_random(services, beds, rng):
    """Shuffled first-fit: random order, first bed with room."""
    order = list(services)
    rng.shuffle(order)
    load = _Load(beds)
    assignment = {}
    for service in order:
        assignment[service.id] = None
        for bed in load.beds:
            if load.fits(service, bed):
                load.add(service, bed)
                assignment[service.id] = bed.id
                break
    return assignment


def place_binpack(services, beds, rng):
    """First-fit decreasing by cpu+mem.  Companion- and nutrient-blind."""
    order = sorted(services, key=lambda s: (-(s.cpu + s.mem), s.id))
    load = _Load(beds)
    assignment = {}
    for service in order:
        assignment[service.id] = None
        for bed in load.beds:
            if load.fits(service, bed):
                load.add(service, bed)
                assignment[service.id] = bed.id
                break
    return assignment


# Garden scoring weights.  The policy is a greedy heuristic, not an oracle:
# it can fragment capacity, it pays for rotation and weeding in simulate(),
# and its companion term saturates, so it does not win by construction.
_GARDEN_COMPANION_W = 4.0     # weight on capped neighbour effect
_GARDEN_NUTRIENT_W = 0.6      # weight on nutrient balance term
_GARDEN_HEADROOM_W = 0.5      # weight on headroom term
_GARDEN_EMPTY_BED_PENALTY = 0.15  # opening a fresh bed is not free
_GARDEN_TARGET_UTIL = 0.65    # utilisation the headroom term prefers


def garden_bed_score(service, bed, load):
    """Score placing ``service`` on ``bed`` given tentative ``load``.

    Terms: companion help/harm with prospective neighbours, nutrient
    balance (stock headroom for what the service draws, credit for what it
    produces into a depleted pool), and capacity headroom (prefers beds
    near the target utilisation, penalises both near-full and empty beds).
    """
    neighbours = load.kinds[bed.id]
    companion = neighbour_effect(service.kind, neighbours)

    nutrient = 0.0
    for n in NUTRIENTS:
        stock_ratio = bed.nutrient_stock[n] / bed.nutrient_max[n] \
            if bed.nutrient_max[n] else 0.0
        draw = service.spec.nutrient_draw[n]
        produce = service.spec.nutrient_produce[n]
        if draw:
            # Drawing from a full pool is fine; from a depleted pool is not.
            nutrient += (stock_ratio - 0.5) * min(draw, 2.0) / 2.0
        if produce:
            # Producing into a depleted pool is valuable; into a full
            # pool it is wasted.
            nutrient += (0.5 - stock_ratio) * min(produce, 2.0) / 2.0
    nutrient /= len(NUTRIENTS)

    util_after = max((load.cpu[bed.id] + service.cpu) / bed.cpu_capacity,
                     (load.mem[bed.id] + service.mem) / bed.mem_capacity)
    headroom = -abs(util_after - _GARDEN_TARGET_UTIL)
    if util_after > 0.9:
        headroom -= (util_after - 0.9) * 2.0  # contention zone

    score = (_GARDEN_COMPANION_W * companion
             + _GARDEN_NUTRIENT_W * nutrient
             + _GARDEN_HEADROOM_W * headroom)
    if not neighbours:
        score -= _GARDEN_EMPTY_BED_PENALTY
    return score


def place_garden(services, beds, rng, initial_load=None):
    """Companion-aware greedy placement, deterministic tie-breaking.

    Most-constrained services first (largest footprint, then most harmful
    to others, then id); each goes to its highest-scoring bed that fits,
    ties broken by lowest bed id.  ``rng`` is accepted for the shared
    interface but unused: the policy is deterministic.
    """
    del rng  # deterministic by design
    harm = {k: -sum(min(0.0, v) for v in COMPANIONS[k].values())
            for k in KINDS}
    order = sorted(services,
                   key=lambda s: (-(s.cpu + s.mem), -harm[s.kind], s.id))
    load = _Load(beds, initial_load)
    assignment = {}
    for service in order:
        best_bed, best_score = None, None
        for bed in sorted(load.beds, key=lambda b: b.id):
            if not load.fits(service, bed):
                continue
            score = garden_bed_score(service, bed, load)
            if best_score is None or score > best_score + 1e-12:
                best_bed, best_score = bed, score
        assignment[service.id] = best_bed.id if best_bed else None
        if best_bed:
            load.add(service, best_bed)
    return assignment


#: Policy name -> placement function, all with the same interface.
POLICIES = {
    "random": place_random,
    "binpack": place_binpack,
    "garden": place_garden,
}
