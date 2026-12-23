"""The review skill's domain-pass table: rows, links, and Interface selection."""
import fnmatch
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

REFS = ROOT / "skills" / "review" / "references"
TABLE = REFS / "domain-reviewers.md"
INTERFACE = REFS / "interface.md"

PASSES = ["Payments", "Migrations", "Dependencies", "Interface"]
PRD_EXTENSIONS = ["*.tsx", "*.jsx", "*.vue", "*.svelte", "*.css", "*.scss"]
SIGNALS = [
    "aria-label",
    "alt=",
    ":focus-visible",
    "outline",
    "tabindex",
    "prefers-reduced-motion",
    "logical properties",
    "lang=",
    "dir=",
    "token",
]
UI_PATHS = ["src/App.tsx", "styles/main.scss", "views/show.html.erb",
            "a/Button.vue"]
NON_UI_PATHS = ["README.md", "skills/x/templates/TEMPLATE.md", "src/api.ts",
                "package.json", "migrations/001.sql"]


def rows():
    """Table rows as (pass name, selection cell, read cell)."""
    out = []
    for line in TABLE.read_text().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) == 3 and cells[0] not in (
                "Pass", "---"):
            out.append(tuple(cells))
    return out


def interface_row():
    for row in rows():
        if row[0] == "Interface":
            return row
    return None


class DomainTableTest(unittest.TestCase):
    def test_pass_names(self):
        self.assertEqual([r[0] for r in rows()], PASSES)

    def test_read_links_resolve(self):
        for name, _, read in rows():
            with self.subTest(row=name):
                m = re.search(r"\]\(([^)]+)\)", read)
                self.assertIsNotNone(m, f"{name} row has no Read link")
                self.assertTrue((REFS / m.group(1)).is_file(),
                                f"{name} row links {m.group(1)}, not a file")

    def test_interface_row_extensions(self):
        row = interface_row()
        self.assertIsNotNone(row, "missing the Interface row")
        tokens = re.findall(r"`(\*\.[A-Za-z0-9]+)`", row[1])
        for ext in PRD_EXTENSIONS:
            self.assertIn(ext, tokens, f"Interface row lacks {ext}")

    def test_interface_reference_names_signals(self):
        self.assertTrue(INTERFACE.is_file(), "missing interface.md")
        text = INTERFACE.read_text()
        for signal in SIGNALS:
            self.assertIn(signal, text, f"interface.md lacks {signal}")

    def test_selection_by_path(self):
        row = interface_row()
        self.assertIsNotNone(row, "missing the Interface row")
        tokens = re.findall(r"`(\*\.[A-Za-z0-9]+)`", row[1])

        def selected(path):
            return any(fnmatch.fnmatch(path.lower(), "*" + t[1:])
                       for t in tokens)
        for path in UI_PATHS:
            with self.subTest(path=path):
                self.assertTrue(selected(path))
        for path in NON_UI_PATHS:
            with self.subTest(path=path):
                self.assertFalse(selected(path))


class VerificationGapPassTest(unittest.TestCase):
    """skills/review includes the verification-gap pass (four shapes +
    concrete-regression evidence bar) and TEMPLATE records lenses-ran."""

    SHAPES = ("regression gap", "missing-adoption gap",
              "broken-verification gap", "stale-verification gap")

    def test_reference_exists_and_names_all_four_shapes(self):
        ref = REFS / "verification-gaps.md"
        self.assertTrue(ref.is_file(), "missing verification-gaps.md")
        text = ref.read_text(encoding="utf-8").lower()
        for shape in self.SHAPES:
            with self.subTest(shape=shape):
                self.assertIn(shape, text)

    def test_review_skill_and_template_wire_the_pass(self):
        skill = (ROOT / "skills" / "review" / "SKILL.md").read_text(
            encoding="utf-8")
        template = (ROOT / "skills" / "review" / "TEMPLATE.md").read_text(
            encoding="utf-8")
        self.assertIn("references/verification-gaps.md", skill)
        self.assertIn("lenses-ran:", template)
        self.assertIn("verification-gaps", template)

    def test_review_skill_and_template_include_spec_conformance(self):
        skill = (ROOT / "skills" / "review" / "SKILL.md").read_text(
            encoding="utf-8")
        template = (ROOT / "skills" / "review" / "TEMPLATE.md").read_text(
            encoding="utf-8")
        self.assertIn("**Spec conformance**", skill)
        self.assertIn("## Spec conformance", skill)
        self.assertIn("## Spec conformance", template)
        self.assertIn("spec-conformance", template)


class DocCodeDriftSchemaTest(unittest.TestCase):
    """skills/review and skills/audit carry the 3-class doc-vs-code drift
    schema: dual citations, three classes, and one explicit action."""

    TARGETS = ("skills/review/SKILL.md", "skills/audit/SKILL.md")
    REQUIRED = (
        "doc-vs-code drift",
        "doc:line",
        "code:line",
        "Missing implementation",
        "Intentional deviation",
        "Unexplained deviation",
        "Code change | Design correction | Accept deviation",
        "commit, ADR, or comment",
        "never propose `Code change` for an `Intentional deviation`",
    )

    def test_review_and_audit_include_drift_schema(self):
        for rel in self.TARGETS:
            flat = " ".join((ROOT / rel).read_text(encoding="utf-8").split())
            for phrase in self.REQUIRED:
                with self.subTest(file=rel, phrase=phrase):
                    self.assertIn(phrase, flat)


class ReviewAndReadinessChecksTest(unittest.TestCase):
    """skills/review carries fresh-context review and importance-ranked
    chapters; skills/architect and skills/decompose carry Paraphrase First
    and zero-design-choice readiness checks."""

    def _flat(self, rel):
        return " ".join((ROOT / rel).read_text(encoding="utf-8").split())

    def test_review_includes_fresh_context_and_chapters(self):
        flat = self._flat("skills/review/SKILL.md").lower()
        for phrase in (
            "fresh-context review",
            "zero-context subagent",
            "authoring session",
            "review.md",
            "importance-ranked chapters",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, flat)

    def test_architect_and_decompose_include_paraphrase_and_readiness(self):
        for rel in ("skills/architect/SKILL.md", "skills/decompose/SKILL.md"):
            flat = self._flat(rel).lower()
            for phrase in (
                "paraphrase first",
                "what this proposes",
                "how the existing system works",
                "zero-design-choice",
                "schema",
                "api signature",
                "error-handling policy",
            ):
                with self.subTest(file=rel, phrase=phrase):
                    self.assertIn(phrase, flat)


if __name__ == "__main__":
    unittest.main()
