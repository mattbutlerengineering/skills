"""Pin Wave 4B companion-tool guidance across memory, cost, browser, observability, and supervision skills."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTATIONS = {
    "skills/knowledge-base/SKILL.md": (
        "hindsightai/hindsight",
        "rohitg00/agentmemory",
        "docs/kb/",
    ),
    "skills/implement/SKILL.md": ("microsoft/TokenEconomizer",),
    "skills/autorun/SKILL.md": ("microsoft/TokenEconomizer",),
    "skills/verify/SKILL.md": ("vercel-labs/agent-browser", "5.07"),
    "skills/launch-demo/SKILL.md": ("vercel-labs/agent-browser", "5.07"),
    "skills/operate/SKILL.md": (
        "jarrodwatts/claude-hud",
        "statusLine",
        "Kostakurta8/roundtable",
        "AgentOps-AI/tokencost",
        "API key",
    ),
    "skills/implement-queue/references/harness-needs.md": (
        "herdrdev/herdr-app",
        "telemetry",
    ),
}

EXCLUDED_NAMES = (
    "OpenSpec",
    "software-factory-plugin",
    "documentation-writer",
    "verification-before-completion",
    "cmux",
    "openwork",
    "FreeHand",
    "herdr-over9k",
    "awesome-claude-code",
)


class Wave4BCompanionToolsTest(unittest.TestCase):
    def test_wave4b_tools_caveats_and_budgets(self):
        for rel, markers in EXPECTATIONS.items():
            path = ROOT / rel
            text = path.read_text(encoding="utf-8")
            norm = " ".join(text.split())
            self.assertIn("Optional companion tools", text, rel)
            if path.name == "SKILL.md":
                self.assertIn("bare install", norm.lower(), rel)
                self.assertLessEqual(path.stat().st_size, 20_000, rel)
            for marker in markers:
                self.assertIn(marker, norm, f"{rel} missing {marker!r}")

    def test_wave4b_exclusions_not_in_recommended_sections(self):
        for rel in (
            "docs/recommended-tools.md",
            "skills/automate/references/recommended-tools.md",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            rec_part, sep, excl_part = text.partition("## Deliberately excluded")
            self.assertTrue(sep, rel)
            for name in EXCLUDED_NAMES:
                self.assertNotIn(name, rec_part, f"{rel} recommends excluded {name!r}")
                self.assertIn(name, excl_part, f"{rel} missing exclusion {name!r}")


if __name__ == "__main__":
    unittest.main()
