"""check-artifact's format rules for architecture.md (ADR-0148)."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import cli_contract  # noqa: E402
import pipeline  # noqa: E402

FRONT = "---\nstage: architect\nrun: feature:demo\ndate: 2026-12-25\n{extra}---\n\n"

SECTIONS = {
    "Approach": "Add one flag to the parser.",
    "Existing system": (
        "| Fact | Evidence | Quote | Constrains |\n|---|---|---|---|\n"
        "| The parser has one caller | `tools/a.py:10` | `parse(sys.argv)` | Parser |"
    ),
    "Constraints": "none",
    "Components": "### Parser\n\n- Owns: flag parsing\n- Files: modify `tools/a.py`",
    "Decisions & alternatives": (
        "| Decision | Rejected | Deciding evidence | ADR |\n|---|---|---|---|\n"
        "| A flag | A new verb | one caller | none |"
    ),
    "Assumptions": "none",
    "Acceptance criteria": (
        "| ID | WHEN / THEN | Component | Check |\n|---|---|---|---|\n"
        "| AC-1 | WHEN a user passes the flag THEN it parses | Parser | `python3 -m unittest tests.test_a` |"
    ),
}


def document(extra="", **overrides):
    """A passing design; an override of None drops that section."""
    sections = dict(SECTIONS)
    for key, body in overrides.items():
        sections[key.replace("_", " ").replace(" and ", " & ")] = body
    parts = [f"## {name}\n\n{body}\n" for name, body in sections.items() if body is not None]
    return FRONT.format(extra=extra) + "# Architecture: demo\n\n" + "\n".join(parts)


class TestArchitectureFormat(unittest.TestCase):
    def check(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "architecture.md"
            path.write_text(text, encoding="utf-8")
            return cli_contract.capture(pipeline.main, ["check-artifact", str(path)])

    def assert_problem(self, text, fragment):
        code, out = self.check(text)
        self.assertEqual(code, 1, out)
        self.assertIn(fragment, out)

    def assert_passes(self, text):
        code, out = self.check(text)
        self.assertEqual(code, 0, out)

    def test_minimal_design_passes(self):
        self.assert_passes(document())

    def test_full_design_passes(self):
        self.assert_passes(document(
            Data_model="- Parser: gains `strict: bool`.",
            Interfaces_and_contracts=(
                "### parse\n\n```python\ndef parse(argv: list[str]) -> Args\n```\n\n"
                "| Condition | Caller sees |\n|---|---|\n| unknown flag | exit 2 |"
            ),
            Unproven="- The flag is used by CI: grep the workflows.",
        ))

    def test_each_required_section_is_reported_when_missing(self):
        for name in SECTIONS:
            with self.subTest(name=name):
                key = name.replace(" & ", " and ").replace(" ", "_")
                self.assert_problem(
                    document(**{key: None}),
                    f"architecture.md missing '## {name}' section",
                )

    def test_empty_evidence_cell_is_reported(self):
        table = "| Fact | Evidence | Constrains |\n|---|---|---|\n| Unchecked claim |  | Parser |"
        self.assert_problem(
            document(Existing_system=table),
            "Existing system row 'Unchecked claim' has no evidence",
        )

    def test_evidence_that_is_only_a_code_span_with_a_pipe_counts(self):
        table = (
            "| Fact | Evidence | Constrains |\n|---|---|---|\n"
            "| One match | `grep -c 'a\\|b' x.py` prints 1 | Parser |"
        )
        self.assert_passes(document(Existing_system=table))

    def test_component_without_files_line_is_reported(self):
        self.assert_problem(
            document(Components="### Parser\n\n- Owns: flag parsing"),
            "component 'Parser' has no 'Files:' line",
        )

    def test_components_without_any_named_component_is_reported(self):
        self.assert_problem(
            document(Components="The parser changes."),
            "'## Components' names no '### <component>'",
        )

    def test_over_budget_is_reported(self):
        self.assert_problem(
            document(Approach="word " * 1600),
            "over the 1500-word budget",
        )

    def test_over_budget_with_a_reason_passes(self):
        self.assert_passes(document(
            extra="over-budget: replaces three subsystems\n", Approach="word " * 1600,
        ))

    def test_fenced_code_is_not_counted(self):
        self.assert_passes(document(Approach="Small.\n\n```\n" + "word " * 1600 + "\n```"))

    def test_clarification_marker_is_still_reported(self):
        self.assert_problem(
            document(Approach="Add it [NEEDS CLARIFICATION: where?]."),
            "1 unresolved [NEEDS CLARIFICATION] marker(s)",
        )

    def test_template_has_the_required_sections(self):
        template = (ROOT / "skills/architect/TEMPLATE.md").read_text(encoding="utf-8")
        for name in SECTIONS:
            with self.subTest(name=name):
                self.assertIn(f"\n## {name}\n", template)


def existing(evidence, quote="`second line here`"):
    return ("| Fact | Evidence | Quote | Constrains |\n|---|---|---|---|\n"
            f"| A fact | {evidence} | {quote} | Parser |")


class TestEvidence(unittest.TestCase):
    check = TestArchitectureFormat.check
    assert_problem = TestArchitectureFormat.assert_problem
    assert_passes = TestArchitectureFormat.assert_passes

    def test_section_without_a_table_is_reported(self):
        for body in ("", "We looked around."):
            with self.subTest(body=body):
                self.assert_problem(document(Existing_system=body), "Existing system has no evidence table")

    def test_new_repository_needs_no_table(self):
        self.assert_passes(document(Existing_system="none: new repository"))

    def test_evidence_without_a_path_or_command_is_reported(self):
        self.assert_problem(
            document(Existing_system=existing("TBD")), "Existing system row 'A fact' has no evidence")

    def test_cited_path_and_line_must_exist(self):
        cases = {"`nope/zzz.py:9`": "nope/zzz.py:9", "`tools/a.py:99`": "tools/a.py:99"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            (root / "tools").mkdir()
            (root / "tools/a.py").write_text("first line here\nsecond line here\n", encoding="utf-8")
            path = root / "architecture.md"
            for cell, cited in cases.items():
                with self.subTest(cell=cell):
                    path.write_text(document(Existing_system=existing(cell)), encoding="utf-8")
                    code, out = cli_contract.capture(pipeline.main, ["check-artifact", str(path)])
                    self.assertEqual(code, 1, out)
                    self.assertIn(f"evidence {cited!r} does not resolve", out)
            path.write_text(document(Existing_system=existing("`tools/a.py:2`")), encoding="utf-8")
            code, out = cli_contract.capture(pipeline.main, ["check-artifact", str(path)])
            self.assertEqual(code, 0, out)

    def test_interface_without_a_condition_table_is_reported(self):
        self.assert_problem(
            document(Interfaces_and_contracts="### parse\n\nReturns args."),
            "interface 'parse' has no condition table")

    def test_table_rows_do_not_count_toward_the_budget(self):
        self.assert_passes(document(Approach="| a |\n|---|\n| " + "word " * 1600 + "|"))


PRD = ("---\nstage: prd\nrun: feature:demo\ndate: 2026-12-25\nux: not-applicable\n"
       "ux-reason: CLI\n---\n\n## Success criteria\n\n{items}\n")
AC1 = "- [ ] **AC-1** WHEN a user passes the flag THEN it parses"


class TestDesignCoversCriteria(unittest.TestCase):
    def check(self, design, items):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "prd.md").write_text(PRD.format(items=items), encoding="utf-8")
            path = Path(tmp) / "architecture.md"
            path.write_text(design, encoding="utf-8")
            return cli_contract.capture(pipeline.main, ["check-artifact", str(path)])

    def test_matching_row_passes_even_when_the_prd_line_wraps(self):
        code, out = self.check(document(extra="ux: skipped — CLI\n"),
                               AC1.replace("THEN it", "THEN\n  it"))
        self.assertEqual(code, 0, out)

    def test_missing_row_is_reported(self):
        code, out = self.check(document(extra="ux: skipped — CLI\n"),
                               AC1 + "\n- [ ] **AC-2** WHEN nothing THEN an error")
        self.assertEqual(code, 1, out)
        self.assertIn("AC-2 has no row in '## Acceptance criteria'", out)

    def test_drifted_text_is_reported(self):
        code, out = self.check(document(extra="ux: skipped — CLI\n"), AC1 + " quickly")
        self.assertEqual(code, 1, out)
        self.assertIn("AC-1 text differs from prd.md", out)

    def test_empty_component_or_check_is_reported(self):
        table = ("| ID | WHEN / THEN | Component | Check |\n|---|---|---|---|\n"
                 "| AC-1 | WHEN a user passes the flag THEN it parses | Parser |  |")
        code, out = self.check(document(extra="ux: skipped — CLI\n", Acceptance_criteria=table), AC1)
        self.assertEqual(code, 1, out)
        self.assertIn("AC-1 has an empty Component or Check", out)


class TestPrdCriteria(unittest.TestCase):
    def check(self, items):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prd.md"
            path.write_text(PRD.format(items=items), encoding="utf-8")
            return cli_contract.capture(pipeline.main, ["check-artifact", str(path)])

    def test_numbered_when_then_passes(self):
        code, out = self.check(AC1)
        self.assertEqual(code, 0, out)

    def test_bad_criteria_are_reported(self):
        cases = {
            "- [ ] It is fast": "has no AC-n ID",
            "- [ ] **AC-1** The flag parses": "AC-1 is not written as WHEN ... THEN",
            AC1 + "\n" + AC1: "AC-1 is used twice",
        }
        for items, fragment in cases.items():
            with self.subTest(fragment=fragment):
                code, out = self.check(items)
                self.assertEqual(code, 1, out)
                self.assertIn(fragment, out)

    def test_prd_template_uses_the_format(self):
        template = (ROOT / "skills/prd/TEMPLATE.md").read_text(encoding="utf-8")
        self.assertIn("**AC-1** WHEN", template)


class TestGapsAiDesignsLeave(unittest.TestCase):
    check = TestArchitectureFormat.check
    assert_problem = TestArchitectureFormat.assert_problem
    assert_passes = TestArchitectureFormat.assert_passes

    def check_in_repo(self, evidence, quote):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            (root / "tools").mkdir()
            (root / "tools/a.py").write_text("import sys\nif a | b:  run(sys.argv)\n", encoding="utf-8")
            path = root / "architecture.md"
            path.write_text(document(Existing_system=existing(evidence, quote)), encoding="utf-8")
            return cli_contract.capture(pipeline.main, ["check-artifact", str(path)])

    def test_quote_must_be_on_the_cited_line(self):
        code, out = self.check_in_repo("`tools/a.py:1`", "`run(sys.argv)`")
        self.assertEqual(code, 1, out)
        self.assertIn("quote for 'tools/a.py:1' is not on that line", out)

    def test_quote_with_an_escaped_pipe_and_a_range_passes(self):
        for evidence in ("`tools/a.py:2`", "`tools/a.py:1-2`"):
            code, out = self.check_in_repo(evidence, "`if a \\| b:  run(sys.argv)`")
            self.assertEqual(code, 0, out)

    def test_cited_line_needs_a_quote(self):
        for quote in ("", "`a`"):
            with self.subTest(quote=quote):
                code, out = self.check_in_repo("`tools/a.py:2`", quote)
                self.assertEqual(code, 1, out)
                self.assertIn("quote for 'tools/a.py:2'", out)

    def test_file_cited_without_a_line_is_reported(self):
        code, out = self.check_in_repo("`tools/a.py`", "`run(sys.argv)`")
        self.assertEqual(code, 1, out)
        self.assertIn("evidence 'tools/a.py' needs a :line", out)

    def test_command_evidence_needs_no_quote(self):
        code, out = self.check_in_repo("`grep -c run tools/a.py` prints 1", "")
        self.assertEqual(code, 0, out)

    def test_component_no_criterion_or_decision_names_is_reported(self):
        extra = SECTIONS["Components"] + "\n\n### Cache\n\n- Owns: memo\n- Files: create `tools/c.py`"
        self.assert_problem(
            document(Components=extra),
            "component 'Cache' is named by no acceptance criterion or decision")

    def test_component_named_by_a_decision_passes(self):
        extra = SECTIONS["Components"] + "\n\n### Cache\n\n- Owns: memo\n- Files: create `tools/c.py`"
        decisions = SECTIONS["Decisions & alternatives"] + "\n| Cache | recompute | 2 s per call | none |"
        self.assert_passes(document(Components=extra, Decisions_and_alternatives=decisions))

    def test_assumptions_and_constraints_need_rows_or_none(self):
        headers = {
            "Assumptions": "| Assumption | If false |\n|---|---|\n",
            "Constraints": "| Constraint | Source | Met by |\n|---|---|---|\n",
        }
        rows = {"Assumptions": ("| One user | add a lock |", "| One user |  |"),
                "Constraints": ("| stdlib only | CLAUDE.md | argparse |", "| stdlib only |  | argparse |")}
        for name, header in headers.items():
            good, bad = rows[name]
            with self.subTest(name=name):
                self.assert_passes(document(**{name: header + good}))
                self.assert_problem(document(**{name: header + bad}), f"{name} row")
                self.assert_problem(document(**{name: "Some prose."}), f"{name} needs a table or 'none'")

    def test_commented_out_text_does_not_satisfy_a_section(self):
        self.assert_problem(
            document(Assumptions="<!-- none -->"), "Assumptions needs a table or 'none'")


class TestReviewFindings(unittest.TestCase):
    """False passes and false failures found by adversarial review of the checker."""

    def run_check(self, design=None, prd=None, files=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / ".git").mkdir(parents=True)
            (Path(tmp) / "outside.py").write_text("secret_value = 1\n", encoding="utf-8")
            cited = {"tools/a.py": "\n" * 9 + "parse(sys.argv)\n"}
            for name, text in {**cited, **(files or {})}.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            target = None
            if prd is not None:
                target = root / "prd.md"
                target.write_text(PRD.format(items=prd), encoding="utf-8")
            if design is not None:
                target = root / "architecture.md"
                target.write_text(design, encoding="utf-8")
            return cli_contract.capture(pipeline.main, ["check-artifact", str(target)])

    def passes(self, **kwargs):
        code, out = self.run_check(**kwargs)
        self.assertEqual(code, 0, out)

    def fails(self, fragment, **kwargs):
        code, out = self.run_check(**kwargs)
        self.assertEqual(code, 1, out)
        self.assertIn(fragment, out)

    def test_prd_without_criteria_is_reported(self):
        for items in ("The flag parses.", "<!-- - [ ] old -->"):
            with self.subTest(items=items):
                self.fails("no AC-n success criteria", prd=items)

    def test_prd_variants_pass(self):
        for items in (
            "- [ ] **AC-1** When a user asks Then it answers",
            "- [ ] **AC-1:** WHEN a user asks THEN it answers",
            "- [ ] **AC-1** WHEN a user asks\nTHEN it answers",
            "<!-- - [ ] an old bullet -->\n" + AC1,
        ):
            with self.subTest(items=items):
                self.passes(prd=items)

    def test_nested_detail_is_not_part_of_the_criterion(self):
        self.passes(design=document(extra="ux: skipped — CLI\n"), prd=None,
                    files={"prd.md": PRD.format(items=AC1 + "\n  - detail: c")})

    def test_unrecognised_citations_are_still_checked(self):
        for token in ("app/[id]/page.tsx:999", "src/App.vue:999", "Makefile:999", "/etc/hosts:1"):
            with self.subTest(token=token):
                self.fails("does not resolve", design=document(
                    Existing_system=existing(f"`{token}`")))

    def test_cited_file_must_stay_inside_the_repo(self):
        self.fails("does not resolve", design=document(
            Existing_system=existing("`src/../../outside.py:1`", "`secret_value = 1`")),
            files={"src/a.py": "x\n"})

    def test_directory_named_like_a_file_is_reported_not_raised(self):
        self.fails("does not resolve", design=document(Existing_system=existing("`src/d.py:1`")),
                   files={"src/d.py/x": "x\n"})

    def test_new_repository_must_be_the_whole_section(self):
        self.fails("does not resolve", design=document(
            Existing_system="This is not `none: new repository`.\n\n" + existing("`nope.py:1`")))

    def test_honest_variants_pass(self):
        for overrides in (
            {"Existing_system": "None: new repository."},
            {"Constraints": "- none"},
            {"Constraints": "None — no stated limits."},
            {"Components": "### Parser\n\n- Owns: parsing\n- **Files:** modify `a.py`"},
            {"Components": "### Parser\n\n- Owns: parsing\n- Files:\n  - modify `a.py`"},
            {"Components": "### `Parser`\n\n- Owns: parsing\n- Files: modify `a.py`"},
        ):
            with self.subTest(overrides=overrides):
                self.passes(design=document(**overrides))

    def test_quote_keeps_its_own_backticks_and_comments(self):
        for line in ("x = `ls`", "y = 1  <!-- note here -->"):
            with self.subTest(line=line):
                self.passes(design=document(Existing_system=existing("`a.js:1`", line)),
                            files={"a.js": line + "\n"})

    def test_acceptance_table_rejects_what_the_prd_does_not_have(self):
        head = "| ID | WHEN / THEN | Component | Check |\n|---|---|---|---|\n"
        good = "| AC-1 | WHEN a user passes the flag THEN it parses | Parser | `t` |\n"
        cases = {
            "AC-9 is not in prd.md": good + good.replace("AC-1", "AC-9"),
            "AC-1 has more than one row": good + good,
            "AC-1 names no component of this design": good.replace("| Parser |", "| Ghost |"),
        }
        for fragment, rows in cases.items():
            with self.subTest(fragment=fragment):
                self.fails(fragment, design=document(
                    extra="ux: skipped — CLI\n", Acceptance_criteria=head + rows),
                    files={"prd.md": PRD.format(items=AC1)})

    def test_criteria_verb_keeps_wrapped_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "prd.md").write_text(
                PRD.format(items=AC1.replace("THEN it", "THEN\n  it")), encoding="utf-8")
            model, _ = pipeline.criteria(tmp)
            self.assertIn("THEN it parses", model["success_criteria"][0])


class TestCriteriaAreTraced(unittest.TestCase):
    TWO = AC1 + "\n- [ ] **AC-10** WHEN nothing THEN an error"

    def check(self, name, stage, body, items=None):
        with tempfile.TemporaryDirectory() as tmp:
            if items is not None:
                (Path(tmp) / "prd.md").write_text(PRD.format(items=items), encoding="utf-8")
            path = Path(tmp) / name
            path.write_text(f"---\nstage: {stage}\nrun: feature:demo\ndate: 2026-12-25\n---\n\n{body}\n",
                            encoding="utf-8")
            return cli_contract.capture(pipeline.main, ["check-artifact", str(path)])

    def breakdown(self, accept):
        return f"## Milestone 1\n\n- [ ] **Flag** — parse it\n  - Accept: {accept}\n  - Blocked by: —"

    def test_breakdown_must_name_every_criterion_on_an_accept_line(self):
        code, out = self.check("breakdown.md", "decompose",
                               self.breakdown("AC-10 errors") + "\n\nAC-1 is later.", self.TWO)
        self.assertEqual(code, 1, out)
        self.assertIn("AC-1 is on no Accept line", out)
        self.assertNotIn("AC-10 is on", out)

    def test_breakdown_naming_both_passes(self):
        code, out = self.check("breakdown.md", "decompose",
                               self.breakdown("AC-1 and AC-10 hold"), self.TWO)
        self.assertEqual(code, 0, out)

    def test_verification_must_name_every_criterion(self):
        body = "## Summary\n\nAll green.\n\n## Criteria & evidence\n\n### AC-10\n\n- Result: PASS\n<!-- AC-1 -->"
        code, out = self.check("verification.md", "verify", body, self.TWO)
        self.assertEqual(code, 1, out)
        self.assertIn("AC-1 has no evidence", out)
        self.assertNotIn("AC-10 has", out)

    def test_runs_without_numbered_criteria_are_not_traced(self):
        code, out = self.check("breakdown.md", "decompose", self.breakdown("it works"))
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
