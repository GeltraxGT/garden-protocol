"""Static checks for the Slice C demo (CONTRACT.md).

Files exist, no external URLs/resources, honest simulation label present,
root redirect, policy toggle, keyboard + reduced-motion support, and kinds
labelled by shape + name (not colour alone).
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROOT_INDEX = ROOT / "index.html"
WEB_INDEX = ROOT / "web" / "index.html"
WEB_JS = ROOT / "web" / "garden.js"


class DemoStaticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root_html = ROOT_INDEX.read_text(encoding="utf-8")
        cls.web_html = WEB_INDEX.read_text(encoding="utf-8")
        cls.web_js = WEB_JS.read_text(encoding="utf-8")

    def test_files_exist(self):
        for path in (ROOT_INDEX, WEB_INDEX, WEB_JS):
            self.assertTrue(path.is_file(), f"missing {path}")

    def test_root_redirects_to_web(self):
        self.assertIn("url=web/", self.root_html)
        self.assertIn('href="web/"', self.root_html)

    def test_no_external_resources(self):
        for name, text in (
            ("index.html", self.root_html),
            ("web/index.html", self.web_html),
            ("web/garden.js", self.web_js),
        ):
            self.assertNotRegex(text, r"https?://", f"external URL in {name}")
            self.assertNotRegex(text, r'(?:src|href)\s*=\s*["\']//', name)
            self.assertNotIn("@import", text, name)
            self.assertNotRegex(text, r"url\(\s*['\"]?https?:", name)
        # The only script/style sources are local.
        self.assertIn('<script src="garden.js"></script>', self.web_html)

    def test_honest_simulation_label(self):
        self.assertIn("in-browser simulation", self.web_html)
        self.assertIn("not the Python core", self.web_html)
        self.assertIn("not benchmark results", self.web_html)

    def test_loading_state_present(self):
        self.assertIn('id="loading"', self.web_html)
        self.assertIn("Loading the garden", self.web_html)
        self.assertIn("<noscript>", self.web_html)

    def test_policy_toggle_all_three(self):
        for policy in ("garden", "binpack", "random"):
            self.assertIn(f'value="{policy}"', self.web_html)
            self.assertIn(policy, self.web_js)
        self.assertIn("identical seeded demand", self.web_html)

    def test_kinds_labelled_not_colour_alone(self):
        for kind in ("api", "cache", "queue", "db", "worker", "ml",
                     "static", "search"):
            self.assertIn(kind, self.web_js)
        self.assertIn("never colour alone", self.web_html)
        # Shape names are written out in the legend/demand table.
        for shape in ("circle", "diamond", "triangle", "hexagon", "square"):
            self.assertIn(shape, self.web_js)
        # Health is written in words under each plant.
        for word in ("thriving", "struggling"):
            self.assertIn(word, self.web_js)

    def test_seasons_weeds_rotation_present(self):
        for term in ("Spring", "Summer", "Autumn", "Winter",
                     "weed", "rotat", "nutrient"):
            self.assertRegex(self.web_js, re.compile(term, re.IGNORECASE))

    def test_yield_health_counters_in_words(self):
        self.assertIn("Yield so far", self.web_js)
        self.assertIn("Average plant health", self.web_js)

    def test_keyboard_and_reduced_motion(self):
        self.assertIn("prefers-reduced-motion", self.web_html)
        self.assertIn("prefers-reduced-motion", self.web_js)
        self.assertIn("keydown", self.web_js)
        self.assertIn("ArrowRight", self.web_js)
        self.assertIn("focus-visible", self.web_html)


if __name__ == "__main__":
    unittest.main()
