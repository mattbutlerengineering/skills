"""Unit tests for tools/automate_scan.py."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import automate_scan  # noqa: E402
import cli_contract  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestAutomateScan(unittest.TestCase):
    def test_detects_inert_agent_missing_hook_binary_and_bad_make_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".claude/agents/broken.md", "# No frontmatter\n")
            write(root / ".claude/agents/good.md", "---\nname: helper\n---\n")
            write(root / ".claude/rules/a.md", 'Use subagent_type: "ghost"\n')
            write(root / ".claude/settings.json", json.dumps({
                "hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "no_such_bin_xyz arg"}]}]}
            }))
            write(root / "Makefile", "check:\n\techo ok\n")
            write(root / "README.md", "Run `make deploy` to release.\n")
            code, out = cli_contract.capture(automate_scan.main, [str(root), "--json"])
            self.assertEqual(code, 1, out)
            joined = "\n".join(json.loads(out)["problems"])
            self.assertIn("lacks frontmatter 'name:'", joined)
            self.assertIn("unknown subagent_type 'ghost'", joined)
            self.assertIn("no_such_bin_xyz", joined)
            self.assertIn("make deploy", joined)

    def test_clean_empty_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = cli_contract.capture(automate_scan.main, [tmp])
            self.assertEqual(code, 0, out)
            self.assertIn("automate-scan: 0 problem(s)", out)


if __name__ == "__main__":
    unittest.main()
