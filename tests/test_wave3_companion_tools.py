"""Pin Wave 3 companion-tool guidance across architect, audit, polish, writing-skills."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTATIONS = {
    "architect": ("PrefectHQ/fastmcp",),
    "audit": (
        "ghostsecurity/skills",
        "cloudflare/security-audit-skill",
        "OS-enforced sandbox",
        "duriantaco/skylos",
    ),
    "polish": (
        "GoogleChrome/modern-web-guidance",
        "telemetry",
        "Nutlope/hallmark",
        "nextlevelbuilder/ui-ux-pro-max-skill",
    ),
    "writing-skills": ("gepa-ai/gepa",),
}


class Wave3CompanionToolsTest(unittest.TestCase):
    def test_wave3_tools_caveats_and_budgets(self):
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
