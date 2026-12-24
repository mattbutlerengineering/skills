"""Pin optional companion-tool guidance in audit, deepen, and improve."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTATIONS = {
    "audit": (
        "colbymchenry/codegraph",
        "redhat-et/ripwire",
        "vercel-labs/deepsec",
        "kucherenko/jscpd",
        "read-only",
    ),
    "deepen": (
        "colbymchenry/codegraph",
        "redhat-et/ripwire",
        "oraios/serena",
        "execute_shell_command",
        "Graphify-Labs/graphify",
    ),
    "improve": (
        "colbymchenry/codegraph",
        "redhat-et/ripwire",
        "vercel-labs/deepsec",
        "oraios/serena",
        "execute_shell_command",
    ),
}


class AnalysisCompanionToolsTest(unittest.TestCase):
    def test_optional_companion_tools_and_caveats(self):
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
