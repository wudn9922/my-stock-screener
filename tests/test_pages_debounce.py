from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class PagesDebounceTest(unittest.TestCase):
    def test_automatic_triggers_wait_before_assembling(self):
        doc = yaml.load((ROOT / ".github/workflows/generated-pages.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(doc["concurrency"]["cancel-in-progress"], "true")
        steps = doc["jobs"]["deploy"]["steps"]
        first = steps[0]
        self.assertEqual(first["run"], "sleep 90")
        self.assertIn("workflow_run", first["if"])
        self.assertIn("push", first["if"])
        self.assertNotIn("workflow_dispatch", first["if"])
        self.assertTrue(steps[1]["uses"].startswith("actions/checkout@"))


if __name__ == "__main__":
    unittest.main()
