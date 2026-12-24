"""Pin automate's curated companion-tool catalog and its cross-links."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills/automate/SKILL.md"
CATALOG = ROOT / "skills/automate/references/catalog.md"
RECOMMENDED = ROOT / "skills/automate/references/recommended-tools.md"

REQUIRED_TOOLS = (
    "context7",
    "codegraph",
    "ripwire",
    "playwright",
    "stryker-js",
    "deepsec",
    "security-guidance",
    "markitdown",
    "SkillSpector",
    "ccusage",
    "claude-code-action",
    "claude-mem",
    "claude-reflect",
    "documentation-and-adrs",
    "archify",
    "graphify",
    "cc-safety-net",
    "gstack",
    "worktrunk",
    "sandcastle",
    "code-review",
    "pr-review-toolkit",
    "brooks-lint",
    "tdd-guard",
    "chrome-devtools-mcp",
    "playwright-cli",
    "promptfoo",
    "agentlint",
    "codeburn",
    "repomix",
    "i-have-adhd",
    "fastmcp",
    "ghostsecurity/skills",
    "cloudflare/security-audit-skill",
    "skylos",
    "modern-web-guidance",
    "hallmark",
    "ui-ux-pro-max",
    "gepa",
    "elephant-goldfish-model",
    "ratchet",
    "gitingest",
    "ts-morph",
    "ponytail",
    "agentskills",
    "hindsight",
    "agentmemory",
    "TokenEconomizer",
    "agent-browser",
    "claude-hud",
    "roundtable",
    "tokencost",
    "herdr-app",
    "orca",
    "CodexBar",
    "docling",
    "emilkowalski/skills",
    "crit",
    "open-code-review",
    "strix",
    "code-on-incus",
    "agent-desktop",
    "herdr",
    "t3code",
    "xerj",
)
EXCLUDED_ONLY = (
    "beads",
    "OpenSpec",
    "software-factory-plugin",
    "documentation-writer",
    "verification-before-completion",
    "cmux",
    "openwork",
    "FreeHand",
    "herdr-over9k",
    "awesome-claude-code",
    "lightpanda",
    "deepseek-harness",
    "earendil-works/pi",
    "paperclip",
    "awesome-design-md",
)
SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
)


class AutomateRecommendedToolsTest(unittest.TestCase):
    def test_catalog_exists_and_is_linked(self):
        self.assertTrue(RECOMMENDED.is_file())
        skill_text = SKILL.read_text(encoding="utf-8")
        catalog_text = CATALOG.read_text(encoding="utf-8")
        self.assertIn("references/recommended-tools.md", skill_text)
        self.assertIn("recommended-tools.md", catalog_text)
        self.assertLessEqual(SKILL.stat().st_size, 20_000)

    def test_required_sections_and_columns(self):
        text = RECOMMENDED.read_text(encoding="utf-8")
        for heading in ("Friction", "Why", "Benefit", "Cost", "Deliberately excluded"):
            self.assertIn(heading, text)
        self.assertIn("bare install", text.lower())

    def test_verified_tools_present_and_excluded_not_recommended(self):
        text = RECOMMENDED.read_text(encoding="utf-8")
        rec_part, sep, excl_part = text.partition("## Deliberately excluded")
        self.assertTrue(sep, "missing Deliberately excluded section")
        for tool in REQUIRED_TOOLS:
            self.assertIn(tool, rec_part, f"{tool} missing from recommended section")
        for excluded in EXCLUDED_ONLY:
            self.assertNotIn(
                excluded, rec_part, f"{excluded} must not be recommended"
            )
            self.assertIn(excluded, excl_part, f"{excluded} missing from exclusions")

    def test_no_secret_values(self):
        text = RECOMMENDED.read_text(encoding="utf-8")
        for pattern in SECRET_PATTERNS:
            self.assertIsNone(pattern.search(text))


if __name__ == "__main__":
    unittest.main()
