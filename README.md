# Garden Protocol

Companion planting for services: neighbours that help or harm, seasons of
traffic, weeds that hog resources, soil nutrients as shared quotas, and crop
rotation between beds.

**Live demo:** https://geltraxgt.github.io/garden-protocol/
**Spec:** [SPEC.md](SPEC.md) (RFC-style, explicitly not an IETF document)

![Demo](docs/screenshots/demo.png)
![Seasons turning](docs/screenshots/garden.gif)

## Idea

Services are plants. Beds are nodes with finite cpu/memory and soil nutrients
(io / bandwidth / connections quotas that deplete and replenish). Eight
service kinds — api, cache, queue, db, worker, ml, static, search — have
companion relationships: a cache beside an api helps, ml beside a
latency-sensitive api harms, two io-heavy kinds together contend. Demand
swings by season. Weeds appear, spread, and drain nutrients. Crop rotation
moves kinds between beds so soil recovers.

Three placement policies face identical seeded demand, service populations and
weed spawn attempts:

- **random** — shuffled first-fit.
- **binpack** — first-fit decreasing by cpu+mem, companion-blind.
- **garden** — companion-aware scoring (neighbour help/harm, nutrient
  balance, headroom), weeds at a yield cost, rotates between seasons at a
  move cost.

## Benchmark (real run, `bench/results.json`, seeds 42–46, mean yield)

| scenario | random | binpack | garden |
|---|---:|---:|---:|
| balanced | 1164.1 | 1137.6 | **1275.6** |
| seasonal_swing | 1229.0 | 1207.8 | **1293.7** |
| weed_pressure | 1109.8 | 1083.5 | **1220.2** |
| nutrient_scarce | 941.5 | 921.7 | **1110.0** |
| tight_capacity | **1489.1** | 1445.5 | 1428.9 |

Honest reading: garden wins where companions, nutrients and weeds matter —
most under nutrient scarcity (+18% over random), where nutrient-aware
placement and rotation keep depletion events down. **Garden loses under
tight capacity**: companion scoring fragments beds, leaves the most services
unplaced (2.0 vs random's 1.2), and binpack's dumb packing wins. Weeding
economics are also questionable: under weed pressure garden pays 81.2 yield
units to weed, more than the ~64 units of weed loss the baselines suffer —
it wins that scenario on companions, not on weeding. Rotation and weeding
costs are charged against garden in every number above.

## Run it

```sh
./bin/garden demo    # one seeded run, yield + health by policy
./bin/garden bench   # regenerate bench/results.json from the core
./bin/garden sim --policy garden --seed 42
python3 -m unittest discover -s tests
```

Exit codes: 0 ok, 2 usage/refusal (including missing core — the bench
refuses rather than fabricate), 1 error.

## Honest limits

Simulation only: invented kinds, companion scores, seasons and costs, chosen
for legibility, not fitted to any real fleet. Companion effects are asserted
by the model, so garden winning companion scenarios is partly by construction
— the interesting results are the costs (tight capacity, weeding economics)
and where the margin comes from. No real scheduler, no migration downtime
model, no noisy measurements, weeds are a scalar drain. The web demo mirrors
the rules in JavaScript at illustrative scale; benchmark numbers come only
from the Python core.

## Future work

Learned companion scores from telemetry, migration downtime in rotation cost,
per-bed soil specialisation, weed resistance, second implementation against
SPEC.md.

MIT licensed. Crazy slate 7.
