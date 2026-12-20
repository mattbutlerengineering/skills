"""Audit defect #1852: a nested-map `sources:`/`related:` value is a kb
problem string, not an AttributeError."""
import tempfile
import unittest
from pathlib import Path

import kb
import kb_drift
import run_tests


class TestNestedMapField(unittest.TestCase):
    def test_nested_sources_is_a_problem_not_a_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            page = root / "docs" / "kb" / "p.md"
            page.parent.mkdir(parents=True)
            page.write_text("---\nsummary: s\nsources:\n  code: kb.py\n"
                            "verified: abc1234\nrelated:\n---\n\n# T\n")
            problems = kb.lint(root)
            self.assertIn("kb: docs/kb/p.md field 'sources' is a nested"
                          " map, not a comma-separated list", problems)

    def test_nested_checked_and_max_age_are_problems_not_crashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CLAUDE.md").write_text("# Notes\n", encoding="utf-8")
            page = root / "docs" / "kb" / "p.md"
            page.parent.mkdir(parents=True)
            page.write_text(
                "---\nsummary: s\nsources: CLAUDE.md\nverified: abc1234\n"
                "related:\nchecked-against: x\nchecked:\n  d: 2026-12-01\n"
                "max-age:\n  days: 30\n---\n\n# T\n", encoding="utf-8")
            problems = kb.lint(root, git=lambda args: "")
            self.assertTrue(any("not a YYYY-MM-DD date" in p for p in problems),
                            problems)
            self.assertTrue(any("not a whole number of days" in p
                                for p in problems), problems)

    def test_nested_frontmatter_in_kb_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".claude" / "agents").mkdir(parents=True)
            (root / ".claude" / "agents" / "a.md").write_text(
                "---\nname:\n  short: foo\n---\n# Agent\n", encoding="utf-8")
            self.assertIn("a", kb_drift.Disk(root).agents)

    def test_non_ascii_digits_are_refused_in_cli_parsers(self):
        self.assertIsNone(run_tests.parse_args(["-j", "\u00b2"], lambda: 4))


if __name__ == "__main__":
    unittest.main()
