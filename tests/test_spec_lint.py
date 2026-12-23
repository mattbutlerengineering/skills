"""spec_lint.py (ADR-0146): validator for lightweight living product specs
under docs/spec/<product>/<capability>.md, plus contract checks on the
prd.md delta template and ship/operate delta-fold steps.
"""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import spec_lint  # noqa: E402

VALID_SPEC = """# Availability rules

## Current shipped behavior

Availability resolves opening hours, overrides, and holiday closures.

## Invariants

- Holiday overrides take precedence over recurring weekly hours.

## Requirements

- **REQ-001**: Returns closed when a holiday matches the date — `tests/test_availability.py`
- **REQ-AVAIL-02**: Falls back to default hours when no override exists — [test](tests/availability_test.py::test_fallback)
"""


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestCheckSpecs(unittest.TestCase):
    def test_absent_spec_dir_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(spec_lint.check_specs(tmp), [])

    def test_non_directory_root_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope"
            problems = spec_lint.check_specs(missing)
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("spec-lint: "))

    def test_spec_path_that_is_a_file_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec", "not a dir\n")
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(problems, ["spec-lint: docs/spec is not a directory"])

    def test_valid_spec_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/hospitality/availability.md",
                  VALID_SPEC)
            self.assertEqual(spec_lint.check_specs(tmp), [])

    def test_valid_spec_with_wrapped_requirement_passes(self):
        wrapped = (
            "# Booking\n\n"
            "## Current shipped behavior\n\nBooks a table.\n\n"
            "## Invariants\n\n- No double bookings.\n\n"
            "## Requirements\n\n"
            "- **REQ-BOOK-01**: Rejects overlapping reservations\n"
            "  verified by `src/booking.test.ts`.\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/hospitality/booking.md", wrapped)
            self.assertEqual(spec_lint.check_specs(tmp), [])

    def test_missing_required_section_fails(self):
        missing_inv = (
            "# Availability\n\n"
            "## Current shipped behavior\n\nWorks.\n\n"
            "## Requirements\n\n"
            "- **REQ-001**: Works — `tests/test_a.py`\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/hospitality/availability.md",
                  missing_inv)
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(problems, [
            "spec-lint: docs/spec/hospitality/availability.md: missing "
            "required section '## Invariants'"
        ])

    def test_heading_inside_code_fence_does_not_satisfy_section(self):
        fenced = (
            "# Availability\n\n"
            "## Current shipped behavior\n\nWorks.\n\n"
            "```markdown\n## Invariants\n```\n\n"
            "## Requirements\n\n"
            "- **REQ-001**: Works — `tests/test_a.py`\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/hospitality/availability.md", fenced)
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(problems, [
            "spec-lint: docs/spec/hospitality/availability.md: missing "
            "required section '## Invariants'"
        ])

    def test_exact_byte_budget_boundary(self):
        cap = spec_lint.BYTE_BUDGET
        base = VALID_SPEC.encode("utf-8")
        at_cap = base + b"a" * (cap - len(base))
        over_cap = at_cap + b"a"
        self.assertEqual(len(at_cap), cap)
        self.assertEqual(len(over_cap), cap + 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "docs/spec/hospitality/availability.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(at_cap)
            self.assertEqual(spec_lint.check_specs(tmp), [])
            path.write_bytes(over_cap)
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(problems, [
            f"spec-lint: docs/spec/hospitality/availability.md: {cap + 1} "
            f"bytes, over the {cap}-byte UTF-8 budget"
        ])

    def test_utf8_multibyte_over_budget_counts_bytes_not_chars(self):
        cap = spec_lint.BYTE_BUDGET
        prefix = VALID_SPEC
        # Each 'é' is 2 bytes in UTF-8, 1 char.
        pad_chars = (cap - len(prefix.encode("utf-8"))) // 2 + 1
        content = prefix + ("é" * pad_chars)
        byte_len = len(content.encode("utf-8"))
        self.assertLess(len(content), cap)
        self.assertGreater(byte_len, cap)
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/hospitality/availability.md", content)
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(len(problems), 1)
        self.assertIn(f"{byte_len} bytes, over the {cap}-byte UTF-8 budget",
                      problems[0])

    def test_undecodable_file_is_a_problem_string(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "docs/spec/hospitality/availability.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"# Caf\xe9\n")
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith(
            "spec-lint: cannot read docs/spec/hospitality/availability.md: "))

    def test_bad_requirement_id_and_missing_test_link_fail(self):
        bad_reqs = (
            "# Availability\n\n"
            "## Current shipped behavior\n\nWorks.\n\n"
            "## Invariants\n\n- Holds.\n\n"
            "## Requirements\n\n"
            "- **REQ-abc**: Lowercase ID — `tests/test_a.py`\n"
            "- **REQ-**: Empty suffix — `tests/test_a.py`\n"
            "- **REQ-002**: No test link at all\n"
            "- **REQ-003**: Points to a doc, not a test — `docs/readme.md`\n"
            "- **REQ-004**: Traversal rejected — `../tests/test_a.py`\n"
            "- **REQ-005**: Absolute rejected — `/abs/tests/test_a.py`\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/hospitality/availability.md", bad_reqs)
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(len(problems), 6)
        self.assertTrue(any("REQ-abc" in p and "invalid requirement ID" in p
                            for p in problems))
        self.assertTrue(any("REQ-" in p and "invalid requirement ID" in p
                            for p in problems))
        self.assertTrue(any("REQ-002" in p and "links no automated test path" in p
                            for p in problems))
        self.assertTrue(any("REQ-003" in p and "links no automated test path" in p
                            for p in problems))
        self.assertTrue(any("REQ-004" in p and "links no automated test path" in p
                            for p in problems))
        self.assertTrue(any("REQ-005" in p and "links no automated test path" in p
                            for p in problems))

    def test_requirements_section_with_no_entries_fails(self):
        empty_reqs = (
            "# Availability\n\n"
            "## Current shipped behavior\n\nWorks.\n\n"
            "## Invariants\n\n- Holds.\n\n"
            "## Requirements\n\nNone yet.\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/hospitality/availability.md",
                  empty_reqs)
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(problems, [
            "spec-lint: docs/spec/hospitality/availability.md: "
            "'## Requirements' lists no REQ- entries"
        ])

    def test_invalid_nesting_depth_and_filenames_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/orphan.md", VALID_SPEC)
            write(Path(tmp) / "docs/spec/product/sub/deep.md", VALID_SPEC)
            write(Path(tmp) / "docs/spec/BadProduct/ok.md", VALID_SPEC)
            write(Path(tmp) / "docs/spec/good/Bad_File.md", VALID_SPEC)
            write(Path(tmp) / "docs/spec/good/notes.txt", "hi\n")
            problems = spec_lint.check_specs(tmp)
        self.assertTrue(any("docs/spec/orphan.md" in p for p in problems))
        self.assertTrue(any("docs/spec/product/sub" in p for p in problems))
        self.assertTrue(any("docs/spec/product/sub/deep.md" in p
                            for p in problems))
        self.assertTrue(any("BadProduct" in p for p in problems))
        self.assertTrue(any("Bad_File.md" in p for p in problems))
        self.assertTrue(any("notes.txt" in p for p in problems))

    def test_duplicate_requirement_id_fails(self):
        dup = (
            "# Availability\n\n"
            "## Current shipped behavior\n\nWorks.\n\n"
            "## Invariants\n\n- Holds.\n\n"
            "## Requirements\n\n"
            "- **REQ-001**: First — `tests/test_a.py`\n"
            "- **REQ-001**: Duplicate — `tests/test_b.py`\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/hospitality/availability.md", dup)
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(problems, [
            "spec-lint: docs/spec/hospitality/availability.md:14: "
            "duplicate requirement ID 'REQ-001'"
        ])


class TestMain(unittest.TestCase):
    def test_exit_codes_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = spec_lint.main([tmp])
            self.assertEqual(code, 0)
            self.assertIn("spec-lint: 0 problem(s)", out.getvalue())

            write(Path(tmp) / "docs/spec/bad.md", "nope\n")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = spec_lint.main([tmp])
            self.assertEqual(code, 1)
            self.assertIn("spec-lint: 1 problem(s)", out.getvalue())

    def test_help_and_bad_usage(self):
        for flag in ("-h", "--help"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = spec_lint.main([flag])
            self.assertEqual(code, 0)
            self.assertIn("usage", out.getvalue().lower())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = spec_lint.main(["--bogus"])
        self.assertEqual(code, 2)


class TestTemplateAndSkillContracts(unittest.TestCase):
    def test_prd_template_has_optional_delta_headings(self):
        text = (ROOT / "skills/prd/TEMPLATE.md").read_text(encoding="utf-8")
        self.assertIn("## Spec deltas (optional)", text)
        for heading in ("### ADDED", "### MODIFIED", "### REMOVED"):
            self.assertIn(heading, text)

    def test_ship_and_operate_mention_delta_fold_and_spec_lint(self):
        for slug in ("ship", "operate"):
            text = (ROOT / f"skills/{slug}/SKILL.md").read_text(
                encoding="utf-8")
            with self.subTest(skill=slug):
                self.assertIn("delta-fold", text.lower())
                self.assertIn("docs/spec/<product>/<capability>.md", text)
                self.assertIn("spec_lint.py", text)


if __name__ == "__main__":
    unittest.main()
