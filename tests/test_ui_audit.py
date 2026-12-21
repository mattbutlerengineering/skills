"""Unit tests for tools/ui_audit.py."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
import ui_audit  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestUiAudit(unittest.TestCase):
    def test_polish_mode_detects_wcag_patterns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "app.html", (
                '<html><head><meta name="viewport" content="width=device-width, maximum-scale=1">'
                '<style>.btn { outline: none; transition: opacity 0.2s; }'
                '.box { height: 40px; overflow: hidden; }'
                '.card:hover { color: red; }</style></head>'
                '<body><div onclick="go()">x</div>'
                '<img src="a.png">'
                '<input placeholder="Email">'
                '<button tabindex="3">Hi</button></body></html>'
            ))
            code, out = cli_contract.capture(ui_audit.main, ["--mode", "polish", str(root), "--json"])
            self.assertEqual(code, 1, out)
            rules = {f["rule"] for f in json.loads(out)["findings"]}
            for expected in ("outline-removed", "viewport-zoom-locked", "clickable-non-interactive",
                             "img-missing-alt", "placeholder-only-input", "positive-tabindex",
                             "hover-without-focus", "fixed-height-clipped", "missing-reduced-motion"):
                self.assertIn(expected, rules)

    def test_patterns_mode_counts_and_lints_ux_patterns_doc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "src/a.tsx", 'window.confirm("x"); <Link to="/"/> <Suspense/>')
            write(root / "docs/ux-patterns.md",
                  "See `src/missing.tsx`.\n\n## Decision log\n\n- Picked dialogs\n")
            code, out = cli_contract.capture(ui_audit.main, ["--mode", "patterns", str(root), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            self.assertEqual(data["counts"]["destructive"]["window-confirm"], 1)
            rules = {f["rule"] for f in data["findings"]}
            self.assertEqual(rules, {"dangling-evidence-path", "undated-decision"})

    def test_writing_mode_glossary_copy_and_i18n_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "docs/ux-patterns.md",
                  "## Voice & terms\n\n| Preferred | Avoid |\n|---|---|\n| Project | Workspace |\n")
            write(root / "locales/en.json", json.dumps({"msg": "Please open your Workspace"}))
            write(root / "view.tsx", (
                '<img alt="logo.png"/>'
                '<button>Submit</button>'
                '<p>{count === 1 ? "item" : "items"}</p>'
            ))
            code, out = cli_contract.capture(ui_audit.main, ["--mode", "writing", str(root), "--json"])
            self.assertEqual(code, 1, out)
            rules = {f["rule"] for f in json.loads(out)["findings"]}
            for expected in ("glossary-avoid", "filler-word", "bad-alt-text",
                             "generic-label", "ternary-plural"):
                self.assertIn(expected, rules)

    def test_bad_usage_exits_2(self):
        code, out = cli_contract.capture(ui_audit.main, [])
        self.assertEqual(code, 2)
        self.assertIn("ui-audit: usage:", out)


if __name__ == "__main__":
    unittest.main()
