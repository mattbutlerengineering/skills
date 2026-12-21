"""Unit tests for tools/lean_markers.py."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
import lean_markers  # noqa: E402


class TestLeanMarkers(unittest.TestCase):
    def test_harvests_valid_and_flags_missing_trigger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text(
                "# lean: simple linear scan;\n"
                "# upgrade to index when rows > 1000\n"
                "x = 1\n",
                encoding="utf-8")
            (root / "b.js").write_text(
                "// lean: hardcoded timeout shortcut\n",
                encoding="utf-8")
            code, out = cli_contract.capture(lean_markers.main, [str(root), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            self.assertEqual(len(data["markers"]), 2)
            self.assertTrue(data["markers"][0]["has_trigger"])
            self.assertFalse(data["markers"][1]["has_trigger"])
            self.assertEqual(len(data["problems"]), 1)

    def test_clean_empty_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = cli_contract.capture(lean_markers.main, [tmp])
            self.assertEqual(code, 0, out)
            self.assertIn("0 marker(s), 0 problem(s)", out)


if __name__ == "__main__":
    unittest.main()
