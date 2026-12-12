"""Season simulation and benchmark for Garden Protocol (simulation only).

Rules (documented here because Slice B's SPEC mirrors them):

* Demand trace: generated once per seed -- service population, per-season
  demand per service (base demand x seasonal multiplier x noise) and
  exogenous weed spawn attempts are identical across policies.  Only the
  policy's reactions (placement, rotation, weeding) differ.
* Health of a placed service =
  ``(1 + capped companion effect) x nutrient factor x pressure factor``,
  clamped to [0.1, 1.3].  Nutrient factor is ``0.65 + 0.35 * sufficiency``
  where sufficiency is the worst nutrient ratio on its bed that season
  (nutrient draw scales with the season's demand load); pressure factor
  falls from 1.0 at 80% effective bed utilisation to 0.65 in overload.
  Unplaced services have health 0.
* Yield: gross yield is ``sum(demand * value * health)``; net yield
  subtracts real costs -- rotation moves and weeding both cost yield, so
  the garden policy is not free to churn or weed.  Served demand is
  ``demand * min(1, health)``.
* Weeds: spawn attempts land on a hinted bed and only take hold if that
  bed has cpu/mem room (packed beds resist weeds -- an honest advantage
  of binpacking).  Surviving weeds spread to their own bed with
  probability ``WEED_SPREAD_CHANCE`` per season.  The garden policy weeds
  every weed each season, paying ``WEEDING_COST`` per weed, and weeds
  still drain ``WEED_DRAIN_BEFORE_WEEDING`` of a season's nutrients
  before removal.  Baseline policies (random, binpack) never weed, so
  their weeds persist, drain fully, and spread.
* Rotation: between seasons the garden policy (only, and only when
  ``rotation=True``) greedily moves a service to another bed when the
  garden score there beats its current bed by ``ROTATION_THRESHOLD``,
  capped at ``max(1, services // 8)`` moves per season, each costing
  ``ROTATION_COST``.  Nutrient replenishment arrives between seasons,
  before rotation is evaluated.
* Nutrients: per bed and season, net draw = occupant draw - production
  + weed draw.  Stock covers net draw if it can; otherwise stock hits
  zero, sufficiency is the covered fraction, and a depletion event is
  recorded.  Net production refills stock up to the bed's maximum.
"""

from __future__ import annotations

import random

from .core import (KINDS, NUTRIENTS, POLICIES, SEASONS, WEED_CPU, WEED_DRAW,
                   WEED_MEM, _Load, garden_bed_score,
                   make_beds, make_services, neighbour_effect)

# Costs and weed parameters.  These are deliberately material relative to
# a service's seasonal yield (~8 units): rotation and weeding must earn
# their keep, and in some scenarios they do not.
ROTATION_COST = 6.0            # yield units per moved service
ROTATION_THRESHOLD = 0.25      # score improvement required to move
WEEDING_COST = 7.0             # yield units per weed removed
WEED_DRAIN_BEFORE_WEEDING = 0.25
WEED_SPREAD_CHANCE = 0.35
WEED_NEIGHBOUR_PENALTY = 0.05  # per surviving weed on the bed, capped
DEFAULT_WEED_RATE = 0.7        # exogenous spawn attempts per season
DEFAULT_SERVICES = 24


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def _pressure_factor(utilisation):
    """1.0 up to 80% effective utilisation, falling to 0.65 in overload."""
    if utilisation <= 0.8:
        return 1.0
    return max(0.65, 1.0 - 0.28 * (utilisation - 0.8) / 0.2)


def _make_trace(seed, seasons, services, bed_count, weed_rate,
                seasonal_amplitude):
    """Policy-independent trace: demand and weed spawn attempts.

    Uses its own RNG stream so no policy can perturb the trace.
    """
    rng = random.Random(seed * 1000003 + 17)
    demand = []           # demand[season][service_id]
    demand_by_kind = []   # demand_by_kind[season][kind]
    for season in range(seasons):
        season_idx = season % len(SEASONS)
        per_service = {}
        per_kind = {kind: 0.0 for kind in KINDS}
        for service in services:
            spec = service.spec
            multiplier = 1.0 + seasonal_amplitude * (
                spec.seasonal[season_idx] - 1.0)
            multiplier = max(0.1, multiplier)
            noise = rng.uniform(0.85, 1.15)
            amount = spec.base_demand * multiplier * noise
            per_service[service.id] = amount
            per_kind[service.kind] += amount
        demand.append(per_service)
        demand_by_kind.append(per_kind)

    weed_attempts = []    # weed_attempts[season] = [bed_index, ...]
    for _ in range(seasons):
        attempts = int(weed_rate)
        if rng.random() < weed_rate - attempts:
            attempts += 1
        weed_attempts.append([rng.randrange(bed_count)
                              for _ in range(attempts)])
    return demand, demand_by_kind, weed_attempts


def _resolve_beds(beds, nutrient_scale):
    if isinstance(beds, int):
        if beds < 1:
            raise ValueError("beds must be >= 1")
        return make_beds(beds, nutrient_scale=nutrient_scale)
    resolved = [bed.clone() for bed in beds]
    if not resolved:
        raise ValueError("beds must not be empty")
    if nutrient_scale != 1.0:
        for bed in resolved:
            bed.nutrient_stock = {n: v * nutrient_scale
                                  for n, v in bed.nutrient_stock.items()}
            bed.nutrient_max = {n: v * nutrient_scale
                                for n, v in bed.nutrient_max.items()}
            bed.nutrient_replenish = {
                n: v * nutrient_scale
                for n, v in bed.nutrient_replenish.items()}
    return resolved


def _resolve_services(services, seed):
    if services is None:
        services = DEFAULT_SERVICES
    if isinstance(services, int):
        if services < 1:
            raise ValueError("services must be >= 1")
        return make_services(services, random.Random(seed * 7919 + 3))
    resolved = list(services)
    if not resolved:
        raise ValueError("services must not be empty")
    return resolved


def _bed_load(beds, assignment, services_by_id, weeds):
    """Current cpu/mem/kinds per bed, weeds included in cpu/mem only."""
    load = {}
    for bed in beds:
        cpu = mem = 0.0
        kinds = []
        for service_id, bed_id in assignment.items():
            if bed_id == bed.id:
                service = services_by_id[service_id]
                cpu += service.cpu
                mem += service.mem
                kinds.append(service.kind)
        for weed in weeds:
            if weed["bed_id"] == bed.id:
                cpu += WEED_CPU
                mem += WEED_MEM
        load[bed.id] = (cpu, mem, kinds)
    return load


def _rotate(beds, assignment, services, services_by_id, weeds):
    """Garden crop rotation: greedy improving moves, capped. Returns moves."""
    beds_by_id = {bed.id: bed for bed in beds}
    cap = max(1, len(services) // 8)
    moves = 0
    for service in sorted(services, key=lambda s: s.id):
        if moves >= cap:
            break
        current_bed_id = assignment[service.id]
        # Load with this service removed, so scores compare like with like.
        reduced = dict(assignment)
        reduced[service.id] = None
        load = _Load(beds, _bed_load(beds, reduced, services_by_id, weeds))

        current_score = None
        if current_bed_id is not None:
            current_score = garden_bed_score(
                service, beds_by_id[current_bed_id], load)
        best_bed, best_score = None, None
        for bed in sorted(beds, key=lambda b: b.id):
            if bed.id == current_bed_id or not load.fits(service, bed):
                continue
            score = garden_bed_score(service, bed, load)
            if best_score is None or score > best_score + 1e-12:
                best_bed, best_score = bed, score
        if best_bed is None:
            continue
        if current_score is None or best_score > current_score + ROTATION_THRESHOLD:
            assignment[service.id] = best_bed.id
            moves += 1
    return moves


def simulate(policy, seed, seasons=8, beds=6, services=None, weeds=True,
             rotation=True, *, weed_rate=DEFAULT_WEED_RATE,
             nutrient_scale=1.0, seasonal_amplitude=1.0):
    """Run one simulation. Deterministic per (policy, seed, parameters).

    ``beds`` is a count or a list of ``Bed``; ``services`` is a count, a
    list of ``Service``, or None for the default population size.  The
    service population, demand trace and weed spawn attempts depend only
    on ``seed`` (and sizes), never on the policy.
    """
    if policy not in POLICIES:
        raise ValueError(f"unknown policy {policy!r}; "
                         f"expected one of {sorted(POLICIES)}")
    if seasons < 1:
        raise ValueError("seasons must be >= 1")
    bed_list = _resolve_beds(beds, nutrient_scale)
    service_list = _resolve_services(services, seed)
    services_by_id = {s.id: s for s in service_list}
    beds_by_id = {b.id: b for b in bed_list}

    demand, demand_by_kind, weed_attempts = _make_trace(
        seed, seasons, service_list, len(bed_list),
        weed_rate if weeds else 0.0, seasonal_amplitude)
    spread_rng = random.Random(seed * 104729 + 5)

    # Initial placement.  The random policy gets its own RNG stream so it
    # cannot perturb the shared trace.
    assignment = POLICIES[policy](
        service_list, bed_list, random.Random(seed * 31 + 7))

    weed_list = []        # {"id", "bed_id", "born_season"}
    weed_counter = 0
    initial_stock = sum(sum(b.nutrient_stock.values()) for b in bed_list)
    accounting = {"replenished": 0.0, "consumed": 0.0, "surplus": 0.0}

    season_records = []
    totals = {"yield": 0.0, "gross_yield": 0.0, "served": 0.0,
              "health_sum": 0.0, "unplaced": 0, "weed_loss": 0.0,
              "weeding_cost": 0.0, "rotation_cost": 0.0, "moves": 0,
              "nutrient_depletion_events": 0, "weeds_spawned": 0,
              "weeds_removed": 0}

    for season in range(seasons):
        moves = 0
        # Between seasons: soil replenishes, then garden rotates.
        if season > 0:
            for bed in bed_list:
                for n in NUTRIENTS:
                    before = bed.nutrient_stock[n]
                    bed.nutrient_stock[n] = min(
                        bed.nutrient_max[n], before + bed.nutrient_replenish[n])
                    accounting["replenished"] += bed.nutrient_stock[n] - before
            if rotation and policy == "garden":
                moves = _rotate(bed_list, assignment, service_list,
                                services_by_id, weed_list)
        rotation_cost = moves * ROTATION_COST

        # Weeds: exogenous spawns, then spread from survivors.
        spawned = 0
        if weeds:
            survivors = list(weed_list)
            load_now = _bed_load(bed_list, assignment, services_by_id,
                                 weed_list)
            cpu_used = {bid: v[0] for bid, v in load_now.items()}
            mem_used = {bid: v[1] for bid, v in load_now.items()}

            def try_add_weed(bed):
                nonlocal weed_counter, spawned
                if (cpu_used[bed.id] + WEED_CPU <= bed.cpu_capacity
                        and mem_used[bed.id] + WEED_MEM <= bed.mem_capacity):
                    weed_list.append({"id": f"weed-{weed_counter}",
                                      "bed_id": bed.id,
                                      "born_season": season})
                    weed_counter += 1
                    spawned += 1
                    cpu_used[bed.id] += WEED_CPU
                    mem_used[bed.id] += WEED_MEM
                    return True
                return False

            for bed_index in weed_attempts[season]:
                try_add_weed(bed_list[bed_index])
            for weed in survivors:
                if spread_rng.random() < WEED_SPREAD_CHANCE:
                    try_add_weed(beds_by_id[weed["bed_id"]])

        # Weeding: garden only, at a cost; weeds drain partially first.
        weeds_present = len(weed_list)
        weeded_this_season = []
        weeding_cost = 0.0
        if policy == "garden" and weed_list:
            weeded_this_season = weed_list
            weed_list = []
            weeding_cost = len(weeded_this_season) * WEEDING_COST

        # Per-bed nutrient accounting and sufficiency.
        occupants = {bed.id: [] for bed in bed_list}
        for service in service_list:
            bed_id = assignment[service.id]
            if bed_id is not None:
                occupants[bed_id].append(service)
        surviving_weeds = {bed.id: 0 for bed in bed_list}
        for weed in weed_list:
            surviving_weeds[weed["bed_id"]] += 1
        weeded_weeds = {bed.id: 0 for bed in bed_list}
        for weed in weeded_this_season:
            weeded_weeds[weed["bed_id"]] += 1

        bed_state = {}
        depletion_events = 0
        for bed in bed_list:
            stock_before = dict(bed.nutrient_stock)
            weed_factor = (surviving_weeds[bed.id]
                           + WEED_DRAIN_BEFORE_WEEDING * weeded_weeds[bed.id])
            sufficiency = 1.0
            sufficiency_no_weed = 1.0
            for n in NUTRIENTS:
                # Draw scales with this season's demand load: a kind in
                # its peak season pulls harder on the soil.
                net = sum((s.spec.nutrient_draw[n]
                           - s.spec.nutrient_produce[n])
                          * demand[season][s.id] / s.spec.base_demand
                          for s in occupants[bed.id])
                net_no_weed = net
                net += WEED_DRAW[n] * weed_factor
                if net <= 0:
                    before = bed.nutrient_stock[n]
                    bed.nutrient_stock[n] = min(bed.nutrient_max[n],
                                                before - net)
                    accounting["surplus"] += bed.nutrient_stock[n] - before
                elif bed.nutrient_stock[n] >= net:
                    bed.nutrient_stock[n] -= net
                    accounting["consumed"] += net
                else:
                    sufficiency = min(sufficiency,
                                      bed.nutrient_stock[n] / net)
                    accounting["consumed"] += bed.nutrient_stock[n]
                    bed.nutrient_stock[n] = 0.0
                    depletion_events += 1
                if net_no_weed > 0:
                    sufficiency_no_weed = min(
                        sufficiency_no_weed,
                        min(1.0, stock_before[n] / net_no_weed))
            cpu_used_bed = (sum(s.cpu for s in occupants[bed.id])
                            + WEED_CPU * surviving_weeds[bed.id])
            mem_used_bed = (sum(s.mem for s in occupants[bed.id])
                            + WEED_MEM * surviving_weeds[bed.id])
            bed_state[bed.id] = {
                "occupants": occupants[bed.id],
                "sufficiency": sufficiency,
                "sufficiency_no_weed": sufficiency_no_weed,
                "cpu_used": cpu_used_bed,
                "mem_used": mem_used_bed,
                "surviving_weeds": surviving_weeds[bed.id],
            }

        # Health and yield.
        gross_yield = served = weed_loss = health_sum = 0.0
        unplaced = 0
        for service in service_list:
            bed_id = assignment[service.id]
            amount = demand[season][service.id]
            if bed_id is None:
                unplaced += 1
                continue
            bed = beds_by_id[bed_id]
            state = bed_state[bed_id]
            neighbour_kinds = [s.kind for s in state["occupants"]
                               if s.id != service.id]
            companion = neighbour_effect(service.kind, neighbour_kinds)
            weed_penalty = min(0.15, WEED_NEIGHBOUR_PENALTY
                               * (state["surviving_weeds"]
                                  + WEED_DRAIN_BEFORE_WEEDING
                                  * weeded_weeds[bed_id]))
            load_factor = (sum(demand[season][s.id] / s.spec.base_demand
                               for s in state["occupants"])
                           / max(1, len(state["occupants"])))
            util = load_factor * max(state["cpu_used"] / bed.cpu_capacity,
                                     state["mem_used"] / bed.mem_capacity)
            pressure = _pressure_factor(util)
            nutrient_factor = 0.65 + 0.35 * state["sufficiency"]
            health = _clamp((1.0 + companion - weed_penalty)
                            * nutrient_factor * pressure, 0.1, 1.3)
            health_sum += health
            served += amount * min(1.0, health)
            gross_yield += amount * service.spec.value * health
            if state["surviving_weeds"] or weeded_weeds[bed_id]:
                # Counterfactual: same bed with no weeds at all.
                cpu_cf = state["cpu_used"] - WEED_CPU * state["surviving_weeds"]
                mem_cf = state["mem_used"] - WEED_MEM * state["surviving_weeds"]
                util_cf = load_factor * max(cpu_cf / bed.cpu_capacity,
                                            mem_cf / bed.mem_capacity)
                pressure_cf = _pressure_factor(util_cf)
                health_cf = _clamp(
                    (1.0 + companion)
                    * (0.65 + 0.35 * state["sufficiency_no_weed"])
                    * pressure_cf, 0.1, 1.3)
                weed_loss += (amount * service.spec.value
                              * max(0.0, health_cf - health))

        net_yield = gross_yield - rotation_cost - weeding_cost
        mean_health = health_sum / len(service_list)
        season_records.append({
            "season": season,
            "season_name": SEASONS[season % len(SEASONS)],
            "demand_by_kind": {k: round(v, 4)
                               for k, v in demand_by_kind[season].items()},
            "total_demand": round(sum(demand_by_kind[season].values()), 4),
            "yield": round(net_yield, 4),
            "gross_yield": round(gross_yield, 4),
            "served": round(served, 4),
            "health": round(mean_health, 4),
            "unplaced": unplaced,
            "weeds": weeds_present,
            "weeds_spawned": spawned,
            "weeds_removed": len(weeded_this_season),
            "weed_loss": round(weed_loss, 4),
            "weeding_cost": round(weeding_cost, 4),
            "rotation_cost": round(rotation_cost, 4),
            "moves": moves,
            "nutrient_depletion_events": depletion_events,
            "beds": [{
                "bed_id": bed.id,
                "occupants": [s.id for s in bed_state[bed.id]["occupants"]],
                "cpu_used": bed_state[bed.id]["cpu_used"],
                "mem_used": bed_state[bed.id]["mem_used"],
                "cpu_capacity": bed.cpu_capacity,
                "mem_capacity": bed.mem_capacity,
                "weeds": bed_state[bed.id]["surviving_weeds"],
                "nutrient_stock": {n: round(bed.nutrient_stock[n], 4)
                                   for n in NUTRIENTS},
                "nutrient_sufficiency": round(
                    bed_state[bed.id]["sufficiency"], 4),
            } for bed in bed_list],
        })
        totals["yield"] += net_yield
        totals["gross_yield"] += gross_yield
        totals["served"] += served
        totals["health_sum"] += mean_health
        totals["unplaced"] += unplaced
        totals["weed_loss"] += weed_loss
        totals["weeding_cost"] += weeding_cost
        totals["rotation_cost"] += rotation_cost
        totals["moves"] += moves
        totals["nutrient_depletion_events"] += depletion_events
        totals["weeds_spawned"] += spawned
        totals["weeds_removed"] += len(weeded_this_season)

    final_stock = sum(sum(b.nutrient_stock.values()) for b in bed_list)
    return {
        "policy": policy,
        "seed": seed,
        "seasons": season_records,
        "demand_trace": [record["demand_by_kind"]
                         for record in season_records],
        "services": [{"id": s.id, "kind": s.kind} for s in service_list],
        "assignment": dict(assignment),
        "summary": {
            "yield": round(totals["yield"], 4),
            "gross_yield": round(totals["gross_yield"], 4),
            "served": round(totals["served"], 4),
            "mean_health": round(totals["health_sum"] / seasons, 4),
            "unplaced": round(totals["unplaced"] / seasons, 4),
            "weed_loss": round(totals["weed_loss"], 4),
            "weeding_cost": round(totals["weeding_cost"], 4),
            "rotation_cost": round(totals["rotation_cost"], 4),
            "moves": totals["moves"],
            "nutrient_depletion_events": totals["nutrient_depletion_events"],
            "weeds_spawned": totals["weeds_spawned"],
            "weeds_removed": totals["weeds_removed"],
        },
        # Stock identity: final == initial + replenished + surplus - consumed
        "nutrient_accounting": {
            "initial_stock": round(initial_stock, 4),
            "final_stock": round(final_stock, 4),
            "replenished": round(accounting["replenished"], 4),
            "consumed": round(accounting["consumed"], 4),
            "surplus": round(accounting["surplus"], 4),
        },
    }


#: Benchmark scenarios: name -> simulate() keyword overrides.
SCENARIOS = {
    "balanced": {},
    "seasonal_swing": {"seasonal_amplitude": 2.4},
    "weed_pressure": {"weed_rate": 2.5},
    "nutrient_scarce": {"nutrient_scale": 0.35},
    # Tight capacity: packing efficiency matters most, companion-aware
    # spreading can fragment beds and leave services unplaced.
    "tight_capacity": {"services": 34, "beds": 5},
}

_BENCHMARK_METRICS = ("yield", "gross_yield", "mean_health", "unplaced",
                      "weed_loss", "weeding_cost", "rotation_cost",
                      "nutrient_depletion_events", "moves")


def run_benchmark(seeds=(42, 43, 44, 45, 46)):
    """Mean metrics per scenario per policy over ``seeds``.

    Returns a JSON-serialisable dict:
    ``{"seeds": [...], "scenarios": {name: {policy: {metric: mean}}}}``
    with floats rounded to 3 decimals.  Every policy faces the identical
    demand/weed trace for a given seed.
    """
    seeds = list(seeds)
    scenarios = {}
    for name, overrides in SCENARIOS.items():
        per_policy = {}
        for policy in ("random", "binpack", "garden"):
            runs = [simulate(policy, seed, **overrides)["summary"]
                    for seed in seeds]
            per_policy[policy] = {
                metric: round(sum(run[metric] for run in runs) / len(runs), 3)
                for metric in _BENCHMARK_METRICS
            }
        scenarios[name] = per_policy
    return {"seeds": seeds, "scenarios": scenarios}
