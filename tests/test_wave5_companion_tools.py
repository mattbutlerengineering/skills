"""Pin Wave 5 Orca (RUN), Tier-2 REVIEW companions, claude-squad license fix, and exclusions."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTATIONS = {
    "skills/implement-queue/references/harness-needs.md": (
        "stablyai/orca",
        "telemetry",
        "herdrdev/herdr",
        "pingdotgg/t3code",
    ),
    "skills/operate/SKILL.md": ("steipete/CodexBar", "credential"),
    "skills/architect/SKILL.md": (
        "docling-project/docling",
        "tomasz-tomczyk/crit",
        "xerj-org/xerj",
        "XERJ_DISABLE_FEEDBACK",
    ),
    "skills/prd/SKILL.md": ("docling-project/docling",),
    "skills/polish/SKILL.md": ("emilkowalski/skills",),
    "skills/ux-design/SKILL.md": ("emilkowalski/skills",),
    "skills/review/SKILL.md": ("tomasz-tomczyk/crit", "alibaba/open-code-review"),
    "skills/audit/SKILL.md": ("usestrix/strix", "staging"),
    "skills/autorun/SKILL.md": ("coipond/coi",),
    "skills/verify/SKILL.md": ("vercel-labs/agent-desktop", "--stdin"),
    "skills/implement/SKILL.md": ("xerj-org/xerj", "XERJ_DISABLE_FEEDBACK"),
}

WAVE5_EXCLUSIONS = (
    "lightpanda",
    "deepseek-harness",
    "earendil-works/pi",
    "paperclip",
    "awesome-design-md",
)


class Wave5CompanionToolsTest(unittest.TestCase):
    def test_wave5_skills_caveats_and_budgets(self):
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

    def test_claude_squad_license_fixed_and_exclusions_separated(self):
        for rel in (
            "docs/recommended-tools.md",
            "skills/automate/references/recommended-tools.md",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("AGPL-3.0-only", text, rel)
            self.assertNotIn("claude-squad`](https://github.com/smtg-ai/claude-squad) (MIT", text, rel)
            rec_part, sep, excl_part = text.partition("## Deliberately excluded")
            self.assertTrue(sep, rel)
            for name in WAVE5_EXCLUSIONS:
                self.assertNotIn(name, rec_part, f"{rel} recommends excluded {name!r}")
                self.assertIn(name, excl_part, f"{rel} missing exclusion {name!r}")


if __name__ == "__main__":
    unittest.main()
