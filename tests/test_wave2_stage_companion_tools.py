"""Pin Wave 2 optional companion-tool guidance across 7 skills."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTATIONS = {
    "review": (
        "plugins/code-review",
        "plugins/pr-review-toolkit",
        "hyhmrright/brooks-lint",
    ),
    "verify": (
        "ChromeDevTools/chrome-devtools-mcp",
        "microsoft/playwright-cli",
    ),
    "implement": (
        "nizos/tdd-guard",
        "model judgement",
        "blocked a compliant edit twice",
    ),
    "capture": (
        "ChromeDevTools/chrome-devtools-mcp",
        "microsoft/markitdown",
        "yamadashy/repomix",
    ),
    "writing-skills": (
        "promptfoo/promptfoo",
        "vendor endpoints",
        "mauhpr/agentlint",
    ),
    "operate": (
        "getagentseal/codeburn",
        "estimates",
    ),
    "house-voice": (
        "ayghri/i-have-adhd",
        "50.0% output tokens",
        "voice_grade.py",
    ),
}


class Wave2StageCompanionToolsTest(unittest.TestCase):
    def test_wave2_tools_caveats_and_budgets(self):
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
