import json
import unittest

from garden.core import Bed, Service
from garden.sim import run_benchmark, simulate


class SimulateTest(unittest.TestCase):
    def test_deterministic_per_seed(self):
        self.assertEqual(simulate("garden", 42), simulate("garden", 42))
        self.assertEqual(simulate("random", 42), simulate("random", 42))

    def test_identical_trace_across_policies(self):
        results = {policy: simulate(policy, 42)
                   for policy in ("random", "binpack", "garden")}
        traces = [r["demand_trace"] for r in results.values()]
        self.assertEqual(traces[0], traces[1])
        self.assertEqual(traces[1], traces[2])
        populations = [r["services"] for r in results.values()]
        self.assertEqual(populations[0], populations[1])
        self.assertEqual(populations[1], populations[2])
        # A different seed is a different trace.
        self.assertNotEqual(traces[0], simulate("garden", 43)["demand_trace"])

    def test_capacity_never_exceeded_including_weeds(self):
        for policy in ("random", "binpack", "garden"):
            result = simulate(policy, 42, weed_rate=2.5)
            for season in result["seasons"]:
                for bed in season["beds"]:
                    self.assertLessEqual(bed["cpu_used"], bed["cpu_capacity"])
                    self.assertLessEqual(bed["mem_used"], bed["mem_capacity"])

    def test_nutrient_accounting_identity_and_bounds(self):
        for policy in ("random", "binpack", "garden"):
            result = simulate(policy, 42, nutrient_scale=0.35)
            account = result["nutrient_accounting"]
            self.assertAlmostEqual(
                account["final_stock"],
                account["initial_stock"] + account["replenished"]
                + account["surplus"] - account["consumed"],
                places=3)
            for season in result["seasons"]:
                for bed in season["beds"]:
                    for stock in bed["nutrient_stock"].values():
                        self.assertGreaterEqual(stock, 0.0)
                    self.assertGreaterEqual(bed["nutrient_sufficiency"], 0.0)
                    self.assertLessEqual(bed["nutrient_sufficiency"], 1.0)

    def test_companion_effect_direction_in_simulation(self):
        # Same single bed, no weeds: api beside cache is healthier than
        # api beside ml.
        friendly = simulate(
            "binpack", 42, seasons=1, beds=1, weeds=False,
            services=[Service("a", "api"), Service("c", "cache")])
        hostile = simulate(
            "binpack", 42, seasons=1, beds=1, weeds=False,
            services=[Service("a", "api"), Service("m", "ml")])
        self.assertGreater(friendly["summary"]["mean_health"],
                           hostile["summary"]["mean_health"])

    def test_weeds_hurt_baselines_and_garden_pays_to_weed(self):
        weedy = simulate("binpack", 42, weed_rate=2.5)
        clean = simulate("binpack", 42, weeds=False)
        self.assertLess(weedy["summary"]["yield"],
                        clean["summary"]["yield"])
        self.assertGreater(weedy["summary"]["weed_loss"], 0)
        self.assertGreater(weedy["summary"]["weeds_spawned"], 0)
        self.assertEqual(weedy["summary"]["weeds_removed"], 0)

        garden = simulate("garden", 42, weed_rate=2.5)
        self.assertGreater(garden["summary"]["weeds_removed"], 0)
        self.assertGreater(garden["summary"]["weeding_cost"], 0)

    def test_rotation_effect_measurable_and_garden_only(self):
        rotated = simulate("garden", 42, rotation=True)
        still = simulate("garden", 42, rotation=False)
        self.assertGreater(rotated["summary"]["moves"], 0)
        self.assertGreater(rotated["summary"]["rotation_cost"], 0)
        self.assertNotEqual(rotated["summary"]["yield"],
                            still["summary"]["yield"])
        self.assertEqual(still["summary"]["moves"], 0)

        baseline = simulate("binpack", 42, rotation=True)
        self.assertEqual(baseline["summary"]["moves"], 0)

    def test_unplaced_services_earn_nothing(self):
        result = simulate(
            "garden", 42, seasons=2, weeds=False,
            beds=[Bed(id="tiny", cpu_capacity=4, mem_capacity=4)],
            services=[Service("m1", "ml"), Service("m2", "ml")])
        self.assertEqual(result["summary"]["unplaced"], 1.0)

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            simulate("chaos", 42)
        with self.assertRaises(ValueError):
            simulate("garden", 42, seasons=0)


class BenchmarkTest(unittest.TestCase):
    def test_benchmark_shape(self):
        benchmark = run_benchmark(seeds=(42, 43))
        self.assertEqual(benchmark["seeds"], [42, 43])
        for scenario in ("balanced", "seasonal_swing", "weed_pressure",
                         "nutrient_scarce"):
            self.assertIn(scenario, benchmark["scenarios"])
            for policy in ("random", "binpack", "garden"):
                metrics = benchmark["scenarios"][scenario][policy]
                for metric in ("yield", "mean_health", "unplaced",
                               "weed_loss", "nutrient_depletion_events",
                               "moves"):
                    self.assertIn(metric, metrics)
                    self.assertIsInstance(metrics[metric], (int, float))
        json.dumps(benchmark)  # JSON-serialisable

    def test_garden_does_not_win_everywhere(self):
        # Honest model: under tight capacity the companion-aware policy
        # fragments beds, leaves more services unplaced, and loses.
        benchmark = run_benchmark(seeds=(42, 43, 44, 45, 46))
        tight = benchmark["scenarios"]["tight_capacity"]
        self.assertLess(tight["garden"]["yield"], tight["random"]["yield"])
        self.assertGreater(tight["garden"]["unplaced"],
                           tight["random"]["unplaced"])


if __name__ == "__main__":
    unittest.main()
