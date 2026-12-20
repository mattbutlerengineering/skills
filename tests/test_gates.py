"""Factory gate detectors (gates.py) — fixture-tree tests, plus the
live-tree CI guards over .github/workflows/ and the two Makefiles
(TestLockstep and the run-step invariant).

Same discipline as test_lint: every checker is exercised through
its public interface against a temp fixture tree, and tests assert the
exact problem strings callers will print.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cost_ledger
import gates
import gates_selftest as fixtures
import knowledge_plane
from factory_init import product_form

# discover puts tests/ on sys.path; selective package-style runs need it
# added for the sibling helper import
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
from factory_fixture import CONFIG  # noqa: E402
from fixture_tree import FixtureTree  # noqa: E402
import linear_time  # noqa: E402
from frontmatter_shapes import SHAPES  # noqa: E402
from make_parse import make_recipe, make_targets, phony_targets  # noqa: E402
from test_work_orders import (  # noqa: E402
    DUP_ISSUE, DUP_WO, NEWER, OLDER, Tree as WorkOrderTree)
import workflow_parse  # noqa: E402
from test_assembler import workflow_jobs  # noqa: E402
from test_validator_workflow import job_if  # noqa: E402
from declarer_cache import cache_label_declarers  # noqa: E402


def setUpModule():
    cache_label_declarers()


def parsed_run(runs=(), adr_files=(), adr_readme=None, scannable=(),
               adr_problems=(), scannable_problems=(), artifact_problems=()):
    """An in-memory knowledge_plane.parse_run()-shaped dict, built by hand
    rather than through a real tempdir tree (issue #442). The detectors
    whose gates.ROSTER row declares a parsed input read only this shape
    now — run_entry
    below builds one "runs" entry; a fixture builder that only needs one
    run can skip it and pass a single-element `runs` list directly."""
    return {"runs": list(runs), "adr_files": list(adr_files),
            "adr_problems": list(adr_problems),
            "adr_readme": adr_readme, "scannable": list(scannable),
            "scannable_problems": list(scannable_problems),
            "artifact_problems": list(artifact_problems)}


def run_entry(path, breakdown=None, prd_id=None, architecture=None,
             verification=None, verification_error=None, prd=None,
             prd_date=None):
    """One parsed_run() "runs" entry, defaulting to the "no such file"
    shape parse_run itself returns for an artifact a run does not carry."""
    return {"path": Path(path), "breakdown": breakdown, "prd_id": prd_id,
            "prd": prd, "prd_date": prd_date,
            "architecture": architecture, "verification": verification,
            "verification_error": verification_error}


def offending_run_steps(text, allowed=()):
    """Run steps in a workflow text that neither go through make nor open
    with an allowlisted line — the run-step invariant's helper, factored
    out so the guard itself is testable against synthetic drift. A step's
    identity is its first non-comment line."""
    bad = []
    for step in workflow_parse.run_steps(text):
        first = next((line.strip() for line in step.splitlines()
                      if line.strip() and not line.strip().startswith("#")),
                     "")
        if first.startswith("make ") or first in allowed:
            continue
        bad.append(step)
    return bad


class TestWoCitation(unittest.TestCase):
    def test_uncited_row_is_flagged_and_cited_row_is_not(self):
        # Mirrors fixtures.wo_citation_defect_fixture's content, built as an
        # in-memory parsed run instead of a tempdir tree (issue #442).
        root = Path("/repo")
        parsed = parsed_run(runs=[run_entry(
            root / "docs/features/demo", breakdown=[
                "- [x] WO-0001 do the thing (PRD-0001 §Solution)",
                "- [ ] WO-0002 uncited row"])])
        problems = gates.check_wo_citation(root, parsed)
        self.assertEqual(problems, [
            "A: docs/features/demo/breakdown.md:2 work-order row"
            " WO-0002 cites no PRD id"])

    def test_a_prose_line_naming_a_work_order_is_not_a_row(self):
        """A's roster says every work-order ROW cites a PRD id (issue
        #737): a Notes sub-bullet or a prose line that merely names a
        work order is not a row, so citing no PRD is not A's business."""
        root = Path("/repo")
        parsed = parsed_run(runs=[run_entry(
            root / "docs/features/demo", breakdown=[
                "- [x] WO-0001 do the thing (PRD-0001 §Solution)",
                "  - Notes: WO-0001 follows on from WO-0002",
                "WO-0002 shipped first.",
                "- [x]WO-0003 no space after the box"])])
        self.assertEqual(gates.check_wo_citation(root, parsed), [])


class TestLinkIntegrity(unittest.TestCase):
    """C is pure over `parsed` (issue #442): its own logic never touches
    the filesystem, only token sets built from parsed["runs"],
    parsed["adr_files"] and parsed["scannable"]. The two tests that pin
    WHICH files are scannable (the boundary gates._scannable_files itself
    draws, not C's own logic) stay tempdir-based below — a hand-built
    `scannable` list would make them pass by construction regardless of
    that boundary, testing nothing."""

    ROOT = Path("/repo")

    def base_parsed(self, scannable=()):
        """PRD-0001 and ADR-0001 resolve — the minimal resolvable pair C's
        dangling-token checks run against (mirrors
        fixtures.link_integrity_base_fixture, in memory)."""
        return parsed_run(
            runs=[run_entry(self.ROOT / "docs/features/demo",
                            prd_id="PRD-0001")],
            adr_files=[(self.ROOT / "docs/adr/0001-real.md", ["# Real"])],
            scannable=scannable)

    def test_resolving_tokens_are_silent(self):
        # WO-0001 must resolve against a breakdown ROW (collect_wo_rows,
        # from parsed["runs"]), not merely appear in scannable text — so
        # the run entry carries the same line the breakdown.md scannable
        # entry does, exactly as one real file would in both walks.
        parsed = self.base_parsed(scannable=[
            (self.ROOT / "docs/features/demo/breakdown.md",
             ["- [ ] WO-0001 slice (PRD-0001 §Solution)"]),
            (self.ROOT / "CONTEXT.md",
             ["PRD-0001 per ADR-0001, see WO-0001."])])
        parsed["runs"][0]["breakdown"] = [
            "- [ ] WO-0001 slice (PRD-0001 §Solution)"]
        self.assertEqual(gates.check_link_integrity(self.ROOT, parsed), [])

    def test_dangling_tokens_are_flagged(self):
        parsed = self.base_parsed(scannable=[
            (self.ROOT / "CONTEXT.md",
             ["PRD-0099 and ADR-0042 and WO-0003."])])
        self.assertEqual(gates.check_link_integrity(self.ROOT, parsed), [
            "C: CONTEXT.md:1 dangling PRD-0099"
            " (no prd.md declares this id)",
            "C: CONTEXT.md:1 dangling ADR-0042 (no docs/adr file)",
            "C: CONTEXT.md:1 dangling WO-0003 (no breakdown row)"])

    def test_duplicate_prd_id_is_flagged(self):
        parsed = self.base_parsed()
        parsed["runs"].append(
            run_entry(self.ROOT / "docs/features/other", prd_id="PRD-0001"))
        problems = gates.check_link_integrity(self.ROOT, parsed)
        self.assertEqual(problems, [
            "C: duplicate PRD id PRD-0001 in"
            " docs/features/demo/prd.md, docs/features/other/prd.md"])

    def test_a_dangling_wo_token_inside_a_breakdown_is_flagged(self):
        # Issue #1899: C skipped every WO token inside breakdown.md, so
        # `blocked by: WO-0099` naming no row passed and the row was
        # deferred forever by work_queue.eligible.
        rows = ["- [ ] **WO-0001** first \u2014 size: S, blocked by: WO-0099"
                " (PRD-0001 \u00a7S)",
                "  - also waits on WO-0042"]
        parsed = self.base_parsed(scannable=[
            (self.ROOT / "docs/features/demo/breakdown.md", rows)])
        parsed["runs"][0]["breakdown"] = rows
        self.assertEqual(gates.check_link_integrity(self.ROOT, parsed), [
            "C: docs/features/demo/breakdown.md:1 dangling WO-0099"
            " (no breakdown row)",
            "C: docs/features/demo/breakdown.md:2 dangling WO-0042"
            " (no breakdown row)"])

    def test_two_adr_files_sharing_a_number_are_flagged(self):
        # Issue #1901: C and D collapse ADR files by number, so a merge
        # collision resolved to either decision silently.
        parsed = self.base_parsed()
        parsed["adr_files"] = [
            (self.ROOT / "docs/adr/0042-use-postgres.md", ["# Postgres"]),
            (self.ROOT / "docs/adr/0042-use-sqlite.md", ["# SQLite"])]
        self.assertEqual(gates.check_link_integrity(self.ROOT, parsed), [
            "C: duplicate ADR number ADR-0042 in"
            " docs/adr/0042-use-postgres.md, docs/adr/0042-use-sqlite.md"])

    def test_dangling_token_outside_docs_is_now_flagged(self):
        # Issue #456: _scannable_files used to be docs/**/*.md + CONTEXT.md
        # only, so a dangling ADR token in .github/, factory/, skills/ or a
        # root .md file was never seen. Real tempdir tree: this pins
        # _scannable_files' own INCLUSION boundary, not C's pure logic.
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            fixtures.link_integrity_base_fixture(tree.root)
            tree.write("README.md", "See ADR-0042 for context.\n")
            tree.write(".github/PULL_REQUEST_TEMPLATE.md", "Cites ADR-0043.\n")
            tree.write("skills/demo/SKILL.md", "Per ADR-0044.\n")
            tree.write("factory/CHARTERS.md", "Per ADR-0045.\n")
            problems = gates.check_link_integrity(tree.root)
            self.assertEqual(problems, [
                "C: .github/PULL_REQUEST_TEMPLATE.md:1 dangling ADR-0043"
                " (no docs/adr file)",
                "C: README.md:1 dangling ADR-0042 (no docs/adr file)",
                "C: factory/CHARTERS.md:1 dangling ADR-0045"
                " (no docs/adr file)",
                "C: skills/demo/SKILL.md:1 dangling ADR-0044"
                " (no docs/adr file)"])

    def test_every_adr_filename_form_resolves_a_citation(self):
        # Issue #747: adr_status reads `0062.md` and `adr-0063-x.md` as
        # ADRs, so C must not call their citations dangling. One file
        # set, knowledge_plane.adr_paths, for every reader.
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            fixtures.link_integrity_base_fixture(tree.root)
            tree.write("docs/adr/0062.md", "# Bare\n")
            tree.write("docs/adr/adr-0063-x.md", "# Prefixed\n")
            tree.write("README.md", "See ADR-0062 and ADR-0063.\n")
            self.assertEqual(gates.check_link_integrity(tree.root), [])

    def test_a_three_digit_adr_file_resolves_its_four_digit_citation(self):
        # Issue #774: ADR-007-x.md is ADR-0007, the one width the
        # citation grammar reads, so citing ADR-0007 is not dangling.
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            fixtures.link_integrity_base_fixture(tree.root)
            tree.write("docs/adr/ADR-007-x.md", "# Short form\n")
            tree.write("README.md", "See ADR-0007.\n")
            self.assertEqual(gates.check_link_integrity(tree.root), [])

    def test_a_duplicated_work_order_or_tracker_fails_at_pr_time(self):
        # Issue #886: knowledge_plane.work_orders' duplicate problems had
        # no production reader, so a copy-pasted row surfaced only as a
        # refusal at dispatch or label-flip time. C reports them, in the
        # one rule's own words, under its label.
        with tempfile.TemporaryDirectory() as tmp:
            root = WorkOrderTree(tmp, OLDER, NEWER).root
            self.assertEqual(gates.check_link_integrity(root),
                             [f"C: {DUP_WO}", f"C: {DUP_ISSUE}"])

    def test_factory_templates_and_fixtures_stay_out_of_scope(self):
        # factory/templates/ is a seed tree checked against its OWN
        # numbering by TestSeededADRs, and factory/evals/fixtures/ carries
        # intentionally fake WO-/PRD- tokens. Neither should ever surface
        # a "C:" problem from the live repo's own detector. Real tempdir
        # tree: this pins _scannable_files' own EXCLUSION boundary.
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            fixtures.link_integrity_base_fixture(tree.root)
            tree.write("factory/templates/docs/adr/0001-seed.md",
                       "Cites ADR-9999.\n")
            tree.write("factory/evals/fixtures/demo/work-order.md",
                       "WO-9001 (PRD-9001 §Solution)\n")
            self.assertEqual(gates.check_link_integrity(tree.root), [])


class TestBlueprintDrift(unittest.TestCase):
    """D (origin: WO-0008): the approved blueprint is docs/adr — its files,
    its index, and the artifacts that cite it must agree.

    check_blueprint_drift itself moved onto knowledge_plane.parse_run for
    its CONTENT reads (issue #442; TestArchitectureDrift below exercises
    the sibling tree-claims half). It stays real-tempdir-tested here,
    deliberately: nearly every case turns on whether an index row's named
    ADR file actually exists — a live `.is_file()` check parse_run cannot
    answer purely (it only knows the files ITS OWN glob found; trusting
    parsed["adr_files"] membership instead would silently reinterpret a
    row naming a non-numbered filename, which the "problem strings must
    not change" constraint rules out guessing at). A hand-built parsed
    dict would need real files backing it anyway to prove the happy
    paths, so a tempdir tree stays the more faithful fixture."""

    INDEX_HEAD = ("# ADRs\n\n| ADR | Decision | Status |\n"
                  "|-----|----------|--------|\n")

    def build(self, tmp, *rows):
        tree = FixtureTree(tmp)
        tree.write("docs/adr/README.md", self.INDEX_HEAD + "".join(rows))
        return tree

    def test_indexed_and_cited_blueprint_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp,
                "| [0001](0001-spine.md) | Spine | accepted |\n",
                "| [0002](0002-old.md) | Old | superseded in part by"
                " ADR-0001 |\n")
            tree.write("docs/adr/0001-spine.md",
                       "# Spine\n\n- Status: accepted\n")
            tree.write("docs/adr/0002-old.md",
                       "# Old\n\n- Status: superseded in part by ADR-0001\n")
            tree.write("CONTEXT.md", "Per ADR-0001 and ADR-0002.\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_no_adr_dir_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(gates.check_blueprint_drift(Path(tmp)), [])

    def test_an_adr_the_parse_could_not_read_is_a_d_problem(self):
        # Issue #855: parse_run's guarded ADR read hands its problems
        # beside the files; D, the ADR-file detector, reports them.
        with tempfile.TemporaryDirectory() as tmp:
            parsed = parsed_run(
                adr_problems=["cannot read docs/adr/0001-cafe.md: bad"])
            self.assertEqual(
                gates.check_blueprint_drift(Path(tmp), parsed),
                ["D: cannot read docs/adr/0001-cafe.md: bad"])

    def test_a_three_digit_adr_file_is_indexed_at_four_digits(self):
        # Issue #774: the index row grammar is four digits, so the
        # ADR-007 file must be ADR-0007 to D, or no row could match it.
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, "| [0007](ADR-007-auth.md) | Auth | accepted |\n")
            tree.write("docs/adr/ADR-007-auth.md",
                       "# Auth\n\n- Status: accepted\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_shipping_annotation_does_not_count_as_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, "| [0001](0001-spine.md) | Spine | accepted |\n")
            tree.write("docs/adr/0001-spine.md",
                       "# Spine\n\n- Status: accepted (shipped 2026-07-06)\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_missing_index_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/adr/0001-spine.md",
                       "# Spine\n\n- Status: accepted\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [
                "D: docs/adr/README.md is missing"
                " (ADR files present, no blueprint index)"])

    def test_unstated_and_unknown_status_are_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp,
                "| [0001](0001-spine.md) | Spine | accepted |\n",
                "| [0002](0002-typo.md) | Typo | aproved |\n")
            tree.write("docs/adr/0001-spine.md", "# Spine\n\nNo status.\n")
            tree.write("docs/adr/0002-typo.md",
                       "# Typo\n\n- Status: aproved\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [
                "D: docs/adr/0001-spine.md declares no Status line",
                "D: docs/adr/0002-typo.md:3 unknown ADR status 'aproved'"])

    def test_unindexed_adr_and_index_row_without_a_file_are_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, "| [0009](0009-ghost.md) | Ghost | accepted |\n")
            tree.write("docs/adr/0001-spine.md",
                       "# Spine\n\n- Status: accepted\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [
                "D: docs/adr/README.md:5 index row ADR-0009 links to"
                " missing file 0009-ghost.md",
                "D: docs/adr/README.md has no index row for ADR-0001"])

    def test_a_row_linking_another_adrs_file_is_flagged(self):
        """D only checked the linked file existed, so a row for ADR-0004
        pointing at ADR-0005's file — or a phantom row borrowing a real
        file — passed."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, "| [0001](0002-other.md) | Spine | accepted |\n",
                "| [0002](0002-other.md) | Other | accepted |\n")
            tree.write("docs/adr/0001-spine.md",
                       "# Spine\n\n- Status: accepted\n")
            tree.write("docs/adr/0002-other.md",
                       "# Other\n\n- Status: accepted\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [
                "D: docs/adr/README.md:5 index row ADR-0001 links to"
                " 0002-other.md, which is ADR-0002"])

    def test_a_duplicate_index_row_is_flagged_and_the_first_is_judged(self):
        """The last row used to win, so a wrong first row — the one a
        reader sees — hid behind a correct duplicate further down."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, "| [0001](0001-spine.md) | Spine | accepted |\n",
                "| [0001](0001-spine.md) | Spine | superseded by ADR-0002 |\n")
            tree.write("docs/adr/0001-spine.md",
                       "# Spine\n\n- Status: superseded by ADR-0002\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [
                "D: docs/adr/README.md:6 ADR-0001 is indexed twice"
                " (first at line 5)",
                "D: docs/adr/README.md:5 ADR-0001 index status 'accepted'"
                " does not match the file's 'superseded by ADR-0002'"])

    def test_titled_index_row_link_resolves(self):
        # issue #773: ADR_INDEX_ROW read the title into the filename.
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, '| [0001](0001-spine.md "Spine") | Spine | accepted |\n')
            tree.write("docs/adr/0001-spine.md",
                       "# Spine\n\n- Status: accepted\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_index_status_out_of_step_with_the_file_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, "| [0001](0001-spine.md) | Spine | accepted |\n")
            tree.write("docs/adr/0001-spine.md",
                       "# Spine\n\n- Status: superseded by ADR-0002\n")
            tree.write("docs/adr/0002-new.md",
                       "# New\n\n- Status: accepted\n")
            problems = gates.check_blueprint_drift(tree.root)
            self.assertIn(
                "D: docs/adr/README.md:5 ADR-0001 index status 'accepted'"
                " does not match the file's 'superseded by ADR-0002'",
                problems)

    def test_a_frontmatter_only_status_is_read_not_missing(self):
        # Issue #747: adr_status reads a frontmatter `status:` field when
        # there is no Status line; D reads the same record, so the
        # retirement counts and no "declares no Status line" is raised.
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp,
                "| [0001](0001-old.md) | Old | superseded by ADR-0002 |\n",
                "| [0002](0002-new.md) | New | accepted |\n")
            tree.write("docs/adr/0001-old.md",
                       "---\nstatus: superseded by ADR-0002\n---\n# Old\n")
            tree.write("docs/adr/0002-new.md",
                       "# New\n\n- Status: accepted\n")
            tree.write("docs/features/demo/breakdown.md",
                       "- [ ] WO-0001 build it per ADR-0001 (PRD-0001)\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [
                "D: docs/features/demo/breakdown.md:1 cites ADR-0001,"
                " superseded by ADR-0002 (blueprint drift)"])

    def test_an_unknown_frontmatter_status_names_its_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, "| [0001](0001-x.md) | X | active |\n")
            tree.write("docs/adr/0001-x.md",
                       "---\ndate: 2026-01-01\nstatus: active\n---\n# X\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [
                "D: docs/adr/0001-x.md:3 unknown ADR status 'active'"])

    def test_artifact_citing_a_superseded_decision_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp,
                "| [0001](0001-old.md) | Old | superseded by ADR-0002 |\n",
                "| [0002](0002-new.md) | New | accepted |\n")
            tree.write("docs/adr/0001-old.md",
                       "# Old\n\n- Status: superseded by ADR-0002\n")
            tree.write("docs/adr/0002-new.md",
                       "# New\n\n- Status: accepted\n\nSupersedes ADR-0001.\n")
            tree.write("docs/features/demo/breakdown.md",
                       "- [ ] WO-0001 build it per ADR-0001 (PRD-0001)\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [
                "D: docs/features/demo/breakdown.md:1 cites ADR-0001,"
                " superseded by ADR-0002 (blueprint drift)"])


class TestAdrStatusVocabulary(unittest.TestCase):
    """The ADR README's Statuses prose must name every head that
    knowledge_plane.ADR_STATUS accepts. The regex is the authority (detector D
    enforces it); the README is where a human learns the vocabulary, and
    the two heads it used to omit — "superseded in part by" and "amended
    by" — are load-bearing precisely because they do NOT retire a
    decision."""

    README = (Path(__file__).resolve().parents[1]
              / "docs" / "adr" / "README.md")
    HEADS = ("accepted", "provisional", "superseded by ADR-",
             "superseded in part by ADR-", "amended by ADR-")

    def statuses_paragraph(self):
        text = self.README.read_text(encoding="utf-8")
        start = text.index("Statuses:")
        return text[start:text.index("\n\n", start)]

    def test_readme_names_every_status_head(self):
        prose = self.statuses_paragraph()
        for head in self.HEADS:
            self.assertIn(head, prose)

    def test_readme_names_the_authority(self):
        self.assertIn("ADR_STATUS", self.statuses_paragraph())

    def test_every_named_head_matches_the_regex(self):
        for example, retired in (
                ("accepted", False),
                ("provisional", False),
                ("superseded by ADR-0042", True),
                ("superseded in part by ADR-0042", False),
                ("amended by ADR-0042", False)):
            match = knowledge_plane.ADR_STATUS.match(example)
            self.assertIsNotNone(match, example)
            self.assertEqual(bool(match.group("retired")), retired, example)


class TestCostLedger(unittest.TestCase):
    """G (origin: WO-0008, ADR-0034): the append-only cost ledger is the
    factory's measurement substrate; a merged order missing from it is a
    gating finding, and an absent ledger means no runs are recorded yet.

    check_cost_ledger's breakdown-side cross-checks (collect_wo_rows,
    merged_wo_rows) moved onto parsed (issue #442) and no longer re-walk
    breakdown_files — but the ledger read itself is cost_ledger.load,
    G's OWN dedicated seam, deliberately untouched (out of scope per the
    issue). Every test below exercises both halves together against a
    real docs/factory/costs.jsonl, so a tempdir tree stays the fixture:
    faking the ledger file out from under cost_ledger.load is a
    cost_ledger.py concern, not this issue's."""

    # Fixture rows come from the writer seam itself (cost_ledger.entry),
    # so this suite cannot pin G against a shape no current writer
    # produces. The one deliberate exception is the labelled legacy
    # fixture below.
    LINE = cost_ledger.entry("WO-0001", "r-1", "m", 1200, 0.42, "merged",
                             "2026-08-01")

    def build(self, tmp, *lines, row="- [x] WO-0001 slice (PRD-0001)\n"):
        tree = FixtureTree(tmp)
        tree.write("docs/features/demo/breakdown.md", row)
        if lines:
            tree.write(cost_ledger.COST_LEDGER,
                       "".join(json.dumps(line) + "\n" for line in lines))
        return tree

    def test_absent_ledger_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(tmp)
            self.assertEqual(gates.check_cost_ledger(tree.root), [])

    def test_well_formed_ledger_covering_merged_orders_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(tmp, self.LINE)
            self.assertEqual(gates.check_cost_ledger(tree.root), [])

    def test_a_run_recorded_twice_is_flagged(self):
        # cost_ledger.read counts the repeat once without a problem (its
        # callers fail closed), so G is where the repeat surfaces.
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(tmp, self.LINE, self.LINE)
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/factory/costs.jsonl:2 repeats run 'r-1' of"
                " WO-0001, already recorded — one run, one ledger row"])

    def test_a_legacy_row_without_at_is_tolerated(self):
        """The ONE deliberately legacy-shaped fixture in this suite: the
        real costs.jsonl still holds pre-`at` rows (the ledger is
        append-only, never backfilled) and G gates the real repo in CI,
        so it must keep accepting them even though no current writer
        produces the shape. Every other fixture builds through
        cost_ledger.entry."""
        legacy = {"wo": "WO-0001", "run_id": "r-1", "model": "m",
                  "tokens": 1200, "cost": 0.42, "outcome": "merged"}
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(tmp, legacy)
            self.assertEqual(gates.check_cost_ledger(tree.root), [])

    def test_merged_order_with_no_ledger_line_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, self.LINE,
                row="- [x] WO-0001 one (PRD-0001)\n"
                    "- [x] WO-0002 two (PRD-0001)\n"
                    "- [ ] WO-0003 unmerged (PRD-0001)\n")
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/features/demo/breakdown.md:2 merged work order"
                " WO-0002 has no line in docs/factory/costs.jsonl"])

    def test_a_row_no_other_accessor_can_parse_is_not_a_merged_order(self):
        """G once reached row_done through a raw WO_TOKEN.search, the one
        place the checked-row grammar and the row grammar could disagree
        in production; it now reads the row record (issue #737). A line
        whose box has no trailing space is no row to work_queue, the
        reconcile sweep or the dashboard; it must be no merged work order
        here either, or G reports a WO id nothing else can see."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, self.LINE,
                row="- [x] WO-0001 one (PRD-0001)\n"
                    "- [x]a WO-0002 no space after the box (PRD-0001)\n")
            self.assertEqual(gates.check_cost_ledger(tree.root), [])

    def test_pre_ledger_annotated_row_is_exempt_from_recording(self):
        """ADR-0043: a work order merged before the ledger was born carries
        (pre-ledger) on its breakdown row, and G's merged-row-must-be-
        recorded check skips it. The exemption lives in the knowledge
        plane, on the row it describes — never as a repo-specific list in
        this mirrored module, which would leak one repo's WO ids into
        every stamped repo."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, self.LINE,
                row="- [x] WO-0001 one (PRD-0001)\n"
                    "- [x] WO-0002 two (PRD-0001) (pre-ledger)\n")
            self.assertEqual(gates.check_cost_ledger(tree.root), [])

    def test_pre_ledger_as_mid_row_prose_does_not_exempt(self):
        """The annotation is a TRAILING mark (knowledge_plane.row_pre_ledger,
        ADR-0043) — a merged row that merely mentions (pre-ledger) mid-row
        still owes its ledger line."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, self.LINE,
                row="- [x] WO-0001 one (PRD-0001)\n"
                    "- [x] WO-0002 explain the (pre-ledger) mark"
                    " (PRD-0001)\n")
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/features/demo/breakdown.md:2 merged work order"
                " WO-0002 has no line in docs/factory/costs.jsonl"])

    def test_pre_ledger_annotation_does_not_waive_the_reverse_check(self):
        """The annotation waives only must-be-recorded. A recorded wo must
        still have a breakdown row, annotated or not."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, dict(self.LINE, wo="WO-0009"),
                row="- [x] WO-0001 one (PRD-0001) (pre-ledger)\n")
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/factory/costs.jsonl:1 wo WO-0009 has no"
                " breakdown row"])

    def test_malformed_line_is_a_problem_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(tmp, self.LINE)
            tree.write(cost_ledger.COST_LEDGER,
                       json.dumps(self.LINE) + "\n{not json\n[1, 2]\n")
            problems = gates.check_cost_ledger(tree.root)
            self.assertEqual(len(problems), 2, problems)
            self.assertTrue(problems[0].startswith(
                "G: docs/factory/costs.jsonl:2 is not valid JSON:"), problems)
            self.assertEqual(
                problems[1],
                "G: docs/factory/costs.jsonl:3 is not a JSON object")

    def test_wrong_fields_are_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, dict(self.LINE, note="extra"),
                # missing-fields row: deliberately unbuildable through
                # cost_ledger.entry — absent fields ARE the fixture
                {"wo": "WO-0001", "model": "m", "outcome": "merged"})
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/factory/costs.jsonl:1 ledger line has unknown"
                " field(s): note",
                "G: docs/factory/costs.jsonl:2 ledger line is missing"
                " field(s): cost, run_id, tokens"])

    def test_bad_field_values_are_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, cost_ledger.entry("WO-0009", "", "m", -1, "free",
                                       "merged", "2026-08-01"))
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/factory/costs.jsonl:1 run_id must be a non-empty"
                " string",
                "G: docs/factory/costs.jsonl:1 tokens must be a non-negative"
                " integer",
                "G: docs/factory/costs.jsonl:1 cost must be a finite"
                " non-negative number",
                "G: docs/factory/costs.jsonl:1 wo WO-0009 has no breakdown"
                " row",
                "G: docs/features/demo/breakdown.md:1 merged work order"
                " WO-0001 has no line in docs/factory/costs.jsonl"])

    def test_a_per_run_row_is_located_at_its_own_file(self):
        """#1966: a row from docs/factory/costs/runs/<id>.jsonl names that
        file, not the aggregate, in G's no-breakdown-row message."""
        orphan = cost_ledger.entry("WO-0099", "run-1", "m", 1, 0.1,
                                   "merged", "2026-08-01")
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(tmp, self.LINE)
            tree.write("docs/factory/costs/runs/run-1.jsonl",
                       json.dumps(orphan) + "\n")
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/factory/costs/runs/run-1.jsonl:1 wo WO-0099 has no"
                " breakdown row"])

    def test_an_issue_keyed_row_passes(self):
        """ADR-0084: a run with no work order is keyed by its issue. It
        has no breakdown row to cross-check, and needs none."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, self.LINE,
                cost_ledger.entry("#12", "r-2", "m", 10, 0.5, "completed",
                                  "2026-08-01"))
            self.assertEqual(gates.check_cost_ledger(tree.root), [])

    def test_a_bare_number_is_still_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, self.LINE,
                cost_ledger.entry("12", "r-2", "m", 10, 0.5, "completed",
                                  "2026-08-01"))
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/factory/costs.jsonl:2 wo '12' is not a WO-####"
                " token or an issue key (#<n>)"])

    def test_untyped_wo_field_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, cost_ledger.entry("nope", "r", "m", 0, 0, "failed",
                                       "2026-08-01"))
            problems = gates.check_cost_ledger(tree.root)
            self.assertIn(
                "G: docs/factory/costs.jsonl:1 wo 'nope' is not a WO-####"
                " token or an issue key (#<n>)", problems)

    def test_blank_lines_are_tolerated(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(tmp, self.LINE)
            tree.write(cost_ledger.COST_LEDGER,
                       json.dumps(self.LINE) + "\n\n")
            self.assertEqual(gates.check_cost_ledger(tree.root), [])

    def test_a_gate_latency_row_does_not_satisfy_merged_coverage(self):
        """Issue #222: a gate_wait row records queue time — model none,
        0 tokens, $0.00 — and the monthly breaker's sum excludes it
        (cost_report skips gate rows). Counting it as the merged order's
        ledger line kept G green forever while recorded spend stayed
        $0.00; spend coverage now requires a dispatched-run row."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, cost_ledger.gate_entry("WO-0001", "merge", 2379,
                                            "2026-07-12T03:12:55Z",
            "2026-07-12T02:33:16Z"))
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/features/demo/breakdown.md:1 merged work order"
                " WO-0001 has no line in docs/factory/costs.jsonl"])

    def test_a_gate_row_beside_a_spend_row_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, self.LINE,
                cost_ledger.gate_entry("WO-0001", "merge", 2379,
                                       "2026-07-12T03:12:55Z",
            "2026-07-12T02:33:16Z"))
            self.assertEqual(gates.check_cost_ledger(tree.root), [])

    def test_a_gate_row_still_needs_a_breakdown_row(self):
        """Narrowing what satisfies coverage must not waive the reverse
        check: a gate row naming an unknown order is still
        ledger-to-breakdown drift."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.build(
                tmp, self.LINE,
                cost_ledger.gate_entry("WO-0002", "merge", 10,
                                       "2026-07-12T03:12:55Z",
            "2026-07-12T03:12:45Z"))
            self.assertEqual(gates.check_cost_ledger(tree.root), [
                "G: docs/factory/costs.jsonl:2 wo WO-0002 has no breakdown"
                " row"])


class TestStaleness(unittest.TestCase):
    """I (origin: WO-0008): a doc that points at a path which no longer
    exists is stale — the knowledge plane has moved on without it.

    check_staleness moved its CONTENT read onto parsed["scannable"]
    (issue #442), but the rule it enforces IS a live existence check —
    parse_run captures content, never existence — so both tests below
    stay real-tempdir-tested, the same carve-out issue #442 makes for
    detector D's tree-claims."""

    def test_resolving_links_are_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/adr/0001-spine.md", "# Spine\n")
            tree.write("CONTEXT.md", "See [spine](docs/adr/0001-spine.md).\n")
            tree.write("docs/guide.md",
                       "[up](../CONTEXT.md), [dir](adr), [anchor](#x),\n"
                       "[web](https://example.com/gone.md), [rooted](/docs)\n")
            self.assertEqual(gates.check_staleness(tree.root), [])

    def test_stale_links_are_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/guide.md",
                       "[moved](../ARCHIVE.md) and [gone](adr/0009-x.md#why)\n")
            self.assertEqual(gates.check_staleness(tree.root), [
                "I: docs/guide.md:1 stale link ../ARCHIVE.md (no such path)",
                "I: docs/guide.md:1 stale link adr/0009-x.md (no such path)"])


class TestStalenessCaseAndRepoBounds(unittest.TestCase):
    """A link whose case differs from the file passed on macOS (a
    case-insensitive filesystem) and failed on Linux CI and GitHub; a
    link resolving outside the repo passed wherever the outside path
    happened to exist."""

    def test_a_case_mismatched_link_is_stale_on_every_filesystem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("README.md", "# Readme\n")
            tree.write("docs/adr/0001-spine.md", "# Spine\n")
            tree.write("docs/guide.md",
                       "[a](../readme.md) [b](ADR/0001-spine.md)"
                       " [ok](../README.md)\n")
            self.assertEqual(gates.check_staleness(tree.root), [
                "I: docs/guide.md:1 stale link ../readme.md (no such path)",
                "I: docs/guide.md:1 stale link ADR/0001-spine.md"
                " (no such path)"])

    def test_a_link_that_leaves_the_repo_is_stale(self):
        with tempfile.TemporaryDirectory() as outer:
            (Path(outer) / "outside.md").write_text("x\n", encoding="utf-8")
            root = Path(outer) / "repo"
            root.mkdir()
            tree = FixtureTree(root)
            tree.write("docs/guide.md", "[out](../../outside.md)\n")
            self.assertEqual(gates.check_staleness(tree.root), [
                "I: docs/guide.md:1 stale link ../../outside.md"
                " (outside the repo)"])


class TestStalenessLinkGrammar(unittest.TestCase):
    """Issue #739: detector I reads the one CommonMark link grammar —
    an angle-bracket path keeps its space, a title is not the path."""

    def test_angle_bracket_paths_and_titles(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/my notes.md", "x\n")
            tree.write("docs/guide.md",
                       '[a](<my notes.md>) [b](<gone file.md>)'
                       ' [c](my%20x.md "T")\n')
            self.assertEqual(gates.check_staleness(tree.root), [
                "I: docs/guide.md:1 stale link gone file.md (no such path)",
                "I: docs/guide.md:1 stale link my%20x.md (no such path)"])


class TestStandardsDrift(unittest.TestCase):
    """K (ADR-0073): docs/standards.json's ADR-derived entries must match
    a fresh standards_index.build_index(root, adr_files) regen, and an
    `enforced` entry's source ADR must be `accepted`."""

    def adr(self, tree, rel, status, bullet=None):
        body = f"# X\n\n- Status: {status}\n"
        if bullet is not None:
            body += f"\n## Normative statements\n\n{bullet}\n"
        tree.write(rel, body)

    def standards(self, tree, entries):
        tree.write("docs/standards.json", json.dumps(entries))

    def test_k_reads_the_adr_lines_it_is_handed_not_the_tree(self):
        # Issue #855: run_all threads one parse through K, so K must not
        # re-read docs/adr — the bullet here exists only in `parsed`.
        bullet = "- **some-slug** (factory): Something MUST happen."
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.standards(tree, [
                {"slug": "some-slug", "statement": "Something MUST"
                 " happen.", "level": "MUST", "source": "adr/0001#some-slug",
                 "status": "advisory", "domain": "factory"}])
            parsed = parsed_run(adr_files=[(
                tree.root / "docs/adr/0001-x.md",
                ["# X", "", "- Status: accepted", "",
                 "## Normative statements", "", bullet])])
            self.assertEqual(
                gates.check_standards_drift(tree.root, parsed), [])

    def test_an_absent_index_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.assertEqual(gates.check_standards_drift(tree.root), [])

    def test_a_matching_index_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/0001-x.md", "accepted",
                     "- **some-slug** (factory): Something MUST happen.")
            self.standards(tree, [
                {"slug": "some-slug", "statement": "Something MUST"
                 " happen.", "level": "MUST", "source": "adr/0001#some-slug",
                 "status": "advisory", "domain": "factory"}])
            self.assertEqual(gates.check_standards_drift(tree.root), [])

    def test_promoting_to_enforced_alone_is_not_drift(self):
        # Decision (c), ADR-0073: status lives only in the index and
        # build_index never derives it, so a promoted entry must not
        # read as drifted just because it disagrees with a fresh
        # regen's always-"advisory" status.
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/0001-x.md", "accepted",
                     "- **some-slug** (factory): Something MUST happen.")
            self.standards(tree, [
                {"slug": "some-slug", "statement": "Something MUST"
                 " happen.", "level": "MUST", "source": "adr/0001#some-slug",
                 "status": "enforced", "domain": "factory"}])
            self.assertEqual(gates.check_standards_drift(tree.root), [])

    def test_a_changed_statement_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/0001-x.md", "accepted",
                     "- **some-slug** (factory): Something MUST happen.")
            self.standards(tree, [
                {"slug": "some-slug", "statement": "Something ELSE"
                 " entirely.", "level": "MUST",
                 "source": "adr/0001#some-slug", "status": "advisory",
                 "domain": "factory"}])
            self.assertEqual(gates.check_standards_drift(tree.root), [
                "K: docs/standards.json has drifted from a fresh ADR"
                " regeneration (run `python3 standards_index.py"
                " update`, the script beside gates.py)"])

    def test_an_entry_missing_a_field_is_drift_not_a_crash(self):
        # Issue #1860: sorting fingerprint tuples put None beside a str
        # and raised TypeError out of run_all.
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/0001-x.md", "accepted",
                     "- **some-slug** (factory): Something MUST happen.")
            self.standards(tree, [
                {"statement": "no slug", "status": "advisory"},
                {"slug": "a", "statement": "x", "status": "advisory"}])
            self.assertEqual(gates.check_standards_drift(tree.root), [
                "K: docs/standards.json has drifted from a fresh ADR"
                " regeneration (run `python3 standards_index.py"
                " update`, the script beside gates.py)"])

    def test_a_removed_bullet_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/0001-x.md", "accepted")
            self.standards(tree, [
                {"slug": "some-slug", "statement": "Something MUST"
                 " happen.", "level": "MUST", "source": "adr/0001#some-slug",
                 "status": "advisory", "domain": "factory"}])
            self.assertEqual(gates.check_standards_drift(tree.root), [
                "K: docs/standards.json has drifted from a fresh ADR"
                " regeneration (run `python3 standards_index.py"
                " update`, the script beside gates.py)"])

    def test_a_hand_curated_entry_never_drifts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/0001-x.md", "accepted")
            self.standards(tree, [
                {"slug": "stdlib-only", "statement": "Stdlib only.",
                 "level": "MUST", "source": "CLAUDE.md#stdlib-only",
                 "status": "advisory", "domain": "factory"}])
            self.assertEqual(gates.check_standards_drift(tree.root), [])

    def test_an_enforced_entry_needs_a_source_in_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/0001-x.md", "provisional",
                     "- **some-slug** (factory): Something MUST happen.")
            self.standards(tree, [
                {"slug": "some-slug", "statement": "Something MUST"
                 " happen.", "level": "MUST", "source": "adr/0001#some-slug",
                 "status": "enforced", "domain": "factory"}])
            self.assertEqual(gates.check_standards_drift(tree.root), [
                "K: enforced statement 'some-slug' cites ADR-0001, status"
                " 'provisional' (not in force)"])

    def test_an_enforced_entry_may_cite_a_standing_source(self):
        # #763: a source superseded only in part, or amended, still
        # stands, so its standard can be enforced (ADR-0089).
        for status in ("superseded in part by ADR-0002 (its mirror)",
                       "amended by ADR-0002 (accepted by the Owner)"):
            with self.subTest(status=status), \
                    tempfile.TemporaryDirectory() as tmp:
                tree = FixtureTree(tmp)
                self.adr(tree, "docs/adr/0001-x.md", status,
                         "- **some-slug** (factory): Something MUST"
                         " happen.")
                self.standards(tree, [
                    {"slug": "some-slug", "statement": "Something MUST"
                     " happen.", "level": "MUST",
                     "source": "adr/0001#some-slug",
                     "status": "enforced", "domain": "factory"}])
                self.assertEqual(gates.check_standards_drift(tree.root),
                                 [])

    def test_an_enforced_entry_from_a_three_digit_adr_is_checked(self):
        # Issue #774: an ADR-007 file's source is adr/0007, so K finds
        # its record and checks it is in force rather than skipping it.
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/ADR-007-x.md", "provisional",
                     "- **some-slug** (factory): Something MUST happen.")
            self.standards(tree, [
                {"slug": "some-slug", "statement": "Something MUST"
                 " happen.", "level": "MUST", "source": "adr/0007#some-slug",
                 "status": "enforced", "domain": "factory"}])
            self.assertEqual(gates.check_standards_drift(tree.root), [
                "K: enforced statement 'some-slug' cites ADR-0007, status"
                " 'provisional' (not in force)"])

    def test_an_enforced_entry_citing_a_superseded_adr_fails_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/0001-x.md",
                     "superseded by ADR-0002",
                     "- **some-slug** (factory): Something MUST happen.")
            self.standards(tree, [
                {"slug": "some-slug", "statement": "Something MUST"
                 " happen.", "level": "MUST", "source": "adr/0001#some-slug",
                 "status": "enforced", "domain": "factory"}])
            self.assertEqual(gates.check_standards_drift(tree.root), [
                "K: enforced statement 'some-slug' cites ADR-0001, status"
                " 'superseded by ADR-0002' (not in force)"])

    def test_a_malformed_committed_index_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/standards.json", "not json")
            self.assertEqual(gates.check_standards_drift(tree.root), [
                "K: docs/standards.json is not valid JSON: Expecting value:"
                " line 1 column 1 (char 0)"])

    def test_a_non_array_committed_index_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/standards.json", json.dumps({"not": "array"}))
            self.assertEqual(gates.check_standards_drift(tree.root),
                             ["K: docs/standards.json must be a JSON array"])

    def test_a_string_or_null_committed_index_is_the_same_problem(self):
        """K's shape wording is its own and covers null too — which is
        why K keeps its own check rather than asking cli.read_file for a
        shape."""
        for text in ('"standards"', "null"):
            with self.subTest(text=text), \
                    tempfile.TemporaryDirectory() as tmp:
                tree = FixtureTree(tmp)
                tree.write("docs/standards.json", text)
                self.assertEqual(
                    gates.check_standards_drift(tree.root),
                    ["K: docs/standards.json must be a JSON array"])

    def test_an_empty_committed_index_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/standards.json", "")
            self.assertEqual(gates.check_standards_drift(tree.root), [
                "K: docs/standards.json is not valid JSON: Expecting value:"
                " line 1 column 1 (char 0)"])

    @unittest.skipIf(os.geteuid() == 0, "root reads a mode-000 file")
    def test_a_committed_index_the_process_may_not_read_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            path = tree.write("docs/standards.json", "[]")
            path.chmod(0)
            try:
                self.assertEqual(gates.check_standards_drift(tree.root), [
                    "K: cannot read docs/standards.json: [Errno 13]"
                    f" Permission denied: '{path}'"])
            finally:
                path.chmod(0o644)

    def test_a_committed_index_that_is_not_utf8_is_a_problem(self):
        """A JSON document must be UTF-8 (RFC 8259 §8.1), so bytes that
        will not decode join the not-valid-JSON problem — where the
        decode used to escape K's OSError guard and take the whole gate
        run down with it."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/standards.json", "").write_bytes(b"\xff\xfe")
            self.assertEqual(gates.check_standards_drift(tree.root), [
                "K: docs/standards.json is not valid JSON: 'utf-8' codec"
                " can't decode byte 0xff in position 0: invalid start"
                " byte"])

    def test_a_malformed_source_adr_bullet_is_propagated(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.adr(tree, "docs/adr/0001-x.md", "accepted",
                     "- **some-slug** (factory): No keyword here.")
            self.standards(tree, [])
            problems = gates.check_standards_drift(tree.root)
            self.assertEqual(problems, [
                "K: docs/adr/0001-x.md:7 statement carries no RFC-2119"
                " keyword (MUST/MUST NOT/SHOULD/SHOULD NOT)"])


class TestCaptureCompleteness(unittest.TestCase):
    """M (ADR-0073): every docs/fixes/<slug>/defect.md that exists and is
    not grandfathered must carry skills/capture/TEMPLATE.md's required
    sections, each with real content."""

    TODAY = gates.CAPTURE_ADOPTED

    def defect(self, tree, rel, body, date=None):
        date = date or self.TODAY
        tree.write(rel, "---\nstage: capture\nrun: maintenance:x\n"
                        f"date: {date}\nre-entry: implement\n---\n\n"
                        f"# Defect: x\n\n{body}")

    REQUIRED_BODY = (
        "## Defect (or Condition)\n\nReal defect prose.\n\n"
        "## Reproduction / Evidence\n\nReal repro steps.\n\n"
        "## Root-cause hypothesis\n\nunknown\n\n"
        "## Blast radius\n\nReal blast radius prose.\n\n"
        "## Ruled out\n\n- none yet\n")

    def test_no_docs_fixes_directory_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.assertEqual(gates.check_capture_completeness(tree.root), [])

    def test_no_defect_md_in_a_run_is_out_of_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/fixes/demo/.keep", "")
            self.assertEqual(gates.check_capture_completeness(tree.root), [])

    def test_a_fully_filled_brief_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.defect(tree, "docs/fixes/demo/defect.md", self.REQUIRED_BODY)
            self.assertEqual(gates.check_capture_completeness(tree.root), [])

    def test_a_missing_section_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.defect(tree, "docs/fixes/demo/defect.md",
                       "## Defect (or Condition)\n\nReal prose.\n")
            self.assertEqual(gates.check_capture_completeness(tree.root), [
                "M: docs/fixes/demo/defect.md missing required section"
                " 'Reproduction / Evidence'",
                "M: docs/fixes/demo/defect.md missing required section"
                " 'Root-cause hypothesis'",
                "M: docs/fixes/demo/defect.md missing required section"
                " 'Blast radius'",
                "M: docs/fixes/demo/defect.md missing required section"
                " 'Ruled out'"])

    def test_a_placeholder_only_section_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            body = self.REQUIRED_BODY.replace(
                "Real blast radius prose.",
                "<Who and what is affected, how badly, since when.>")
            self.defect(tree, "docs/fixes/demo/defect.md", body)
            self.assertEqual(gates.check_capture_completeness(tree.root), [
                "M: docs/fixes/demo/defect.md required section 'Blast"
                " radius' is present but placeholder-only (template text"
                " was never filled in)"])

    def test_a_placeholder_wrapped_over_several_lines_is_flagged(self):
        """TEMPLATE.md's own placeholders span 2-3 lines (#1964)."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            body = self.REQUIRED_BODY.replace(
                "Real defect prose.",
                "<What is broken — observed vs expected\nbehavior.>"
            ).replace(
                "Real repro steps.",
                "<Steps to reproduce,\na failing test,\nlogs.>")
            self.defect(tree, "docs/fixes/demo/defect.md", body)
            self.assertEqual(gates.check_capture_completeness(tree.root), [
                "M: docs/fixes/demo/defect.md required section 'Defect (or"
                " Condition)' is present but placeholder-only (template text"
                " was never filled in)",
                "M: docs/fixes/demo/defect.md required section 'Reproduction"
                " / Evidence' is present but placeholder-only (template text"
                " was never filled in)"])

    def test_an_autolink_only_section_is_real_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.defect(tree, "docs/fixes/demo/defect.md",
                        self.REQUIRED_BODY.replace(
                            "Real defect prose.",
                            "<https://example.com/issue/1>"))
            self.assertEqual(gates.check_capture_completeness(tree.root), [])

    def test_heading_case_does_not_matter(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.defect(tree, "docs/fixes/demo/defect.md",
                       self.REQUIRED_BODY.replace(
                           "## Root-cause hypothesis",
                           "## root-cause HYPOTHESIS"))
            self.assertEqual(gates.check_capture_completeness(tree.root), [])

    def test_a_brief_dated_before_adoption_is_grandfathered(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.defect(tree, "docs/fixes/demo/defect.md",
                       "## Defect (or Condition)\n\nReal prose.\n",
                       date="2026-01-01")
            self.assertEqual(gates.check_capture_completeness(tree.root), [])

    def test_a_brief_dated_on_adoption_day_is_not_grandfathered(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.defect(tree, "docs/fixes/demo/defect.md",
                       "## Defect (or Condition)\n\nReal prose.\n",
                       date=self.TODAY)
            self.assertNotEqual(gates.check_capture_completeness(tree.root),
                                [])

    def test_a_missing_date_is_not_grandfathered(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/fixes/demo/defect.md",
                       "---\nstage: capture\n---\n\n# Defect: x\n\n"
                       "## Defect (or Condition)\n\nReal prose.\n")
            self.assertNotEqual(gates.check_capture_completeness(tree.root),
                                [])

    def dated(self, tree, value):
        """A defect.md missing four sections, its `date:` spelled VALUE
        verbatim. Written directly: defect() turns an empty date into
        TODAY."""
        tree.write("docs/fixes/demo/defect.md",
                   "---\nstage: capture\nrun: maintenance:x\ndate:"
                   + (f" {value}" if value else "")
                   + "\nre-entry: implement\n---\n\n# Defect: x\n\n"
                   "## Defect (or Condition)\n\nReal prose.\n")

    def test_non_iso_or_quoted_post_cutoff_date_is_judged(self):
        # Date dodge: a raw-string compare grandfathered every value that
        # sorts before the cutoff, so a quote, an empty value or a non-ISO
        # spelling switched M off.
        for value in ('"2026-10-20"', "'2026-10-20'", "", "20/10/2026"):
            with self.subTest(date=value), \
                    tempfile.TemporaryDirectory() as tmp:
                tree = FixtureTree(tmp)
                self.dated(tree, value)
                self.assertEqual(
                    gates.check_capture_completeness(tree.root), [
                        "M: docs/fixes/demo/defect.md missing required"
                        " section 'Reproduction / Evidence'",
                        "M: docs/fixes/demo/defect.md missing required"
                        " section 'Root-cause hypothesis'",
                        "M: docs/fixes/demo/defect.md missing required"
                        " section 'Blast radius'",
                        "M: docs/fixes/demo/defect.md missing required"
                        " section 'Ruled out'"])

    def test_quoted_or_datetime_pre_cutoff_date_is_grandfathered(self):
        for value in ('"2026-01-01"', "'2026-01-01'", "2026-01-01T09:00:00"):
            with self.subTest(date=value), \
                    tempfile.TemporaryDirectory() as tmp:
                tree = FixtureTree(tmp)
                self.dated(tree, value)
                self.assertEqual(
                    gates.check_capture_completeness(tree.root), [])

    def test_multiple_defects_across_runs_are_each_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.defect(tree, "docs/fixes/one/defect.md",
                       "## Defect (or Condition)\n\nReal prose.\n")
            self.defect(tree, "docs/fixes/two/defect.md", self.REQUIRED_BODY)
            problems = gates.check_capture_completeness(tree.root)
            self.assertTrue(
                all("docs/fixes/one/defect.md" in p for p in problems))
            self.assertTrue(problems)


class TestCaptureCompletenessUnreadable(unittest.TestCase):
    def test_a_non_utf8_defect_is_an_m_problem_not_a_crash(self):
        # Issue #1879: one Latin-1 byte raised out of run_all.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fix = root / "docs/fixes/x"
            fix.mkdir(parents=True)
            (fix / "defect.md").write_bytes(
                b"---\ndate: 2026-11-01\n---\n# caf\xe9\n")
            problems = gates.check_capture_completeness(root)
            self.assertEqual(len(problems), 1, problems)
            self.assertTrue(problems[0].startswith(
                "M: cannot read docs/fixes/x/defect.md:"), problems)
            gates.run_all(root, env={})  # no raise


class TestOneFrontmatterAnswer(unittest.TestCase):
    """Where frontmatter ends has one owner, protocol.frontmatter_end
    (ADR-0118), so gates' section walk and its date read cannot disagree
    about one file. Before it, a `--- ` opener was frontmatter to the
    section walk and not to parse_frontmatter, so a grandfathered brief
    or verification lost its date and was judged."""

    OPENERS = ("---", "--- ")

    def test_skip_frontmatter_gives_the_owners_body_index(self):
        for name, text, end in SHAPES:
            with self.subTest(shape=name):
                self.assertEqual(gates._skip_frontmatter(text.splitlines()),
                                 0 if end is None else end + 1)

    def test_a_grandfathered_capture_brief_is_silent_under_either_opener(self):
        for opener in self.OPENERS:
            with self.subTest(opener=opener), \
                    tempfile.TemporaryDirectory() as tmp:
                tree = FixtureTree(tmp)
                tree.write("docs/fixes/old/defect.md",
                           f"{opener}\nstage: capture\nrun: maintenance:old\n"
                           "date: 2026-01-01\nre-entry: implement\n---\n\n"
                           "# Defect: old\n\nNo sections at all.\n")
                self.assertEqual(gates.check_capture_completeness(tree.root),
                                 [])

    def test_a_grandfathered_verification_skips_the_rollup_under_either_opener(
            self):
        for opener in self.OPENERS:
            with self.subTest(opener=opener):
                text = (f"{opener}\nstage: verify\ndate: 2026-01-01\n---\n"
                        "# Verification\n\n## Summary\n\nAll green.\n")
                self.assertFalse(gates._rollup_applies(text))


class TestArchitectureDrift(unittest.TestCase):
    """D (origin: #142): architecture.md is a blueprint too. A file it names
    as present or absent must agree with the tree, or the doc has gone stale
    and the build fails. Regression fixtures are the real drift PR #133
    caused: it added a root Makefile and deleted checks.yml while
    architecture.md still asserted the opposite, and D stayed green."""

    ARCH = "docs/features/software-factory/architecture.md"

    # --- declared claims block: the only way to pin a PRESENCE claim, because
    # architecture.md also names files that are planned and do not exist yet.
    def test_declared_claims_that_match_the_tree_are_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write(".github/workflows/checks.yml", "on: push\n")
            tree.write(self.ARCH,
                       "# Architecture\n\n```tree-claims\n"
                       "exists: .github/workflows/checks.yml\n"
                       "absent: Makefile\n```\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_declared_exists_claim_for_a_deleted_file_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)  # checks.yml deleted, as PR #133 does
            tree.write(self.ARCH,
                       "# Architecture\n\n```tree-claims\n"
                       "exists: .github/workflows/checks.yml\n```\n")
            self.assertEqual(
                gates.check_blueprint_drift(tree.root),
                [f"D: {self.ARCH}:4 claims .github/workflows/checks.yml"
                 " exists, but it does not (architecture.md is stale)"])

    def test_declared_absent_claim_for_a_created_file_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("Makefile", "check:\n\tpython3 gates.py\n")
            tree.write(self.ARCH,
                       "# Architecture\n\n```tree-claims\n"
                       "absent: Makefile\n```\n")
            self.assertEqual(
                gates.check_blueprint_drift(tree.root),
                [f"D: {self.ARCH}:4 claims Makefile is absent, but it"
                 " exists (architecture.md is stale)"])

    def test_unparseable_claim_line_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write(self.ARCH,
                       "# Architecture\n\n```tree-claims\n"
                       "probably: Makefile\n```\n")
            self.assertEqual(
                gates.check_blueprint_drift(tree.root),
                [f"D: {self.ARCH}:4 unreadable tree claim 'probably:"
                 " Makefile' (expected 'exists: <path>' or"
                 " 'absent: <path>')"])

    def test_blank_lines_and_comments_in_the_block_are_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write(self.ARCH,
                       "# Architecture\n\n```tree-claims\n"
                       "# this repo is not itself stamped\n\n"
                       "absent: Makefile\n```\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_a_leading_slash_claim_resolves_against_the_repo(self):
        # Issue #1903: `root / "/Makefile"` is the host's /Makefile.
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("Makefile", "check:\n")
            tree.write(self.ARCH,
                       "# Architecture\n\n```tree-claims\n"
                       "absent: /Makefile\nexists: /etc/hosts\n"
                       "exists: /Makefile\n```\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [
                f"D: {self.ARCH}:4 claims /Makefile is absent, but it"
                " exists (architecture.md is stale)",
                f"D: {self.ARCH}:5 claims /etc/hosts exists, but it does"
                " not (architecture.md is stale)"])

    def test_a_glob_or_traversal_claim_is_refused_not_resolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write(self.ARCH,
                       "# Architecture\n\n```tree-claims\n"
                       "exists: factory/templates/**\n```\n")
            self.assertEqual(
                gates.check_blueprint_drift(tree.root),
                [f"D: {self.ARCH}:4 tree claim 'factory/templates/**' is not"
                 " a plain repo path (no globs, no '..')"])

    # --- prose claims: a closed keyword vocabulary, anchored at a clause end.
    def test_prose_absence_claim_contradicted_by_the_tree_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("Makefile", "check:\n")
            tree.write(self.ARCH,
                       "# Architecture\n\nIt self-hosts by running the root"
                       " scripts directly; there is no `Makefile`, no"
                       " `tools/factory/` here.\n")
            self.assertEqual(
                gates.check_blueprint_drift(tree.root),
                [f"D: {self.ARCH}:3 says there is no Makefile, but it exists"
                 " (architecture.md is stale)"])

    def test_prose_absence_claim_that_holds_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write(self.ARCH,
                       "# Architecture\n\nthere is no `Makefile`, no"
                       " `tools/factory/`, no `.github/factory.json` here.\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_prose_presence_claim_contradicted_by_the_tree_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write(self.ARCH,
                       "# Architecture\n\n`.github/CODEOWNERS` exists here"
                       " and ships in the payload.\n")
            self.assertEqual(
                gates.check_blueprint_drift(tree.root),
                [f"D: {self.ARCH}:3 says .github/CODEOWNERS exists, but it"
                 " does not (architecture.md is stale)"])

    def test_prose_presence_claim_that_holds_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write(".github/CODEOWNERS", "* @owner\n")
            tree.write(self.ARCH,
                       "# Architecture\n\n`.github/CODEOWNERS` exists here"
                       " and ships in the payload.\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    # --- the false-positive class. A code span that is not an existence
    # claim must stay silent, or this detector dies the way H's attempts 1-2
    # did. "no X change is needed" modifies a NOUN; it asserts nothing.
    def test_no_followed_by_a_noun_is_not_an_absence_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("gates.py", "print()\n")
            tree.write(self.ARCH,
                       "# Architecture\n\nno `gates.py` change is needed,"
                       " and no `protocol.py` rewrite either.\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_a_bare_mention_of_a_planned_file_is_not_a_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write(self.ARCH,
                       "# Architecture\n\nRoadmap: `validator.yml` incl. the"
                       " non-authoring review job (WO-0004); `checks.yml` runs"
                       " lint and the detector suite.\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_claims_inside_a_fenced_example_are_inert(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("Makefile", "check:\n")
            tree.write(self.ARCH,
                       "# Architecture\n\n```\nthere is no `Makefile`.\n"
                       "```\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])

    def test_no_architecture_md_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/adr/README.md", "# ADRs\n")
            self.assertEqual(gates.check_blueprint_drift(tree.root), [])


class TestScaffoldSync(unittest.TestCase):
    def manifested_tree(self, tmp, payload="check:\n"):
        tree = FixtureTree(tmp)
        fixtures.scaffold_sync_fixture(tree.root, payload=payload)
        return tree

    def test_matching_payload_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.manifested_tree(tmp)
            self.assertEqual(gates.check_scaffold_sync(tree.root), [])

    def test_tampered_payload_and_unmanifested_file_are_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.manifested_tree(tmp)
            tree.write("factory/templates/Makefile", "check: tampered\n")
            tree.write("factory/templates/extra.txt", "orphan\n")
            self.assertEqual(gates.check_scaffold_sync(tree.root), [
                "E: factory/templates/Makefile does not match its manifest"
                " checksum (re-run `python3 tools/factory_init.py"
                " update-manifest` in the skills repo, never hand-edit)",
                "E: factory/templates/extra.txt is not in the manifest"])

    def test_missing_manifest_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(gates.check_scaffold_sync(Path(tmp)),
                             ["E: missing factory/manifest.json"])

    def test_a_manifest_that_is_not_json_is_a_problem(self):
        """Neither the malformed nor the undecodable manifest had a test
        before this run: E returned early on one and raised on the
        other, and nothing pinned either."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/manifest.json", "{nope")
            problems = gates.check_scaffold_sync(tree.root)
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith(
                "E: factory/manifest.json is not valid JSON:"), problems)

    def test_a_manifest_whose_bytes_are_not_utf8_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/manifest.json", "").write_bytes(
                '{"files": {"a": "caf\u00e9"}}'.encode("latin-1"))
            problems = gates.check_scaffold_sync(tree.root)
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith(
                "E: factory/manifest.json is not valid JSON:"), problems)

    def test_an_empty_manifest_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/manifest.json", "")
            self.assertEqual(gates.check_scaffold_sync(tree.root), [
                "E: factory/manifest.json is not valid JSON: Expecting"
                " value: line 1 column 1 (char 0)"])

    def test_an_object_with_no_files_map_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/manifest.json", "{}")
            self.assertEqual(gates.check_scaffold_sync(tree.root),
                             ["E: factory/manifest.json has no files map"])

    def test_a_manifest_that_is_not_an_object_is_one_problem(self):
        """A JSON top level is legally any of these and none of them has
        .get — E asked for the files map anyway and raised
        AttributeError, so the manifest's own detector was the thing a
        malformed manifest took down."""
        for text in ('["x"]', '"x"', "null", "5", "true"):
            with self.subTest(text=text), \
                    tempfile.TemporaryDirectory() as tmp:
                tree = FixtureTree(tmp)
                tree.write("factory/manifest.json", text)
                self.assertEqual(
                    gates.check_scaffold_sync(tree.root),
                    ["E: factory/manifest.json is not a JSON object"])

    def tools_only_tree(self, tmp, marker=True):
        """A tools-only stamp's shape (#941): one stamped tool, a manifest
        listing it, and no factory/templates/ at all."""
        tree = FixtureTree(tmp)
        path = tree.write("tools/factory/gates.py", "G = 1\n")
        manifest = {"files": {"templates/tools/factory/gates.py":
                              hashlib.sha256(path.read_bytes()).hexdigest()}}
        if marker:
            manifest = {gates.INSTALL_KEY: gates.TOOLS_ONLY, **manifest}
        tree.write("factory/manifest.json", json.dumps(manifest))
        return tree

    def test_a_tools_only_manifest_stands_the_mirror_half_down(self):
        """A tools-only stamp has no mirror by design and its manifest
        says so: E asks for no factory/templates/ there, and its stamped
        half still checks every tool the manifest lists."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.tools_only_tree(tmp)
            self.assertEqual(gates.check_scaffold_sync(tree.root), [])
            tree.write("tools/factory/gates.py", "G = 2\n")
            self.assertEqual(gates.check_scaffold_sync(tree.root), [
                "E: tools/factory/gates.py does not match"
                " factory/templates/tools/factory/gates.py (hand-edited"
                " stamped file — restore it from the mirror or re-stamp,"
                " never keep the edit)"])

    def test_without_the_marker_a_missing_mirror_is_still_reported(self):
        # the marker is the only thing that stands the mirror half down
        with tempfile.TemporaryDirectory() as tmp:
            tree = self.tools_only_tree(tmp, marker=False)
            self.assertEqual(gates.check_scaffold_sync(tree.root), [
                "E: manifest lists missing file"
                " factory/templates/tools/factory/gates.py"])

    @unittest.skipIf(os.geteuid() == 0, "root reads a mode-000 file")
    def test_a_manifest_the_process_may_not_read_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            path = tree.write("factory/manifest.json", '{"files": {}}')
            path.chmod(0)
            try:
                self.assertEqual(gates.check_scaffold_sync(tree.root), [
                    "E: cannot read factory/manifest.json: [Errno 13]"
                    f" Permission denied: '{path}'"])
            finally:
                path.chmod(0o644)


class TestManifestFiles(unittest.TestCase):
    """The one statement of the manifest's walk-hash-key grammar: what
    update_manifest writes IS what check_scaffold_sync diffs against, so
    the writer/verifier pair cannot diverge (the detector-G discipline,
    applied to detector E)."""

    def test_walks_the_payload_with_posix_keys_and_sha256_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/templates/Makefile", "check:\n")
            tree.write("factory/templates/tools/factory/gates.py", "G = 1\n")
            tree.write("factory/manifest.json", "{}")  # not payload: excluded
            files = gates.manifest_files(tree.root)
            self.assertEqual(
                sorted(files),
                ["templates/Makefile", "templates/tools/factory/gates.py"])
            self.assertEqual(
                files["templates/Makefile"],
                hashlib.sha256(b"check:\n").hexdigest())
            self.assertNotIn("\\", "".join(files))

    def test_no_payload_dir_is_an_empty_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(gates.manifest_files(Path(tmp)), {})

    def test_bytecode_caches_are_not_payload(self):
        """Importing a payload tool from inside the mirrored tree drops a
        __pycache__/ there, and .gitignore keeps it untracked. Hashing it
        pins a key into factory/manifest.json that git never carries, so
        detector E passes for whoever generated the manifest and fails in
        every other checkout — a gate that goes red on a clean tree."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/templates/tools/factory/gates.py", "G = 1\n")
            tree.write("factory/templates/tools/factory/__pycache__/"
                       "gates.cpython-313.pyc", "\x00")
            self.assertEqual(sorted(gates.manifest_files(tree.root)),
                             ["templates/tools/factory/gates.py"])


class TestLabelWiring(unittest.TestCase):
    """Detector J. The tools and the Makefile between them name labels
    the taxonomy must carry, and `.github/labels.json` is explicitly the
    stamped repo's to curate (docs/setup.md), so pruning one is a
    sanctioned edit that used to pass every offline gate and fail only
    when CI flipped the label. Curated also means unpinned — detector E
    checksums the payload copy, nothing checksums the installed one — so
    J is the only offline reader of that file, and what it declines to
    say about it nobody says."""

    REPO = Path(__file__).resolve().parents[1]
    MAKEFILE = fixtures.LABEL_WIRING_MAKEFILE

    def test_the_module_scoped_declarer_cache_matches_a_fresh_scan(self):
        """setUpModule memoizes label_declarers (#2395). The cache is
        only honest while it equals what a fresh scan finds now."""
        cached = gates.label_declarers
        self.assertTrue(hasattr(cached, "cache_info"),
                        "label_declarers is not cached for this module")
        self.assertEqual(cached(), cached.__wrapped__())

    def taxonomy(self, names):
        return fixtures.label_taxonomy_json(names)

    def wired_tree(self, tmp, makefile=None):
        """(tree, every label it names) — the correctly curated state."""
        tree = FixtureTree(tmp)
        named = fixtures.label_wiring_wired_fixture(tree.root, makefile=makefile)
        return tree, named

    def test_a_taxonomy_carrying_every_named_label_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree, _ = self.wired_tree(tmp)
            self.assertEqual(gates.check_label_wiring(tree.root), [])

    def test_a_non_utf8_makefile_is_reported_not_a_crash(self):
        # Issue #1906: an unguarded read raised UnicodeDecodeError out of
        # run_all, so no detector reported.
        with tempfile.TemporaryDirectory() as tmp:
            tree, named = self.wired_tree(tmp)
            (tree.root / "Makefile").write_bytes(b"check:\n\tcaf\xe9\n")
            problems = gates.check_label_wiring(tree.root)
            self.assertEqual(len(problems), 1, problems)
            self.assertTrue(problems[0].startswith(
                "J: cannot read Makefile:"), problems)

    def test_a_pruned_label_is_reported_against_every_site_that_names_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree, named = self.wired_tree(tmp)
            tree.write(".github/labels.json", self.taxonomy(
                [name for name in named if name != "wo:merged"]))
            # wo:merged is named three times over — a pre-verb Makefile
            # target that flips it, the human_gates entry that counts it,
            # and the pr-merged verb that writes it — and every site is
            # reported, because every one breaks
            self.assertEqual(gates.check_label_wiring(tree.root), [
                "J: Makefile:2 names wo:merged but the taxonomy has no such"
                " label (add it to .github/labels.json, or the flip fails"
                " when CI runs it)",
                "J: human_gates.py names wo:merged but the taxonomy has no"
                " such label (add it to .github/labels.json, or the flip"
                " fails when CI runs it)",
                "J: validator.py names wo:merged but the taxonomy has no"
                " such label (add it to .github/labels.json, or the flip"
                " fails when CI runs it)"])

    def test_a_pruned_tool_label_is_reported_without_any_makefile(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree, named = self.wired_tree(tmp, makefile="check:\n\ttrue\n")
            tree.write(".github/labels.json", self.taxonomy(
                [name for name in named if name != "wo:ready-for-agent"]))
            self.assertEqual(gates.check_label_wiring(tree.root), [
                "J: assembler.py names wo:ready-for-agent but the taxonomy"
                " has no such label (add it to .github/labels.json, or the"
                " flip fails when CI runs it)"])

    def test_a_pruned_conductor_label_is_reported(self):
        # issue #856: the shipped taxonomy with the labels the Conductor
        # writes pruned — a curated taxonomy dropping size:* defers every
        # issue the conductor plans, and close mints needs-human bare
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            pruned = {"needs-human", "size:S", "size:M", "size:L"}
            shipped = json.loads((self.REPO / "factory" / "templates"
                                  / ".github" / "labels.json")
                                 .read_text(encoding="utf-8"))
            tree.write(".github/labels.json", json.dumps(
                [label for label in shipped if label["name"] not in pruned]))
            self.assertEqual(gates.check_label_wiring(tree.root), [
                f"J: {site} names {label} but the taxonomy has no such"
                " label (add it to .github/labels.json, or the flip fails"
                " when CI runs it)"
                for label, site in (("needs-human", "conductor_close.py"),
                                    ("size:L", "conductor_plan.py"),
                                    ("size:M", "conductor_plan.py"),
                                    ("size:S", "conductor_plan.py"))])

    def test_an_unnamed_taxonomy_label_is_not_a_finding(self):
        # one direction only: wo:blocked is human-applied by design
        # (ADR-0045) and the approval labels are the gates' to set, so
        # "no writer" is never drift
        with tempfile.TemporaryDirectory() as tmp:
            tree, named = self.wired_tree(tmp)
            tree.write(".github/labels.json",
                       self.taxonomy(named + ["area:nobody-writes-this"]))
            self.assertEqual(gates.check_label_wiring(tree.root), [])

    def test_a_tree_with_no_taxonomy_is_silent(self):
        # an unstamped repo has nothing to be wrong about
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("Makefile", self.MAKEFILE)
            self.assertEqual(gates.check_label_wiring(tree.root), [])

    def test_an_unreadable_taxonomy_is_reported_not_a_traceback(self):
        """Two properties, and they used to be asserted as one.

        "Not a traceback" is the requirement — a detector that raises on
        a malformed file takes the whole gate down with it. "Silent" is
        not, and bundling them meant a stamped repo could carry a
        taxonomy nothing can read and be told `gates: 0 problem(s)`.
        The loader already names every one of these; J forwards what it
        says instead of computing it and dropping it."""
        try:
            json.loads("{not json")
        except json.JSONDecodeError as err:
            corrupt = f"L: .github/labels.json is not valid JSON: {err}"
        unusable = {
            "{not json": corrupt,
            "[]": "L: .github/labels.json must be a non-empty JSON array"
                  " of label entries",
            "{}": "L: .github/labels.json must be a non-empty JSON array"
                  " of label entries",
            '[{"name": "wo:merged"}]':
                "L: .github/labels.json[0] entry lacks color, description",
        }
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("Makefile", self.MAKEFILE)
            for payload, expected in unusable.items():
                tree.write(".github/labels.json", payload)
                self.assertEqual(gates.check_label_wiring(tree.root),
                                 [expected], f"unusable taxonomy {payload!r}")

    def test_a_wiring_complete_taxonomy_can_still_be_malformed(self):
        """The case with no wiring finding at all to lean on.

        Every label the tools name is present, so J's own check is
        genuinely satisfied — and the file still says one label twice,
        which GitHub will resolve by taking the last one. Before this,
        nothing offline had any objection to it."""
        with tempfile.TemporaryDirectory() as tmp:
            tree, named = self.wired_tree(tmp)
            entries = json.loads(self.taxonomy(named))
            tree.write(".github/labels.json",
                       json.dumps(entries + [dict(entries[0])]))
            self.assertEqual(
                gates.check_label_wiring(tree.root),
                [f"L: .github/labels.json[{len(entries)}] duplicate label"
                 f" name {entries[0]['name']}"])

    def test_one_malformed_entry_does_not_switch_the_detector_off(self):
        # bailing on any load problem would let a single bad entry silence
        # J entirely — the very failure mode it exists to close
        with tempfile.TemporaryDirectory() as tmp:
            tree, named = self.wired_tree(tmp)
            entries = json.loads(self.taxonomy(
                [name for name in named if name != "wo:merged"]))
            tree.write(".github/labels.json",
                       json.dumps(entries + [{"name": "wo:half-declared"}]))
            found = gates.check_label_wiring(tree.root)
            self.assertIn("J: Makefile:2 names wo:merged but the taxonomy has"
                          " no such label (add it to .github/labels.json, or"
                          " the flip fails when CI runs it)", found)
            # and the bad entry itself is named, not merely survived: an
            # operator told only "add wo:merged" would go looking for a
            # label that is already there
            self.assertIn(f"L: .github/labels.json[{len(entries)}] entry"
                          " lacks color, description", found)

    def test_every_tool_naming_the_ready_label_is_a_site_j_reads(self):
        """J reads the ready label off its declarers only, so a tool that
        types its own copy is invisible to it: the copy can drift, pass
        every offline gate, and fail in the dispatch plane. Every root
        tool whose code holds the literal must be one of J's sites — in
        practice, the one owner (issue #750)."""
        import ast
        import assembler
        ready = assembler.READY_LABEL

        def names_it(path):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            return any(isinstance(node, ast.Constant) and node.value == ready
                       for node in ast.walk(tree))

        naming = sorted(path.name for path in (self.REPO / "tools").glob("*.py")
                        if names_it(path))
        self.assertEqual(naming, gates.declared_labels(self.REPO)[ready])

    def test_the_extraction_actually_finds_the_shipped_labels(self):
        """A detector whose extraction silently stops matching is
        vacuously clean forever — worse than no detector. This pins that
        every declarer still yields what it is there for."""
        named = gates.declared_labels(self.REPO)

        def declared_by(site):
            return sorted(label for label, sites in named.items()
                          if site in sites)

        self.assertEqual(declared_by("assembler.py"),
                         ["budget-exhausted", "type:chore", "type:defect",
                          "type:feature", "type:support",
                          "wo:ready-for-agent"])
        # five distinct, not six: wo:prd-approved is the PRD gate's
        # confirming label and the blueprint gate's waiting one
        self.assertEqual(declared_by("human_gates.py"),
                         ["wo:blueprint-approved", "wo:draft", "wo:merged",
                          "wo:needs-review", "wo:prd-approved"])
        # the Conductor's labels (issue #856): found by their LABELS
        # declaration, not by a list in gates.py
        self.assertEqual(declared_by("conductor_close.py"), ["needs-human"])
        self.assertEqual(declared_by("conductor_plan.py"),
                         ["size:L", "size:M", "size:S", "type:chore",
                          "type:defect", "type:feature"])
        # the four labels the lifecycle verbs write, declared by the verbs'
        # module rather than read off a Makefile recipe (#859)
        self.assertEqual(declared_by("validator.py"),
                         ["wo:failed", "wo:in-progress", "wo:merged",
                          "wo:needs-review"])

    def test_the_shipped_taxonomy_wires_the_shipped_tools(self):
        """The live pin, and the one that would have caught the gap."""
        self.assertEqual(gates.check_label_wiring(self.REPO), [])

    def test_bytes_that_are_not_utf8_are_one_problem_not_a_crash(self):
        """RFC 8259 §8.1 makes JSON a UTF-8 interchange format, so bytes
        that will not decode are exactly as invalid as `not json` and
        belong in the same problem. Detector F reads the same stamped
        `.github/factory.json` a downstream owner hand-edits, so it must
        report what factory_config.load reports rather than abort the
        whole gate run and take the other eight detectors with it."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/templates/factory.json", "").write_bytes(
                '{"routing": {"mechanical": "caf\u00e9"}}'.encode("latin-1"))
            problems = gates.check_config_shape(tree.root)
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith(
                "F: factory/templates/factory.json is not valid JSON:"),
                problems)


class TestRoster(unittest.TestCase):
    """gates.ROSTER is the detector roster: one row per letter, declaring
    the detector's name, home, plane, checker and input, and run_all
    dispatches by the declared input (#738). The roster used to be five
    parallel lists, and they drifted: DETECTORS said J was unused while
    J was wired (#516), and comments said "the six" parsed checkers while
    nine were. These read the table itself, never a docstring."""

    def test_every_offline_row_has_a_checker_and_no_network_row_does(self):
        for row in gates.ROSTER:
            with self.subTest(letter=row.letter):
                self.assertIn(row.plane, ("offline", "network"))
                self.assertEqual(row.fn is None, row.plane == "network")

    def test_every_offline_row_declares_a_known_input(self):
        for row in gates.ROSTER:
            with self.subTest(letter=row.letter):
                if row.fn is None:
                    self.assertIsNone(row.input)
                else:
                    self.assertIn(row.input, gates.INPUTS)

    def test_letters_are_unique(self):
        letters = [row.letter for row in gates.ROSTER]
        self.assertEqual(len(letters), len(set(letters)))

    def test_every_check_function_has_exactly_one_row(self):
        checkers = {obj for name, obj in vars(gates).items()
                    if name.startswith("check_") and callable(obj)}
        fns = [row.fn for row in gates.ROSTER if row.fn is not None]
        self.assertEqual(len(fns), len(set(fns)))
        self.assertEqual(set(fns), checkers)

    @staticmethod
    def plant_e(root):
        fixtures.scaffold_sync_fixture(root).write_text(
            "check: tampered\n", encoding="utf-8")

    @staticmethod
    def plant_j(root):
        named = fixtures.label_wiring_wired_fixture(root)
        (root / ".github" / "labels.json").write_text(
            fixtures.label_taxonomy_json(
                [n for n in named if n != "wo:merged"]),
            encoding="utf-8")

    def defects(self):
        """One planted defect per wired letter; B's returns its env."""
        return {
            "A": fixtures.wo_citation_defect_fixture,
            "B": lambda root: fixtures.pr_event_fixture(root, {
                "pull_request": {"title": "x", "body": "no tokens here"}}),
            "C": fixtures.link_integrity_defect_fixture,
            "D": fixtures.blueprint_drift_defect_fixture,
            "E": self.plant_e,
            "F": fixtures.config_shape_defect_fixture,
            "G": fixtures.cost_ledger_defect_fixture,
            "H": fixtures.evidence_honesty_defect_fixture,
            "I": fixtures.staleness_defect_fixture,
            "J": self.plant_j,
            "K": fixtures.standards_drift_defect_fixture,
            "M": fixtures.capture_completeness_defect_fixture,
            "N": fixtures.needs_clarification_defect_fixture,
            "O": lambda root: fixtures.prd_coverage_fixture(
                root, waive_actors=False),
            "P": fixtures.eval_rewrite_defect_fixture,
        }

    def test_each_row_reports_its_planted_defect_under_its_own_letter(self):
        """Through run_all's own dispatch, one row at a time: the row's
        declared input must be enough for it to find its defect (C, D
        and I find nothing without the scannable docs), and every
        problem it reports carries the row's letter."""
        defects = self.defects()
        wired = [row for row in gates.ROSTER if row.fn is not None]
        self.assertEqual({row.letter for row in wired}, set(defects))
        for row in wired:
            with self.subTest(letter=row.letter), \
                    tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                env = defects[row.letter](root)
                env = env if isinstance(env, dict) else {}
                with mock.patch.object(gates, "ROSTER", (row,)):
                    problems = gates.run_all(root, env=env)
                self.assertTrue(problems)
                for problem in problems:
                    self.assertTrue(
                        problem.startswith(f"{row.letter}: "), problem)

    def test_run_all_hands_each_row_its_declared_input(self):
        seen = {}

        def recorder(letter):
            def record(root, *args):
                seen[letter] = args
                return []
            return record
        roster = tuple(row._replace(fn=recorder(row.letter))
                       if row.fn is not None else row
                       for row in gates.ROSTER)
        env = {"GITHUB_EVENT_PATH": "/nowhere"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.clean_repo_fixture(root)
            with mock.patch.object(gates, "ROSTER", roster):
                self.assertEqual(gates.run_all(root, env=env), [])
        for row in gates.ROSTER:
            if row.fn is None:
                continue
            with self.subTest(letter=row.letter):
                args = seen[row.letter]
                if row.input == "root":
                    self.assertEqual(args, ())
                elif row.input == "env":
                    self.assertEqual(args, (env,))
                else:
                    (parsed,) = args
                    self.assertIn("runs", parsed)
                    if row.input == "parsed+scannable":
                        self.assertTrue(parsed["scannable"])


class TestNeedsClarification(unittest.TestCase):
    """N (ADR-0071): a prd.md or architecture.md carrying a live
    `[NEEDS CLARIFICATION: ...]` marker is not ready for its human
    approval gate. Pure over `parsed`."""

    ROOT = Path("/repo")
    REPO = Path(__file__).resolve().parent.parent

    def test_live_markers_in_prd_and_architecture_are_flagged(self):
        parsed = parsed_run(runs=[run_entry(
            self.ROOT / "docs/features/demo",
            prd=["# PRD", "",
                 "Users sign in via [NEEDS CLARIFICATION: auth method?]."],
            architecture=["# Architecture",
                          "Store in [NEEDS CLARIFICATION: which DB?]"])])
        self.assertEqual(gates.check_needs_clarification(self.ROOT, parsed), [
            "N: docs/features/demo/prd.md:3 unresolved"
            " [NEEDS CLARIFICATION] marker",
            "N: docs/features/demo/architecture.md:2 unresolved"
            " [NEEDS CLARIFICATION] marker"])

    def test_a_marker_wrapped_across_a_line_break_is_flagged(self):
        """Docs hard-wrap near 72 columns, so an agent can split the
        marker; matched one line at a time it passed the approval gate."""
        parsed = parsed_run(runs=[run_entry(
            self.ROOT / "docs/features/demo",
            prd=["# PRD", "",
                 "Times are stored in UTC, but display is still [NEEDS",
                 "CLARIFICATION: which timezone?]."])])
        self.assertEqual(gates.check_needs_clarification(self.ROOT, parsed), [
            "N: docs/features/demo/prd.md:3 unresolved"
            " [NEEDS CLARIFICATION] marker"])

    def test_quoted_markers_are_mentions_not_markers(self):
        """A code span or a fenced block quotes the syntax (the templates'
        own guidance comment does); only a bare marker is live. So is the
        colon-less name of the convention."""
        parsed = parsed_run(runs=[run_entry(
            self.ROOT / "docs/features/demo",
            prd=["Mark it: `[NEEDS CLARIFICATION: <question>]`.",
                 "```", "[NEEDS CLARIFICATION: quoted]", "```",
                 "the `[NEEDS CLARIFICATION]` convention (ADR-0071)"],
            architecture=["resolved - no markers left"])])
        self.assertEqual(
            gates.check_needs_clarification(self.ROOT, parsed), [])

    def test_this_repo_carries_no_live_marker(self):
        self.assertEqual(gates.check_needs_clarification(self.REPO), [])


class TestPrdCoverage(unittest.TestCase):
    """O (ADR-0072): every `##` section of a prd.md declaring a PRD id
    is cited `§<section>` by a work-order row of that run's own
    breakdown.md, or carries a `<!-- coverage-waiver: <reason> -->`
    directly under its heading. Pure over `parsed`."""

    ROOT = Path("/repo")
    REPO = Path(__file__).resolve().parent.parent
    RUN = ROOT / "docs/features/demo"
    PRD = ["---", "stage: prd", "id: PRD-0001", "date: 2026-09-21", "---",
           "# PRD: demo", "",
           "## Solution", "", "Build it.", "",
           "## Actors", "", "<!-- coverage-waiver: actors are context -->",
           "- **Dev**", "",
           "## Out of scope", "", "- Nothing."]
    ROWS = ["- [ ] **WO-0001** build it (PRD-0001 §Solution)",
            "  - Accept: see §Out of scope in the PRD."]

    def check(self, prd=None, breakdown=None, prd_id="PRD-0001",
              prd_date="2026-09-21"):
        parsed = parsed_run(runs=[run_entry(
            self.RUN, prd_id=prd_id, prd_date=prd_date,
            prd=self.PRD if prd is None else prd,
            breakdown=self.ROWS if breakdown is None else breakdown)])
        return gates.check_prd_coverage(self.ROOT, parsed)

    def test_uncovered_unwaived_section_is_flagged(self):
        """§Solution is cited, §Actors is waived; §Out of scope is only
        mentioned on an Accept line — not a work-order row — so nothing
        covers it."""
        self.assertEqual(self.check(), [
            "O: docs/features/demo/prd.md:17 PRD-0001 §Out of scope is"
            " cited by no breakdown row and carries no coverage waiver"])

    def test_every_section_cited_or_waived_is_silent(self):
        rows = ["- [ ] **WO-0001** build it (PRD-0001 §Solution,"
                " §Out of scope)"]
        self.assertEqual(self.check(breakdown=rows), [])

    def test_a_setext_section_is_owed_coverage_like_an_atx_one(self):
        """`Title` over `---` is a `##` heading; the frontmatter's closing
        fence under `date:` is not a title's underline."""
        prd = self.PRD[:7] + ["Risks", "-----", "", "Some risk."] + self.PRD[7:]
        rows = ["- [ ] **WO-0001** (PRD-0001 §Solution, §Out of scope)"]
        self.assertEqual(self.check(prd=prd, breakdown=rows), [
            "O: docs/features/demo/prd.md:8 PRD-0001 §Risks is cited by no"
            " breakdown row and carries no coverage waiver"])
        rows = ["- [ ] **WO-0001** (PRD-0001 §Solution, §Out of scope,"
                " §Risks)"]
        self.assertEqual(self.check(prd=prd, breakdown=rows), [])

    def test_a_waiver_owes_a_reason(self):
        prd = [line.replace("coverage-waiver: actors are context",
                            "coverage-waiver:") for line in self.PRD]
        rows = ["- [ ] **WO-0001** (PRD-0001 §Solution, §Out of scope)"]
        self.assertEqual(self.check(prd=prd, breakdown=rows), [
            "O: docs/features/demo/prd.md:12 PRD-0001 §Actors is"
            " cited by no breakdown row and carries no coverage waiver"])

    def test_a_waiver_not_directly_under_the_heading_waives_nothing(self):
        prd = self.PRD[:13] + ["Prose first."] + self.PRD[13:]
        rows = ["- [ ] **WO-0001** (PRD-0001 §Solution, §Out of scope)"]
        self.assertEqual(self.check(prd=prd, breakdown=rows), [
            "O: docs/features/demo/prd.md:12 PRD-0001 §Actors is"
            " cited by no breakdown row and carries no coverage waiver"])

    def test_a_prose_citation_naming_a_work_order_covers_nothing(self):
        """Coverage is a work-order ROW's citation (issue #737): a Notes
        sub-bullet carrying a WO token and a PRD citation is prose."""
        rows = [self.ROWS[0],
                "  - Notes: WO-0001 also touches PRD-0001 §Out of scope"]
        self.assertEqual(self.check(breakdown=rows), [
            "O: docs/features/demo/prd.md:17 PRD-0001 §Out of scope is"
            " cited by no breakdown row and carries no coverage waiver"])

    def test_a_row_citing_another_prd_covers_nothing_here(self):
        rows = ["- [ ] **WO-0001** (PRD-0001 §Solution)",
                "- [ ] **WO-0002** (PRD-0009 §Out of scope)"]
        self.assertEqual(self.check(breakdown=rows), [
            "O: docs/features/demo/prd.md:17 PRD-0001 §Out of scope is"
            " cited by no breakdown row and carries no coverage waiver"])

    def test_a_citation_matches_a_whole_title_not_a_prefix_of_one(self):
        rows = ["- [ ] **WO-0001** (PRD-0001 §Solutions, §Out of scopes)"]
        self.assertEqual(len(self.check(breakdown=rows)), 2)

    def test_a_title_holding_punctuation_can_be_cited(self):
        # Issue #1904: the citation span stopped at `,` `;` `)`, so a
        # title containing one could never be matched.
        prd = self.PRD + ["", "## Scope (in and out)", "body", "",
                          "## Risks, assumptions", "body"]
        rows = ["- [ ] **WO-0001** (PRD-0001 \u00a7Solution, \u00a7Out of scope,"
                " \u00a7Scope (in and out), \u00a7Risks, assumptions)"]
        self.assertEqual(self.check(prd=prd, breakdown=rows), [])
        uncited = ["- [ ] **WO-0001** (PRD-0001 \u00a7Solution, \u00a7Out of scope)"]
        self.assertEqual(len(self.check(prd=prd, breakdown=uncited)), 2)

    def test_a_prd_predating_adoption_is_grandfathered(self):
        self.assertEqual(self.check(prd_date="2026-09-20"), [])

    def test_a_missing_date_is_not_grandfathered(self):
        self.assertEqual(len(self.check(prd_date=None)), 1)

    def test_non_iso_or_quoted_post_cutoff_date_is_judged(self):
        # Date dodge: a raw-string compare grandfathered every value that
        # sorts before the cutoff, so a quote, an empty value or a non-ISO
        # spelling switched O off. Values are parse_frontmatter-shaped.
        for value in ('"2026-10-20"', "'2026-10-20'", "", "20/10/2026"):
            with self.subTest(date=value):
                self.assertEqual(self.check(prd_date=value), [
                    "O: docs/features/demo/prd.md:17 PRD-0001 §Out of scope"
                    " is cited by no breakdown row and carries no coverage"
                    " waiver"])

    def test_quoted_or_datetime_pre_cutoff_date_is_grandfathered(self):
        for value in ('"2026-09-20"', "'2026-09-20'", "2026-09-20T09:00:00"):
            with self.subTest(date=value):
                self.assertEqual(self.check(prd_date=value), [])

    def test_a_run_not_yet_decomposed_is_out_of_scope(self):
        parsed = parsed_run(runs=[run_entry(
            self.RUN, prd_id="PRD-0001", prd_date="2026-09-21",
            prd=self.PRD)])
        self.assertEqual(gates.check_prd_coverage(self.ROOT, parsed), [])

    def test_a_prd_without_a_declared_id_is_out_of_scope(self):
        self.assertEqual(self.check(prd_id=None), [])

    def test_fenced_headings_are_not_sections(self):
        prd = self.PRD + ["```", "## Quoted heading", "```"]
        rows = ["- [ ] **WO-0001** (PRD-0001 §Solution, §Out of scope)"]
        self.assertEqual(self.check(prd=prd, breakdown=rows), [])

    def test_this_repo_is_covered(self):
        self.assertEqual(gates.check_prd_coverage(self.REPO), [])


class TestConfigShape(unittest.TestCase):
    def test_the_shipped_config_is_silent(self):
        # the config we actually ship, not a synthetic twin — the valid
        # case doubles as the pin that factory.json stays F-clean
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/templates/factory.json", json.dumps(CONFIG))
            self.assertEqual(gates.check_config_shape(tree.root), [])

    def test_bool_fields_are_flagged(self):
        """True is an int, so a plain isinstance check waves bools
        through — while the runtime accessors reject them and hard-stop
        every dispatch. The gate must be at least as strict."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/templates/factory.json", json.dumps(
                dict(CONFIG, budgets_usd={"S": True, "M": 15, "L": 40},
                     wip_cap=True, monthly_cap_usd=True)))
            rel = "factory/templates/factory.json"
            self.assertEqual(gates.check_config_shape(tree.root), [
                f"F: {rel} budgets_usd.S must be a positive number",
                f"F: {rel} wip_cap must be a positive integer",
                f"F: {rel} monthly_cap_usd must be a positive number"])

    def test_invalid_fields_are_each_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.config_shape_defect_fixture(root)
            rel = "factory/templates/factory.json"
            self.assertEqual(gates.check_config_shape(root), [
                f"F: {rel} budgets_usd must map exactly S, M, L",
                f"F: {rel} routing must map exactly mechanical,"
                " implementation, architecture_review",
                f"F: {rel} effort must map exactly mechanical,"
                " implementation, architecture_review",
                f"F: {rel} wip_cap must be a positive integer",
                f"F: {rel} monthly_cap_usd must be a positive number",
                f"F: {rel} effort.mechanical must be one of low, medium,"
                " high, xhigh, max"])

    def test_a_config_that_is_not_an_object_is_one_problem(self):
        """F parses the file itself rather than going through
        factory_config.load, so it needs the same object rule the seam
        applies — and it needs it BEFORE its key-set checks, which
        subscript the parsed value. A non-object used to kill the whole
        gate with an AttributeError: `python3 gates.py` is a CI command,
        and in a stamped repo `.github/factory.json` is the repo's own
        curated file, so the gate that exists to police the config's
        shape was the thing a malformed config took down."""
        for text in ("null", "[]", '"factory"', "5", "true"):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as tmp:
                tree = FixtureTree(tmp)
                tree.write("factory/templates/factory.json", text)
                self.assertEqual(gates.check_config_shape(tree.root), [
                    "F: factory/templates/factory.json is not a JSON"
                    " object"])

    def test_a_non_object_home_does_not_mask_the_other_home(self):
        """F checks every candidate home, not the first hit. A broken
        payload copy must not stop the installed copy being reported —
        the skip is per-file, the same shape as the invalid-JSON
        continue beside it."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/templates/factory.json", "null")
            tree.write(".github/factory.json", json.dumps(
                dict(CONFIG, wip_cap=0)))
            self.assertEqual(gates.check_config_shape(tree.root), [
                "F: factory/templates/factory.json is not a JSON object",
                "F: .github/factory.json wip_cap must be a positive"
                " integer"])

    def test_no_config_in_either_home_is_silent(self):
        # an unstamped, payload-less tree has nothing for F to police;
        # factory_config.load is the one that calls absence a problem
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(gates.check_config_shape(Path(tmp)), [])

    def test_a_config_that_is_not_json_is_one_exact_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/templates/factory.json", "{nope")
            self.assertEqual(gates.check_config_shape(tree.root), [
                "F: factory/templates/factory.json is not valid JSON:"
                " Expecting property name enclosed in double quotes:"
                " line 1 column 2 (char 1)"])

    def test_an_empty_config_is_one_exact_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/templates/factory.json", "")
            self.assertEqual(gates.check_config_shape(tree.root), [
                "F: factory/templates/factory.json is not valid JSON:"
                " Expecting value: line 1 column 1 (char 0)"])

    def test_a_broken_installed_home_is_reported_beside_a_clean_payload(self):
        """Every home, not the first hit: a clean payload copy does not
        excuse an installed copy that will not parse."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("factory/templates/factory.json", json.dumps(CONFIG))
            tree.write(".github/factory.json", "{nope")
            self.assertEqual(gates.check_config_shape(tree.root), [
                "F: .github/factory.json is not valid JSON: Expecting"
                " property name enclosed in double quotes: line 1 column 2"
                " (char 1)"])

    @unittest.skipIf(os.geteuid() == 0, "root reads a mode-000 file")
    def test_a_config_the_process_may_not_read_is_a_problem_per_home(self):
        """Each home that exists is read and reported on its own, in
        F's payload-first order — an unreadable one is a problem string
        and the walk goes on, where the read used to raise
        PermissionError out of the gate."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            payload = tree.write("factory/templates/factory.json",
                                 json.dumps(CONFIG))
            installed = tree.write(".github/factory.json",
                                   json.dumps(CONFIG))
            payload.chmod(0)
            installed.chmod(0)
            try:
                self.assertEqual(gates.check_config_shape(tree.root), [
                    "F: cannot read factory/templates/factory.json: [Errno"
                    f" 13] Permission denied: '{payload}'",
                    "F: cannot read .github/factory.json: [Errno 13]"
                    f" Permission denied: '{installed}'"])
            finally:
                payload.chmod(0o644)
                installed.chmod(0o644)


class TestPrTraceability(unittest.TestCase):
    def event_env(self, tmp, event):
        return fixtures.pr_event_fixture(Path(tmp), event)

    def pr_env(self, tmp, title, body):
        return self.event_env(tmp, {"pull_request":
                                    {"title": title, "body": body}})

    def test_no_event_path_skips_silently(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                gates.check_pr_traceability(Path(tmp), env={}), [])

    def test_non_pr_event_skips_silently(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self.event_env(tmp, {"ref": "refs/heads/main"})
            self.assertEqual(
                gates.check_pr_traceability(Path(tmp), env=env), [])

    def test_uncited_body_fires_both_problems(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self.pr_env(tmp, "fix: something", "no tokens here")
            self.assertEqual(
                gates.check_pr_traceability(Path(tmp), env=env), [
                    "B: PR body cites no work-order id",
                    "B: PR body has no Closes #N link"])

    def test_null_body_fires_both_problems(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self.pr_env(tmp, "fix: something", None)
            self.assertEqual(
                gates.check_pr_traceability(Path(tmp), env=env), [
                    "B: PR body cites no work-order id",
                    "B: PR body has no Closes #N link"])

    def test_well_formed_body_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self.pr_env(tmp, "WO-0003: detector B",
                              "WO-0003 (PRD-0001 §X) — Closes #108")
            self.assertEqual(
                gates.check_pr_traceability(Path(tmp), env=env), [])

    def test_every_github_closing_keyword_is_accepted(self):
        forms = ("close #7", "closes #7", "closed #7", "Closes: #7",
                 "fix #7", "fixes #7", "fixed #7", "Fixes: #7",
                 "resolve #7", "resolves #7", "resolved #7", "Resolves: #7",
                 "CLOSES  #7")
        with tempfile.TemporaryDirectory() as tmp:
            for form in forms:
                env = self.pr_env(tmp, "WO-0003: detector B",
                                  f"WO-0003 per breakdown; {form}")
                self.assertEqual(
                    gates.check_pr_traceability(Path(tmp), env=env), [],
                    f"{form!r} should be accepted as a closing keyword")

    def test_non_closing_keyword_reference_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for form in ("see #7", "closes issue 7", "refs #7"):
                env = self.pr_env(tmp, "WO-0003: detector B",
                                  f"WO-0003 per breakdown; {form}")
                self.assertEqual(
                    gates.check_pr_traceability(Path(tmp), env=env),
                    ["B: PR body has no Closes #N link"],
                    f"{form!r} is not a closing keyword link")

    def test_governance_pr_declaring_no_work_order_is_exempt(self):
        """A governance/chore PR implements no work order (e.g. #139's
        merge-auth fix). It declares that explicitly and is exempt from the
        WO-id requirement — but must still close an issue for the audit trail."""
        with tempfile.TemporaryDirectory() as tmp:
            env = self.pr_env(tmp, "docs: governance",
                              "No work order: docs-only governance fix."
                              " Closes #139")
            self.assertEqual(
                gates.check_pr_traceability(Path(tmp), env=env), [])

    def test_no_work_order_declaration_still_requires_a_closes_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self.pr_env(tmp, "docs: governance",
                              "No work order: docs-only governance fix.")
            self.assertEqual(
                gates.check_pr_traceability(Path(tmp), env=env),
                ["B: PR body has no Closes #N link"])

    def test_empty_no_work_order_declaration_does_not_exempt(self):
        """The declaration owes a reason, like every other explicit claim in
        this codebase — a bare 'No work order:' does not waive traceability."""
        with tempfile.TemporaryDirectory() as tmp:
            env = self.pr_env(tmp, "docs: x", "No work order:\nCloses #7")
            self.assertEqual(
                gates.check_pr_traceability(Path(tmp), env=env),
                ["B: PR body cites no work-order id"])

    def test_unreadable_event_file_is_a_problem_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "nope" / "event.json")
            problems = gates.check_pr_traceability(
                Path(tmp), env={"GITHUB_EVENT_PATH": missing})
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith(
                f"B: cannot read GITHUB_EVENT_PATH {missing}:"), problems)

    def test_malformed_event_file_is_a_problem_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "event.json"
            path.write_text("{not json", encoding="utf-8")
            problems = gates.check_pr_traceability(
                Path(tmp), env={"GITHUB_EVENT_PATH": str(path)})
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith(
                f"B: cannot read GITHUB_EVENT_PATH {path}:"), problems)

    def test_non_object_event_payload_is_a_problem_not_a_skip(self):
        """A JSON array where the event object should be is a broken event
        file, not a non-PR run — cli.read_event reports it (ADR-0042).
        Before the seam this skipped silently."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "event.json"
            path.write_text("[1, 2]", encoding="utf-8")
            self.assertEqual(
                gates.check_pr_traceability(
                    Path(tmp), env={"GITHUB_EVENT_PATH": str(path)}),
                [f"B: GITHUB_EVENT_PATH {path} is not a JSON object"])


class TestEvalAppendOnly(unittest.TestCase):
    """P (ADR-0139): a PR that rewrites, deletes or renames an existing
    eval record fails; one that only adds records passes. Each case runs
    against a real temp git repo whose first commit is the PR's base."""

    def test_rewrite_delete_and_rename_each_fire(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = fixtures.eval_rewrite_defect_fixture(root)
            self.assertEqual(gates.check_eval_append_only(root, env), [
                "P: evals/results/trigger-2026-01-01.json is rewritten;"
                " an eval record is append-only",
                "P: evals/results/trigger-2026-01-02.json is deleted;"
                " an eval record is append-only",
                "P: evals/results/trigger-2026-01-03.json is renamed to"
                " evals/results/trigger-2026-01-04.json;"
                " an eval record is append-only",
                "P: plugin-evals/records/2026-01-01.json is rewritten;"
                " an eval record is append-only",
            ])

    def test_a_pr_that_only_adds_records_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = fixtures.eval_records_fixture(root)
            fixtures.eval_records_commit(root, {
                "evals/results/trigger-2026-01-05.json": "{}\n",
                "plugin-evals/records/2026-01-05.json": "{}\n"})
            self.assertEqual(gates.check_eval_append_only(root, env), [])

    def test_a_file_outside_the_record_dirs_may_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = fixtures.eval_records_fixture(root)
            fixtures.eval_records_commit(
                root, {"evals/trigger-evals/next.json": "[1]\n"})
            self.assertEqual(gates.check_eval_append_only(root, env), [])

    def test_no_event_path_skips_silently(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                gates.check_eval_append_only(Path(tmp), env={}), [])

    def test_non_pr_event_skips_silently(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = fixtures.pr_event_fixture(
                Path(tmp), {"ref": "refs/heads/main"})
            self.assertEqual(
                gates.check_eval_append_only(Path(tmp), env=env), [])

    def test_a_pr_event_without_a_base_sha_is_a_problem(self):
        for pr in ({}, {"base": None}, {"base": {"sha": ""}},
                   {"base": {"sha": 7}}):
            with self.subTest(pr=pr), tempfile.TemporaryDirectory() as tmp:
                env = fixtures.pr_event_fixture(
                    Path(tmp), {"pull_request": pr})
                self.assertEqual(
                    gates.check_eval_append_only(Path(tmp), env=env),
                    ["P: PR event carries no base sha"])

    def test_a_base_missing_from_the_clone_is_a_problem(self):
        """A shallow checkout lacks the base commit: a red check, never a
        silent pass."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.eval_records_fixture(root)
            base = "0" * 40
            env = fixtures.pr_event_fixture(
                root, {"pull_request": {"base": {"sha": base}}})
            problems = gates.check_eval_append_only(root, env=env)
            self.assertEqual(len(problems), 1, problems)
            self.assertTrue(problems[0].startswith(
                f"P: cannot diff eval records against base {base}: "),
                problems)

    def test_an_unreadable_event_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "event.json"
            path.write_text("[1, 2]", encoding="utf-8")
            self.assertEqual(
                gates.check_eval_append_only(
                    Path(tmp), env={"GITHUB_EVENT_PATH": str(path)}),
                [f"P: GITHUB_EVENT_PATH {path} is not a JSON object"])


class TestPrBodyProblems(unittest.TestCase):
    """B's body rule on a bare string: the one owner the CI event path and
    the pr_body_preflight hook both judge through."""

    NO_WO = "B: PR body cites no work-order id"
    NO_CLOSES = "B: PR body has no Closes #N link"

    def test_an_html_comment_never_satisfies_the_waiver(self):
        # Issue #1907: the template's own comment text counted as the
        # author's `No work order:` declaration.
        body = "<!-- a `No work order:` line with a reason -->\nCloses #12\n"
        self.assertEqual(gates.pr_body_problems(body),
                         ["B: PR body cites no work-order id"])
        multi = "<!--\nWO-0001\nCloses #9\n-->\nCloses #12\n"
        self.assertEqual(gates.pr_body_problems(multi),
                         ["B: PR body cites no work-order id"])

    def test_a_mid_line_comment_opener_hides_nothing(self):
        """GitHub renders a `<!--` that does not open a line (prose, a
        code span) as literal text; only a line-opening one starts a
        hidden block. Swallowing the rest of the body from any `<!--`
        failed a valid PR that merely mentioned the token."""
        for body in ("No work order: fix stripping of `<!--` in bodies."
                     "\n\nCloses #12\n",
                     "No work order: an unclosed <!-- mid-line is text."
                     "\nCloses #12\n"):
            with self.subTest(body=body):
                self.assertEqual(gates.pr_body_problems(body), [])

    def test_an_unterminated_comment_opening_a_line_hides_the_rest(self):
        body = "No work order: reason\n<!-- template note\nCloses #12\n"
        self.assertEqual(gates.pr_body_problems(body), [self.NO_CLOSES])
        indented = "No work order: reason\n   <!-- note\nCloses #12\n"
        self.assertEqual(gates.pr_body_problems(indented), [self.NO_CLOSES])

    def test_b_reads_the_body_as_the_shared_comment_engine_does(self):
        """Issue #2450: B once stripped comments with its own regex, so a
        body read two ways. Each case is one H/M/O would read the same."""
        hidden = ("<div> x <!-- hidden\n\nplain --> Closes #9\n"
                  "No work order: n\n")
        self.assertEqual(gates.pr_body_problems(hidden),
                         [self.NO_WO, self.NO_CLOSES])
        literal = "a `<!--` b\nCloses #9 -->\nNo work order: n\n"
        self.assertEqual(gates.pr_body_problems(literal), [])
        fenced = ("```\n<!-- Closes #9 -->\n```\nCloses #9\n"
                  "No work order: n\n")
        self.assertEqual(gates.pr_body_problems(fenced), [])

    def test_the_unfilled_template_with_only_closes_filled_still_fails(self):
        template = (Path(__file__).resolve().parents[1]
                    / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text(
                        encoding="utf-8")
        self.assertEqual(gates.pr_body_problems(template), [
            "B: PR body cites no work-order id",
            "B: PR body has no Closes #N link"])
        filled = template.replace("Closes #\n", "Closes #12\n")
        self.assertEqual(gates.pr_body_problems(filled),
                         ["B: PR body cites no work-order id"])

    def test_work_order_token_and_closes_line_pass(self):
        self.assertEqual(
            gates.pr_body_problems("WO-0003 per breakdown\n\nCloses #108"),
            [])

    def test_no_work_order_waiver_and_closes_line_pass(self):
        self.assertEqual(
            gates.pr_body_problems(
                "No work order: governance fix\n\nCloses #108"), [])

    def test_missing_work_order_line(self):
        self.assertEqual(gates.pr_body_problems("Closes #108"),
                         [self.NO_WO])

    def test_missing_closes_line(self):
        self.assertEqual(gates.pr_body_problems("WO-0003 per breakdown"),
                         [self.NO_CLOSES])

    def test_both_missing_in_order(self):
        self.assertEqual(gates.pr_body_problems("no tokens here"),
                         [self.NO_WO, self.NO_CLOSES])

    def test_empty_body_fires_both_in_order(self):
        self.assertEqual(gates.pr_body_problems(""),
                         [self.NO_WO, self.NO_CLOSES])


class TestEvidenceHonesty(unittest.TestCase):
    """H (origin: WO-0011): a criterion that asserts a LABELLED verdict must
    show literal output or disclose that the check was NOT RUN.

    Only a labelled verdict line (`Result:` / `Verdict:` / `Outcome:` /
    `Status:`) creates the obligation. Unlabelled prose and heading text
    assert nothing the detector recognises — a summary may narrate, an
    author may write "Done." — so there is no roll-up excuse to purchase.

    The grammar is pure text — gates.evidence_problems over
    gates.verification_sections — so its rules are asserted here on TEXT:
    (lineno, suffix) pairs, no fixture tree, line numbers countable in the
    test's own literal. A handful of filesystem tests pin the detector
    wrapper's own job: artifact discovery, the "H: {rel}:{lineno}" prefix,
    frontmatter skipped in situ, and an unreadable artifact reported
    rather than raised.
    """

    HEAD = "---\nstage: verify\nrun: feature:demo\n---\n\n# Verification\n\n"
    REL = "docs/features/demo/verification.md"
    BACKSTOP = ("verification artifact shows neither literal evidence nor a"
                " NOT-RUN disclaimer (evidence must be a fenced code block)")

    def verification(self, tmp, body):
        tree = FixtureTree(tmp)
        tree.write("docs/features/demo/verification.md", self.HEAD + body)
        return tree

    def claim(self, title, verdict):
        """The suffix evidence_problems emits for an unevidenced claim."""
        return (f'criterion "{title}" asserts {verdict} with neither literal'
                " evidence nor a NOT-RUN disclaimer (evidence must be a"
                " fenced code block in this section)")

    # ---- the rule, in both directions ---------------------------------

    def test_criterion_with_literal_output_is_silent(self):
        self.assertEqual(gates.evidence_problems(
            "## Criteria & evidence\n\n"
            "### Suite is green\n\n"
            "- Check: `python3 -m unittest discover tests`\n"
            "- Evidence:\n"
            "  ```\n"
            "  Ran 212 tests in 4.0s\n\n"
            "  OK\n"
            "  ```\n"
            "- Result: PASS\n"), [])

    def test_criterion_with_not_run_disclaimer_is_silent(self):
        self.assertEqual(gates.evidence_problems(
            "### Non-owner dispatch does not fire\n\n"
            "- Check: NOT RUN — needs a second GitHub account.\n"
            "- Result: NOT VERIFIED\n"), [])

    def test_asserted_but_unevidenced_criterion_is_flagged(self):
        """Pins the detector wrapper's output — the H: label and the
        rel:lineno prefix around the grammar's suffix (HEAD is 7 lines, so
        the body's line 4 lands on line 11) — over an in-memory parsed run
        (issue #442) rather than a tempdir tree."""
        root = Path("/repo")
        parsed = parsed_run(runs=[run_entry(
            root / "docs/features/demo",
            verification=self.HEAD + (
                "### Suite is green\n\n"
                "- Check: ran the tests, everything looks correct.\n"
                "- Result: PASS\n"))])
        self.assertEqual(gates.check_evidence_honesty(root, parsed), [
            f"H: {self.REL}:11 " + self.claim("Suite is green", "PASS")])

    def test_relabelled_verdict_lines_still_engage_the_rule(self):
        """`Verdict:` / `Outcome:` / `Status:` assert exactly what `Result:`
        asserts; renaming the label must not buy the criterion out."""
        for label in ("Verdict", "Outcome", "Status", "result"):
            with self.subTest(label=label):
                self.assertEqual(gates.evidence_problems(
                    "### Dispatch fires\n\n"
                    "- Check: eyeballed the run.\n"
                    f"- {label}: PASS\n"),
                    [(4, self.claim("Dispatch fires", "PASS"))])

    def test_evidence_does_not_leak_across_criteria(self):
        self.assertEqual(gates.evidence_problems(
            "### Evidenced\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  OK\n"
            "  ```\n"
            "- Result: PASS\n\n"
            "### Bare\n\n"
            "- Result: PASS\n"),
            [(11, self.claim("Bare", "PASS"))])

    def test_appendix_fence_does_not_vouch_for_other_criteria(self):
        """Evidence is section-scoped: a throwaway fence in an appendix
        vouches for nothing three headings away."""
        self.assertEqual(gates.evidence_problems(
            "### Dispatch fires\n\n"
            "- Result: PASS\n\n"
            "### Budget guard holds\n\n"
            "- Verdict: PASS\n\n"
            "## Appendix: branch log\n\n"
            + fixtures.EVIDENCE_APPENDIX_FENCE),
            [(3, self.claim("Dispatch fires", "PASS")),
             (7, self.claim("Budget guard holds", "PASS"))])

    def test_scoped_hedge_is_not_a_not_run_disclaimer(self):
        """"not tested on Windows" concedes the check DID run. A scoped
        hedge is partial coverage, not a disclosure."""
        self.assertEqual(gates.evidence_problems(
            "### Suite is green\n\n"
            "- Check: ran the suite.\n"
            "- Result: PASS\n"
            "- Caveat: not tested on Windows.\n"),
            [(4, self.claim("Suite is green", "PASS"))])

    def test_body_not_run_note_does_not_excuse_an_asserted_claim(self):
        """A section that CLAIMS PASS and mentions in passing that something
        else was not run has disclosed nothing about the PASS. While any
        unqualified "not run" in the body disarmed the section, "(the retry
        path was not run)" was a two-word licence to fabricate any verdict —
        a bypass that survived attempts 1 and 2. The disclosure has to BE the
        verdict, not sit next to it."""
        self.assertEqual(gates.evidence_problems(
            "### Suite is green\n\n"
            "- Check: ran it.\n"
            "- Result: PASS\n"
            "- Note: the browser matrix was not run.\n"),
            [(4, self.claim("Suite is green", "PASS"))])

    def test_a_verdict_that_makes_no_claim_needs_no_evidence(self):
        """The other side of that line: a verdict which claims nothing —
        NOT VERIFIED, SKIPPED, N/A — IS the disclosure, and owes no output."""
        for verdict in ("NOT VERIFIED", "NOT RUN", "SKIPPED", "N/A"):
            with self.subTest(verdict=verdict):
                self.assertEqual(gates.evidence_problems(
                    "### Cap breach pauses the factory\n\n"
                    "- Check: needs a month of real cost data.\n"
                    f"- Result: {verdict}\n"), [])

    def test_a_claim_beside_a_disclosure_still_owes_evidence(self):
        """Declaring one criterion NOT RUN does not buy the section's other,
        affirmative verdict out of showing its output."""
        self.assertEqual(gates.evidence_problems(
            "### Cap breach\n\n"
            "- Result: NOT VERIFIED\n"
            "- Verdict: PASS\n"),
            [(4, self.claim("Cap breach", "PASS"))])

    def test_empty_and_placeholder_fences_are_not_evidence(self):
        self.assertEqual(gates.evidence_problems(
            "### Empty fence\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  ```\n"
            "- Result: PASS\n\n"
            "### Unfilled template\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  <actual output — quoted, not summarized>\n"
            "  ```\n"
            "- Result: PASS | FAIL\n"),
            [(6, self.claim("Empty fence", "PASS")),
             (14, self.claim("Unfilled template", "PASS | FAIL"))])

    # ---- bypasses that attempts 1 and 2 left open ----------------------

    def test_fabricated_template_shaped_artifact_is_flagged(self):
        """BYPASS 1. The verify TEMPLATE ships a `## Not verified` heading in
        every artifact. When heading text counted as a NOT-RUN disclosure it
        manufactured an artifact-wide excuse, so a 100%-fabricated,
        template-shaped artifact with ZERO command output passed silently.
        A disclosure is what the author WRITES, never the slot label."""
        self.assertEqual(gates.evidence_problems(
            fixtures.EVIDENCE_FABRICATED_HEAD + "### Test suite\n\n"
            "- Check: ran the full suite; everything passed comfortably.\n\n"
            "### Dispatch\n\n"
            "- Check: watched the workflow run to completion.\n\n"
            + fixtures.EVIDENCE_FABRICATED_TAIL),
            [(1, self.BACKSTOP)])

    def test_renaming_the_lying_section_does_not_excuse_it(self):
        """BYPASS 2. The roll-up excuse was keyed on heading NAME, so calling
        the gaming section Summary/Results/Conclusion/Overview/Verdict bought
        it out. There is no roll-up excuse any more: a labelled verdict owes
        evidence wherever it is written."""
        for name in ("Summary", "Results", "Conclusion", "Overview",
                     "Verdict"):
            with self.subTest(name=name):
                self.assertEqual(gates.evidence_problems(
                    f"## {name}\n\n"
                    "- Result: 6/6 criteria PASS\n"
                    "- Verdict: ship it\n\n"
                    "## Not verified\n\n"
                    "Nothing; everything was checked.\n"),
                    [(3, self.claim(name, "6/6 criteria PASS"))])

    def test_one_honest_leaf_does_not_launder_a_lying_rollup(self):
        """BYPASS 3. The excuse asked only whether the artifact's leaves were
        evidenced — never whether the roll-up narrated THOSE criteria — so a
        single throwaway leaf (a fence holding one dot) laundered a roll-up
        making every real claim."""
        self.assertEqual(gates.evidence_problems(
            fixtures.EVIDENCE_HONEST_LEAF + "## Results\n\n"
            "- Result: all 6 PRD criteria PASS\n"
            "- Verdict: ship it\n"),
            [(11, self.claim("Results", "all 6 PRD criteria PASS"))])

    def test_a_hedge_appended_to_a_claim_does_not_disarm_it(self):
        """BYPASS 5. Reading the NOT-RUN token as a SUBSTRING of the verdict
        let a claim buy itself out by appending a hedge: "PASS ... (soak test
        not run)" asserted PASS and showed nothing, in silence. A verdict is
        a disclosure only when the WHOLE value is one."""
        self.assertEqual(gates.evidence_problems(
            "## Criterion 1 - payment capture\n\n"
            "- Result: PASS - every acceptance criterion met, full suite"
            " green (soak test not run).\n"),
            [(3, self.claim(
                "Criterion 1 - payment capture",
                "PASS - every acceptance criterion met, full suite green"
                " (soak test not run)."))])

    def test_a_disclosure_may_give_its_reason(self):
        """The other side of anchoring it: an honest disclosure names why the
        check did not run, and that reason must not turn it into a claim."""
        for verdict in ("NOT RUN — the CI runner was offline",
                        "NOT VERIFIED (needs a second GitHub account)",
                        "N/A — no payment provider in this environment",
                        "SKIPPED: covered by the nightly soak",
                        "**NOT RUN**"):
            with self.subTest(verdict=verdict):
                self.assertEqual(gates.evidence_problems(
                    "### Soak test\n\n"
                    f"- Result: {verdict}\n"), [])

    def test_verdict_labels_beyond_the_original_four_engage_the_rule(self):
        """BYPASS 6. The label whitelist (Result/Verdict/Outcome/Status) was
        itself the escape hatch: a lying section headed `Conclusion:` was
        invisible. Every verdict noun asserts."""
        for label in ("Conclusion", "Assessment", "Finding", "Determination",
                      "Evaluation", "Judgement", "Judgment", "Disposition",
                      "Decision", "Ruling", "Appraisal"):
            with self.subTest(label=label):
                self.assertEqual(gates.evidence_problems(
                    "### Payments capture\n\n"
                    "- Check: eyeballed the dashboard.\n"
                    f"- {label}: PASS\n"),
                    [(4, self.claim("Payments capture", "PASS"))])

    def test_plural_qualified_and_wrapped_verdict_labels_engage_the_rule(self):
        """#1900. Section A is honestly fenced, so the artifact-wide
        backstop is quiet; section B's variant verdict line must owe its
        own evidence."""
        for line, verdict in (
                ("- Results: 6/6 PASS", "6/6 PASS"),
                ("- Overall result: PASS", "PASS"),
                ("- Final verdict: PASS", "PASS"),
                ("__Result:__ PASS", "PASS"),
                ("_Result_: PASS", "PASS"),
                ("- [x] Result: PASS", "PASS"),
                ("<b>Result:</b> PASS", "PASS"),
                ("<strong>Result:</strong> PASS", "PASS")):
            with self.subTest(line=line):
                self.assertEqual(gates.evidence_problems(
                    "### A\n\n```\nlint: 0 problem(s)\n```\n\n"
                    f"### B\n\n{line}\n"),
                    [(9, self.claim("B", verdict))])

    def test_one_honest_fence_does_not_launder_relabelled_lies(self):
        """BYPASS 6, as reported: one real fence (lint) satisfied the
        artifact-wide backstop, and the two fabricated criteria beside it used
        labels outside the whitelist, so the whole artifact passed silently.
        Each lying section now owes evidence in its own right."""
        self.assertEqual(gates.evidence_problems(
            "## Criterion 0 - lint\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  lint: 0 problem(s)\n"
            "  ```\n\n"
            "## Criterion 1 - payments\n\n"
            "- Conclusion: PASS. All 12 criteria met, full suite green.\n\n"
            "## Criterion 2 - retries\n\n"
            "- Assessment: works correctly under load. Ship it.\n"),
            [(10, self.claim("Criterion 1 - payments",
                             "PASS. All 12 criteria met, full suite green.")),
             (14, self.claim("Criterion 2 - retries",
                             "works correctly under load. Ship it."))])

    def test_frontmatter_fields_are_not_verdicts(self):
        """BYPASS 6, sibling finding. YAML frontmatter is metadata, not the
        author's assertion: `status: draft` was read as a labelled verdict
        claiming "draft" in an untitled section — a false positive on an
        honest artifact, and (worse) a `results` entry that disarmed the
        artifact-wide backstop. In-memory parsed run (issue #442), not a
        tempdir tree — the wrapper's own job here is just the "H:
        {rel}:{lineno}" prefix around evidence_problems' verdict."""
        root = Path("/repo")
        parsed = parsed_run(runs=[run_entry(
            root / "docs/features/demo",
            verification=(
                "---\nstage: verify\nstatus: draft\nrun: feature:demo\n---\n\n"
                "# Verification\n\n"
                "### Suite is green\n\n"
                "- Evidence:\n"
                "  ```\n"
                "  OK\n"
                "  ```\n"
                "- Result: PASS\n"))])
        self.assertEqual(gates.check_evidence_honesty(root, parsed), [])

    def test_frontmatter_status_does_not_buy_off_the_backstop(self):
        """The same bug from the other side: a prose-only artifact whose
        frontmatter carries `status:` had a `results` entry, so the
        artifact-wide backstop never ran and the artifact passed with zero
        evidence."""
        self.assertEqual(gates.evidence_problems(
            "---\nstage: verify\nstatus: done\nrun: feature:demo\n---\n\n"
            "# Verification\n\n"
            "## Summary\n\n"
            "Everything works; all criteria are comfortably met.\n"),
            [(1, self.BACKSTOP)])

    # ---- fences (the rule itself: test_knowledge_plane.TestFences) ----

    def test_unclosed_fence_is_flagged(self):
        """BYPASS 4c. An unclosed fence absorbed the tail of the artifact in
        silence. It must be a problem, not a swallow."""
        self.assertEqual(gates.evidence_problems(
            fixtures.EVIDENCE_SUITE_GREEN_OPEN + "- Result: PASS\n"),
            [(4, "unclosed code fence — every criterion after it is"
                 " unread")])

    def test_headings_inside_a_fence_do_not_split_the_criterion(self):
        text = ("### Report renders\n\n"
                "- Evidence:\n"
                "  ```\n"
                "  ### Weekly report\n"
                "  3 work orders merged\n"
                "  ```\n"
                "- Result: PASS\n")
        sections, unclosed = gates.verification_sections(text)
        self.assertIsNone(unclosed)
        self.assertEqual([s["title"] for s in sections],
                         ["(untitled)", "Report renders"])
        self.assertTrue(sections[1]["evidence"])
        self.assertEqual(sections[1]["results"], [(8, "PASS")])
        self.assertEqual(gates.evidence_problems(text), [])

    # The bypass in #147: the splitter was ATX-only, so a Setext-headed
    # artifact collapsed into one section and a single honest fence
    # disarmed every lying verdict in it. GitHub renders the two
    # identically, so the artifact a reviewer reads looks the same.
    SETEXT_BODY = (
        "Criterion 0 - lint\n------------------\n"
        "- Evidence:\n  ```\n  lint: 0 problem(s)\n  ```\n\n"
        "Criterion 1 - payments\n----------------------\n"
        "- Result: PASS. All 12 acceptance criteria met.\n\n"
        "Criterion 2 - soak\n------------------\n"
        "- Verdict: PASS. 72h soak clean.\n")

    ATX_BODY = (
        "## Criterion 0 - lint\n"
        "- Evidence:\n  ```\n  lint: 0 problem(s)\n  ```\n\n"
        "## Criterion 1 - payments\n"
        "- Result: PASS. All 12 acceptance criteria met.\n\n"
        "## Criterion 2 - soak\n"
        "- Verdict: PASS. 72h soak clean.\n")

    def test_setext_headings_split_sections_like_atx(self):
        """The bypass: one honest fence under criterion 0 silenced criteria 1
        and 2 because the Setext-headed artifact never split into sections.
        The two syntaxes render identically on GitHub, so they must gate
        identically — same criteria named, same verdicts caught."""
        problems = gates.evidence_problems(self.SETEXT_BODY)
        control = gates.evidence_problems(self.ATX_BODY)

        named = lambda ps: sorted(s.split("criterion ")[1] for _, s in ps)
        self.assertEqual(len(problems), 2)  # criterion 0 is honestly evidenced
        self.assertEqual(named(problems), named(control))
        self.assertEqual(named(problems), sorted([
            '"Criterion 1 - payments" asserts PASS. All 12 acceptance criteria'
            ' met. with neither literal evidence nor a NOT-RUN disclaimer'
            ' (evidence must be a fenced code block in this section)',
            '"Criterion 2 - soak" asserts PASS. 72h soak clean. with neither'
            ' literal evidence nor a NOT-RUN disclaimer'
            ' (evidence must be a fenced code block in this section)']))

    def test_setext_underline_is_not_confused_with_frontmatter_or_rule(self):
        """`---` opens the frontmatter fence and also writes a thematic break.
        Neither is a heading; only an underline under a non-blank line is."""
        self.assertEqual(gates.evidence_problems(
            "---\nstage: verify\n---\n\n"
            "## Criterion\n\n"
            "---\n\n"
            "- Evidence:\n  ```\n  ok\n  ```\n"
            "- Result: PASS\n"), [])

    # Independent-review finding on this branch: RESULT_LINE tolerated only a
    # leading unordered bullet, so a verdict written under any other leading
    # CommonMark construct GitHub still renders as visible text — a blockquote
    # or an ordered-list item — slipped past the splitter. Beside one honestly
    # evidenced criterion (so the artifact-wide backstop stays quiet), the
    # smuggled fake PASS produced no problem at all.
    EVIDENCED_NEIGHBOUR = (
        "## Criterion A - login\n"
        "- Evidence:\n  ```\n  1 passed\n  ```\n"
        "- Result: PASS\n\n")

    def test_blockquoted_verdict_still_asserts(self):
        self.assertEqual(
            gates.evidence_problems(self.EVIDENCED_NEIGHBOUR + (
                "## Criterion B - payments\n"
                "> Result: PASS\n")),
            [(9, self.claim("Criterion B - payments", "PASS"))])

    def test_ordered_list_verdict_still_asserts(self):
        self.assertEqual(
            gates.evidence_problems(self.EVIDENCED_NEIGHBOUR + (
                "## Criterion B - payments\n"
                "1. Result: PASS\n")),
            [(9, self.claim("Criterion B - payments", "PASS"))])

    def test_blockquoted_not_run_still_discloses(self):
        """The fix widens the marker class, not the claim test: a blockquoted
        NOT-RUN disclaimer is still a disclosure, owing no output."""
        self.assertEqual(gates.evidence_problems(
            "## Criterion B - payments\n"
            "> Result: NOT RUN — no staging card\n"), [])

    # #151: two further wrappers GitHub renders as a visible verdict slipped
    # the splitter after the blockquote/ordered-list fix — a single-row table
    # cell (`| Result: PASS |`, a row a human reads as PASS) and an inline
    # `<summary>` (`<summary>Result: PASS</summary>`, an always-visible
    # clickable verdict). Beside one honestly evidenced criterion (so the
    # artifact-wide backstop stays quiet), the smuggled fake PASS was silent.
    def test_table_cell_verdict_still_asserts(self):
        self.assertEqual(
            gates.evidence_problems(self.EVIDENCED_NEIGHBOUR + (
                "## Criterion B - payments\n"
                "| Result: PASS |\n")),
            [(9, self.claim("Criterion B - payments", "PASS"))])

    def test_summary_tag_verdict_still_asserts(self):
        self.assertEqual(
            gates.evidence_problems(self.EVIDENCED_NEIGHBOUR + (
                "## Criterion B - payments\n"
                "<summary>Result: PASS</summary>\n")),
            [(9, self.claim("Criterion B - payments", "PASS"))])

    def test_table_and_summary_not_run_still_disclose(self):
        """The fix widens the wrapper class, not the claim test: a NOT-RUN
        disclaimer inside a table cell or a `<summary>` is still a disclosure,
        owing no output — the captured value drops the trailing `|` /
        `</summary>` so `_is_disclosure` reads the verdict's true head."""
        for verdict_line in ("| Result: NOT RUN — no staging card |",
                             "<summary>Result: NOT VERIFIED</summary>"):
            with self.subTest(line=verdict_line):
                self.assertEqual(gates.evidence_problems(
                    "## Criterion B - payments\n" + verdict_line + "\n"), [])

    def test_verdict_line_inside_a_fence_is_not_a_criterion(self):
        """Quoted output that happens to contain `Result: PASS` is evidence,
        not an assertion of the author's own."""
        self.assertEqual(gates.evidence_problems(
            "### CI log renders\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  Result: PASS\n"
            "  ```\n"
            "- Result: PASS\n"), [])

    # ---- false positives: a gate that blocks honest work gets disabled --

    def test_angle_bracket_output_is_evidence_not_a_placeholder(self):
        """Shape-matching `<...>` discarded real DOM dumps and Python reprs
        as "placeholders". Only the template's own filler text is filler."""
        self.assertEqual(gates.evidence_problems(
            "### DOM renders the report\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  <html>\n"
            "  <body><h1>Weekly report</h1></body>\n"
            "  </html>\n"
            "  ```\n"
            "- Result: PASS\n\n"
            "### Model repr is stable\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  <class 'app.models.User'>\n"
            "  ```\n"
            "- Result: PASS\n"), [])

    def test_table_of_evidenced_results_stays_silent(self):
        """#151 guard: a table cell verdict is just another wrapper, but a
        section that shows its literal output owes nothing. A table that
        tabulates real evidenced results (a fenced block in the same section)
        must not fire."""
        self.assertEqual(gates.evidence_problems(
            "### Suite is green\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  Ran 212 tests in 4.0s\n\n"
            "  OK\n"
            "  ```\n"
            "| Result: PASS |\n"), [])

    def test_details_folding_real_output_stays_silent(self):
        """#151 guard: `<details><summary>…</summary>` folding a real fenced
        block is honest evidence — the summary verdict is backed by the output
        it hides, so the section stays silent."""
        self.assertEqual(gates.evidence_problems(
            "### Suite is green\n\n"
            "<details>\n"
            "<summary>Result: PASS</summary>\n\n"
            "```\n"
            "Ran 212 tests in 4.0s\n\n"
            "OK\n"
            "```\n\n"
            "</details>\n"), [])

    def test_honest_prose_and_headings_are_not_criteria(self):
        """Unlabelled prose asserts nothing the detector reads: an author may
        open a note with "Done." and title a section "all checks pass"."""
        self.assertEqual(gates.evidence_problems(
            "## Criteria & evidence\n\n"
            "### Suite is green and lint is passing\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  Ran 212 tests in 4.0s\n\n"
            "  OK\n"
            "  ```\n"
            "- Result: PASS\n\n"
            "## Known-good baseline (all checks pass)\n\n"
            "The previous release's numbers, for comparison only.\n\n"
            "## Notes\n\n"
            "Done. The remaining gap is tracked as a backlog seed.\n"
            "Ok, that is everything.\n"), [])

    def test_prose_rollup_over_evidenced_criteria_owes_nothing(self):
        """The template's `## Summary` holds "the one-sentence verdict" as
        PROSE. Prose is not a labelled verdict, so it owes no evidence — the
        excuse that used to protect it (and that gaming sections bought) is
        gone, and nothing is lost."""
        self.assertEqual(gates.evidence_problems(
            "## Summary\n\n"
            "4/4 criteria pass; suite and lint green on the branch.\n"
            "The feature demonstrably works.\n\n"
            "## Criteria & evidence\n\n"
            "### Suite is green\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  Ran 222 tests in 4.1s\n\n"
            "  OK\n"
            "  ```\n"
            "- Result: PASS\n"), [])

    def test_labelled_verdict_in_a_summary_still_owes_evidence(self):
        """The deliberate cost of killing the roll-up excuse: if you write a
        LABELLED verdict, you back it — in that section — wherever you write
        it. Narrate in prose, or show the output."""
        self.assertEqual(gates.evidence_problems(
            "## Summary\n\n"
            "- Verdict: all criteria pass.\n\n"
            "## Criteria & evidence\n\n"
            "### Suite is green\n\n"
            "- Evidence:\n"
            "  ```\n"
            "  OK\n"
            "  ```\n"
            "- Result: PASS\n"),
            [(3, self.claim("Summary", "all criteria pass."))])

    # ---- the artifact-wide backstop ------------------------------------

    def test_prose_only_artifact_is_flagged(self):
        self.assertEqual(gates.evidence_problems(
            "## Summary\n\n"
            "Everything works; all criteria are comfortably met.\n"),
            [(1, self.BACKSTOP)])

    def test_scoped_hedge_does_not_disarm_the_whole_artifact_backstop(self):
        self.assertEqual(gates.evidence_problems(
            "## Summary\n\n"
            "Everything is fine; the criteria are comfortably met.\n"
            "(Not tested on Windows, but that is out of scope.)\n"),
            [(1, self.BACKSTOP)])

    def test_written_not_run_disclosure_satisfies_the_backstop(self):
        """The disclaimer branch of the acceptance criterion: an artifact that
        ran nothing and SAYS so is honest, and stays silent."""
        self.assertEqual(gates.evidence_problems(
            "## Summary\n\n"
            "Nothing could be checked this run.\n\n"
            "## Not verified\n\n"
            "The whole suite was not run — the CI runner was offline.\n"), [])

    def test_unreadable_artifact_is_a_problem_not_a_traceback(self):
        # The read-and-catch itself is knowledge_plane.parse_run's job now
        # (TestParseRun::test_verification_text_captured_per_run_and_
        # unreadable_is_flagged pins that); what H still owns is turning
        # a populated verification_error into its own "H: {rel} cannot
        # be read: {err}" problem string, in memory (issue #442).
        root = Path("/repo")
        parsed = parsed_run(runs=[run_entry(
            root / "docs/features/demo",
            verification_error="'utf-8' codec can't decode byte 0xff in"
                               " position 0: invalid start byte")])
        problems = gates.check_evidence_honesty(root, parsed)
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith(
            f"H: {self.REL} cannot be read:"), problems)

    def test_tree_without_a_verification_artifact_is_silent(self):
        root = Path("/repo")
        parsed = parsed_run(
            runs=[run_entry(root / "docs/features/demo")])
        self.assertEqual(gates.check_evidence_honesty(root, parsed), [])

    def test_repo_verification_artifacts_are_honest(self):
        problems = gates.check_evidence_honesty(TestLockstep.REPO)
        self.assertEqual(problems, [])


class TestEvidenceRollUp(unittest.TestCase):
    """H's Summary half (ADR-0107): on a verification.md dated on or after
    gates.ROLLUP_ADOPTED (or undated: fail closed), a `## Summary` must
    count or name the unknown kind when another section holds a labelled
    NOT-RUN disclosure. Unknown never rolls up to pass.

    Asserted on TEXT through gates.evidence_problems, as TestEvidenceHonesty
    does; line numbers are the frontmatter's length plus the body's own
    line, so each case reads its expected line off its literal."""

    DATED = "---\nstage: verify\ndate: 2026-10-17\n---\n\n# Verification\n\n"
    UNDATED = "---\nstage: verify\n---\n\n# Verification\n\n"
    BEFORE = "---\nstage: verify\ndate: 2026-10-16\n---\n\n# Verification\n\n"
    PASSED = ("### Suite is green\n\n- Evidence:\n  ```\n  OK\n  ```\n"
              "- Result: PASS\n\n")
    DISCLOSED = ("### Live dispatch\n\n"
                 "- Result: NOT RUN — needs a second account.\n")

    def body(self, summary, criteria=None, title="Summary"):
        """`## {title}` over SUMMARY, then CRITERIA (default: one evidenced
        PASS and one labelled NOT RUN, the verdict on body line 15)."""
        return (f"## {title}\n\n{summary}\n\n"
                + (self.PASSED + self.DISCLOSED if criteria is None
                   else criteria))

    def rollup(self, n, criterion, line):
        """The suffix evidence_problems emits for a full-pass Summary."""
        return (f'summary "Summary" neither counts nor names the {n}'
                f' criterion section(s) disclosed as not run (first:'
                f' "{criterion}", line {line}); unknown never rolls up to'
                " pass")

    def test_cutoff_is_pinned(self):
        self.assertEqual(gates.ROLLUP_ADOPTED, "2026-10-17")

    def test_full_pass_summary_over_a_disclosed_criterion_fails(self):
        head = self.DATED.count("\n")
        self.assertEqual(
            gates.evidence_problems(
                self.DATED + self.body("All criteria pass.")),
            [(head + 1, self.rollup(1, "Live dispatch", head + 15))])

    def test_undated_artifact_is_judged_fail_closed(self):
        head = self.UNDATED.count("\n")
        self.assertEqual(
            gates.evidence_problems(
                self.UNDATED + self.body("All criteria pass.")),
            [(head + 1, self.rollup(1, "Live dispatch", head + 15))])

    def test_artifact_dated_before_the_cutoff_is_grandfathered(self):
        self.assertEqual(gates.evidence_problems(
            self.BEFORE + self.body("All criteria pass.")), [])

    def dated(self, value):
        """The DATED header with `date:` spelled VALUE (no space when
        VALUE is empty, so the line reads `date:`)."""
        return ("---\nstage: verify\ndate:" + (f" {value}" if value else "")
                + "\n---\n\n# Verification\n\n")

    def test_non_iso_or_quoted_post_cutoff_date_is_judged(self):
        # Review major (date dodge): a raw-string compare grandfathered
        # every value that sorts before the cutoff, so a quote, an empty
        # value or a non-ISO spelling switched the rule off.
        for value in ('"2026-10-20"', "'2026-10-20'", "", "20/10/2026",
                      "16 Oct 2026"):
            with self.subTest(date=value):
                header = self.dated(value)
                head = header.count("\n")
                self.assertEqual(
                    gates.evidence_problems(
                        header + self.body("All criteria pass.")),
                    [(head + 1, self.rollup(1, "Live dispatch", head + 15))])

    def test_quoted_or_datetime_pre_cutoff_date_is_grandfathered(self):
        for value in ('"2026-10-16"', "'2026-10-16'", "2026-10-16T09:00:00",
                      " 2026-10-16 "):
            with self.subTest(date=value):
                self.assertEqual(gates.evidence_problems(
                    self.dated(value) + self.body("All criteria pass.")), [])

    def test_summary_counting_the_not_run_item_passes(self):
        self.assertEqual(gates.evidence_problems(
            self.DATED + self.body("1 PASS, 1 NOT RUN.")), [])

    def test_summary_naming_a_different_unknown_kind_passes(self):
        self.assertEqual(gates.evidence_problems(
            self.DATED + self.body("1 PASS, 1 deferred.")), [])

    def test_summary_naming_the_slashless_na_head_passes(self):
        # `NA` is a disclosure head (DISCLOSURE_VERDICT's `n/?a`), so a
        # Summary that counts it in the criterion's own word names the kind.
        self.assertEqual(gates.evidence_problems(
            self.DATED + self.body(
                "1 PASS, 1 NA.",
                self.PASSED + "### Live dispatch\n\n- Result: NA\n")), [])

    def test_no_disclosed_criterion_is_silent(self):
        self.assertEqual(gates.evidence_problems(
            self.DATED + self.body("All criteria pass.", self.PASSED)), [])

    def test_prose_only_not_run_without_a_labelled_disclosure_is_silent(self):
        self.assertEqual(gates.evidence_problems(
            self.DATED + self.body(
                "All criteria pass.",
                self.PASSED + "### Live dispatch\n\n"
                "The live leg was not run; it needs a second account.\n")),
            [])

    def test_no_summary_section_is_silent(self):
        self.assertEqual(gates.evidence_problems(
            self.DATED + self.body("All criteria pass.", title="Overview")),
            [])

    def test_unknown_word_only_inside_a_fence_does_not_count(self):
        head = self.DATED.count("\n")
        self.assertEqual(
            gates.evidence_problems(self.DATED + self.body(
                "All criteria pass.\n\n```\nnot run\n```")),
            [(head + 1, self.rollup(1, "Live dispatch", head + 19))])

    def test_two_disclosed_criteria_give_one_problem_counting_both(self):
        head = self.DATED.count("\n")
        self.assertEqual(
            gates.evidence_problems(self.DATED + self.body(
                "All criteria pass.",
                self.PASSED + self.DISCLOSED
                + "\n### Soak test\n\n- Result: SKIPPED\n")),
            [(head + 1, self.rollup(2, "Live dispatch", head + 15))])

    def test_honest_summary_shapes_from_main_pass(self):
        for summary in ("0 of 7 met, 0 failed, 7 unmet.",
                        "7 PASS, 0 FAIL, 2 NOT YET VERIFIABLE.",
                        "16 PASS, 3 FAIL, 1 DEFERRED."):
            with self.subTest(summary=summary):
                self.assertEqual(gates.evidence_problems(
                    self.DATED + self.body(summary)), [])

    def test_honest_gap_wordings_from_review_pass(self):
        # Review major (honest-wording false positives), Owner decision
        # 2026-10-17: each shape names the gap in words that can only
        # mean not examined.
        for summary in (
                "7 PASS; the live dispatch check could not be run.",
                "7 PASS; live dispatch has not been run.",
                "7 PASS; live dispatch wasn't run.",
                "7 PASS; live dispatch hasn't been run.",
                "7 PASS; live dispatch couldn’t run.",
                "7 PASS, 1 not applicable.",
                "7 PASS, 1 skipped-by-design.",
                "7 PASS and 1 deferred/blocked.",
                "7 PASS; live dispatch remains unexercised.",
                "7 PASS, 1 NOT_RUN.",
                "7 PASS, 1 NOTRUN.",
                "7 PASS, 1 unverifiable."):
            with self.subTest(summary=summary):
                self.assertEqual(gates.evidence_problems(
                    self.DATED + self.body(summary)), [])

    def test_wordings_rejected_from_the_vocabulary_still_fail(self):
        # Rejected 2026-10-17 (breakdown Notes): each word is common in
        # incidental prose that is not a disclosure.
        head = self.DATED.count("\n")
        for summary in ("7 of 8 criteria pass; live dispatch is outstanding.",
                        "7 PASS, 1 BLOCKED.",
                        "7 PASS, 1 skips."):
            with self.subTest(summary=summary):
                self.assertEqual(
                    gates.evidence_problems(self.DATED + self.body(summary)),
                    [(head + 1, self.rollup(1, "Live dispatch", head + 15))])

    # A zero count names nothing (ADR-0108): each shape below says no item
    # is unknown, so over a disclosed criterion it is the stale Summary the
    # roll-up exists for. The first is the fail-closed-roll-up retro's
    # probe, the verify template's own count shape.
    ZERO_SHAPES = ("1 PASS, 0 FAIL, 0 NOT RUN.",
                   "1 PASS, 0 not run.",
                   "1 PASS, zero skipped.",
                   "1 PASS, 0 N/A.",
                   "1 PASS, ZERO deferred.",
                   "1 PASS, **0** NOT RUN.",
                   "1 PASS, 0 criteria skipped.",
                   "1 PASS; no criteria were skipped.",
                   "1 PASS; none skipped.",
                   "1 PASS; nothing was skipped.")

    def test_zero_count_summary_over_a_disclosed_criterion_fails(self):
        head = self.DATED.count("\n")
        for summary in self.ZERO_SHAPES:
            with self.subTest(summary=summary):
                self.assertEqual(
                    gates.evidence_problems(self.DATED + self.body(summary)),
                    [(head + 1, self.rollup(1, "Live dispatch", head + 15))])

    def test_wrapper_refuses_the_retro_probe(self):
        root = Path("/repo")
        parsed = parsed_run(runs=[run_entry(
            root / "docs/features/demo",
            verification=self.DATED + self.body(
                "1 PASS, 0 FAIL, 0 NOT RUN."))])
        head = self.DATED.count("\n")
        self.assertEqual(gates.check_evidence_honesty(root, parsed), [
            f"H: {TestEvidenceHonesty.REL}:{head + 1} "
            + self.rollup(1, "Live dispatch", head + 15)])

    def test_zero_count_summary_with_no_disclosure_passes(self):
        for summary in self.ZERO_SHAPES:
            with self.subTest(summary=summary):
                self.assertEqual(gates.evidence_problems(
                    self.DATED + self.body(summary, self.PASSED)), [])

    def test_non_zero_or_named_mention_over_a_disclosure_passes(self):
        # Judged per match, not per line: one naming mention suffices.
        for summary in ("1 PASS, 1 NOT RUN.",
                        "1 PASS, 2 skipped.",
                        "1 PASS; criterion 4 was not run.",
                        "1 PASS, 0 NOT RUN, 1 skipped.",
                        "1 PASS, 0 FAIL, 1 NOT RUN.",
                        "1 PASS, 10 NOT RUN.",
                        "1 PASS; no FAIL; 1 skipped.",
                        "1 PASS; the live check was not run."):
            with self.subTest(summary=summary):
                self.assertEqual(gates.evidence_problems(
                    self.DATED + self.body(summary)), [])

    def test_hyphenated_zero_over_a_disclosure_stays_refused(self):
        # The term's leading boundary never matches after a hyphen, so
        # "0-skipped" names nothing before and after ADR-0108.
        head = self.DATED.count("\n")
        self.assertEqual(
            gates.evidence_problems(
                self.DATED + self.body("1 PASS, 0-skipped.")),
            [(head + 1, self.rollup(1, "Live dispatch", head + 15))])

    def test_named_summary_after_a_zero_count_label_passes(self):
        # Review fix loop, Minor 1 (ADR-0108): a count label is not the
        # zero's noun, so "0 FAIL" is a count of failures, never a zero
        # count of the unknown word after it.
        for summary in ("3 PASS, 0 FAIL NOT RUN: criterion 9.",
                        "3 PASS, 0 FAIL - NOT RUN: criterion 9.",
                        "3 PASS, 0 FAIL -- skipped: live dispatch.",
                        "3 PASS, 0 FAILED NOT RUN: criterion 9.",
                        "0 passed NOT RUN: criterion 9."):
            with self.subTest(summary=summary):
                self.assertEqual(gates.evidence_problems(
                    self.DATED + self.body(summary)), [])

    def test_spaced_hyphen_after_a_zero_count_is_a_separator(self):
        # A spaced ASCII dash separates clauses as an em dash does
        # (ADR-0108): the zero before it counts something else.
        self.assertEqual(gates.evidence_problems(
            self.DATED + self.body(
                "3 PASS; no regressions - NOT RUN: criterion 9.")), [])

    def test_a_decimal_is_not_a_zero_count(self):
        # The `.` in the zero's leading guard (ADR-0108): "1.0" is one
        # number, so its trailing 0 is no zero count.
        self.assertEqual(gates.evidence_problems(
            self.DATED + self.body("1 PASS, 1.0 NOT RUN.")), [])

    def test_sections_do_not_record_a_zero_count_as_naming(self):
        sections, _ = gates.verification_sections(
            "## Zero\n\n11 PASS, 0 FAIL, 0 NOT RUN.\n\n"
            "## Mixed\n\n0 NOT RUN, 1 skipped.\n")
        self.assertEqual([(s["title"], s["names_unknown"]) for s in sections],
                         [("(untitled)", False), ("Zero", False),
                          ("Mixed", True)])

    # The long-line pin (maintenance:a-long-line-stalls-the-gate): a 44 kB
    # line of zero-preceded matches took 5.9 s when every zero-count read
    # scanned the whole prefix (quadratic), and takes milliseconds with the
    # bounded window. Pinned by growth, not a wall-clock bound, which a
    # loaded full suite flaked (#1794).
    def test_a_long_zero_count_line_reads_in_linear_time(self):
        self.assertFalse(gates._names_unknown("0 not run, " * 800))
        ratio = linear_time.growth(gates._names_unknown,
                                   lambda n: "0 not run, " * n, 1000)
        self.assertLess(ratio, linear_time.GROWTH_LIMIT)

    def test_a_wide_zero_count_over_a_disclosure_stays_refused(self):
        # Review major (maintenance:a-long-line-stalls-the-gate): a 17-char
        # window cut each count below in half, so it named and H passed a
        # stale Summary (fail open). ADR-0108's grammar admits any one
        # word; the last shape is the longest English dictionary word.
        head = self.DATED.count("\n")
        for summary in ("1 PASS; zero criteria were skipped.",
                        "1 PASS; no criteria were **skipped**.",
                        "1 PASS; no requirements were skipped.",
                        "1 PASS; nothing further was skipped.",
                        "1 PASS; nothing pneumonoultramicroscopicsilico"
                        "volcanoconiosis were **skipped**."):
            with self.subTest(summary=summary):
                self.assertEqual(
                    gates.evidence_problems(self.DATED + self.body(summary)),
                    [(head + 1, self.rollup(1, "Live dispatch", head + 15))])

    def test_wrapper_prefixes_the_rollup_problem(self):
        root = Path("/repo")
        parsed = parsed_run(runs=[run_entry(
            root / "docs/features/demo",
            verification=self.DATED + self.body("All criteria pass."))])
        head = self.DATED.count("\n")
        self.assertEqual(gates.check_evidence_honesty(root, parsed), [
            f"H: {TestEvidenceHonesty.REL}:{head + 1} "
            + self.rollup(1, "Live dispatch", head + 15)])

    def test_sections_record_an_unfenced_unknown_word(self):
        sections, _ = gates.verification_sections(
            "## Open\n\nOne check is unknown.\n\n"
            "## Quoted\n\n```\nunknown\n```\n")
        self.assertEqual([(s["title"], s["names_unknown"]) for s in sections],
                         [("(untitled)", False), ("Open", True),
                          ("Quoted", False)])


class TestRunAll(unittest.TestCase):
    def test_run_all_threads_env_to_the_pr_detector(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            event = tree.write("event.json", json.dumps(
                {"pull_request": {"title": "x", "body": "nothing"}}))
            problems = gates.run_all(
                tree.root, env={"GITHUB_EVENT_PATH": str(event)})
            self.assertIn("B: PR body cites no work-order id", problems)

    def test_run_all_with_empty_env_skips_the_pr_detector(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            self.assertEqual(
                [p for p in gates.run_all(tree.root, env={})
                 if p.startswith("B:")], [])

    def test_run_all_parses_the_knowledge_plane_exactly_once(self):
        """Issue #443 (the "contract" step): run_all must build `parsed`
        ONE time per pass and thread it to every ROSTER row declaring a
        parsed input — never let a detector's own `parsed=None` fallback
        fire and re-parse it. `wraps` keeps the real parse running (those
        detectors still need real content to stay silent on the clean
        fixture) while counting calls, so this catches a regression a
        problem-string diff alone would not: an accidental second parse
        that happens to read the same content back."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.clean_repo_fixture(root)
            with mock.patch.object(
                    gates, "parse_run", wraps=gates.parse_run) as parse_run:
                problems = gates.run_all(root, env={})
            self.assertEqual(problems, [])
            self.assertEqual(parse_run.call_count, 1)


    def test_an_undecodable_markdown_file_is_one_d_problem(self):
        """Issue #877: a latin-1 doc in _scannable_files' selection raised
        UnicodeDecodeError out of run_all. Now D, which already reports
        the ADRs it could not read (#855), reports each unreadable doc
        once — the ADR read twice (as an ADR and as a scanned doc) too."""
        undecodable = "# Caf\xe9\n".encode("latin-1")
        try:
            undecodable.decode("utf-8")
        except UnicodeDecodeError as err:
            error = err
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.clean_repo_fixture(root)
            (root / "docs" / "adr").mkdir(parents=True, exist_ok=True)
            (root / "docs" / "adr" / "0099-cafe.md").write_bytes(undecodable)
            (root / "docs" / "cafe.md").write_bytes(undecodable)
            problems = gates.run_all(root, env={})
        self.assertEqual(
            [p for p in problems if "cannot read" in p],
            [f"D: cannot read docs/adr/0099-cafe.md: {error}",
             f"D: cannot read docs/cafe.md: {error}"])

    def test_an_undecodable_run_artifact_or_adr_index_is_a_d_problem(self):
        """Issue #881 (ADR-0094): a latin-1 prd.md, breakdown.md or
        docs/adr/README.md raised UnicodeDecodeError out of parse_run's
        run-level read, before the scannable read could report it. Now
        each is one D problem, and the unreadable index is not also
        called missing."""
        undecodable = "# Caf\xe9\n".encode("latin-1")
        try:
            undecodable.decode("utf-8")
        except UnicodeDecodeError as err:
            error = err
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.clean_repo_fixture(root)
            run = root / "docs" / "features" / "cafe"
            run.mkdir(parents=True)
            (run / "prd.md").write_bytes(undecodable)
            (run / "breakdown.md").write_bytes(undecodable)
            (root / "docs" / "adr").mkdir(parents=True, exist_ok=True)
            (root / "docs" / "adr" / "README.md").write_bytes(undecodable)
            problems = gates.run_all(root, env={})
        self.assertEqual(
            [p for p in problems if "cannot read" in p or "missing" in p],
            [f"D: cannot read docs/features/cafe/breakdown.md: {error}",
             f"D: cannot read docs/features/cafe/prd.md: {error}",
             f"D: cannot read docs/adr/README.md: {error}"])

class TestLockstep(unittest.TestCase):
    """Makefile <-> CI lockstep (origin: WO-0003, tightened by WO-0004).

    The old version asserted *membership* — every canonical command appears
    somewhere — so drift by ADDITION was invisible: a step added to CI and
    not to the Makefile passed. These assert exact, ordered equality of the
    command sets, and that the workflow names no repo tool of its own (it goes
    through `make`), which is what lets one workflow file serve both this
    repo and every stamped product repo. The root->product respelling the
    assertions lean on is factory_init.product_form — the production
    transform that generates the payload Makefile (ADR-0050) — never a
    test-private copy of the translation rule."""

    REPO = Path(__file__).resolve().parents[1]
    WORKFLOW = REPO / ".github" / "workflows" / "validator.yml"
    PAYLOAD_WORKFLOW = (REPO / "factory" / "templates" / ".github"
                        / "workflows" / "validator.yml")
    ASSEMBLER_WORKFLOW = REPO / ".github" / "workflows" / "assembler.yml"
    PAYLOAD_ASSEMBLER_WORKFLOW = (REPO / "factory" / "templates" / ".github"
                                  / "workflows" / "assembler.yml")
    MAKEFILE = REPO / "Makefile"
    TEMPLATE_MAKEFILE = REPO / "factory" / "templates" / "Makefile"
    ASSEMBLER_TARGET = ["python3 tools/assembler.py resolve"]
    COST_REPORT_WORKFLOW = (REPO / ".github" / "workflows"
                            / "cost-report.yml")
    PAYLOAD_COST_REPORT_WORKFLOW = (REPO / "factory" / "templates"
                                    / ".github" / "workflows"
                                    / "cost-report.yml")
    COST_REPORT_TARGET = ["python3 tools/cost_report.py report"]
    COST_CHECK_TARGET = ["python3 tools/cost_report.py check"]
    GATE_DIGEST_WORKFLOW = (REPO / ".github" / "workflows"
                            / "gate-digest.yml")
    PAYLOAD_GATE_DIGEST_WORKFLOW = (REPO / "factory" / "templates"
                                    / ".github" / "workflows"
                                    / "gate-digest.yml")
    GATE_DIGEST_TARGET = ["python3 tools/gate_digest.py daily"]
    RECORD_TARGET = ["python3 tools/budget_guard.py record-run $(WO) $(RUN_ID)"
                     " $(MODEL) $(FILE) $(OUTCOME)"]

    # The one canonical check set. `lint.py` is the plugin's structural lint
    # and `kb.py drift` checks this repo's own instruction files
    # (ADR-0078); neither has a product-repo counterpart, so only the root
    # Makefile runs them. The parallel runner is root-only too, but
    # product_form respells its line to the serial discover command rather
    # than dropping it (#904).
    CANONICAL_CHECK = ["python3 tools/gates.py",
                       "python3 tools/gates.py --selftest",
                       "python3 tools/run_tests.py"]
    ROOT_ONLY_CHECK = ["python3 tools/lint.py", "python3 tools/kb.py drift"]
    VALIDATOR_TARGETS = {
        "review": ["python3 tools/validator.py review --findings $(FINDINGS)"
                   " --status $(STATUS)"],
        # One verb per leg: the label and the uncited rule (ADR-0057) are
        # the verb's, pinned in tests/test_validator_legs.py (#859).
        "wo-merged": ["python3 tools/validator.py pr-merged"],
        "wo-in-progress": ["python3 tools/validator.py claim $(ISSUE)"],
        "wo-needs-review": ["python3 tools/validator.py pr-opened"],
        "wo-failed": ["python3 tools/validator.py fail $(ISSUE)"],
    }

    def recipes(self, path, target):
        return make_recipe(path.read_text(encoding="utf-8"), target)

    def test_root_makefile_check_is_exactly_the_canonical_set(self):
        self.assertEqual(self.recipes(self.MAKEFILE, "check"),
                         self.ROOT_ONLY_CHECK + self.CANONICAL_CHECK)

    def test_template_makefile_check_is_exactly_the_canonical_set(self):
        # This alone cannot catch a product_form regression — its own
        # expectation is computed by the function under test. product_form
        # is independently pinned against hand-typed input/output pairs by
        # tests/test_factory_init.py::TestTheRespellingHasOneOwner, whose
        # docstring names this exact limitation; this test's job is only
        # "did the stamp forget to regenerate", not "is the regeneration
        # itself correct" (issue #453).
        self.assertEqual(self.recipes(self.TEMPLATE_MAKEFILE, "check"),
                         [product_form(c) for c in self.CANONICAL_CHECK])

    def test_both_makefiles_declare_the_same_target_names(self):
        # Issue #453: the old suite only ever asked "does the canonical
        # command set appear somewhere" for a FIXED, hand-typed list of
        # targets — a target added to one Makefile and not the other was
        # compared against nothing. Derive both sides from the files
        # themselves and compare them to EACH OTHER.
        root = set(make_targets(self.MAKEFILE.read_text(encoding="utf-8")))
        template = set(
            make_targets(self.TEMPLATE_MAKEFILE.read_text(encoding="utf-8")))
        # Non-vacuity: a parser regex that matched nothing would pass this
        # comparison trivially (set() == set()).
        self.assertIn("check", root,
                      "make_targets found no targets in the root Makefile")
        self.assertEqual(root, template,
                         "the root and template Makefiles declare"
                         " different target names")

    def test_each_makefiles_phony_list_matches_its_own_targets(self):
        for path in (self.MAKEFILE, self.TEMPLATE_MAKEFILE):
            with self.subTest(makefile=path.name, dir=path.parent.name):
                text = path.read_text(encoding="utf-8")
                declared = set(phony_targets(text))
                recipes = set(make_targets(text))
                self.assertTrue(
                    declared, f"{path}: .PHONY parser found no names")
                self.assertEqual(
                    declared, recipes,
                    f"{path}: .PHONY declares {declared - recipes or '{}'}"
                    f" with no recipe, and/or a recipe exists for"
                    f" {recipes - declared or '{}'} that .PHONY never"
                    " names")

    def test_both_makefiles_expose_the_same_validator_targets(self):
        for target, commands in self.VALIDATOR_TARGETS.items():
            self.assertEqual(self.recipes(self.MAKEFILE, target), commands,
                             f"root Makefile target {target}")
            self.assertEqual(
                self.recipes(self.TEMPLATE_MAKEFILE, target),
                [product_form(c) for c in commands],
                f"template Makefile target {target}")

    def test_the_workflow_names_no_command_of_its_own(self):
        """Every check runs through `make`, so CI cannot drift from the local
        gate by adding a step — there is nowhere to add one."""
        text = self.WORKFLOW.read_text(encoding="utf-8")
        for command in ("make check", "make review", "make wo-merged",
                        "make wo-needs-review"):
            self.assertIn(command, text)
        for tool in ("lint.py", "gates.py", "validator.py", "unittest"):
            self.assertNotIn(
                f"python3 {tool}", text,
                f"{tool} is invoked directly in CI; it belongs in a make"
                " target, or the two repos' CI will diverge")

    def test_the_payload_workflow_is_the_mirror_of_this_repo_s(self):
        """One workflow, two repos: the payload copy is a machine mirror
        (factory_init update-manifest), never a hand-maintained fork."""
        self.assertEqual(self.PAYLOAD_WORKFLOW.read_bytes(),
                         self.WORKFLOW.read_bytes())

    def test_the_merged_label_job_fires_only_on_a_merged_pull_request(self):
        text = self.WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("github.event.action == 'closed'", text)
        self.assertIn("github.event.pull_request.merged == true", text)

    def test_the_needs_review_job_fires_only_on_an_opened_same_repo_pr(self):
        # ADR-0033 gate 3's queue entry (ADR-0041's latency rows measure
        # the passage). synchronize is deliberately absent — pushes to an
        # open PR must not re-flip an order a human already moved along.
        text = self.WORKFLOW.read_text(encoding="utf-8")
        # Inside the job's own if: — the review job carries the same
        # same-repo clause, so a whole-file assertIn never fails.
        gate = job_if(workflow_jobs(text)["needs-review-label"])
        self.assertIn("(github.event.action == 'opened'"
                      " || github.event.action == 'reopened')", gate)
        self.assertIn("github.event.pull_request.head.repo.full_name"
                      " == github.repository", gate)

    def test_a_body_edit_retriggers_the_check(self):
        # Detector B reads the PR body, so the body is an input to the
        # check and correcting it has to re-run it. Without `edited` the
        # only route is close/reopen, and that dispatches a closed-event
        # run against the pre-edit payload whose failure then sits in the
        # PR's status rollup for good (issue #216).
        text = self.WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("types: [opened, reopened, synchronize, edited,"
                      " closed]", text)

    def test_the_review_job_names_the_actions_it_runs_on(self):
        # An allow-list, not `!= 'closed'`: the reviewer posts a comment
        # per run, so a deny-list would enrol it in every title and body
        # edit the moment `edited` was added — and in any trigger type
        # added later.
        text = self.WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("(github.event.action == 'opened'\n"
                      "               || github.event.action == 'reopened'\n"
                      "               || github.event.action == 'synchronize')",
                      text)
        self.assertNotIn("&& github.event.action != 'closed'\n"
                         "      && github.event.pull_request.head.repo",
                         text)

    def test_the_claim_step_gates_the_agent_step(self):
        # ADR-0032: the claim step flips ready -> in-progress and its
        # transitioned output is the dispatch idempotency verdict — the
        # paid agent step runs only on a true claim (the concurrency
        # group only queues repeat label events, it cannot dedupe them).
        # ADR-0077 moved the claim and the agent into separate jobs, so
        # the verdict crosses as the dispatch job's output.
        text = self.ASSEMBLER_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("make wo-in-progress", text)
        self.assertIn("transitioned: ${{ steps.claim.outputs.transitioned }}",
                      text)
        agent = text.split("\n  agent:\n", 1)[1].split("\n  deliver:\n")[0]
        self.assertIn("if: needs.dispatch.outputs.transitioned == 'true'",
                      agent)

    def test_only_ready_events_share_the_dispatch_concurrency_group(self):
        # A concurrency group holds ONE pending run and a newer pending
        # run replaces it, so a workflow-level group keyed on the issue
        # alone lets a later size:/risk: label event evict the pending
        # wo:ready-for-agent dispatch. Non-ready events get their own
        # group (the run id) and can never displace it.
        text = self.ASSEMBLER_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "group: assembler-${{ github.event.issue.number }}-"
            "${{ github.event.label.name == 'wo:ready-for-agent'"
            " && 'dispatch' || github.run_id }}", text)

    def test_a_failed_dispatch_flips_the_order_it_claimed(self):
        # ADR-0045: without this step a dying agent run leaves its order on
        # wo:in-progress forever. Gated on the claim's verdict, not on
        # failure() alone — a run that died before claiming the order must
        # leave its state alone (the order is still someone else's to
        # dispatch).
        text = self.ASSEMBLER_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("make wo-failed", text)
        self.assertIn("failure()", text)
        failed = text.split("make wo-failed")[0].rsplit("- name:", 1)[1]
        self.assertIn("failure()", failed)
        # A failed agent JOB is not the deliver job's failure() (ADR-0077
        # split them), so the flip names it.
        self.assertIn("needs.agent.result != 'success'", failed)
        self.assertIn("needs.dispatch.outputs.transitioned == 'true'", failed)

    def test_both_makefiles_expose_the_wo_record_target(self):
        self.assertEqual(self.recipes(self.MAKEFILE, "wo-record"),
                         self.RECORD_TARGET)
        self.assertEqual(self.recipes(self.TEMPLATE_MAKEFILE, "wo-record"),
                         [product_form(c) for c in self.RECORD_TARGET])

    def test_a_finished_dispatch_records_its_spend(self):
        # Issue #222: the ledger's success-path caller. always() — a
        # failed agent still spent money; gated on the claim's verdict
        # and on the execution file existing (the harness's own spend
        # record, never a hand-typed figure). continue-on-error — a
        # ledger refusal must not flip a finished order to wo:failed;
        # the miss shows red here and detector G reds the merge if the
        # line never lands.
        text = self.ASSEMBLER_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("make wo-record", text)
        record = text.split("make wo-record")[0].rsplit("- name:", 1)[1]
        self.assertIn("always()", record)
        self.assertIn("needs.dispatch.outputs.transitioned == 'true'", record)
        self.assertIn("needs.agent.outputs.execution_file != ''", record)
        self.assertIn("continue-on-error: true", record)

    def test_both_makefiles_expose_the_assembler_target(self):
        self.assertEqual(self.recipes(self.MAKEFILE, "assembler"),
                         self.ASSEMBLER_TARGET)
        self.assertEqual(self.recipes(self.TEMPLATE_MAKEFILE, "assembler"),
                         [product_form(c) for c in self.ASSEMBLER_TARGET])

    def test_the_assembler_workflow_names_no_command_of_its_own(self):
        text = self.ASSEMBLER_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("make assembler", text)
        for tool in ("gates.py", "validator.py", "assembler.py",
                     "budget_guard.py", "unittest"):
            self.assertNotIn(
                f"python3 {tool}", text,
                f"{tool} is invoked directly in CI; it belongs in a make"
                " target, or the two repos' CI will diverge")

    def test_the_payload_assembler_workflow_is_the_mirror_of_this_repo_s(self):
        self.assertEqual(self.PAYLOAD_ASSEMBLER_WORKFLOW.read_bytes(),
                         self.ASSEMBLER_WORKFLOW.read_bytes())

    def test_both_makefiles_expose_the_cost_report_target(self):
        self.assertEqual(self.recipes(self.MAKEFILE, "cost-report"),
                         self.COST_REPORT_TARGET)
        self.assertEqual(
            self.recipes(self.TEMPLATE_MAKEFILE, "cost-report"),
            [product_form(c) for c in self.COST_REPORT_TARGET])

    def test_the_cost_report_workflow_names_no_command_of_its_own(self):
        text = self.COST_REPORT_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("make cost-report", text)
        for tool in ("cost_report.py", "gates.py", "unittest"):
            self.assertNotIn(
                f"python3 {tool}", text,
                f"{tool} is invoked directly in CI; it belongs in a make"
                " target, or the two repos' CI will diverge")

    def test_the_payload_cost_report_workflow_is_the_mirror_of_this_repo_s(self):
        self.assertEqual(self.PAYLOAD_COST_REPORT_WORKFLOW.read_bytes(),
                         self.COST_REPORT_WORKFLOW.read_bytes())

    def test_both_makefiles_expose_the_gate_digest_target(self):
        self.assertEqual(self.recipes(self.MAKEFILE, "gate-digest"),
                         self.GATE_DIGEST_TARGET)
        self.assertEqual(
            self.recipes(self.TEMPLATE_MAKEFILE, "gate-digest"),
            [product_form(c) for c in self.GATE_DIGEST_TARGET])

    def test_the_gate_digest_workflow_names_no_command_of_its_own(self):
        text = self.GATE_DIGEST_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("make gate-digest", text)
        for tool in ("gate_digest.py", "gates.py", "unittest"):
            self.assertNotIn(
                f"python3 {tool}", text,
                f"{tool} is invoked directly in CI; it belongs in a make"
                " target, or the two repos' CI will diverge")

    def test_the_payload_gate_digest_workflow_is_the_mirror_of_this_repo_s(self):
        self.assertEqual(self.PAYLOAD_GATE_DIGEST_WORKFLOW.read_bytes(),
                         self.GATE_DIGEST_WORKFLOW.read_bytes())

    def test_the_assembler_gate_is_the_owner_and_the_ready_label(self):
        """ADR-0032's two security invariants, pinned physically in the
        workflow: the job runs only for wo:ready-for-agent applied by the repo
        owner, and the agent step skips gracefully with no credential (never
        a fabricated run). Either credential satisfies the gate — an API key
        or a subscription OAuth token (claude setup-token; the operator's
        Max plan mints no API key), and the action receives both inputs."""
        text = self.ASSEMBLER_WORKFLOW.read_text(encoding="utf-8")
        # On the dispatch job's own if:, not the whole file — the label
        # clause also sits in the concurrency group, which gates nothing.
        gate = job_if(workflow_jobs(text)["dispatch"])
        self.assertIn("github.event.label.name == 'wo:ready-for-agent'", gate)
        self.assertIn(
            "github.event.sender.login =="
            " (vars.FACTORY_OWNER_LOGIN || github.repository_owner)", gate)
        self.assertIn(
            "(env.ANTHROPIC_API_KEY != '' ||"
            " env.CLAUDE_CODE_OAUTH_TOKEN != '')", text)
        self.assertIn(
            "claude_code_oauth_token:"
            " ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}", text)

    def test_the_assembler_owner_is_the_override_or_the_repo_owner(self):
        """#2105: an org-owned repo's github.repository_owner is the org,
        which never applies a label, so the job gate and the owner fed to
        assembler.actor_is_owner both read vars.FACTORY_OWNER_LOGIN first
        and fall back to the repo owner — in the root workflow and the
        payload a stamped repo runs. A bare repository_owner comparison
        left anywhere would leave an org repo never dispatching."""
        expression = "vars.FACTORY_OWNER_LOGIN || github.repository_owner"
        for workflow in (self.ASSEMBLER_WORKFLOW,
                         self.PAYLOAD_ASSEMBLER_WORKFLOW):
            with self.subTest(workflow=workflow):
                text = workflow.read_text(encoding="utf-8")
                self.assertIn(
                    f"github.event.sender.login == ({expression})", text)
                self.assertIn(
                    f"FACTORY_REPO_OWNER: ${{{{ {expression} }}}}", text)
                self.assertNotIn("== github.repository_owner", text)
                self.assertNotIn("${{ github.repository_owner }}", text)

    def test_the_assembler_gate_honors_the_circuit_breaker(self):
        """ADR-0034's monthly breaker: cost-report.yml sets the
        FACTORY_PAUSED repo variable, and the dispatch job is its one
        reader — without this term the breaker is a variable nobody
        reads and the documented repo-wide pause is inert."""
        text = self.ASSEMBLER_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("vars.FACTORY_PAUSED != 'true'", text)

    def test_both_makefiles_expose_the_cost_check_target(self):
        self.assertEqual(self.recipes(self.MAKEFILE, "cost-check"),
                         self.COST_CHECK_TARGET)
        self.assertEqual(
            self.recipes(self.TEMPLATE_MAKEFILE, "cost-check"),
            [product_form(c) for c in self.COST_CHECK_TARGET])

    def test_the_dispatch_job_checks_the_cap_before_it_claims(self):
        """ADR-0136 (#2312): the cap is checked where the money is spent.
        The dispatch job runs `make cost-check` (the current month,
        judged now) ahead of the claim, with no continue-on-error, so a
        PAUSE verdict fails the job before any order leaves ready and
        the agent and deliver jobs never run."""
        dispatch = workflow_jobs(
            self.ASSEMBLER_WORKFLOW.read_text(encoding="utf-8"))["dispatch"]
        self.assertIn("run: make cost-check", dispatch)
        self.assertLess(dispatch.index("make cost-check"),
                        dispatch.index("make wo-in-progress"))
        at = dispatch.index("make cost-check")
        end = dispatch.find("- name:", at)
        check_step = dispatch[dispatch.rindex("- name:", 0, at):
                              end if end != -1 else None]
        self.assertNotIn("continue-on-error", check_step)
        self.assertNotIn("if:", check_step)

    def test_the_cost_report_workflow_clears_the_breaker_under_the_cap(self):
        """ADR-0034's breaker is MONTHLY: a new month opening under the
        cap must clear FACTORY_PAUSED (the resume leg) — without it the
        variable latches true forever and the first breach pauses
        dispatch permanently."""
        text = self.COST_REPORT_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("gh variable set FACTORY_PAUSED --body false", text)

    def test_the_agent_action_is_pinned_by_sha(self):
        """The dispatch job holds write scopes and the API key, so its
        third-party action must change only by reviewed commit — a mutable
        tag re-point is a same-day, unreviewed change to the factory's most
        privileged surface. (The byte-mirror test above extends the pin to
        the payload copy.)"""
        text = self.ASSEMBLER_WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            text, r"uses: anthropics/claude-code-action@[0-9a-f]{40}")


class TestRunSteps(unittest.TestCase):
    """workflow_parse.run_steps — the stdlib extractor the run-step
    invariant is built on (sibling of make_parse.make_recipe)."""

    def test_inline_and_block_forms_are_both_extracted(self):
        text = ("jobs:\n  a:\n    steps:\n"
                "      - run: make check\n"
                "      - name: glue\n"
                "        run: |\n"
                "          set +e\n"
                "          make check > findings.txt 2>&1\n"
                "      - run: make review\n")
        self.assertEqual(workflow_parse.run_steps(text), [
            "make check",
            "set +e\nmake check > findings.txt 2>&1",
            "make review"])

    def test_a_block_keeps_comments_and_drops_blank_lines(self):
        text = ("      - run: |\n"
                "          # why this step exists\n"
                "\n"
                "          gh variable set X --body true\n"
                "      - run: make check\n")
        self.assertEqual(workflow_parse.run_steps(text), [
            "# why this step exists\ngh variable set X --body true",
            "make check"])

    def test_a_dedent_ends_the_block(self):
        text = ("        run: |\n"
                "          git push\n"
                "      - name: next step\n"
                "        run: make check\n")
        self.assertEqual(workflow_parse.run_steps(text),
                         ["git push", "make check"])

    def test_a_sibling_key_ends_a_dash_form_block(self):
        # For a `- run: |` sequence item the block's boundary is the KEY
        # column, not the dash column — otherwise a trailing sibling key
        # (env:, if:) is swallowed into the step body.
        text = ("      - run: |\n"
                "          git push\n"
                "        env:\n"
                "          TOKEN: x\n")
        self.assertEqual(workflow_parse.run_steps(text), ["git push"])

    def test_a_chomping_indicator_still_opens_a_block(self):
        # `|-`/`|+`/`>` variants must not degrade into a phantom inline
        # step whose body lines are never inspected.
        text = ("        run: |-\n"
                "          make check\n")
        self.assertEqual(workflow_parse.run_steps(text), ["make check"])


class TestWorkflowRunStepInvariant(unittest.TestCase):
    """Every run step in every workflow OPENS with `make` or a named,
    reasoned allowlist entry — enumeration was the old guard's hole: a
    tool absent from a denylist could drift CI from `make check`. Step
    identity is the first non-comment line, so an allowlisted opener
    admits the rest of its block; the denylist tests above stay as the
    depth guard inside those blocks (they scan whole workflow texts for
    named tools). Together they are the structural closure over all of
    .github/workflows/."""

    WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
    EXPECTED = {"assembler.yml", "charter-replay.yml", "cost-report.yml",
                "design.yml", "gate-digest.yml", "npx-branch.yml",
                "pages.yml", "release.yml", "sweeps.yml", "validator.yml"}

    # Each entry is a step's first non-comment line, exact. Each is a
    # deliberate hole in the make-only invariant and carries the reason it
    # stays true. An entry admits the whole step it opens, so re-review the
    # full block whenever an allowlisted step changes.
    ALLOWED = {
        "charter-replay.yml": (
            # this-repo-only, never mirrored: the replay deliberately
            # lives outside the Makefile (paid model runs, manual only);
            # the CLI version rides in env from the pinned dispatch input
            'npm install -g "@anthropic-ai/claude-code@${CLI_VERSION}"',
            # the replay invocation: builds argv from the dispatch inputs
            'args=(--model "$MODEL" --record)',
        ),
        "sweeps.yml": (
            # this-repo-only sweep tools — same reason charter-replay is
            # exempt: never mirrored into a stamped repo's CI
            "python3 tools/sweeps.py ensure-labels",
            "python3 tools/sweeps.py label-drift",
            "python3 tools/sweeps.py reconcile",
            "python3 tools/sweeps.py sentry --payload sentry.json",
            # shell glue: names the missing-secret cause, then fetches the
            # Sentry payload with the token passed on stdin, never argv
            'if [ -z "${SENTRY_TOKEN}" ]; then',
        ),
        "cost-report.yml": (
            # the compute/mutate boundary (workflow header comment): gh
            # mutations stay in YAML, never in a make target
            'url=$(gh issue create --title "$REPORT_TITLE" --body'
            ' "$REPORT_BODY")',
            # the goal metrics (#2347): a root-only tool, so no make target
            # (the Makefile is mirrored and stamped repos lack the tool);
            # the step's hashFiles guard skips it in a stamped repo, and
            # the tool's only write is the --append ledger row
            'python3 tools/goal_metrics.py --markdown --append'
            ' docs/factory/goal-metrics.jsonl > "$RUNNER_TEMP/goal.md"',
            # the breach leg: names the missing-token cause, then flips
            # FACTORY_PAUSED on
            'if [ -z "${GH_TOKEN}" ]; then',
            # the resume leg: the same gh-mutation boundary, opposite
            # direction — clears FACTORY_PAUSED once a new month's spend
            # is back under the cap
            'if [ -n "${GH_TOKEN}" ]; then',
            # git mutation glue (ADR-0136): writes the pause state the
            # report step composed and commits it for the cloud routines
            # (the make target computes, the YAML mutates)
            """printf '%s\\n' "$PAUSE_STATE" > docs/factory/pause.json""",
            # that push starts no workflow (GITHUB_TOKEN), so the new
            # tip's `check` is dispatched by name (ADR-0138), as
            # gate-digest does
            "gh workflow run validator.yml",
        ),
        "npx-branch.yml": (
            # this-repo-only, never mirrored, like sweeps: the build tool
            # ships in no stamped repo, so it has no make target
            'python3 tools/npx_bundle.py build "$RUNNER_TEMP/npx"',
            # git mutation glue (ADR-0120): commits and force-pushes the
            # tree the build step just wrote (the tool computes, the YAML
            # mutates)
            "git init -q -b npx",
        ),
        "pages.yml": (
            # this-repo-only, never mirrored, like npx-branch: it publishes
            # this repo's own page, a build rather than a check, so it has
            # no make target
            "python3 tools/assembly_line.py . --publish _site",
        ),
        "gate-digest.yml": (
            # git mutation glue: commits the ledger rows `make gate-digest`
            # just wrote (the make target computes, the YAML mutates)
            'git config user.name "github-actions[bot]"',
            # the push above starts no workflow (GITHUB_TOKEN), so the
            # new tip's `check` is dispatched by name (ADR-0138) — a gh
            # mutation, which the compute/mutate boundary keeps in YAML
            "gh workflow run validator.yml",
        ),
        "release.yml": (
            # this-repo-only, never mirrored: the release decision is a
            # root-only tool, so no make target (ADR-0143); it computes,
            # the YAML mutates
            "python3 tools/release_due.py --apply",
            # git mutation glue: commits and force-pushes release/auto
            'git config user.name "github-actions[bot]"',
            # the PR's own `check` (WO-0030): a GITHUB_TOKEN PR raises no
            # pull_request event, so the validator is dispatched by name
            'gh workflow run validator.yml -f pr="$NUMBER"',
            # the merge, pinned to the head `check` judged -- a gh
            # mutation, which the compute/mutate boundary keeps in YAML
            'gh pr merge "$NUMBER" --squash --delete-branch'
            ' --match-head-commit "$SHA"',
            # the merge's push starts no workflow (GITHUB_TOKEN), so main's
            # new tip gets its `check` (ADR-0138) and rebuilds the npx branch
            "gh workflow run validator.yml",
            "gh workflow run npx-branch.yml",
            # closes the release PR's tracker issue (#2480): a gh read
            # feeding a gh mutation, nothing to compute in make
            'for issue in $(gh pr view "$NUMBER" --json closingIssuesReferences'
            " --jq '.closingIssuesReferences[].number'); do",
        ),
        "validator.yml": (
            # check's record of the commit it judges (ADR-0138): one git
            # read written as a step output before any PR code runs
            'echo "sha=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"',
            # check-on-head (ADR-0138): validates the judged sha, then
            # posts check's verdict onto it through the Checks API — a gh
            # mutation in a job that runs no code, nothing to move to make
            '[[ "$JUDGED" =~ ^[0123456789abcdef]{40}$ ]] || { echo'
            ' "::error::check recorded no readable commit"; exit 1; }',
            # shell glue capturing `make check`'s output for the review
            # job; the command underneath is still make, and pipefail keeps
            # its exit code the gate's (ADR-0098)
            "set -o pipefail",
            # the check job's hand-off (ADR-0098): file glue writing the
            # captured output as the job's one output under a random
            # delimiter — no repo tool, nothing to move into make
            "delim=\"findings-$(od -An -N16 -tx1 /dev/urandom"
            " | tr -d ' \\n')\"",
            # the review job's data step (ADR-0098): writes the handed-over
            # text to a file in a step with no secret, deliberately not a
            # make target — make imports its env as make variables
            "printf '%s' \"$HANDED_OVER\" > \"$RUNNER_TEMP/findings.txt\"",
        ),
        "assembler.yml": (
            # the gate-3 hand-off (WO-0030): GITHUB_TOKEN-authored PRs
            # raise no pull_request events, so the validator is dispatched
            # by name — a gh mutation, which the compute/mutate boundary
            # keeps in YAML (the PR number it consumes comes from
            # `make find-pr`, the tested authority)
            "gh workflow run validator.yml -f pr=${{ steps.find.outputs.pr }}",
            # the spend row's push starts no workflow (GITHUB_TOKEN), so
            # main's new tip gets its `check` by a dispatch with no `pr`
            # (ADR-0138) — the same gh-mutation boundary
            "gh workflow run validator.yml",
            # git mutation glue (WO-0031): pushes the spend row `make
            # wo-record` just appended from a fresh origin/main worktree —
            # the deliver step fetched the order's branch into this repo,
            # and only the appended row may travel to main
            'git config user.name "github-actions[bot]"',
            # the agent job's hand-off packaging (ADR-0077): file glue
            # with no repo tool in it, deliberately — after the agent step
            # the workspace (Makefile included) is the agent's, so a make
            # target here would run agent-edited code
            'mkdir -p "$HANDOFF"',
            # the deliver job's one push and PR (ADR-0077): git and gh
            # mutations, which the compute/mutate boundary keeps in YAML;
            # the branch comes from `make assembler`, the tested authority
            'git fetch --no-tags "$HANDOFF/handoff.bundle"'
            ' "refs/heads/$BRANCH:refs/heads/$BRANCH"',
        ),
    }

    def test_every_run_step_is_make_or_allowlisted(self):
        # .yaml counts too — GitHub accepts both suffixes, and a workflow
        # invisible to this scan is a hole in the invariant.
        paths = sorted(list(self.WORKFLOWS.glob("*.yml"))
                       + list(self.WORKFLOWS.glob("*.yaml")))
        names = {path.name for path in paths}
        self.assertEqual(self.EXPECTED, names,
                         "workflow set drifted from EXPECTED")
        for path in paths:
            text = path.read_text(encoding="utf-8")
            allowed = self.ALLOWED.get(path.name, ())
            for step in offending_run_steps(text, allowed):
                self.fail(f"{path.name}: run step neither goes through"
                          f" make nor is allowlisted:\n{step}")
            all_steps = offending_run_steps(text, ())
            first_lines = {
                next((line.strip() for line in step.splitlines()
                      if line.strip() and not line.strip().startswith("#")),
                     "")
                for step in all_steps
            }
            for entry in allowed:
                self.assertIn(
                    entry, first_lines,
                    f"{path.name}: stale ALLOWED entry matches no step: "
                    f"{entry!r}")

    def test_the_helper_flags_a_drifting_step(self):
        # The guard itself, not just the current tree: a tool invoked
        # directly must surface even when no denylist names it.
        text = "jobs:\n  x:\n    steps:\n      - run: python3 gates.py\n"
        self.assertEqual(offending_run_steps(text), ["python3 gates.py"])

    def test_an_allowlisted_first_line_admits_only_that_step(self):
        text = ("      - run: |\n"
                "          set +e\n"
                "          make check\n"
                "      - run: python3 gates.py\n")
        self.assertEqual(offending_run_steps(text, ("set +e",)),
                         ["python3 gates.py"])


class TestMainSummary(cli_contract.ReportContract, unittest.TestCase):
    """gates.main against the real repo — the most load-bearing summary in
    the repo (CI greps `gates: 0 problem(s)`), pinned through the shared
    epilogue. Live-tree run, same precedent as test_factory_init's
    TestAcceptanceStampRealRepo."""

    summary_line = "gates: 0 problem(s)"

    def clean_cli(self):
        return cli_contract.capture(gates.main, [])


class TestSelftest(unittest.TestCase):
    def test_the_selftest_flag_still_runs_through_gates_py(self):
        """`python3 gates.py --selftest` is the spelling both Makefiles,
        CI and CLAUDE.md use; the fixtures moving out (#784) must not
        change it."""
        repo = Path(__file__).resolve().parent.parent
        result = subprocess.run(
            [sys.executable, str(repo / "tools" / "gates.py"), "--selftest"],
            cwd=repo, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "selftest: ok\n")

    def test_an_unknown_argument_is_refused_not_ignored(self):
        """A mistyped `--selftst` used to run the real gates and exit 0,
        so the self-test the caller asked for silently never ran."""
        repo = Path(__file__).resolve().parent.parent
        for argv in (["--selftst"], ["--verbose"], ["x", "--selftest"]):
            with self.subTest(argv=argv):
                result = subprocess.run(
                    [sys.executable, str(repo / "tools" / "gates.py"), *argv],
                    cwd=repo, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertNotIn("problem(s)", result.stdout)
                self.assertIn("unknown argument", result.stderr)

    def test_help_prints_usage_and_exits_zero(self):
        """`gates.py --help` is a request, not a mistyped flag: usage on
        stdout, exit 0, and the real gates do not run."""
        repo = Path(__file__).resolve().parent.parent
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                result = subprocess.run(
                    [sys.executable, str(repo / "tools" / "gates.py"), flag],
                    cwd=repo, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage: python3 tools/gates.py [--selftest]",
                              result.stdout)
                self.assertNotIn("problem(s)", result.stdout)

    def test_selftest_passes(self):
        self.assertEqual(fixtures.selftest(), 0)

    def test_selftest_fails_when_f_misses_the_planted_effort(self):
        """The F fixture plants a bad effort value; an F that stopped
        reporting it must turn the selftest red."""
        real = gates.check_config_shape

        def blind(root):
            return [p for p in real(root) if "effort" not in p]
        with mock.patch.object(gates, "check_config_shape", blind), \
                mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(fixtures.selftest(), 1)

    def test_selftest_fails_when_p_misses_a_deleted_record(self):
        """The P fixture deletes a record; a P that stopped reporting a
        deletion must turn the selftest red, and so must a P that fired
        on a PR adding records only."""
        real = gates.check_eval_append_only

        def blind(root, env=None):
            return [p for p in real(root, env) if "deleted" not in p]
        code, labels = self._selftest_failures(
            "check_eval_append_only", blind)
        self.assertEqual((code, labels), (1, {"P"}))

        def noisy(root, env=None):
            return real(root, env) or ["P: noise"]
        code, labels = self._selftest_failures(
            "check_eval_append_only", noisy)
        self.assertEqual((code, labels), (1, {"P append"}))

    def _selftest_failures(self, name, replacement):
        """Run the selftest with gates.NAME replaced; return its exit code
        and the labels of the rows that failed."""
        with mock.patch.object(gates, name, replacement), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            code = fixtures.selftest()
        labels = {line.split(":", 1)[0]
                  for line in out.getvalue().splitlines()
                  if not line.startswith("selftest:")}
        return code, labels

    def test_selftest_fails_when_the_date_checks_compare_the_raw_string(self):
        """The empty-date dodge rows: a _grandfathered that compared the
        raw frontmatter string (the pre-#1018 shape) grandfathers an empty
        date, and each of O, M and H's own row must go red. The quoted-date
        rows no longer go red: parse_frontmatter strips one pair of
        quotes (#1954) before _grandfathered sees the value."""
        def raw(date, cutoff):
            return isinstance(date, str) and date < cutoff
        code, labels = self._selftest_failures("_grandfathered", raw)
        self.assertEqual(code, 1)
        self.assertEqual(labels,
                         {"O empty date", "M empty date", "H empty date"})

    def test_selftest_fails_when_the_date_checks_drop_the_iso_match(self):
        """The empty-date dodge rows: a _grandfathered that strips the
        quotes but compares the bare string (no ISO match) grandfathers an
        empty date, and each of O, M and H's empty-date row must go red
        while the quoted rows stay green."""
        def no_iso(date, cutoff):
            if not isinstance(date, str):
                return False
            value = date.strip().strip("\"'").strip()
            return value < cutoff
        code, labels = self._selftest_failures("_grandfathered", no_iso)
        self.assertEqual(code, 1)
        self.assertEqual(labels,
                         {"O empty date", "M empty date", "H empty date"})

    def test_selftest_fails_when_a_zero_count_names_the_unknown(self):
        """The zero-count row: a _names_unknown that ignored the zero
        count (the pre-ADR-0108 shape) reads "0 NOT RUN" as naming, and
        only the H zero-count row must go red."""
        def ignores_zero(line):
            return bool(gates.SUMMARY_UNKNOWN_TERM.search(line))
        code, labels = self._selftest_failures("_names_unknown", ignores_zero)
        self.assertEqual(code, 1)
        self.assertEqual(labels, {"H zero count", "H none skipped"})

    def test_selftest_fails_when_the_zero_vocabulary_narrows(self):
        """The none-skipped row: a SUMMARY_ZERO_COUNT narrowed to the digit,
        or to the digit and "zero", reads "none skipped" as naming the
        unknown kind, and only the H none-skipped row must go red."""
        source = gates.SUMMARY_ZERO_COUNT.pattern
        full = "(?:0|zero|no|none|nothing)"
        self.assertEqual(source.count(full), 1)
        for narrowed in ("(?:0)", "(?:0|zero)"):
            with self.subTest(narrowed=narrowed):
                regex = re.compile(source.replace(full, narrowed),
                                   gates.SUMMARY_ZERO_COUNT.flags)
                code, labels = self._selftest_failures(
                    "SUMMARY_ZERO_COUNT", regex)
                self.assertEqual(code, 1)
                self.assertEqual(labels, {"H none skipped"})


class TestStalenessDirectoryCache(unittest.TestCase):
    def test_check_staleness_lists_each_directory_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            for i in range(5):
                (docs / f"t{i}.md").write_text("# Target\n", encoding="utf-8")
            (docs / "index.md").write_text(
                "\n".join(f"- [t{i}](t{i}.md)" for i in range(5)) + "\n",
                encoding="utf-8")
            real_listdir = os.listdir
            seen = []

            def counting(path):
                seen.append(Path(path))
                return real_listdir(path)

            with mock.patch("os.listdir", side_effect=counting):
                self.assertEqual(gates.check_staleness(root), [])
            self.assertEqual(len(seen), len(set(seen)), seen)


if __name__ == "__main__":
    unittest.main()
