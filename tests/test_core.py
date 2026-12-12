import random
import unittest

from garden.core import (COMPANIONS, KINDS, NUTRIENTS, POLICIES, Bed,
                         Service, companion_score, make_beds, make_services,
                         neighbour_effect)


class KindsTest(unittest.TestCase):
    def test_required_kinds_present(self):
        for kind in ("api", "cache", "queue", "db", "worker", "ml",
                     "static", "search"):
            self.assertIn(kind, KINDS)

    def test_kind_fields(self):
        for kind in KINDS.values():
            self.assertGreater(kind.cpu, 0)
            self.assertGreater(kind.mem, 0)
            self.assertEqual(set(kind.nutrient_draw), set(NUTRIENTS))
            self.assertEqual(set(kind.nutrient_produce), set(NUTRIENTS))
            self.assertGreater(kind.base_demand, 0)
            self.assertEqual(len(kind.seasonal), 4)
            self.assertTrue(all(m > 0 for m in kind.seasonal))
            self.assertGreater(kind.value, 0)


class CompanionTest(unittest.TestCase):
    def test_matrix_symmetric(self):
        for a in KINDS:
            for b in KINDS:
                self.assertEqual(COMPANIONS[a][b], COMPANIONS[b][a])

    def test_help_and_harm_directions(self):
        self.assertGreater(companion_score("api", "cache"), 0)
        self.assertGreater(companion_score("queue", "worker"), 0)
        self.assertLess(companion_score("api", "ml"), 0)
        self.assertLess(companion_score("db", "ml"), 0)
        self.assertLess(companion_score("ml", "ml"), 0)

    def test_neighbour_effect_direction_and_diminishing(self):
        self.assertGreater(neighbour_effect("api", ["cache"]), 0)
        self.assertLess(neighbour_effect("api", ["ml"]), 0)
        self.assertEqual(neighbour_effect("api", []), 0.0)
        one = neighbour_effect("api", ["cache"])
        four = neighbour_effect("api", ["cache"] * 4)
        self.assertLess(four, 4 * one)  # diminishing, not linear stacking


class PlacementTest(unittest.TestCase):
    def setUp(self):
        self.services = make_services(24, random.Random(1))
        self.beds = make_beds(6)

    def test_capacity_never_exceeded(self):
        by_id = {s.id: s for s in self.services}
        for name, place in POLICIES.items():
            with self.subTest(policy=name):
                assignment = place(self.services, self.beds,
                                   random.Random(7))
                self.assertEqual(set(assignment), set(by_id))
                for bed in self.beds:
                    occupants = [by_id[sid] for sid, bid in assignment.items()
                                 if bid == bed.id]
                    self.assertLessEqual(sum(s.cpu for s in occupants),
                                         bed.cpu_capacity)
                    self.assertLessEqual(sum(s.mem for s in occupants),
                                         bed.mem_capacity)

    def test_policies_do_not_mutate_beds(self):
        for place in POLICIES.values():
            place(self.services, self.beds, random.Random(7))
        for bed in self.beds:
            self.assertEqual(bed.occupants, [])

    def test_deterministic_policies(self):
        for name in ("binpack", "garden"):
            first = POLICIES[name](self.services, self.beds, random.Random(1))
            second = POLICIES[name](self.services, self.beds, random.Random(2))
            self.assertEqual(first, second)
        first = POLICIES["random"](self.services, self.beds, random.Random(5))
        second = POLICIES["random"](self.services, self.beds, random.Random(5))
        self.assertEqual(first, second)

    def test_garden_colocates_companions_and_separates_antagonists(self):
        beds = make_beds(4)
        pair = [Service("a", "api"), Service("c", "cache")]
        assignment = POLICIES["garden"](pair, beds, random.Random(0))
        self.assertEqual(assignment["a"], assignment["c"])

        pair = [Service("a", "api"), Service("m", "ml")]
        assignment = POLICIES["garden"](pair, beds, random.Random(0))
        self.assertNotEqual(assignment["a"], assignment["m"])

    def test_binpack_packs_first_bed(self):
        services = [Service(f"s{i}", "static") for i in range(8)]
        assignment = POLICIES["binpack"](services, make_beds(3),
                                         random.Random(0))
        self.assertTrue(all(bid == "bed-0" for bid in assignment.values()))

    def test_unplaced_when_no_room(self):
        beds = [Bed(id="tiny", cpu_capacity=4, mem_capacity=4)]
        services = [Service("m1", "ml"), Service("m2", "ml")]
        for place in POLICIES.values():
            assignment = place(services, beds, random.Random(0))
            self.assertEqual(list(assignment.values()).count(None), 1)


if __name__ == "__main__":
    unittest.main()
