"""Tests for pre-implementation cold-reader spec checks and unresolved-clarification gate (#2581)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "tools"))

import cli_contract  # noqa: E402
import pipeline  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class PreImplSpecCheckTest(unittest.TestCase):
    def test_gate_blocks_unresolved_clarification_in_prd_and_architecture(self):
        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "docs" / "features" / "demo"
            write(rdir / "idea.md", "---\nstage: idea\nrun: feature:demo\ndate: 2026-12-24\n---\n\nIdea.\n")
            write(
                rdir / "prd.md",
                "---\nstage: prd\nrun: feature:demo\ndate: 2026-12-24\nux: not-applicable\nux-reason: CLI\n---\n\n"
                "## Success criteria\n\n- Fast [NEEDS CLARIFICATION: latency target?]\n",
            )
            write(
                rdir / "architecture.md",
                "---\nstage: architect\nrun: feature:demo\ndate: 2026-12-24\nux: skipped — CLI\n---\n\n"
                "## Components\n\n- Core [NEEDS CLARIFICATION: retry policy?]\n",
            )

            code, out = cli_contract.capture(pipeline.main, ["gate", str(rdir), "decompose", "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            self.assertFalse(data["ok"])
            joined = "\n".join(data["problems"])
            self.assertIn("predecessor prd (prd.md) has 1 unresolved [NEEDS CLARIFICATION] marker(s)", joined)
            self.assertIn("predecessor architect (architecture.md) has 1 unresolved [NEEDS CLARIFICATION] marker(s)", joined)

    def test_gate_passes_once_clarifications_resolved_and_ignores_code_spans(self):
        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "docs" / "features" / "demo"
            write(rdir / "idea.md", "---\nstage: idea\nrun: feature:demo\ndate: 2026-12-24\n---\n\nIdea.\n")
            write(
                rdir / "prd.md",
                "---\nstage: prd\nrun: feature:demo\ndate: 2026-12-24\nux: not-applicable\nux-reason: CLI\n---\n\n"
                "Mentions `[NEEDS CLARIFICATION: example]` only inside inline code.\n",
            )
            write(
                rdir / "architecture.md",
                "---\nstage: architect\nrun: feature:demo\ndate: 2026-12-24\nux: skipped — CLI\n---\n\n"
                "## Components\n\n- Core\n",
            )

            code, out = cli_contract.capture(pipeline.main, ["gate", str(rdir), "decompose", "--json"])
            self.assertEqual(code, 0, out)
            data = json.loads(out)
            self.assertTrue(data["ok"])
            self.assertEqual(data["problems"], [])

    def test_architect_and_prd_skills_include_pre_impl_checks_and_fit_budget(self):
        arch_path = ROOT / "skills/architect/SKILL.md"
        arch_norm = " ".join(arch_path.read_text(encoding="utf-8").split())
        self.assertIn("Cold-reader pre-implementation check", arch_norm)
        self.assertIn("PRD↔Architecture drift", arch_norm)
        self.assertLessEqual(arch_path.stat().st_size, 20_000)

        prd_path = ROOT / "skills/prd/SKILL.md"
        prd_norm = " ".join(prd_path.read_text(encoding="utf-8").split())
        self.assertIn("Fresh-eyes testability & assumption check", prd_norm)
        self.assertIn("## Out of scope", prd_norm)
        self.assertLessEqual(prd_path.stat().st_size, 20_000)


if __name__ == "__main__":
    unittest.main()
