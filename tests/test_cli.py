"""Slice B tests: CLI exit codes and bench refusal path.

These must pass whether or not the core (Slice A) has landed: usage and
refusal paths are exercised unconditionally (refusal via the
GARDEN_SIMULATE_MISSING_CORE test hook, and for real when the core is
absent), while success paths run only when garden.sim is importable.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GARDEN = os.path.join(ROOT, "bin", "garden")
BENCH = os.path.join(ROOT, "bench", "bench.py")


def core_present():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    try:
        from garden import sim
    except ImportError:
        return False
    return callable(getattr(sim, "simulate", None)) and callable(
        getattr(sim, "run_benchmark", None)
    )


def run(argv, env_extra=None):
    env = dict(os.environ)
    env.pop("GARDEN_SIMULATE_MISSING_CORE", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        argv,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=120,
    )


MISSING = {"GARDEN_SIMULATE_MISSING_CORE": "1"}


class UsageTest(unittest.TestCase):
    def test_no_args_is_usage_error(self):
        result = run([sys.executable, GARDEN])
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_unknown_subcommand_is_usage_error(self):
        result = run([sys.executable, GARDEN, "water"])
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_help_succeeds(self):
        result = run([sys.executable, GARDEN, "--help"])
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("demo", "bench", "sim"):
            self.assertIn(name, result.stdout)

    def test_invalid_policy_is_usage_error(self):
        result = run([sys.executable, GARDEN, "sim", "--policy", "chaos"])
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_invalid_seed_is_usage_error(self):
        result = run([sys.executable, GARDEN, "demo", "--seed", "spring"])
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_nonpositive_seasons_is_usage_error(self):
        result = run([sys.executable, GARDEN, "sim", "--seasons", "0"])
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_bench_invalid_seeds_is_usage_error(self):
        result = run([sys.executable, BENCH, "--seeds", "a,b"])
        self.assertEqual(result.returncode, 2, result.stderr)


class RefusalTest(unittest.TestCase):
    """Without the core, everything refuses (exit 2) and writes nothing."""

    def test_demo_refuses_without_core(self):
        result = run([sys.executable, GARDEN, "demo"], MISSING)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("refusing", result.stderr)

    def test_sim_refuses_without_core(self):
        result = run([sys.executable, GARDEN, "sim"], MISSING)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("refusing", result.stderr)

    def test_bench_refuses_and_writes_nothing_without_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "results.json")
            result = run(
                [sys.executable, BENCH, "--output", output], MISSING
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("refusing", result.stderr)
            self.assertFalse(os.path.exists(output))

    def test_cli_bench_refuses_and_writes_nothing_without_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "results.json")
            result = run(
                [sys.executable, GARDEN, "bench", "--output", output],
                MISSING,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertFalse(os.path.exists(output))

    @unittest.skipIf(core_present(), "core present; simulated refusal covers it")
    def test_real_absence_also_refuses(self):
        for argv in (
            [sys.executable, GARDEN, "demo"],
            [sys.executable, GARDEN, "sim"],
            [sys.executable, BENCH],
        ):
            result = run(argv)
            self.assertEqual(result.returncode, 2, (argv, result.stderr))


@unittest.skipUnless(core_present(), "core (Slice A) not landed yet")
class SuccessTest(unittest.TestCase):
    def test_demo_prints_yield_by_policy(self):
        result = run([sys.executable, GARDEN, "demo", "--seed", "42"])
        self.assertEqual(result.returncode, 0, result.stderr)
        for policy in ("random", "binpack", "garden"):
            self.assertIn(policy, result.stdout)
        self.assertIn("yield", result.stdout)

    def test_sim_succeeds(self):
        result = run(
            [sys.executable, GARDEN, "sim", "--policy", "garden",
             "--seed", "42", "--seasons", "4"]
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("yield", result.stdout)

    def test_bench_writes_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "results.json")
            result = run(
                [sys.executable, BENCH, "--seeds", "42",
                 "--output", output]
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(output, encoding="utf-8") as handle:
                json.load(handle)  # must be valid JSON


class SpecTest(unittest.TestCase):
    def test_spec_exists_and_disclaims_ietf(self):
        path = os.path.join(ROOT, "SPEC.md")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("not an IETF", text)
        for topic in ("companion", "season", "weed", "nutrient",
                      "rotation", "abuse"):
            self.assertIn(topic, text.lower())

    def test_committed_results_json_is_real(self):
        # Integration generates bench/results.json against the merged
        # core; if committed it must be valid and cover all policies.
        path = os.path.join(ROOT, "bench", "results.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            self.assertIn("scenarios", data)
            for scenario in data["scenarios"].values():
                for policy in ("random", "binpack", "garden"):
                    self.assertIn(policy, scenario)
            return
        git_dir = os.path.join(ROOT, ".git")
        if not os.path.exists(git_dir):
            self.skipTest("not a git checkout")
        result = subprocess.run(
            ["git", "-C", ROOT, "ls-files", "bench/results.json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            timeout=30,
        )
        self.assertEqual(result.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
