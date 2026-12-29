"""macOS keeps a file's metadata in a `._` twin where the disk has no room
for it: on an exFAT stick, a network drive, or in an archive unpacked
elsewhere. The twin has the extension of the file and is no text."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests")]
import automate_scan  # noqa: E402
import cli_contract  # noqa: E402
import eval_trends  # noqa: E402
import kb  # noqa: E402
import md_claims  # noqa: E402
import prisma_inspect  # noqa: E402
import spec_lint  # noqa: E402
import ui_audit  # noqa: E402

TWIN = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02\x00\x00\x00\x09\x00\x00\x002\x00\x00\x00\xb0"
AGENT = "---\nname: {}\ndescription: Reviews.\n---\n"
FILES = {
    "README.md": "# Shop\n",
    "CLAUDE.md": "# Notes\n\nAgents: `rev`, `deep`.\n",
    "docs/guide.md": "# Guide\n",
    "docs/ux-patterns.md": "# Patterns\n",
    "web/a.html": '<!doctype html><html lang="en"><title>Shop</title><p>Hi</p></html>\n',
    ".claude/agents/rev.md": AGENT.format("rev"),
    ".claude/agents/team/deep.md": AGENT.format("deep"),
    ".claude/rules/style.md": "Use short names.\n",
    ".github/workflows/ci.yml": "on: push\njobs: {}\n",
    "prisma/schema/user.prisma": "model User {\n  id Int @id\n}\n",
    "package.json": json.dumps({"dependencies": {"prisma": "6"}, "prisma": {"schema": "prisma/schema"}}),
}
COMMANDS = {
    "automate_scan": (automate_scan, ["{root}", "--json"]),
    "eval_trends": (eval_trends, ["{root}"]),
    "kb drift": (kb, ["drift", "{root}"]),
    "md_claims": (md_claims, ["check", "{root}"]),
    "prisma_inspect": (prisma_inspect, ["{root}"]),
    "spec_lint": (spec_lint, ["{root}"]),
    "ui_audit patterns": (ui_audit, ["--mode", "patterns", "{root}"]),
    "ui_audit polish": (ui_audit, ["--mode", "polish", "{root}"]),
    "ui_audit writing": (ui_audit, ["--mode", "writing", "{root}"]),
}


class TestTwins(unittest.TestCase):
    def test_no_tool_reads_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, text in FILES.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            record = sorted((ROOT / "plugin-evals/records").glob("*.json"))[-1]
            (root / "plugin-evals/records").mkdir(parents=True)
            shutil.copy(record, root / "plugin-evals/records")

            def outputs():
                return {name: cli_contract.capture(tool.main, [arg.format(root=root) for arg in args])
                        for name, (tool, args) in COMMANDS.items()}

            before = outputs()
            for path in [p for p in root.rglob("*") if p.is_file()]:
                (path.parent / f"._{path.name}").write_bytes(TWIN)
            after = outputs()
        for name, result in before.items():
            with self.subTest(command=name):
                self.assertEqual(result[0], 0, result)
                self.assertEqual(after[name], result)

    def test_another_hidden_file_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = {"prisma_inspect": (".github/workflows/.a.yml", "prisma/schema/.a.prisma"),
                     "md_claims": (".a.md", "docs/.a.md"), "ui_audit polish": ("web/.a.html",),
                     "kb drift": (".claude/rules/.a.md", ".claude/agents/.a.md"),
                     "automate_scan": (".claude/agents/.a.md",)}
            for name in {name for names in files.values() for name in names}:
                (Path(tmp) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(tmp) / name).write_bytes(TWIN)
            (Path(tmp) / "package.json").write_text(FILES["package.json"], encoding="utf-8")
            for command, names in files.items():
                tool, args = COMMANDS[command]
                out = cli_contract.capture(tool.main, [arg.format(root=tmp) for arg in args])[1]
                for name in names:
                    with self.subTest(command=command, name=name):
                        self.assertIn(f" {name}", out)


if __name__ == "__main__":
    unittest.main()
