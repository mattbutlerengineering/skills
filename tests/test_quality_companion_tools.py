"""Pin optional companion-tool guidance in verify, review, and polish."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTATIONS = {
    "verify": ("microsoft/playwright-mcp", "stryker-mutator/stryker-js", "NOT RUN"),
    "review": (
        "security-guidance",
        "vercel-labs/deepsec",
        "NVIDIA/SkillSpector",
        "manual",
    ),
    "polish": ("microsoft/playwright-mcp", "web-quality-skills", "not rendered"),
}


class QualityCompanionToolsTest(unittest.TestCase):
    def test_optional_companion_tools_sections_and_fallbacks(self):
        for slug, markers in EXPECTATIONS.items():
            path = ROOT / "skills" / slug / "SKILL.md"
            text = path.read_text(encoding="utf-8")
            self.assertIn("## Optional companion tools", text, slug)
            self.assertIn("bare install", text.lower(), slug)
            self.assertLessEqual(path.stat().st_size, 20_000, slug)
            for marker in markers:
                self.assertIn(marker, text, f"{slug} missing {marker!r}")


if __name__ == "__main__":
    unittest.main()
