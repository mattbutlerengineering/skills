"""Pin docs/recommended-tools.md and delivery-stage companion-tool notes."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUIDE = ROOT / "docs/recommended-tools.md"
SETUP = ROOT / "docs/setup.md"
README = ROOT / "README.md"
OPERATE = ROOT / "skills/operate/SKILL.md"
SHIP = ROOT / "skills/ship/SKILL.md"
HARNESS_NEEDS = ROOT / "skills/implement-queue/references/harness-needs.md"
IQ_SKILL = ROOT / "skills/implement-queue/SKILL.md"


class RecommendedToolsDocsTest(unittest.TestCase):
    def test_guide_exists_and_is_linked_from_readme_and_setup(self):
        self.assertTrue(GUIDE.is_file())
        self.assertIn("docs/recommended-tools.md", README.read_text(encoding="utf-8"))
        self.assertIn("recommended-tools.md", SETUP.read_text(encoding="utf-8"))

    def test_guide_explains_why_benefit_and_exclusions(self):
        text = GUIDE.read_text(encoding="utf-8")
        self.assertIn("bare install", text.lower())
        self.assertIn("Why we add it", text)
        self.assertIn("Concrete benefit", text)
        self.assertIn("## Deliberately excluded", text)
        rec_part, sep, excl_part = text.partition("## Deliberately excluded")
        self.assertTrue(sep)
        for tool in (
            "context7", "codegraph", "ripwire", "playwright", "deepsec",
            "ccusage", "claude-code-action", "claude-squad", "claude-mem",
            "claude-reflect", "documentation-and-adrs", "archify", "graphify",
            "cc-safety-net", "gstack", "worktrunk", "sandcastle",
            "code-review", "pr-review-toolkit", "brooks-lint", "tdd-guard",
            "chrome-devtools-mcp", "playwright-cli", "promptfoo", "agentlint",
            "codeburn", "repomix", "i-have-adhd",
            "fastmcp", "ghostsecurity/skills", "cloudflare/security-audit-skill",
            "skylos", "modern-web-guidance", "hallmark", "ui-ux-pro-max", "gepa",
            "elephant-goldfish-model", "ratchet", "gitingest", "ts-morph",
            "ponytail", "agentskills",
            "hindsight", "agentmemory", "TokenEconomizer", "agent-browser",
            "claude-hud", "roundtable", "tokencost", "herdr-app",
        ):
            self.assertIn(tool, rec_part)
        self.assertNotIn("beads", rec_part)
        self.assertIn("beads", excl_part)

    def test_delivery_skills_and_iq_size_budget(self):
        for path, markers in (
            (OPERATE, ("ccusage/ccusage", "graykode/abtop", "unobserved")),
            (SHIP, ("anthropics/claude-code-action", "resolving-merge-conflicts")),
            (HARNESS_NEEDS, ("smtg-ai/claude-squad", "anthropics/claude-code-action")),
        ):
            text = path.read_text(encoding="utf-8")
            self.assertIn("Optional companion tools", text, str(path))
            for marker in markers:
                self.assertIn(marker, text, f"{path} missing {marker!r}")
        self.assertLessEqual(IQ_SKILL.stat().st_size, 20_000)


if __name__ == "__main__":
    unittest.main()
