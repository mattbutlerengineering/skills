"""Pin aggregate startup description budget checks and reporting (#2567, #2583)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import lint  # noqa: E402
import protocol  # noqa: E402
import trigger_eval  # noqa: E402


class AggregateDescriptionBudgetTest(unittest.TestCase):
    def test_real_repo_fits_aggregate_budget(self):
        self.assertEqual(lint.check_description_budget(ROOT), [])

    def test_aggregate_ceiling_fires_when_exceeded(self):
        desc = "x" * 280
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for slug in protocol.ALL_SKILLS:
                skill_dir = root / "skills" / slug
                skill_dir.mkdir(parents=True)
                (skill_dir / "SKILL.md").write_text(
                    f"---\nname: {slug}\ndescription: {desc}\n---\n",
                    encoding="utf-8",
                )
            problems = lint.check_description_budget(root)
            expected_bytes = len(protocol.ALL_SKILLS) * 280
            self.assertEqual(
                problems,
                [
                    f"total skill descriptions are {expected_bytes} UTF-8 bytes, "
                    f"over the {lint.DESCRIPTION_TOTAL_BYTE_BUDGET}-byte aggregate budget"
                ],
            )
            rep = lint.budget_report(root)
            self.assertFalse(rep["ok"])
            self.assertTrue(rep["description_over"])
            self.assertLess(rep["description_headroom_bytes"], 0)

    def test_budget_report_cli_text_and_json(self):
        res_txt = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "lint.py"), "--budgets"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(res_txt.returncode, 0, res_txt.stderr)
        self.assertIn("lint budgets: startup descriptions", res_txt.stdout)
        self.assertIn("SKILL.md compaction ceiling 20000 bytes", res_txt.stdout)
        self.assertIn("headroom", res_txt.stdout)

        res_json = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "lint.py"), "--budgets", "--json"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(res_json.returncode, 0, res_json.stderr)
        data = json.loads(res_json.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["skill_body_ceiling"], lint.SKILL_BODY_BUDGET)
        self.assertEqual(data["description_total_ceiling"], lint.DESCRIPTION_TOTAL_BYTE_BUDGET)
        sizes = [s["bytes"] for s in data["skills"]]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertGreaterEqual(data["description_headroom_bytes"], 0)

    def test_budget_report_flags_oversized_skill_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "skills" / protocol.ALL_SKILLS[0]
            sdir.mkdir(parents=True)
            body = "a" * (lint.SKILL_BODY_BUDGET + 50)
            (sdir / "SKILL.md").write_text(
                f"---\nname: {protocol.ALL_SKILLS[0]}\ndescription: ok\n---\n{body}\n",
                encoding="utf-8",
            )
            rep = lint.budget_report(root)
            self.assertFalse(rep["ok"])
            self.assertTrue(rep["skills"][0]["over"])
            self.assertLess(rep["skills"][0]["headroom"], 0)

    def test_offline_report_includes_total_and_per_skill_sizes(self):
        descs = {"alpha": "short desc", "beta": "longer description café"}
        out = "\n".join(trigger_eval.offline_report([], descs))
        total_chars = len(descs["alpha"]) + len(descs["beta"])
        total_bytes = len(descs["alpha"].encode("utf-8")) + len(descs["beta"].encode("utf-8"))
        self.assertIn(
            f"description budget: 2 skills, {total_chars} chars / {total_bytes} bytes",
            out,
        )
        self.assertIn(
            f"  beta: {len(descs['beta'])} chars / {len(descs['beta'].encode('utf-8'))} bytes",
            out,
        )
        self.assertIn(
            f"  alpha: {len(descs['alpha'])} chars / {len(descs['alpha'].encode('utf-8'))} bytes",
            out,
        )


if __name__ == "__main__":
    unittest.main()
