from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ContributingTests(unittest.TestCase):
    def test_plate_instructions_match_the_dark_only_renderer(self) -> None:
        text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        plates = text.split("## Plates", 1)[1].split("## Validation", 1)[0]
        self.assertNotIn("plate-0N-dark", plates)
        self.assertNotIn("light and dark", plates)
        self.assertIn("`docs/images/plate-0N.svg`", plates)
        self.assertIn("`docs/images/plate-0N.png`", plates)


if __name__ == "__main__":
    unittest.main()
