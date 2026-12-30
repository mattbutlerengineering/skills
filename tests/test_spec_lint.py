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
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import linear_time  # noqa: E402
import spec_lint  # noqa: E402
import locked  # noqa: E402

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


def write_tests(root, *paths):
    """The test files a spec cites: a citation must name one that exists."""
    for path in paths or ("tests/test_a.py", "tests/test_b.py",
                          "tests/test_availability.py",
                          "tests/availability_test.py",
                          "src/booking.test.ts", "src/my cart.test.ts",
                          "app/[id]/page.test.tsx",
                          "app/(shop)/cart.test.tsx",
                          "packages/web/src/__tests__/a.test.ts",
                          "spec/models/user_spec.rb"):
        write(Path(root) / path, "")


class TestRequirementEntries(unittest.TestCase):
    """Every REQ- item under Requirements is read, however the list is
    written, and the test it cites is there."""

    def check(self, requirements):
        with tempfile.TemporaryDirectory() as tmp:
            write_tests(tmp)
            write(Path(tmp) / "docs/spec/app/c.md",
                  "# C\n\n## Current shipped behavior\n\nx\n\n"
                  "## Invariants\n\n- y\n\n## Requirements\n\n"
                  + requirements)
            return spec_lint.check_specs(tmp)

    NONE = ("spec-lint: docs/spec/app/c.md:13: requirement REQ-001 cites no"
            " test that exists: ")

    def test_a_requirement_whose_only_tests_are_gone_is_a_problem(self):
        for cited, named in (
                ("`tests/test_gone.py`", "tests/test_gone.py"),
                ("`tests/test_gone.py::test_x[a]`", "tests/test_gone.py"),
                ("`tests/test_gone.py:12`", "tests/test_gone.py"),
                ("`tests/Test_a.py`", "tests/Test_a.py"),
                ("`nowhere/tests/test_*.py`", "nowhere/tests/test_*.py"),
                ("`tests/test_x.py`, `tests/test_y.py`",
                 "tests/test_x.py, tests/test_y.py")):
            with self.subTest(cited=cited):
                self.assertEqual(self.check(f"- REQ-001: a — {cited}\n"),
                                 [self.NONE + named])

    def test_one_test_that_exists_is_enough(self):
        # ADR-0146 asks for at least one; the rest may be an API route, a
        # report path or a URL that only looks like a test.
        for other in ("`reports/tests/latest.json`", "`GET api/tests/{id}`",
                      "[ci](https://ci.example.com/tests/1)",
                      "`tests/test_gone.py`"):
            with self.subTest(other=other):
                self.assertEqual(self.check(
                    f"- REQ-001: a, {other} — `tests/test_a.py`\n"), [])

    def test_every_way_of_citing_a_real_test_is_read(self):
        for cited in (
                "`pytest -q tests/test_a.py`", "`tests/test_a.py:12`",
                "`tests/test_a.py:12-20`", "`tests/test_a.py#L12`",
                "`tests/test_a.py::TestA::test_x[a b]`",
                '`pytest "tests/test_a.py::test_x[a b]"`',
                "`tests/test_a.py, tests/test_b.py`",
                "`src/my cart.test.ts`", "[t](src/my%20cart.test.ts)",
                "`app/[id]/page.test.tsx`", "`app/[id]/*.test.tsx`",
                "`tests/test_*.py`", "`tests/**.py`", "`tests/test_?.py`",
                "`tests/test_[ab].py`",
                "`packages/{web,api}/src/__tests__/a.test.ts`",
                "`cd packages/web && npx vitest src/__tests__/a.test.ts`",
                "`(cd packages/web && npx vitest src/__tests__/a.test.ts)`",
                "`npm --prefix=packages/web test -- src/__tests__/a.test.ts`",
                "`pnpm --filter web test src/__tests__/a.test.ts`",
                "`pnpm --filter web test src/__tests__/*.test.ts`",
                "`npx vitest app/(shop)/cart.test.tsx`",
                "`npx jest packages/{web,api}/src/__tests__/a.test.ts`",
                "`npx vitest run src/{my cart,b}.test.ts`",
                "`npx vitest run src/{cart,b}.test.ts,tests/x.py`",
                "`(npx vitest app/(shop)/cart.test.tsx)`",
                "`tests/test_a.py:test_x`",
                "`spec/models/user_spec.rb`"):
            with self.subTest(cited=cited):
                self.assertEqual(self.check(f"- REQ-001: a — {cited}\n"), [])

    def test_the_test_files_of_other_stacks_are_tests(self):
        paths = (
            "accounts/tests.py", "src/parser/tests.rs", "test.js", "test-login.sh", "src/login-test.js", "src/login-spec.ts",
            "cypress/e2e/login.cy.ts", "src/login.cy.tsx", "e2e/login.ts", "src/login.e2e.ts", "src/app.e2e-spec.ts", "src/a.test-d.ts",
            "src/LoginTest.php", "src/LoginTests.java", "src/APITest.java", "src/LoginIT.java", "src/LoginIT.kt", "src/LoginTests.cs", "src/login_test/a.go", "src/load-test/a.py", "engines/a/spec/x.rb", "src/tests_login.cpp", "src/LoginSpec.scala", "App.Tests/Login.cs",
            "AppUITests/Login.swift", "Tests/Login.swift", "app/src/androidTest/java/Login.kt", "integration-tests/login.ts",
            "features/login.feature", "test_cases/login.bats", "t/basic.t", "spec/requests/login.rb", "__specs__/login.ts")
        for path in paths:
            with self.subTest(path=path), tempfile.TemporaryDirectory() as tmp:
                spec = VALID_SPEC.replace("tests/test_availability.py", path).replace("tests/availability_test.py", path)
                write(Path(tmp) / "docs/spec/app/c.md", spec)
                self.assertEqual(spec_lint.check_specs(tmp), [
                    f"spec-lint: docs/spec/app/c.md:{line}: requirement {req} cites no test that exists: {path}"
                    for line, req in ((13, "REQ-001"), (14, "REQ-AVAIL-02"))])
                write(Path(tmp) / path, "")
                self.assertEqual(spec_lint.check_specs(tmp), [])

    def test_a_file_whose_name_only_holds_the_word_is_no_test(self):
        for path in ("src/contest.py", "docs/latest.md", "src/testing.ts", "src/attest.go", "latest/a.py", "docs/spec/app/a.md",
                     "specs/001/spec.md", "src/ApiSpec.json", "docs/api-spec.yaml", "docs/test-plan.md", "docs/load-test.md",
                     ".github/workflows/test.yml", ".github/workflows/test-e2e.yml", "test-results.json", "tsconfig.e2e.json", "e2e/README.md",
                     "tests.availability", "test.each", "my-test.com", "i18n.t", "flags.feature", "api/speed-test/run", "spec/fixtures/a.json", "src/UNIT.java", "src/features/login.ts", "src/spec.ts"):
            with self.subTest(path=path):
                self.assertEqual(self.check(f"- REQ-001: a — `{path}`\n"), [
                    "spec-lint: docs/spec/app/c.md:13: requirement REQ-001 links no automated test path"])

    def test_a_long_path_is_read_in_no_time(self):
        with linear_time.quick(2):
            for part in ("spec/", "a-", "aTest", "a/tests", "a.", "t/"):
                for end in ("!", "!.py", "!.rb", "!.t"):
                    spec_lint._test_path(part * 20000 + end)

    def test_a_dangling_symlink_is_no_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "test_x.py").symlink_to("nowhere.py")
            self.assertFalse(spec_lint._exists(Path(tmp), "test_x.py"))

    def test_a_sub_bullet_naming_another_requirement_is_a_reference(self):
        self.assertEqual(self.check(
            "- REQ-002: b\n  - REQ-001 must hold first\n"
            "  - Test: `tests/test_b.py`\n"
            "- REQ-001: a — `tests/test_a.py`\n"), [])

    def test_a_sub_bullet_in_prose_is_a_reference_wherever_its_id_is(self):
        for said in ("REQ-BILL-003 in billing.md must hold first",
                     "REQ-000 was replaced by this"):
            for spec in (f"- REQ-001: a\n  - {said}\n"
                         "  - Test: `tests/test_a.py`\n",
                         f"- REQ-001: a — `tests/test_a.py`\n  - {said}\n"):
                with self.subTest(spec=spec):
                    self.assertEqual(self.check(spec), [])

    def test_a_nested_id_without_a_colon_is_a_reference(self):
        test = "`tests/test_a.py`"
        for spec in (
                f"- REQ-001: a — {test}\n  - Depends on:\n    - REQ-BILL-003\n",
                f"- REQ-001: a\n  - REQ-BILL-003 — see b.md\n  - {test}\n",
                f"- REQ-001: a — {test}\n\n- Notes:\n"
                "  - REQ-001 also covers refunds\n  - REQ-BILL-003 in b.md\n",
                f"- Cart\n  - REQ-001: a — {test}\n  - REQ-B-3 comes first\n"):
            with self.subTest(spec=spec):
                self.assertEqual(self.check(spec), [])

    def test_a_nested_id_with_a_colon_is_a_requirement(self):
        for spec in ("  - REQ-002: b\n", "  - **REQ-002** (P1): b\n",
                     "  - `REQ-002`: b\n", "  - **REQ-002:** b\n", "  - **REQ-002 (must)**: b\n"):
            with self.subTest(spec=spec):
                self.assertEqual(self.check(
                    "- REQ-001: a — `tests/test_a.py`\n" + spec),
                    ["spec-lint: docs/spec/app/c.md:14: requirement REQ-002"
                     " links no automated test path"])

    def test_a_repeated_id_in_a_nested_group_is_a_duplicate(self):
        self.assertEqual(self.check(
            "- Cart\n  - REQ-001: a — `tests/test_a.py`\n"
            "  - REQ-001: b — `tests/test_b.py`\n"), [
            "spec-lint: docs/spec/app/c.md:15: duplicate requirement ID"
            " 'REQ-001'"])

    def test_a_word_too_long_for_a_file_name_is_no_crash(self):
        long = "x" * 5000
        self.assertEqual(self.check(
            f"- REQ-001: a `run {long} tests/{long}.py` —"
            " `tests/test_a.py`\n"), [])

    def test_a_deleted_test_in_a_bracketed_folder_is_gone(self):
        self.assertEqual(self.check(
            "- REQ-001: a — `app/[id]/gone.test.tsx`\n"),
            [self.NONE + "app/[id]/gone.test.tsx"])

    def test_a_subheading_stays_inside_its_requirement(self):
        self.assertEqual(self.check(
            "### REQ-001: a\n\n#### Tests\n\n- `tests/test_a.py`\n"), [])

    def test_every_list_style_is_read(self):
        for item in ("1. REQ-002: b", "2) REQ-002: b", "- [ ] REQ-002: b",
                     "- [x] **REQ-002**: b", "  - REQ-002: b",
                     "- `REQ-002`: b", "- __REQ-002__: b", "#### REQ-002: b"):
            with self.subTest(item=item):
                self.assertEqual(self.check(
                    f"- REQ-001: a — `tests/test_a.py`\n{item}\n"), [
                    "spec-lint: docs/spec/app/c.md:14: requirement REQ-002"
                    " links no automated test path"])

    def test_an_id_that_is_a_link_is_read(self):
        for item in ("- [REQ-002](https://x.test/2): b", "- **[REQ-002](x.md)** b", "- [**REQ-002**](x.md) — b", "- [REQ-002] b",
                     "  - [REQ-002](x.md): b", "### [REQ-002](x.md)", "- [ ] [REQ-002](x.md): b"):
            with self.subTest(item=item):
                self.assertEqual(self.check(f"- REQ-001: a — `tests/test_a.py`\n{item}\n"), [
                    "spec-lint: docs/spec/app/c.md:14: requirement REQ-002 links no automated test path"])
                self.assertEqual(self.check(f"- REQ-001: a — `tests/test_a.py`\n{item} [t](tests/test_b.py)\n"), [])
        self.assertEqual(self.check("- REQ-001: a — `tests/test_a.py`\n  - [REQ-9](x.md) holds first\n"), [])

    def test_a_table_row_is_a_requirement(self):
        head = "| ID | What | Test |\n|---|---|---|\n"
        for row in ("| REQ-002 | b | {} |", "|**REQ-002**|b|{}|", "| `REQ-002` | b | {} |", "| [REQ-002](x.md) | b | {} |"):
            for before in ("", "- REQ-001: a — `tests/test_a.py`\n\n"):
                with self.subTest(row=row, before=before):
                    line = 15 + before.count("\n")
                    spec = before + head + row + "\n"
                    self.assertEqual(self.check(spec.format("`tests/test_b.py`")), [])
                    self.assertEqual(self.check(spec.format("")), [
                        f"spec-lint: docs/spec/app/c.md:{line}: requirement REQ-002 links no automated test path"])
                    self.assertEqual(self.check(spec.format("`tests/gone.py`") + "\nSee `tests/test_b.py`.\n"), [
                        f"spec-lint: docs/spec/app/c.md:{line}: requirement REQ-002 cites no test that exists: tests/gone.py"])

    def test_a_table_row_of_a_listed_requirement_refers_to_it(self):
        for item in ("- REQ-001: a", "### REQ-001: a\n", "- Cart\n  - REQ-001: a"):
            with self.subTest(item=item):
                self.assertEqual(self.check(f"{item} — `tests/test_a.py`\n\n| ID | Owner |\n|---|---|\n| REQ-001 | Ann |\n"), [])

    def test_a_table_below_a_heading_is_part_of_its_requirement(self):
        test = "`tests/test_a.py`"
        for spec in (f"### REQ-001: a\n\n| ID | Test |\n|---|---|\n| REQ-001 | {test} |\n",
                     f"### REQ-001: a\n\n| ID | Owner |\n|---|---|\n| REQ-001 | Ann |\n\nTest: {test}\n",
                     f"### REQ-001: a\n\n| Needs | |\n|---|---|\n| REQ-009 | c.md |\n\nTest: {test}\n",
                     f"### REQ-001: a\n\n| Case | |\n|---|---|\n| REQ-001-a | 1 |\n\nTest: {test}\n"):
            with self.subTest(spec=spec):
                self.assertEqual(self.check(spec), [])

    def test_a_table_row_ends_the_list_item_above_it(self):
        self.assertEqual(self.check("- REQ-001: a\n| REQ-001 | x |\n  `tests/test_a.py`\n"), [
            "spec-lint: docs/spec/app/c.md:13: requirement REQ-001 links no automated test path"])

    def test_a_link_to_a_requirement_of_the_file_refers_to_it(self):
        for spec in ("- [REQ-001](#req-001)\n\n### REQ-001\n\n`tests/test_a.py`\n",
                     "- [REQ-001: a](#req-001-a)\n\n### REQ-001: a\n\n`tests/test_a.py`\n",
                     "1. **[REQ-001 — a](#x)**\n\n### REQ-001: a\n\n`tests/test_a.py`\n",
                     "- [ ] [**REQ-001**: a](#x)\n\n### REQ-001: a\n\n`tests/test_a.py`\n",
                     "### REQ-002: b\n\n`tests/test_b.py`\n\n### REQ-001\n\nDepends on:\n\n- [REQ-002: b](#req-002-b)\n\nTest: `tests/test_a.py`\n",
                     "### REQ-002\n\n`tests/test_b.py`\n\n### REQ-001\n\nDepends on:\n\n- [REQ-002](#req-002)\n\nTest: `tests/test_a.py`\n"):
            with self.subTest(spec=spec):
                self.assertEqual(self.check(spec), [])

    def test_a_test_cited_in_a_later_paragraph_counts(self):
        for requirement in (
                "- REQ-001: a\n\n  Test: `tests/test_a.py`\n",
                "### REQ-001: a\n\nBody.\n\nTest: `tests/test_a.py`\n"):
            with self.subTest(requirement=requirement):
                self.assertEqual(self.check(requirement), [])

    def test_prose_after_a_list_item_is_not_part_of_it(self):
        self.assertEqual(self.check(
            "- REQ-001: a\n\nSee `tests/test_a.py`.\n"), [
            "spec-lint: docs/spec/app/c.md:13: requirement REQ-001 links no"
            " automated test path"])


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

    def test_files_left_by_the_system_or_an_editor_are_no_specs(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_tests(tmp)
            spec = Path(tmp) / "docs/spec"
            write(spec / "hospitality/availability.md", VALID_SPEC)
            for name in (".DS_Store", "hospitality/.DS_Store", "hospitality/._availability.md",
                         "hospitality/.availability.md.swp", "hospitality/availability.md~",
                         "hospitality/#availability.md#", ".obsidian/app.json", ".obsidian/plugins/x/README.md"):
                write(spec / name, "x\n")
            (spec / "hospitality/.#availability.md").symlink_to("me@host.123:1")
            self.assertEqual(spec_lint.check_specs(tmp), [])
            write(spec / "hospitality/notes.txt", "x\n")
            self.assertEqual(spec_lint.check_specs(tmp),
                             ["spec-lint: docs/spec/hospitality/notes.txt: expected .md capability spec"])

    def test_a_tilde_or_hash_elsewhere_in_a_name_is_judged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ".worktrees/x"
            names = ["#a.md", "a#.md", "a.md#", "a~b.md", "~a.md"]
            for name in names:
                write(root / "docs/spec/shop" / name, VALID_SPEC)
            problems = spec_lint.check_specs(root)
        self.assertEqual([p.split(": ")[1] for p in problems], [f"docs/spec/shop/{name}" for name in sorted(names)])

    def test_valid_spec_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_tests(tmp)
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
            write_tests(tmp)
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
            write_tests(tmp)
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
            write_tests(tmp)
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
            write_tests(tmp)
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
            write_tests(tmp)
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
            write_tests(tmp)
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
            write_tests(tmp)
            write(Path(tmp) / "docs/spec/hospitality/availability.md",
                  empty_reqs)
            problems = spec_lint.check_specs(tmp)
        self.assertEqual(problems, [
            "spec-lint: docs/spec/hospitality/availability.md: "
            "'## Requirements' lists no REQ- entries"
        ])

    def test_invalid_nesting_depth_and_filenames_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_tests(tmp)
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
            write_tests(tmp)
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


class TestALockedFolder(unittest.TestCase):
    def test_specs_that_cannot_be_seen_are_no_clean_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write_tests(root)
            write(root / "docs/spec/app/availability.md", VALID_SPEC)
            write(root / "docs/spec/web/Bad_Name.md", VALID_SPEC)
            bad = spec_lint.check_specs(root)
            self.assertEqual(len(bad), 1)
            for rel, also in (("docs", []), ("docs/spec", []), ("docs/spec/app", bad)):
                for silent, lock in locked.both(root / rel):
                    with self.subTest(rel, silent=silent), lock:
                        self.assertEqual(spec_lint.check_specs(root), [
                            f"spec-lint: cannot open {rel}: [Errno 13] Permission denied: '{root / rel}'", *also])

    def test_docs_need_not_be_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/spec/web/Bad_Name.md", VALID_SPEC)
            bad = spec_lint.check_specs(tmp)
            with locked.listing(Path(tmp) / "docs"):
                self.assertEqual(spec_lint.check_specs(tmp), bad)
            self.assertEqual(len(bad), 1)

    def test_the_specs_must_be_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "docs/spec/web/a.md", VALID_SPEC)
            for rel in ("docs/spec", "docs/spec/web"):
                with self.subTest(rel), locked.listing(root / rel):
                    self.assertEqual(spec_lint.check_specs(root), [
                        f"spec-lint: cannot open {rel}: [Errno 13] Permission denied: '{root / rel}'"])

    def test_a_locked_folder_beside_the_specs_is_not_its_business(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write_tests(root)
            write(root / "docs/spec/app/availability.md", VALID_SPEC)
            (root / "docs/features").mkdir()
            for _, lock in locked.both(root / "docs/features"):
                with lock:
                    self.assertEqual(spec_lint.check_specs(root), [])

if __name__ == "__main__":
    unittest.main()
