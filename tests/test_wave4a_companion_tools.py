"""Pin Wave 4A companion-tool guidance across spec-review, guardrail, codemod, digest, and minimalism skills."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTATIONS = {
    "architect": ("google/elephant-goldfish-model", "complete plugin"),
    "prd": ("google/elephant-goldfish-model", "complete plugin"),
    "autorun": ("itsthecsguy/ratchet", "PreToolUse"),
    "writing-skills": ("itsthecsguy/ratchet", "agentskills/agentskills"),
    "capture": ("coderamp-labs/gitingest", "repomix"),
    "audit": ("coderamp-labs/gitingest", "repomix"),
    "implement": ("dsherret/ts-morph",),
    "deepen": ("dsherret/ts-morph",),
    "lean": ("DietrichGebert/ponytail", "SessionStart"),
}


class Wave4ACompanionToolsTest(unittest.TestCase):
    def test_wave4a_tools_caveats_and_budgets(self):
        for slug, markers in EXPECTATIONS.items():
            path = ROOT / "skills" / slug / "SKILL.md"
            text = path.read_text(encoding="utf-8")
            norm = " ".join(text.split())
            self.assertIn("## Optional companion tools", text, slug)
            self.assertIn("bare install", norm.lower(), slug)
            self.assertLessEqual(path.stat().st_size, 20_000, slug)
            for marker in markers:
                self.assertIn(marker, norm, f"{slug} missing {marker!r}")


if __name__ == "__main__":
    unittest.main()
