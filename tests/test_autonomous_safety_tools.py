"""Pin autonomous safety, sandbox, and worktree companion-tool notes."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUTORUN = ROOT / "skills/autorun/SKILL.md"
HARNESS_NEEDS = ROOT / "skills/implement-queue/references/harness-needs.md"
IQ_SKILL = ROOT / "skills/implement-queue/SKILL.md"


class AutonomousSafetyToolsTest(unittest.TestCase):
    def test_autorun_companion_tools_and_budget(self):
        text = AUTORUN.read_text(encoding="utf-8")
        self.assertIn("## Optional companion tools", text)
        self.assertIn("bare install", text.lower())
        for marker in (
            "kenryu42/cc-safety-net",
            "garrytan/gstack",
            "mattpocock/sandcastle",
            "nolabs-ai/nono",
        ):
            self.assertIn(marker, text)
        self.assertLessEqual(AUTORUN.stat().st_size, 20_000)

    def test_implement_queue_harness_needs_and_iq_budget(self):
        text = HARNESS_NEEDS.read_text(encoding="utf-8")
        for marker in (
            "max-sixty/worktrunk",
            "kenryu42/cc-safety-net",
            "mattpocock/sandcastle",
        ):
            self.assertIn(marker, text)
        self.assertLessEqual(IQ_SKILL.stat().st_size, 20_000)


if __name__ == "__main__":
    unittest.main()
