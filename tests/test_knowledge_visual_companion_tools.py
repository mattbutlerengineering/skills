"""Pin optional companion-tool guidance in knowledge/writing/visual skills."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTATIONS = {
    "knowledge-base": (
        "thedotmack/claude-mem",
        "BayramAnnakov/claude-reflect",
        "documentation-and-adrs",
        "microsoft/markitdown",
        "human",
    ),
    "writing-skills": ("NVIDIA/SkillSpector", "tools/lint.py"),
    "animated-diagram": ("tt-a1i/archify", "Graphify-Labs/graphify", "svg_check.py"),
    "launch-demo": ("microsoft/playwright-mcp", "launch_demo.py"),
}


class KnowledgeVisualCompanionToolsTest(unittest.TestCase):
    def test_optional_companion_tools_and_fallbacks(self):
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
