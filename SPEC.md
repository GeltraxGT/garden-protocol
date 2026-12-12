# Garden Protocol

```text
Garden Protocol                                              Experimental
Category: Informational (simulation)                    Crazy Slate 7
Status: Project specification — NOT an IETF document
```

> **This is not an IETF RFC, not an Internet Standard, and not a standards
> track document of any kind.** It borrows the *shape* of an RFC (numbered
> sections, requirement keywords, security considerations) because that shape
> is a clear way to specify a protocol-like system. No IETF working group,
> IESG, or RFC Editor has reviewed, approved, or published it. The key words
> "MUST", "MUST NOT", "SHOULD", and "MAY" below are used in their ordinary
> RFC 2119 sense *within this project only*, to distinguish rules the
> simulation enforces from choices an implementation may vary.

## Abstract

Garden Protocol is a **simulation** of service placement modelled as
companion planting. Services are plants, nodes are garden beds with finite
CPU/memory capacity and shared nutrient quotas ("soil"), service kinds help
or harm each other as neighbours, traffic arrives in seasons, resource-hog
"weed" services invade and drain nutrients, and crop rotation moves kinds
between beds so soil recovers. A companion-aware placement policy (`garden`)
is compared against two baselines (`random`, `binpack`) on identical seeded
demand. Every number this project reports MUST come from running the merged
simulation core; nothing in this specification is a measurement of a real
system.

## 1. Introduction

Conventional schedulers optimise packing: fit the most work into the fewest
nodes. That ignores *interaction* between co-located services — a cache
beside the API it serves is worth more than the same cache three racks away,
while a latency-sensitive API beside a CPU-saturating ML job is worth less
than either alone. Garden Protocol makes those interactions explicit,
priced, and testable, using a gardening vocabulary because the dynamics
genuinely resemble the source domain:

| Garden | System |
| --- | --- |
| Plant | A running service instance |
| Species / kind | Service kind (`api`, `cache`, …) |
| Bed | A node with CPU/memory capacity |
| Soil nutrients | Shared quotas (I/O budget, connection pools, bandwidth) that deplete and replenish |
| Companion planting | Co-location help/harm between kinds |
| Season | A traffic cycle phase with per-kind demand multipliers |
| Weed | A resource-hog service that appears, spreads, and drains nutrients |
| Crop rotation | Moving kinds between beds between seasons so soil recovers |
| Yield | Served demand weighted by value and health |

### 1.1 Scope and non-goals

This specification defines a deterministic, stdlib-only Python simulation
and its interfaces. It does **not** define a wire protocol, a real
scheduler, or an orchestrator integration. It MUST NOT be cited as evidence
about any production system. Where the simulation simplifies reality, §11
says so plainly.

## 2. Terminology

- **Kind**: a service category with fixed resource, nutrient, demand, and
  value parameters (§3.1).
- **Service**: one instance of a kind, requiring CPU and memory.
- **Bed**: a node offering CPU/memory capacity and nutrient stock (§3.2).
- **Assignment**: a mapping from services to beds (or unplaced).
- **Health**: a per-service or aggregate factor in `[0, 1]`-ish range
  reflecting neighbour effects, nutrient sufficiency, and capacity
  pressure (§5).
- **Yield**: served demand weighted by kind value and health (§5).
- **Weed**: an adversarial service not in the operator's service set (§7).
- **Rotation**: reassignment of kinds between beds at season boundaries
  (§8), counted as *moves* with a cost.
- **Policy**: a placement strategy with the interface in §9.1.

## 3. Model

### 3.1 Service kinds

An implementation MUST provide at least these kinds: `api`, `cache`,
`queue`, `db`, `worker`, `ml`, `static`, `search`. Each kind MUST define:

- CPU and memory footprint per instance;
- nutrient draw and/or production per nutrient (§6);
- base demand (units of work offered per season at multiplier 1.0);
- seasonal demand multipliers for the four seasons (§4);
- value per served unit.

Qualitative profiles (exact numbers are defined by the core implementation
and MUST be documented there; this specification fixes the *shape*, so the
spec and core cannot silently disagree about which parameters exist):

| Kind | Character | Typically |
| --- | --- | --- |
| `api` | Latency-sensitive request handling | Moderate CPU, low memory, high value |
| `cache` | In-memory cache | Low CPU, high memory, produces "locality" for neighbours |
| `queue` | Message queue / broker | Moderate CPU/memory, steady demand |
| `db` | Database | I/O-heavy, high memory, high value |
| `worker` | Background job processor | CPU-heavy, delay-tolerant |
| `ml` | ML inference/training | Very CPU-heavy, bursty, harms latency neighbours |
| `static` | Static content serving | Light, cheap, low value per unit |
| `search` | Search index/query | I/O- and memory-heavy |

### 3.2 Beds

A bed MUST have finite CPU and memory capacity, a nutrient stock per
nutrient with a replenishment rate, and a set of occupants. Capacity is a
hard constraint: an assignment MUST NOT exceed a bed's CPU or memory
capacity, and tests MUST verify this. Nutrient stock is a soft constraint:
running a bed's stock to zero degrades health and records a *nutrient
depletion event* rather than forbidding placement (§6).

### 3.3 Determinism and fairness

For a given seed, `simulate` MUST be deterministic. Across policies, the
service set and demand trace for a seed MUST be identical, so differences
in yield are attributable to placement, weeding, and rotation — not to
luck. Randomness MUST flow from a seeded generator passed through the
policy interface, never from global state or wall-clock time.

## 4. Seasons

Time advances in seasons; a simulation runs a configurable number of
seasons (default 8, i.e. two full four-season cycles). In each season,
demand for a kind is its base demand scaled by that kind's multiplier for
the season. Multipliers SHOULD differ meaningfully by kind — e.g. `static`
and `api` peaking in a retail/holiday season, `worker` peaking in a
batch/reporting season, `ml` spiking when models retrain — so that a
placement that is optimal in one season is not automatically optimal in
the next. That mismatch is what makes rotation (§8) worth its cost.
Seasonal demand MUST be part of the seeded trace shared across policies.

## 5. Health and yield

Per season, each placed service's health reflects three factors:

1. **Neighbour effects** — the sum of companion scores (§5.1) with services sharing its bed.
2. **Nutrient sufficiency** — whether the bed's nutrient stock covers the
   occupants' aggregate draw.
3. **Capacity pressure** — how close the bed is to its CPU/memory limits;
   a nearly-full bed is fragile even if it is legal.

Yield for a season is served demand weighted by kind value and health:
roughly, `Σ served_units(kind) × value(kind) × health`. Unplaced services
serve nothing and contribute zero. Implementations MUST document the exact
health formula in code; this specification requires only that each factor
moves health in the direction stated above, and that tests demonstrate the
companion-effect direction (helpful neighbours raise health/yield, harmful
neighbours lower it) with everything else held equal.

### 5.1 Companion rules

Companion scores form a **symmetric** matrix over kinds: if `cache` helps
`api`, `api` helps `cache` by the same score. Symmetry is a modelling
choice (real locality benefits are often one-directional) made so placement
scoring is order-independent; §11 records the simplification. Every pair's
score SHOULD carry a documented rationale. The intended rationale set:

**Helpful pairings**

- `cache` + `api`: cache hits avoid network hops for the API's hot path.
- `cache` + `db`: cache absorbs read load that would otherwise hit the DB.
- `cache` + `search`: cached query results and index pages stay local.
- `cache` + `static`: static assets served from local memory.
- `queue` + `worker`: workers consume from a local broker; short, frequent
  messages stay on-node.
- `api` + `queue`: enqueueing work is a local call instead of a network hop.
- `worker` + `db`: batch writes and reads are local (mild help; see harm
  note for I/O contention below).

**Harmful pairings**

- `ml` + `api`: ML saturates CPU and pollutes caches; API tail latency
  suffers. The canonical bad neighbour.
- `ml` + `search`: both are memory-bandwidth hungry.
- `ml` + `worker`: two CPU-saturating kinds contend for the same cores.
- `db` + `search`: two I/O-heavy kinds contend for the same storage/network
  budget ("two io-heavy kinds together").
- `db` + `queue`: both fsync-heavy; write latency compounds (mild harm).
- `api` + `api` / same-kind crowding: replicas of a kind on one bed share
  fate and contend identically; implementations MAY score same-kind pairs
  mildly negative to encourage spread.

Pairs not listed SHOULD score near zero rather than being invented as
strong effects.

## 6. Soil and nutrients

Nutrients model shared quotas: connection pools, I/O budget, egress
bandwidth, file descriptors — resources that are not owned by one service
but drained by all occupants of a bed. Each bed holds a stock per nutrient
that replenishes per season; each kind draws (and some kinds, notably
`cache`, effectively produce) nutrients per season. Rules:

- Stock MUST be accounted exactly: stock change = replenishment +
  production − draw − weed drain, floored at zero, with depletion events
  counted when demand exceeds stock. Tests MUST verify nutrient accounting.
- A kind that draws heavily on the nutrient another kind needs creates
  *soil competition* even if the pair has no direct companion score.
- Rotation (§8) exists largely to let a bed's stock recover: moving a
  heavy drawer away for a season lets replenishment refill the pool.

## 7. Weeds

Weeds are resource-hog services outside the operator's set: a runaway
batch job, a forgotten debug container, a tenant abusing shared quota.
Model:

- Weeds **spawn** on beds with some seeded probability/rate, worse under
  the `weed_pressure` benchmark scenario.
- Weeds **spread**: an unweeded weed MAY seed neighbouring beds in later
  seasons.
- Weeds **drain** nutrients (and occupy capacity) while producing no yield.
- The `garden` policy **weeds**: it removes weeds at a cost (operator time
  / move budget). Baseline policies do not weed — or, if an implementation
  chooses a different rule, it MUST document it in code and in benchmark
  output, because "garden wins only because only it may weed" is exactly
  the kind of hidden advantage §11 requires disclosing. Weed loss (yield
  or nutrient loss attributable to weeds) MUST be reported per policy.
- Tests MUST show weeds hurt: the same seed with weeds enabled yields no
  more than with weeds disabled, for a non-weeding policy.

## 8. Crop rotation

Between seasons, the `garden` policy MAY rotate: move kinds between beds
so that (a) beds whose nutrient stock is depleted rest from heavy drawers,
(b) kinds whose seasonal demand is rising get beds with headroom, and
(c) harmful neighbour combinations formed by weed removal or demand shifts
are broken up. Rotation is not free: each move MUST be counted and charged
a cost (migration time, cache cold-start), reported as *moves* in benchmark
output. An implementation MUST NOT rotate baselines silently; if baselines
never rotate, that asymmetry MUST be stated wherever results are shown.
Tests MUST show rotation has a measurable effect (in either direction —
an honest result may be that rotation costs more than it earns in some
scenario).

## 9. Placement algorithm

### 9.1 Policy interface

All policies share one interface:

```python
place(services, beds, rng) -> assignment
```

`assignment` maps each service to a bed or marks it unplaced. Policies MUST
respect bed capacity (§3.2) and MUST be deterministic given `rng` state.

### 9.2 Baselines

- **`random`**: shuffled first-fit. Services are shuffled with `rng`, then
  each is placed in the first bed with room. This is the floor.
- **`binpack`**: first-fit decreasing by CPU+memory, companion-blind. This
  is the conventional scheduler: tight packing, no interaction model.

### 9.3 The garden policy

`garden` scores each candidate bed for a service by, at minimum:

1. **Companion score** — sum of help/harm scores with the bed's current
   occupants (§5.1);
2. **Nutrient balance** — whether the bed's stock and replenishment cover
   the service's draw alongside existing occupants, preferring beds where
   the service's production offsets others' draw;
3. **Headroom** — remaining CPU/memory after placement, preferring beds
   that will not be capacity-pressured (§5).

The service is placed in the highest-scoring bed that fits; ties MUST be
broken deterministically (e.g. by bed index), never by dict/hash ordering
or wall-clock. Services SHOULD be considered in a documented order (e.g.
highest value density first) so scarce good beds go to services that
benefit most. The exact weights are implementation-defined but MUST be
documented in code, because the weights *are* the policy claim being
tested.

## 10. Simulation and benchmark interfaces

The core (`garden/sim.py`) provides:

```python
simulate(policy, seed, seasons=8, beds=6, services=..., weeds=True,
         rotation=True) -> dict
run_benchmark(seeds=(42, 43, 44, 45, 46)) -> dict
```

`run_benchmark` MUST cover at least the scenarios `balanced`,
`seasonal_swing`, `weed_pressure`, and `nutrient_scarce`, and for each
policy (`random`, `binpack`, `garden`) report: mean yield, mean health,
unplaced count, weed loss, nutrient depletion events, and moves. Output
MUST be JSON-serialisable with rounded floats.

`bench/bench.py` imports `garden.sim.run_benchmark` and writes
`bench/results.json`. If the core is absent it MUST refuse — exit code 2
with a clear message — and MUST NOT fabricate, estimate, or placeholder
results. Benchmark results are generated only by running the merged core
at integration time.

The CLI (`bin/garden`) provides `demo`, `bench`, and `sim` subcommands
with exit codes: `0` success, `2` usage error or refusal (including a
missing core), `1` runtime error. `demo` runs a small simulation and prints
yield by policy.

## 11. Honest limits

- **This is a simulation, labelled everywhere.** Companion scores, nutrient
  rates, weed behaviour, and seasonal multipliers are invented parameters,
  chosen to be plausible and documented — not fitted to measurements.
- **Symmetric companions** (§5.1) simplify one-directional locality.
- **Asymmetries favour `garden` by design**: only it weeds (§7) and
  rotates (§8). Results MUST be read as "companion-aware placement *plus*
  weeding *plus* rotation vs. packing alone", and any scenario where
  `garden` loses (e.g. rotation cost exceeding soil benefit, or `binpack`
  winning when demand is flat and nutrients plentiful) MUST be reported,
  not omitted.
- **No failure model**: beds do not crash, services do not restart, network
  topology between beds is not modelled, and demand is exogenous (yield
  does not feed back into demand).
- **Small scale**: a handful of beds and kinds. Nothing here extrapolates
  to fleet-scale scheduling, and the greedy scoring in §9.3 is not claimed
  optimal even within the model.
- **Health is a construct**: the §5 formula is a modelling device, not a
  measured SLO.

## 12. Abuse and security considerations

Even a simulation has an abuse surface, because its *rules* are the kind a
real scheduler would inherit:

- **Companion gaming**: a tenant declares its service a kind that scores
  helpfully beside valuable neighbours (e.g. claiming `cache` while
  behaving like `ml`) to win good beds. Mitigation in a real system:
  measure behaviour, don't trust declared kind; in this simulation, kinds
  are honest by construction and that assumption MUST be stated.
- **Weed denial-of-service**: weeds that spawn faster than the weeding
  budget, or spread to every bed, turn nutrient drain into a liveness
  failure. The `weed_pressure` scenario exists to find that threshold;
  implementations SHOULD report the spawn rate at which `garden` stops
  keeping up rather than only reporting wins.
- **Nutrient hoarding**: a service that draws nutrients it does not need
  (holding connections open, pre-allocating I/O budget) starves neighbours
  without violating capacity. Per-kind draw caps and depletion-event
  accounting (§6) are the model's only defences; a real system would need
  enforcement, which is out of scope.
- **Rotation thrash**: an adversary (or a buggy controller) rotating every
  season pays migration cost for no soil benefit. Move counting (§8) makes
  thrash visible; a move budget SHOULD bound it.
- **Benchmark manipulation**: cherry-picked seeds or scenarios. Seeds and
  scenarios are fixed in §10, results are generated by running the core
  (§10), and `bench/bench.py` refuses rather than fabricates — the
  anti-fabrication rule is a security property of the project's reporting,
  not merely a convenience.
- This project runs no network service, handles no credentials, and takes
  no untrusted input beyond CLI arguments, which MUST be validated with
  usage errors (exit 2) rather than tracebacks.

## 13. IANA considerations

None. This document requests no registries, code points, or allocations,
consistent with it not being an IETF document.

## 14. References

- RFC 2119, "Key words for use in RFCs to Indicate Requirement Levels" —
  for the keyword convention borrowed in the header note only.
- `CONTRACT.md` in this repository — the binding build contract; where this
  specification and the contract disagree, the contract governs the build
  and this file MUST be corrected.
- Companion-planting practice (e.g. the Three Sisters: maize, beans,
  squash) — the source metaphor: structure, nitrogen fixing, and ground
  cover as complementary roles, mirrored here by `api`, `cache`, and
  `static`.
