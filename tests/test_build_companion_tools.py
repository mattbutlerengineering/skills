"""Pin optional companion-tool guidance in architect, implement, and lean."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTATIONS = {
    "architect": ("upstash/context7", "colbymchenry/codegraph", "redhat-et/ripwire", "microsoft/markitdown"),
    "implement": ("upstash/context7", "colbymchenry/codegraph", "redhat-et/ripwire", "oraios/serena", "execute_shell_command"),
    "lean": ("webpro-nl/knip", ".claude/settings.json", "safeRequire", "kucherenko/jscpd"),
}


class BuildCompanionToolsTest(unittest.TestCase):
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
