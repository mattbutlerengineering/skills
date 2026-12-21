"""Unit tests for tools/doctor.py."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
import doctor  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestDoctor(unittest.TestCase):
    def test_greenfield_repo_against_real_plugin_is_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = cli_contract.capture(doctor.main, [tmp, "--plugin-root", str(ROOT)])
            self.assertEqual(code, 0, out)
            self.assertIn("plugin: idea-to-prod ", out)
            self.assertEqual(out.splitlines()[-1], "doctor: 0 problem(s) — tier 0 ok")

    def test_flags_bad_artifact_and_bad_backlog_and_skips_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "docs" / "features" / "bad" / "prd.md",
                  "---\nstage: prd\nrun: feature:bad\ndate: 2026-12-20\n---\n")
            write(root / "docs" / "features" / "done" / "retro.md",
                  "---\nstage: operate\nrun: feature:done\ndate: 2026-12-20\nusers-observed: 0\nsignal-source: day-0\n---\n")
            write(root / "docs" / "backlog.md", "- broken line without origin\n")
            code, out = cli_contract.capture(doctor.main, [str(root), "--plugin-root", str(ROOT)])
            self.assertEqual(code, 1, out)
            self.assertIn("has no ux: field", out)
            self.assertIn("backlog: line 1", out)
            self.assertIn("skipped 1 complete run(s)", out)
            self.assertIn("doctor: 2 problem(s) — tier 0 2 problem(s)", out)

    def test_usage_and_missing_root(self):
        code, out = cli_contract.capture(doctor.main, ["--bogus"])
        self.assertEqual(code, 2)
        self.assertIn("doctor: usage:", out)
        code, out = cli_contract.capture(doctor.main, ["/nonexistent/doctor-root"])
        self.assertEqual(code, 1)
        self.assertIn("DOCTOR [tier 0]:", out)


if __name__ == "__main__":
    unittest.main()
