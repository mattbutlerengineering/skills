"""Unit tests for tools/review_preflight.py."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
import git_repo  # noqa: E402
import review_preflight as rp  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


class TestReviewPreflight(unittest.TestCase):
    def test_classify_domains(self):
        dom = rp.classify_domains([
            "src/stripe/checkout.ts",
            "migrations/001.sql",
            "package.json",
            "src/App.tsx",
            "dist/app.min.css",
            "README.md",
        ])
        self.assertEqual(dom, {
            "Payments": ["src/stripe/checkout.ts"],
            "Migrations": ["migrations/001.sql"],
            "Dependencies": ["package.json"],
            "Interface": ["src/App.tsx"],
        })

    def test_detects_adr_rewrite_skip_test_ui_and_sql_hazards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git_repo.init(root, "-b", "main")
            git(root, "config", "user.email", "t@t")
            git(root, "config", "user.name", "t")
            write(root / "docs/adr/0001-keep.md", "# Title\n\n## Decision\n\nKeep A.\n")
            write(root / "src/view.tsx", '<img alt="logo" aria-label="go"/>\n')
            write(root / "docs/standards.json", json.dumps([
                {"id": "S1", "status": "enforced", "domain": "all", "statement": "Never guess"}
            ]))
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            git(root, "checkout", "-b", "feat")
            write(root / "docs/adr/0001-keep.md", "# Title\n\n## Decision\n\nActually B.\n")
            write(root / "tests/test_x.py", "@unittest.skip('later')\ndef test_a(): pass\n")
            write(root / "src/view.tsx", '<img style="outline: none"/>\n')
            write(root / "migrations/002.sql", "DROP TABLE users;\nALTER TABLE t ADD COLUMN c int NOT NULL;\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "feat")

            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            joined = "\n".join(data["problems"])
            self.assertIn("modifies existing ## Decision", joined)
            self.assertIn("broken-verification gap", joined)
            self.assertIn("interface signal removed", joined)
            self.assertIn("interface anti-pattern added", joined)
            self.assertIn("DROP TABLE", joined)
            self.assertIn("ADD COLUMN NOT NULL without DEFAULT", joined)
            self.assertEqual(len(data["standards"]), 1)

    def test_usage_error(self):
        code, out = cli_contract.capture(rp.main, [])
        self.assertEqual(code, 2)
        self.assertIn("review-preflight: usage:", out)


if __name__ == "__main__":
    unittest.main()
