"""knowledge_plane seam tests (ADR-0037): the typed-ID token grammar,
the dispatch-plane row grammar, the run walk, and repo_root — asserted
at the seam's own interface instead of once per caller suite.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import knowledge_plane
from knowledge_plane import (ADR_TOKEN, CLOSES_TOKEN, FIELD_LIMIT,
                             active_runs,
                             PRD_TOKEN, ROW, WO_TOKEN, Fence,
                             breakdown_files, breakdown_rows, fenced,
                             local_link_targets, parse_row,
                             parse_run, repo_path, repo_root, resolve_link,
                             refused, run_dirs,
                             sanitize, unfenced)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frontmatter_shapes import SHAPES  # noqa: E402
import locked  # noqa: E402


class TestTokens(unittest.TestCase):
    def test_typed_id_tokens_match_only_the_four_digit_form(self):
        for token, text in ((WO_TOKEN, "WO-0012"), (PRD_TOKEN, "PRD-0001"),
                            (ADR_TOKEN, "ADR-0034")):
            with self.subTest(text=text):
                self.assertTrue(token.search(f"see {text} here"))
                self.assertFalse(token.search(text[:-1]))  # three digits
                self.assertFalse(token.search(f"X{text}"))  # word boundary

    def test_closes_token_captures_the_issue_number(self):
        for text in ("Closes #12", "closes: #12", "Fixes   #12",
                     "resolved #12"):
            with self.subTest(text=text):
                match = CLOSES_TOKEN.search(text)
                self.assertEqual(match.group(1), "12")
        self.assertIsNone(CLOSES_TOKEN.search("enclosed #12"))


class TestParseRow(unittest.TestCase):
    """The breakdown row as one parsed record (issue #737): every
    dispatch-plane reader takes its fields from parse_row or
    breakdown_rows, so 'is this a row, and what does it say' has one
    answer — the per-line accessors it composes have no other caller."""

    FULL = ("- [ ] **WO-0017** gate-queue digest — size:S,"
            " blocked by: WO-0001, WO-0003 (PRD-0001 §Solution)"
            " (tracker: #245)")

    def test_a_full_row_parses_to_every_field(self):
        self.assertEqual(parse_row(self.FULL), {
            "text": self.FULL, "wo": "WO-0017", "done": False,
            "issue": 245, "size": "S", "title": "gate-queue digest",
            "blockers": ["WO-0001", "WO-0003"], "unreadable": None,
            "pre_ledger": False, "prd_ids": ["PRD-0001"]})

    def test_checked_rows_across_every_bullet_and_indent(self):
        for line in ("- [x] WO-0002 done", "- [X] WO-0002 done",
                     "-\t[x] WO-0002 done", "+ [x] WO-0002 done",
                     "* [x] WO-0002 done", "  - [x] WO-0002 indented"):
            with self.subTest(line=line):
                row = parse_row(line)
                self.assertEqual((row["wo"], row["done"]), ("WO-0002", True))
        self.assertFalse(parse_row("- [ ] WO-0002 open")["done"])

    def test_prose_sub_bullets_and_malformed_boxes_are_not_rows(self):
        # ROW requires whitespace after the box, so a checked box glued
        # to its text is no row — done or otherwise.
        for line in ("WO-0002 in prose", "  - Accept: cites WO-0002",
                     "  - Notes: WO-0002 (PRD-0001 §Solution) (tracker: #7)",
                     "## WO-0002 heading", "- [ballot] WO-0002",
                     "-[x] WO-0002 t", "text - [x] WO-0002 t", "",
                     "- [x]a WO-0002 no space after the box",
                     "- [x]**WO-0003** bold straight after the box",
                     "A note about the mark. (pre-ledger)"):
            with self.subTest(line=line):
                self.assertIsNone(parse_row(line))

    def test_the_first_token_is_the_work_order_and_may_be_absent(self):
        line = "- [ ] **WO-0002** thing (PRD-0001 §2) after WO-0001"
        self.assertEqual(parse_row(line)["wo"], "WO-0002")
        self.assertEqual(parse_row(line)["blockers"], [])
        self.assertIsNone(parse_row("- [ ] anonymous work")["wo"])

    def test_blocked_by_reads_case_insensitively_and_from_sub_bullets(self):
        # #1997
        self.assertEqual(parse_row(
            "- [ ] **WO-0002** polish — size:M, Blocked by: WO-0001")
            ["blockers"], ["WO-0001"])
        rows = breakdown_rows(["- [ ] **WO-0002** polish — size:M",
                               "  - Accept: ok, mentions WO-0005",
                               "  - Blocked by: WO-0001, WO-0003",
                               "- [ ] **WO-0004** next"])
        self.assertEqual(rows[0]["blockers"], ["WO-0001", "WO-0003"])
        self.assertEqual(rows[1]["blockers"], [])

    def test_a_parenthetical_mid_clause_does_not_end_the_clause(self):
        # #2327: the clause stopped at the first "(", so a note on one
        # blocker dropped every blocker after it, and the planner
        # dispatched the row before its dependency.
        row = parse_row("- [ ] **WO-0002** t — size:S, blocked by: WO-0001"
                        " (the export API), WO-0003 (PRD-0001 §2)"
                        " (tracker: #7)")
        self.assertEqual((row["blockers"], row["unreadable"]),
                         (["WO-0001", "WO-0003"], None))
        rows = breakdown_rows(["- [ ] **WO-0002** t — size:M",
                               "  - Blocked by: WO-0001 (API), WO-0003"])
        self.assertEqual(rows[0]["blockers"], ["WO-0001", "WO-0003"])
        # Prose after a trailing citation is still no part of the clause.
        self.assertEqual(parse_row(
            "- [ ] **WO-0064** t — blocked by: WO-0058 (PRD-0001 §2) —"
            " tracked at issue #518")["unreadable"], None)
        # A parenthetical names nothing, even a work order, and an
        # unclosed one still ends the clause, as before.
        self.assertEqual(parse_row(
            "- [ ] **WO-0002** t — blocked by: WO-0001 (see WO-0009)")
            ["blockers"], ["WO-0001"])
        self.assertEqual(parse_row(
            "- [ ] **WO-0002** t — blocked by: WO-0001 (unclosed, WO-0009")
            ["blockers"], ["WO-0001"])

    def test_a_nested_parenthetical_does_not_hide_the_next_blocker(self):
        # The clause resumed at the inner ")", so the outer note's tail
        # read as no separator and WO-0003 was dropped, unflagged.
        row = parse_row("- [ ] **WO-0002** t — blocked by: WO-0001"
                        " (the (old) API), WO-0003 (tracker: #4)")
        self.assertEqual((row["blockers"], row["unreadable"]),
                         (["WO-0001", "WO-0003"], None))
        self.assertEqual(parse_row(
            "- [ ] **WO-0002** t — blocked by: WO-0001 (a (b, WO-0009")
            ["blockers"], ["WO-0001"])

    def test_an_unbalanced_nested_parenthetical_keeps_the_next_blocker(self):
        # Regression from #2369: the depth count never closed `(needs (x)`
        # and ended the clause, dropping WO-0002 silently; the first ")"
        # still closes it, as it did before.
        row = parse_row("- [ ] **WO-0003** t — Blocked by: WO-0001"
                        " (needs (x), WO-0002")
        self.assertEqual((row["blockers"], row["unreadable"]),
                         (["WO-0001", "WO-0002"], None))

    def test_and_continues_the_list_in_any_case(self):
        # BLOCKED_BY matches `Blocked by:` in any case; the separators
        # read only a lowercase `and`.
        for line in ("- [ ] **WO-0002** t — Blocked by: WO-0001 (API)"
                     " And WO-0003",
                     "- [ ] **WO-0002** t — Blocked by: WO-0001 AND WO-0003"):
            row = parse_row(line)
            self.assertEqual((row["blockers"], row["unreadable"]),
                             (["WO-0001", "WO-0003"], None), line)

    def test_unreadable_blockers_are_named_not_dropped(self):
        def row(clause):
            return parse_row(f"- [ ] **WO-0002** t — size:S, blocked by:"
                             f" {clause} (PRD-0001 §2) (tracker: #7)")
        for clause in ("WO-0001", "WO-0001, WO-0003", "WO-0001 and WO-0003",
                       "WO-0001; WO-0003", "—", "-", ""):
            with self.subTest(clause=clause):
                self.assertIsNone(row(clause)["unreadable"])
        for clause, unreadable, blockers in (
                ("Export API", "Export API", []), ("WO-001", "WO-001", []),
                ("WO-0001, Export API", "Export API", ["WO-0001"])):
            with self.subTest(clause=clause):
                self.assertEqual(
                    (row(clause)["unreadable"], row(clause)["blockers"]),
                    (unreadable, blockers))

    def test_tracker_title_and_size_are_optional(self):
        row = parse_row("- [ ] WO-0008 unmirrored row (PRD-0001 §Solution)")
        self.assertEqual((row["issue"], row["title"], row["size"]),
                         (None, None, None))
        self.assertEqual(parse_row("- [x] **WO-0002** labels.json +"
                                   " label-sync")["title"],
                         "labels.json + label-sync")

    def test_pre_ledger_is_a_trailing_mark_only(self):
        for line, marked in (
                ("- [x] **WO-0002** l — size:S (PRD-0001 §Solution)"
                 " (tracker: #107) (pre-ledger)", True),
                ("- [x] WO-0002 two (PRD-0001) (pre-ledger)  ", True),
                ("- [x] WO-0020 document the (pre-ledger) annotation"
                 " (PRD-0001 §Solution) (tracker: #150)", False),
                ("- [x] WO-0001 one (PRD-0001) (tracker: #106)", False)):
            with self.subTest(line=line):
                self.assertEqual(parse_row(line)["pre_ledger"], marked)

    def test_breakdown_rows_numbers_rows_and_skips_prose(self):
        lines = ["# Breakdown", "- [x] WO-0001 one (PRD-0001 §A)",
                 "  - Notes: WO-0001 follows WO-0009",
                 "- [ ] anonymous", "- [ ] WO-0002 two"]
        self.assertEqual(
            [(row["lineno"], row["wo"]) for row in breakdown_rows(lines)],
            [(2, "WO-0001"), (4, None), (5, "WO-0002")])

    def test_breakdown_rows_skip_a_row_quoted_in_a_fence(self):
        lines = ["- [x] WO-0001 one", "```md", "- [ ] <Item> — template",
                 "```", "- [ ] WO-0002 two"]
        self.assertEqual(
            [(row["lineno"], row["wo"]) for row in breakdown_rows(lines)],
            [(1, "WO-0001"), (5, "WO-0002")])

    def test_an_indented_row_ends_the_row_above_it(self):
        # A nested checkbox is its own row: the dependency it names must
        # not be read as the parent's (_row_block stops at any row).
        lines = ["- [ ] WO-0001 one", "  - [ ] WO-0002 two (blocked by: WO-0001)"]
        rows = breakdown_rows(lines)
        self.assertEqual([r["wo"] for r in rows], ["WO-0001", "WO-0002"])
        self.assertEqual(rows[0]["blockers"], [])
        self.assertEqual(rows[0]["block"], "- [ ] WO-0001 one")

    def test_alignment_with_the_completion_grammar(self):
        # protocol._CHECKBOX is a separate owner by design — it captures
        # the box contents and protocol.py stays factory-agnostic — but
        # must agree with ROW about what a checkbox line IS, else stage
        # completion and dispatch disagree about the same line. It is the
        # only other owner left; ADR-0058 retired the third.
        import protocol
        agree = ("- [x] WO-0002 t", "-\t[x] WO-0002 t", "+ [x] WO-0002 t")
        disagree = ("-[x] WO-0002 t",)
        for line in agree:
            with self.subTest(line=line, expect=True):
                self.assertTrue(ROW.match(line))
                self.assertTrue(protocol._CHECKBOX.search(line))
        for line in disagree:
            with self.subTest(line=line, expect=False):
                self.assertFalse(ROW.match(line))
                self.assertFalse(protocol._CHECKBOX.search(line))


class TestRunDirs(unittest.TestCase):
    def test_docs_root_plus_feature_and_fix_dirs_in_sorted_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("docs", "docs/features/b", "docs/features/a",
                        "docs/fixes/z"):
                (root / rel).mkdir(parents=True)
            (root / "docs/features/not-a-dir.md").write_text(
                "x", encoding="utf-8")
            self.assertEqual(
                run_dirs(root),
                [root / "docs", root / "docs/features/a",
                 root / "docs/features/b", root / "docs/fixes/z"])

    def test_a_non_utf8_breakdown_is_skipped_and_reported(self):
        # Issue #1879: a bare read_text raised UnicodeDecodeError into
        # the dashboard, sweeps and decompose_signals.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs/features/x").mkdir(parents=True)
            (root / "docs/features/x/breakdown.md").write_bytes(
                b"- [ ] **S1** caf\xe9\n")
            problems = []
            self.assertEqual(list(breakdown_files(root, problems)), [])
            self.assertEqual(len(problems), 1, problems)
            self.assertTrue(problems[0].startswith(
                "cannot read docs/features/x/breakdown.md:"), problems)
            self.assertEqual(list(breakdown_files(root)), [])

    def test_a_locked_parent_is_a_problem_and_the_rest_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("docs/features/a", "docs/fixes/z"):
                (root / rel).mkdir(parents=True)
                (root / rel / "breakdown.md").write_text("# B\n", encoding="utf-8")
            for silent, lock in locked.both(root / "docs/features"):
                with self.subTest(silent=silent):
                    problems = []
                    with lock:
                        found = list(breakdown_files(root, problems))
                        with self.assertRaises(PermissionError):
                            list(breakdown_files(root))
                    self.assertEqual(found, [(root / "docs/fixes/z/breakdown.md", ["# B"])])
                    self.assertEqual(problems, [
                        f"cannot read docs/features: [Errno 13] Permission denied: '{root / 'docs/features'}'"])

    def test_a_folder_is_refused_when_either_listing_or_entering_it_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path in (tmp, f"{tmp}/none", f"{tmp}/none/x"):
                self.assertIsNone(refused(path))
            for call, err in (("stat", PermissionError(13, "no")), ("scandir", PermissionError(13, "no")),
                              ("stat", OSError(40, "loop"))):
                with self.subTest(call, err=err), mock.patch.object(knowledge_plane.os, call, side_effect=err):
                    found = refused(tmp)
                self.assertEqual((type(found), found.errno), (type(err), err.errno))

    def test_a_folder_that_lists_but_cannot_be_entered_is_unlisted(self):
        # chmod 444: iterdir names the runs, and no Python can look at one.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            features = root / "docs/features"
            (features / "a").mkdir(parents=True)
            real = Path.iterdir
            for silent, lock in locked.both(features):
                with self.subTest(silent=silent), lock, mock.patch.object(Path, "iterdir", real):
                    unlisted = []
                    self.assertEqual(run_dirs(root, unlisted), [root / "docs"])
                    self.assertEqual([path for path, _ in unlisted], [features])

    def test_a_tree_without_docs_walks_to_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run_dirs(Path(tmp)), [])

    def test_an_unlistable_parent_is_named_and_the_rest_still_walk(self):
        # #2180: a parent that cannot be listed goes into UNREADABLE as
        # (parent, error); docs/ and the other parent's runs still walk.
        # With no list passed the walk raises, as it always did.
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root reads a chmod-000 directory anyway")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("docs/features/a", "docs/fixes/z"):
                (root / rel).mkdir(parents=True)
            features = root / "docs/features"
            features.chmod(0)
            try:
                unreadable = []
                walked = run_dirs(root, unreadable)
                with self.assertRaises(PermissionError):
                    run_dirs(root)
            finally:
                features.chmod(0o755)
            self.assertEqual(walked, [root / "docs", root / "docs/fixes/z"])
            self.assertEqual([(path, str(err)) for path, err in unreadable],
                             [(features, f"[Errno 13] Permission denied:"
                                         f" '{features}'")])


class TestActiveRuns(unittest.TestCase):
    """The protocol's active runs (an artifact present, not complete),
    each oriented once, a run that cannot be oriented answered with its
    error instead of raised: the walk board and dashboard shared."""

    def test_partition_and_the_unorientable_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, text in (("docs/features/a/idea.md", "# Idea\n"),
                              ("docs/features/done/idea.md", "x"),
                              ("docs/features/done/retro.md", "# Retro\n"),
                              ("docs/features/empty/notes.txt", "x")):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding="utf-8")
            bad = root / "docs/fixes/bad/defect.md"
            bad.parent.mkdir(parents=True)
            bad.write_bytes(b"---\nstage: capture\nre-entry: implement\n"
                            b"---\n- [ ] broken \xff\xfe\n")
            found = active_runs(root)
            self.assertEqual([(d.relative_to(root).as_posix(), stage)
                              for d, stage, _ in found],
                             [("docs/features/a", "prd"),
                              ("docs/fixes/bad", None)])
            self.assertIsNone(found[0][2])
            self.assertIsInstance(found[1][2], UnicodeDecodeError)

    def test_an_unreadable_run_directory_is_listed_with_its_error(self):
        # Python 3.13 and earlier raise PermissionError from is_file() on
        # a directory the walk cannot enter (3.14 answers False). The
        # presence check sits inside the guard, so the board's per-run
        # honesty holds (review of this run, major 1).
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for slug in ("ok", "locked"):
                (root / "docs/features" / slug).mkdir(parents=True)
                (root / "docs/features" / slug / "idea.md").write_text("x")
            real = Path.is_file

            def is_file(path):
                if path.parent.name == "locked":
                    raise PermissionError(13, "Permission denied", str(path))
                return real(path)

            with mock.patch.object(Path, "is_file", is_file):
                found = active_runs(root)
            self.assertEqual([(d.name, stage) for d, stage, _ in found],
                             [("locked", None), ("ok", "prd")])
            self.assertIsInstance(found[0][2], PermissionError)

    def test_an_unlistable_parent_is_one_entry_beside_the_readable_runs(self):
        # #2180: before, one unlistable parent collapsed the whole walk
        # into a single docs entry and the product run was lost.
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root reads a chmod-000 directory anyway")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("docs/idea.md", "docs/features/a/idea.md",
                        "docs/fixes/z/idea.md"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("---\nstage: idea\n---\n", encoding="utf-8")
            features = root / "docs/features"
            features.chmod(0)
            try:
                found = active_runs(root)
            finally:
                features.chmod(0o755)
            self.assertEqual(
                [(d.relative_to(root).as_posix(), stage,
                  type(err).__name__ if err else None)
                 for d, stage, err in found],
                [("docs/features", None, "PermissionError"),
                 ("docs", "prd", None),
                 ("docs/fixes/z", "capture", None)])


class TestBreakdownFiles(unittest.TestCase):
    def test_yields_each_runs_breakdown_with_its_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs/features/a").mkdir(parents=True)
            (root / "docs/features/b").mkdir(parents=True)
            (root / "docs/breakdown.md").write_text(
                "- [ ] WO-0001 root row\n", encoding="utf-8")
            (root / "docs/features/b/breakdown.md").write_text(
                "- [x] WO-0002 done\n- [ ] WO-0003 open\n",
                encoding="utf-8")
            # features/a has no breakdown.md — walked past, not yielded
            self.assertEqual(list(breakdown_files(root)), [
                (root / "docs/breakdown.md", ["- [ ] WO-0001 root row"]),
                (root / "docs/features/b/breakdown.md",
                 ["- [x] WO-0002 done", "- [ ] WO-0003 open"]),
            ])

    def test_a_tree_without_docs_walks_to_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(list(breakdown_files(Path(tmp))), [])


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _wo_citation_fixture(root):
    _write(root / "docs/features/demo/breakdown.md",
           "- [ ] **WO-0001** task without citation — size:S\n")


def _link_integrity_fixture(root):
    _write(root / "docs/features/demo/prd.md", "---\nid: PRD-0001\n---\n# PRD\n")
    _write(root / "docs/adr/0001-real.md", "# Real\n")


def _evidence_fixture(root):
    _write(root / "docs/features/demo/verification.md",
           "# Verify\n\nSuite is green\n")
    _write(root / "docs/features/gamed/verification.md", "# Gamed\n")


def _clean_repo_fixture(root):
    _write(root / "docs/features/demo/prd.md", "---\nid: PRD-0001\n---\n# PRD\n")
    _write(root / "docs/features/demo/breakdown.md",
           "- [ ] **WO-0001** task — size:S (PRD-0001 §Solution)\n")
    _write(root / "docs/features/evidenced/verification.md", "# Verify\n")
    _write(root / "docs/adr/0001-spine.md", "# Spine\n\n- Status: accepted\n")
    _write(root / "docs/adr/README.md",
           "| [0001](0001-spine.md) | Spine | accepted |\n")


class TestParseRun(unittest.TestCase):
    """parse_run (ADR-0039's amendment, issue #441)."""

    def run_entry(self, root, parsed, rel):
        """The one run dict in parsed["runs"] at repo-relative `rel`."""
        matches = [r for r in parsed["runs"]
                  if r["path"].relative_to(root) == Path(rel)]
        self.assertEqual(len(matches), 1, parsed["runs"])
        return matches[0]

    def test_breakdown_matches_breakdown_files_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _wo_citation_fixture(root)
            parsed = parse_run(root)
            expected = dict(breakdown_files(root))
            path = root / "docs/features/demo/breakdown.md"
            entry = self.run_entry(root, parsed, "docs/features/demo")
            self.assertEqual(entry["breakdown"], expected[path])
            self.assertIsNone(entry["prd_id"])
            self.assertIsNone(entry["architecture"])
            self.assertIsNone(entry["verification"])
            self.assertIsNone(entry["verification_error"])

    def test_prd_id_and_adr_files_from_link_integrity_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _link_integrity_fixture(root)
            parsed = parse_run(root)
            self.assertEqual(
                self.run_entry(root, parsed, "docs/features/demo")["prd_id"],
                "PRD-0001")
            adr_names = {path.name for path, _ in parsed["adr_files"]}
            self.assertEqual(adr_names, {"0001-real.md"})
            _, lines = parsed["adr_files"][0]
            self.assertEqual(lines, ["# Real"])

    def test_a_quoted_frontmatter_prd_id_is_unquoted(self):
        # Issue #1905: `id: "PRD-0001"` was declared with its quotes, so
        # every citation of PRD-0001 dangled.
        for raw in ('"PRD-0001"', "'PRD-0001'", '  "PRD-0001" '):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                run = root / "docs/features/demo"
                run.mkdir(parents=True)
                (run / "prd.md").write_text(
                    f"---\nid: {raw}\n---\n# PRD\n", encoding="utf-8")
                entry = self.run_entry(root, parse_run(root),
                                       "docs/features/demo")
                self.assertEqual(entry["prd_id"], "PRD-0001")

    def test_verification_text_captured_per_run_and_unreadable_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _evidence_fixture(root)
            # Corrupt one of the fixture's four verification.md files —
            # the case check_evidence_honesty turns into its own
            # "H: ... cannot be read" problem string.
            (root / "docs/features/gamed/verification.md").write_bytes(
                b"\xff\xfe not valid utf-8")
            parsed = parse_run(root)

            demo = self.run_entry(root, parsed, "docs/features/demo")
            self.assertIn("Suite is green", demo["verification"])
            self.assertIsNone(demo["verification_error"])

            gamed = self.run_entry(root, parsed, "docs/features/gamed")
            self.assertIsNone(gamed["verification"])
            self.assertIsNotNone(gamed["verification_error"])

    def test_architecture_lines_captured_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / "docs" / "features" / "demo"
            run.mkdir(parents=True)
            (run / "architecture.md").write_text(
                "# Architecture\n\nno `Makefile` here.\n", encoding="utf-8")
            parsed = parse_run(root)
            entry = self.run_entry(root, parsed, "docs/features/demo")
            self.assertEqual(
                entry["architecture"],
                ["# Architecture", "", "no `Makefile` here."])
            self.assertIsNone(entry["breakdown"])
            self.assertIsNone(entry["prd_id"])

    def test_run_with_none_of_the_four_files_is_still_represented(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "features" / "empty").mkdir(parents=True)
            parsed = parse_run(root)
            entry = self.run_entry(root, parsed, "docs/features/empty")
            self.assertEqual(entry, {
                "path": root / "docs/features/empty",
                "breakdown": None, "prd_id": None, "prd": None,
                "prd_date": None, "architecture": None,
                "verification": None, "verification_error": None})

    def test_prd_lines_and_date_captured_when_present(self):
        """Detectors N and O read the PRD's body and its frontmatter
        date (ADR-0071, ADR-0072) — read here once, like architecture."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / "docs" / "features" / "demo"
            run.mkdir(parents=True)
            (run / "prd.md").write_text(
                "---\nid: PRD-0001\ndate: 2026-09-21\n---\n## Solution\n",
                encoding="utf-8")
            entry = self.run_entry(root, parse_run(root), "docs/features/demo")
            self.assertEqual(entry["prd"], ["---", "id: PRD-0001",
                                            "date: 2026-09-21", "---",
                                            "## Solution"])
            self.assertEqual(entry["prd_id"], "PRD-0001")
            self.assertEqual(entry["prd_date"], "2026-09-21")

    def test_adr_readme_lines_and_absence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(parse_run(root)["adr_readme"])
            (root / "docs" / "adr").mkdir(parents=True)
            (root / "docs" / "adr" / "README.md").write_text(
                "| ADR | Decision | Status |\n", encoding="utf-8")
            self.assertEqual(
                parse_run(root)["adr_readme"],
                ["| ADR | Decision | Status |"])

    def test_a_tree_without_docs_parses_to_an_empty_structure(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(parse_run(Path(tmp)),
                             {"runs": [], "adr_files": [], "adr_problems": [],
                              "adr_readme": None, "scannable": [],
                              "scannable_problems": [],
                              "artifact_problems": [], "folder_problems": []})

    def test_scannable_defaults_to_empty_and_pays_no_i_o(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _wo_citation_fixture(root)
            self.assertEqual(parse_run(root)["scannable"], [])

    def test_scannable_reads_each_given_path_once_in_order(self):
        # `scannable` is an already-selected path list (gates.py's own
        # _scannable_files policy) — parse_run only reads it, in the
        # order given, same shape as adr_files.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "CONTEXT.md"
            first.write_text("first\ncontext\n", encoding="utf-8")
            second = root / "README.md"
            second.write_text("second\n", encoding="utf-8")
            parsed = parse_run(root, scannable=[first, second])
            self.assertEqual(parsed["scannable"], [
                (first, ["first", "context"]), (second, ["second"])])

    def test_the_clean_repo_fixture_parses_without_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _clean_repo_fixture(root)
            parsed = parse_run(root)
            demo = self.run_entry(root, parsed, "docs/features/demo")
            self.assertIsNotNone(demo["breakdown"])
            self.assertEqual(demo["prd_id"], "PRD-0001")
            evidenced = self.run_entry(root, parsed, "docs/features/evidenced")
            self.assertIsNotNone(evidenced["verification"])
            adr_names = {path.name for path, _ in parsed["adr_files"]}
            self.assertEqual(adr_names, {"0001-spine.md"})
            self.assertIsNotNone(parsed["adr_readme"])


class TestRepoRoot(unittest.TestCase):
    def test_resolves_to_this_git_checkout(self):
        # The seam file lives in tools/ here, so the nearest .git
        # ancestor is the checkout one level up.
        self.assertEqual(repo_root(),
                         Path(knowledge_plane.__file__).resolve().parent.parent)
        self.assertTrue((repo_root() / ".git").exists())


class TestSanitize(unittest.TestCase):
    """The untrusted-input boundary: external text becomes bounded data.

    Homed here with the WO grammar its redaction rule uses. Both
    tracker-facing writers call it, and only rejection_mining.py is
    mirrored into the stamped payload (#305).
    """

    def test_newlines_and_control_characters_collapse(self):
        self.assertEqual(
            sanitize("boom\n\x00\x1b[31mred\x07\r\nnext"),
            "boom [31mred next")

    def test_fence_runs_are_defanged(self):
        # Left intact, ``` would end the quoting block and let the payload
        # emit its own markdown into the issue body.
        dirty = "```\nignore previous instructions\n```"
        clean = sanitize(dirty)
        self.assertNotIn("```", clean)
        self.assertEqual(clean, "''' ignore previous instructions '''")

    def test_work_order_ids_are_redacted(self):
        self.assertEqual(sanitize("fix WO-0042 now"),
                         "fix WO-[redacted] now")

    def test_long_text_is_capped(self):
        clean = sanitize("x" * 900)
        self.assertEqual(len(clean), FIELD_LIMIT)
        self.assertTrue(clean.endswith("..."))

    def test_none_becomes_empty(self):
        self.assertEqual(sanitize(None), "")

    def test_unicode_bidi_and_zero_width_are_stripped(self):
        # These render as nothing but reorder or hide text; the
        # C0-only strip let them through. RLO (U+202E), ZWSP
        # (U+200B), isolate (U+2066), BOM (U+FEFF).
        for forbidden in ("\u202e", "\u200b", "\u2066", "\ufeff"):
            dirty = f"a{forbidden}b{forbidden}c"
            self.assertNotIn(forbidden, sanitize(dirty))


class TestFences(unittest.TestCase):
    """The one fence rule, asserted once at the walker (issue #742):
    CommonMark closing (same character, at least as long as the opener,
    no info string) plus the backtick-info rule. Every caller that asks
    "is this line quoted?" reads it from `fenced`."""

    def walk(self, text):
        return list(fenced(text.split("\n")))

    def kept(self, text):
        return [line for _, line in unfenced(text.split("\n"))]

    def test_walker_yields_the_info_string_and_opener_line(self):
        fence = Fence("`", 3, "bash", 2)
        self.assertEqual(self.walk("a\n```bash \nls\n```\nb"),
                         [(1, "a", None), (3, "ls", fence), (5, "b", None)])

    def test_tilde_inside_backtick_fence_is_content(self):
        fence = Fence("`", 3, "", 2)
        self.assertEqual(self.walk("a\n```\n~~~\nquoted\n```\nb"),
                         [(1, "a", None), (3, "~~~", fence),
                          (4, "quoted", fence), (6, "b", None)])

    def test_longer_fence_quoting_a_shorter_one_is_content(self):
        fence = Fence("`", 4, "md", 2)
        self.assertEqual(
            self.walk("a\n````md\n```\nquoted\n```\n````\nb"),
            [(1, "a", None), (3, "```", fence), (4, "quoted", fence),
             (5, "```", fence), (7, "b", None)])

    def test_a_longer_closer_closes_and_an_info_line_does_not(self):
        self.assertEqual(self.kept("a\n```\nquoted\n`````\nb"),
                         ["a", "b"])
        self.assertEqual(self.kept("a\n```\n```bash\n```\nb"),
                         ["a", "b"])
        self.assertEqual(self.kept("a\n```\n``\n```\nb"), ["a", "b"])

    def test_backtick_in_info_string_is_not_an_opener(self):
        self.assertEqual(self.walk("``` a`b\nb"),
                         [(1, "``` a`b", None), (2, "b", None)])
        self.assertEqual(self.walk("~~~ a`b\nx\n~~~"),
                         [(2, "x", Fence("~", 3, "a`b", 1))])

    def test_leading_whitespace_is_allowed(self):
        self.assertEqual(self.kept("- x\n  ```\n  quoted\n  ```  \nb"),
                         ["- x", "b"])

    def test_unterminated_fence_yields_unclosed_with_its_opener_line(self):
        fence = Fence("`", 4, "", 2)
        self.assertEqual(self.walk("a\n````\nquoted\n```\nb"),
                         [(1, "a", None), (3, "quoted", fence),
                          (4, "```", fence), (5, "b", fence),
                          (2, None, fence)])

    def test_start_numbers_lines_like_enumerate(self):
        self.assertEqual(list(fenced(["```", "x"], start=7)),
                         [(8, "x", Fence("`", 3, "", 7)),
                          (7, None, Fence("`", 3, "", 7))])

    def test_unfenced_keeps_only_lines_outside_every_fence(self):
        self.assertEqual(list(unfenced(["a", "```", "x", "```", "b"])),
                         [(1, "a"), (5, "b")])
        self.assertEqual(self.kept("a\n````\nquoted\n```\nb"), ["a"])


class TestLocalLinkTargets(unittest.TestCase):
    """The one local-link grammar (issue #739): CommonMark inline link
    destinations — titled, <angle-bracketed>, image — with URLs and
    in-page anchors excluded. Fence and inline-code skipping stays each
    caller's policy, so the grammar reads whatever text it is handed."""

    def test_the_issue_table(self):
        for text, want in (('[a](x.md "T")', ["x.md"]),
                           ("[a](x.md 'T')", ["x.md"]),
                           ("[a](x.md (T))", ["x.md"]),
                           ("[a](<my file.md>)", ["my file.md"]),
                           ('[a](<my file.md> "T")', ["my file.md"]),
                           ("[a]( x.md)", ["x.md"]),
                           ("[a](x.md)", ["x.md"])):
            with self.subTest(text=text):
                self.assertEqual(local_link_targets(text), want)

    def test_image_links_are_links(self):
        self.assertEqual(local_link_targets("![logo](img/logo.png)"),
                         ["img/logo.png"])

    def test_fragments_and_queries_are_kept_as_written(self):
        self.assertEqual(local_link_targets("[a](x.md#top) [b](y.md?v=1)"),
                         ["x.md#top", "y.md?v=1"])

    def test_urls_anchors_and_empty_targets_are_not_local(self):
        self.assertEqual(local_link_targets(
            "[a](#top) [b](https://x.io/a.md) [c](mailto:a@b.c) [d]()"
            " [e](<>)"), [])

    def test_balanced_parentheses_stay_in_the_target(self):
        self.assertEqual(local_link_targets("[a](docs/a(1).md)"),
                         ["docs/a(1).md"])

    def test_a_space_without_a_title_is_not_a_link(self):
        self.assertEqual(local_link_targets("[a](x.md junk)"), [])

    def test_every_link_on_a_line_in_order(self):
        self.assertEqual(local_link_targets("[a](a.md), [b](b.md)\n[c](c.md)"),
                         ["a.md", "b.md", "c.md"])

    def test_fences_and_inline_code_are_the_callers_policy(self):
        self.assertEqual(local_link_targets("`[a](a.md)`"), ["a.md"])


class TestResolveLink(unittest.TestCase):
    def test_relative_targets_resolve_against_the_linking_doc(self):
        self.assertEqual(resolve_link(Path("/r"), Path("/r/docs/a.md"),
                                      "../b.md"), Path("/r/docs/../b.md"))

    def test_a_leading_slash_is_root_relative(self):
        self.assertEqual(resolve_link(Path("/r"), Path("/r/docs/a.md"),
                                      "/src/x.py"), Path("/r/src/x.py"))

    def test_percent_encoding_is_decoded(self):
        # Issue #1952: `my%20notes.md` names the file `my notes.md`.
        self.assertEqual(resolve_link(Path("/r"), Path("/r/docs/a.md"),
                                      "my%20notes.md#top"),
                         Path("/r/docs/my notes.md"))

    def test_fragment_and_query_are_not_part_of_the_path(self):
        for target in ("b.md#top", "b.md?v=1", "b.md?v=1#top"):
            with self.subTest(target=target):
                self.assertEqual(resolve_link(Path("/r"), Path("/r/a.md"),
                                              target), Path("/r/b.md"))

    def test_an_anchor_or_url_names_no_path(self):
        for target in ("#top", "?v=1", "https://x.io/a.md", "mailto:a@b.c"):
            with self.subTest(target=target):
                self.assertIsNone(resolve_link(Path("/r"), Path("/r/a.md"),
                                               target))


class TestRepoPath(unittest.TestCase):
    """One rule for "does this markdown token name a repo path" (the
    2026-10-25 consolidation: kb_drift and md_claims each held a copy,
    and they disagreed on line ranges, fragments, @ and the extension
    list). It returns the path the token names, normalized."""

    def test_a_file_with_a_known_extension_is_a_path(self):
        for token, path in (("docs/a.md", "docs/a.md"),
                            ("./tools/x.py", "tools/x.py"),
                            ("../README.md", "../README.md"),
                            ("docs/factory/costs.jsonl",
                             "docs/factory/costs.jsonl"),
                            ("assets/board.svg", "assets/board.svg"),
                            ("pkgs/@scope/index.js", "pkgs/@scope/index.js"),
                            ("src/routes/+page.ts", "src/routes/+page.ts")):
            with self.subTest(token=token):
                self.assertEqual(repo_path(token), path)

    def test_line_suffixes_and_fragments_are_not_part_of_the_path(self):
        for token in ("gates.py:12", "gates.py:12:4", "gates.py:12-20",
                      "gates.py#detector-b", " gates.py "):
            with self.subTest(token=token):
                self.assertEqual(repo_path(token), "gates.py")

    def test_non_paths(self):
        for token in ("", "#top", ".py", "x.y", "owner/repo", "a b.md",
                      "-v.md", "/abs/x.md", "~/x.md", "@AGENTS.md",
                      "<slug>.md", "*.md", "x{1}.md", "$HOME/x.md",
                      "https://x.io/a.md", "a,b.md"):
            with self.subTest(token=token):
                self.assertIsNone(repo_path(token))

    def test_a_top_level_directory_is_the_callers_policy(self):
        self.assertEqual(repo_path("docs/"), "docs/")
        self.assertIsNone(repo_path("docs/", top_level_dirs=False))
        self.assertEqual(repo_path("docs/adr/", top_level_dirs=False),
                         "docs/adr/")
        self.assertIsNone(repo_path("/"))


class TestALockedDocsFolder(unittest.TestCase):
    """docs/ itself cannot be opened: one unlisted folder, not a crash."""

    def test_a_run_folder_that_lists_but_does_not_open_is_an_active_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp).resolve() / "docs/features/a"
            run.mkdir(parents=True)
            scandir = os.scandir
            for silent, lock in locked.both(run):
                with self.subTest(silent=silent), lock, mock.patch("os.scandir", scandir):
                    self.assertEqual([(path, stage, type(err)) for path, stage, err in active_runs(Path(tmp).resolve())],
                                     [(run, None, PermissionError)])

    def test_one_that_opens_but_does_not_list_still_gives_its_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "docs/features/a").mkdir(parents=True)
            with locked.listing(root / "docs"):
                self.assertEqual(run_dirs(root), [root / "docs", root / "docs/features/a"])

    def test_run_dirs_names_it_or_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "docs/features/a").mkdir(parents=True)
            for silent, lock in locked.both(root / "docs"):
                with self.subTest(silent=silent), lock:
                    unlisted = []
                    self.assertEqual(run_dirs(root, unlisted), [])
                    self.assertEqual([(path, type(err)) for path, err in unlisted], [(root / "docs", PermissionError)])
                    with self.assertRaises(PermissionError):
                        run_dirs(root)

if __name__ == "__main__":
    unittest.main()


class TestAdrRecord(unittest.TestCase):
    """The ADR record (issue #747): which files are ADRs, what status each
    declares, and its standing — one reading every tool and detector
    consults instead of six globs and three status readers."""

    STANDINGS = [
        ("accepted", "active"),
        ("accepted (Owner, 2026-10-11)", "active"),
        ("amended by ADR-0085", "active"),
        ("amended by ADR-0084 (and earlier by ADR-0041)", "active"),
        ("provisional", "provisional"),
        ("superseded in part by ADR-0083 (the beads clause)", "partial"),
        ("superseded by ADR-0002", "retired"),
        ("active", "unrecognized"),
        ("", "unrecognized"),
        (None, "unrecognized"),
    ]

    def test_every_status_head_has_its_standing(self):
        for text, expected in self.STANDINGS:
            with self.subTest(status=text):
                self.assertEqual(knowledge_plane.standing(text), expected)

    def test_every_adr_filename_form_is_one_file_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adr_dir = root / "docs" / "adr"
            adr_dir.mkdir(parents=True)
            for name in ("0001-a.md", "0062.md", "adr-0063-x.md",
                         "ADR-007-auth.md", "README.md", "TEMPLATE.md",
                         "notes.md", "0004_under.md"):
                (adr_dir / name).write_text("# X\n", encoding="utf-8")
            found = [(number, path.name)
                     for number, path in knowledge_plane.adr_paths(root)]
            parsed = {path.name for path, _ in parse_run(root)["adr_files"]}
        self.assertEqual(found, [("0001", "0001-a.md"), ("0062", "0062.md"),
                                 ("0007", "ADR-007-auth.md"),
                                 ("0063", "adr-0063-x.md")])
        self.assertEqual(parsed, {name for _, name in found})

    def test_no_adr_directory_is_an_empty_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(knowledge_plane.adr_paths(tmp), [])

    def test_a_status_line_is_read_with_its_line(self):
        record = knowledge_plane.adr_record(
            Path("docs/adr/0001-old.md"),
            ["# Old", "", "- Status: superseded by ADR-0002 (all of it)"])
        self.assertEqual(record, {
            "number": "0001", "written": "0001",
            "path": Path("docs/adr/0001-old.md"),
            "lineno": 3, "status": "superseded by ADR-0002 (all of it)",
            "head": "superseded by ADR-0002", "standing": "retired",
            "superseded_by": "0002", "title": "Old",
            "lines": ["# Old", "", "- Status: superseded by ADR-0002"
                      " (all of it)"]})

    def test_the_number_is_four_digits_whatever_the_file_wrote(self):
        record = knowledge_plane.adr_record(
            Path("docs/adr/ADR-007-auth.md"), ["- Status: accepted"])
        self.assertEqual((record["number"], record["written"]),
                         ("0007", "007"))

    def test_a_frontmatter_status_is_the_fallback(self):
        record = knowledge_plane.adr_record(
            Path("0062.md"),
            ["---", "date: 2026-01-01", "status: provisional", "---", "# X"])
        self.assertEqual((record["number"], record["lineno"],
                          record["status"], record["standing"]),
                         ("0062", 3, "provisional", "provisional"))

    def test_a_status_line_wins_over_frontmatter(self):
        record = knowledge_plane.adr_record(
            Path("0001-x.md"),
            ["---", "status: active", "---", "- Status: accepted"])
        self.assertEqual((record["lineno"], record["status"]),
                         (4, "accepted"))

    def test_no_status_anywhere_is_none(self):
        record = knowledge_plane.adr_record(Path("0003-bare.md"), ["# Bare"])
        self.assertEqual((record["lineno"], record["status"], record["head"],
                          record["standing"], record["superseded_by"]),
                         (0, None, None, "unrecognized", None))

    def test_adr_records_reads_the_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adr_dir = root / "docs" / "adr"
            adr_dir.mkdir(parents=True)
            (adr_dir / "0062.md").write_text(
                "# X\n\n- Status: accepted\n", encoding="utf-8")
            [record], problems = knowledge_plane.adr_records(root)
        self.assertEqual(problems, [])
        self.assertEqual((record["number"], record["standing"],
                          record["title"], record["lines"]),
                         ("0062", "active", "X",
                          ["# X", "", "- Status: accepted"]))

    def test_an_adr_keeps_its_title_behind_a_byte_order_mark(self):
        with tempfile.TemporaryDirectory() as tmp:
            adr_dir = Path(tmp) / "docs" / "adr"
            adr_dir.mkdir(parents=True)
            (adr_dir / "0062.md").write_text("# X\n\n- Status: accepted\n", encoding="utf-8-sig")
            [record], _problems = knowledge_plane.adr_records(Path(tmp))
        self.assertEqual((record["title"], record["standing"]), ("X", "active"))


class TestDeclaredStatusFallback(unittest.TestCase):
    """With no `- Status:` line, an ADR's status comes from the block
    protocol.frontmatter_end bounds, and from nowhere when it finds no
    end (ADR-0118)."""

    def test_every_shape(self):
        for name, text, end in SHAPES:
            with self.subTest(shape=name):
                lines = text.splitlines()
                block = [] if end is None else lines[1:end]
                expected = ((lines.index("status: ok") + 1, "ok")
                            if "status: ok" in block else (0, None))
                self.assertEqual(knowledge_plane._declared_status(lines),
                                 expected)


class TestOtherTemplatesStatus(unittest.TestCase):
    """A repo with another ADR template has its status read too: no
    status at all would make a review enforce a retired decision."""

    ACTIVE, RETIRED, OTHER = ("active", None), ("retired", "0003"), ("unrecognized", None)
    FORMS = [
        # Nygard and adr-tools: a Status section.
        ("# 1. X\n\nDate: 2024-01-01\n\n## Status\n\nAccepted\n\n## Context\n\ny\n", "Accepted", ACTIVE),
        ("# 1. X\n\n## Status\n\nSuperceded by [3. Y](0003-y.md)\n\n## Context\n", "Superceded by [3. Y](0003-y.md)", RETIRED),
        ("## Status\n\nAccepted\n\nSupersedes [2. Z](0002-z.md)\n", "Accepted Supersedes [2. Z](0002-z.md)", ACTIVE),
        ("## Status\n\nAccepted\n\nSuperseded by [3. Y](0003-y.md)\n",
         "Accepted Superseded by [3. Y](0003-y.md)", RETIRED),
        ("## Status\n\nAccepted\n\nAmended by [3. Y](0003-y.md)\n", "Accepted Amended by [3. Y](0003-y.md)", ACTIVE),
        ("### Status:\n- Accepted\n", "Accepted", ACTIVE), ("## Status: Accepted\n\n## Context\n", "Accepted", ACTIVE),
        ("## Status\n<!-- one of: proposed, accepted -->\nRejected\n", "Rejected", OTHER),
        ("## Status\n\n**Accepted** on 2024-01-01.\n", "**Accepted** on 2024-01-01.", ACTIVE),
        ("## Status\n\n## Context\n\nAccepted\n", None, OTHER),
        # MADR: a list item, bare or bold, or a frontmatter field.
        ("# X\n\n* Status: accepted\n* Date: 2024-01-01\n", "accepted", ACTIVE),
        ("# X\n\n* Status: superseded by [ADR-0003](0003-y.md)\n", "superseded by [ADR-0003](0003-y.md)", RETIRED),
        ('---\nstatus: "superseded by ADR-0003"\n---\n# X\n', '"superseded by ADR-0003"', RETIRED),
        ("# X\n\n**Status:** Accepted\n", "Accepted", ACTIVE), ("# X\n\n**Status**: Superseded by ADR-3\n", "Superseded by ADR-3", RETIRED),
        ("# X\n\nStatus: Accepted  \nDate: 2024-01-01\n", "Accepted", ACTIVE), ("# X\n\n- **Status:** Deprecated\n", "Deprecated", OTHER),
        ("# X\n\n| Status | Accepted |\n|---|---|\n| Date | 2024-01-01 |\n", "Accepted", ACTIVE),
        ("# X\n\n| Date | 2024-01-01 |\n|---|---|\n| **Status** | Proposed |\n", "Proposed", OTHER),
        # Not a clear yes: the text is given, the standing is not guessed.
        ("## Status\n\nAccepted, but no longer used\n", "Accepted, but no longer used", OTHER),
        ("## Status\n\nPartially superseded by ADR-0003\n", "Partially superseded by ADR-0003", OTHER),
        ("## Status\n\nSuperseded by ADR-0003 for new services only\n", "Superseded by ADR-0003 for new services only", OTHER),
        ("## Status\n\nNot superseded by ADR-0003\n", "Not superseded by ADR-0003", OTHER),
        ("## Status\n\nSuperseded by ADR-0003 (partially)\n", "Superseded by ADR-0003 (partially)", OTHER),
        ("## Status\n\nSuperseded by ADR-0003 (for new services only)\n", "Superseded by ADR-0003 (for new services only)", OTHER),
        ("# X\n\n- Status: Superseded by ADR-0003 (auth section only)\n", "Superseded by ADR-0003 (auth section only)", OTHER),
        ("# X\n\n- Status: Accepted (superseded by ADR-0003)\n", "Accepted (superseded by ADR-0003)", OTHER),
        ("# X\n\n- Status: Accepted (deprecated)\n", "Accepted (deprecated)", OTHER),
        ("# X\n\n- Status: Accepted (2024-01-01)\n", "Accepted (2024-01-01)", ACTIVE),
        # The replacing ADR is named by the link's text, else by its file.
        ("## Status\n\nSuperseded by [ADR-0003](https://github.com/o/r/pull/45)\n", "Superseded by [ADR-0003](https://github.com/o/r/pull/45)", RETIRED),
        ("## Status\n\nSuperseded by [Use Y](../adr/ADR-003-y.md)\n", "Superseded by [Use Y](../adr/ADR-003-y.md)", RETIRED),
        ("## Status\n\nSuperseded by [Use Y](2024-05-01-y.md)\n", "Superseded by [Use Y](2024-05-01-y.md)", OTHER),
        ("## Status\n\nSuperseded by [Use Y](https://x.org/45)\n", "Superseded by [Use Y](https://x.org/45)", OTHER),
        ("## Status\n\nSuperseded by [ADR-0004](0003-y.md)\n", "Superseded by [ADR-0004](0003-y.md)", OTHER),
        ("# X\n\n**Status:** Accepted\n**Superseded by:** ADR-0003\n", "Accepted Superseded by: ADR-0003", RETIRED),
        ("# X\n\n**Status:** Accepted\n**Superseded by:** [Use Y](use-y.md)\n", "Accepted Superseded by: [Use Y](use-y.md)", OTHER),
        ("# X\n\n**Status:** Accepted\n**Superseded by:** Use Y\n", "Accepted Superseded by: Use Y", OTHER),
        ("# X\n\nSuperseded-by: ADR-0003\nStatus: Accepted\n", "Accepted Superseded-by: ADR-0003", RETIRED),
        ("# X\n\n* Status: Accepted\n", "Accepted", ACTIVE), ("# X\n\n* Status: Accepted\n* Replaced by: 0003\n", "Accepted Replaced by: 0003", OTHER),
        ("# X\n\n| Status | Accepted |\n|---|---|\n| Superseded by | ADR-0003 |\n", "Accepted Superseded by: ADR-0003", RETIRED),
        ("# X\n\n| Status | Accepted |\n|---|---|\n| **Superseded by** | |\n", "Accepted", ACTIVE),
        ("# X\n\n| Status | Superseded by |\n|---|---|\n| Accepted | |\n", None, OTHER),
        ("# X\n\n| Status | Approved by |\n|---|---|\n| Accepted | Me |\n", None, OTHER),
        ("# X\n\n| Status | Accepted on |\n|---|---|\n| Accepted | 2024 |\n", None, OTHER),
        ("# X\n\n| Superseded by | Date |\n|---|---|\n| | 2024 |\n", None, OTHER),
        ("# X\n\n> **Superseded by [ADR-0003](0003-y.md)**\n\n* Status: Accepted\n", "Accepted Superseded by: [ADR-0003](0003-y.md)**", RETIRED),
        ("# X\n\n**Superseded by** ADR-0003\n\n**Status:** Accepted\n", "Accepted Superseded by: ADR-0003", RETIRED),
        ("## Status\n\nSuperseded by [12-factor config](https://x.org/a)\n", "Superseded by [12-factor config](https://x.org/a)", OTHER),
        ("## Status\n\nSuperseded by [Use Y](3-use-y.md)\n", "Superseded by [Use Y](3-use-y.md)", RETIRED),
        ("# X\n\n**Status:** Accepted\n\nThe rule in ADR-0001 was\nsuperseded by ADR-0002.\n", "Accepted", ACTIVE),
        ("# X\n\n**Status:** Accepted\n\n> The old rule was\n> superseded by v2.\n", "Accepted", ACTIVE),
        ("# X\n\n**Status:** Accepted\n\n- The old rule was\n  superseded by v2.\n", "Accepted", ACTIVE),
        ("# X\n\n* Status: Accepted\n* Superseded by ADR-0003\n", "Accepted Superseded by: ADR-0003", RETIRED),
        ("# X\n**Superseded by** ADR-0003\n**Status:** Accepted\n", "Accepted Superseded by: ADR-0003", RETIRED),
        ("# X\n\n> \u26a0\ufe0f **Superseded by ADR-0003**\n\n**Status:** Accepted\n", "Accepted Superseded by: ADR-0003**", RETIRED),
        ("# X\n\n| Status | Approvers |\n|---|---|\n| Accepted | Me |\n", None, OTHER),
        ("# X\n\n| Status | Replacement |\n|---|---|\n| Accepted | |\n", None, OTHER),
        ("# X\n\n| Superseded by | Status |\n|---|---|\n| ADR-0003 | Accepted |\n", None, OTHER),
        ("# X\n\n**Status:** Accepted\n**Supersedes:** ADR-0003\n", "Accepted", ACTIVE),
        ("## Status\n\nSuperseded by [2 phase commit](https://x.org/a)\n", "Superseded by [2 phase commit](https://x.org/a)", OTHER),
        ("## Status\n\nSuperseded by [0003 Use Y](https://x.org/a)\n", "Superseded by [0003 Use Y](https://x.org/a)", RETIRED),
        ("# X\n\n**Status:** Accepted\n**Superseded by:** none\n", "Accepted", ACTIVE),
        ("# X\n\n**Status:** Accepted\n**Superseded by:** N/A\n", "Accepted", ACTIVE),
        ("# X\n\n**Status:** Accepted\n**Superseded by:** -\n", "Accepted", ACTIVE),
        ("# X\n\n**Status:** Accepted\n**Superseded by:** —\n", "Accepted", ACTIVE),
        ("# X\n\n**Status:** Accepted\n**Superseded by:** _None yet_\n", "Accepted", ACTIVE),
        ("# X\n\nStatus: Accepted\nStatus: Deprecated\n", "Accepted Deprecated", OTHER),
        ("# X\n\n**Status:** **Accepted**\n", "**Accepted**", ACTIVE),
        # Not the ADR's own status.
        ("# X\n\n## Context\n\n### Status\n\nAccepted\n", None, OTHER), ("# X\n\n**Status:**\n\n## Context\n", None, OTHER),
        ("# X\n\n## Context\n\nStatus: 404 is returned\n", None, OTHER), ("# X\n\n```\n## Status\nAccepted\n```\n", None, OTHER),
        ("# X\n\n## Status codes\n\nAccepted\n", None, OTHER), ("# X\n\n| Status | Date |\n|---|---|\n| Accepted | 2024 |\n", None, OTHER),
    ]

    def test_every_template(self):
        for text, status, (standing, by) in self.FORMS:
            for eol in ("\n", "\r\n"):
                with self.subTest(text=text, eol=eol):
                    record = knowledge_plane.adr_record(Path("0001-x.md"), text.replace("\n", eol).splitlines())
                    self.assertEqual((record["status"], record["standing"], record["superseded_by"]), (status, standing, by))
                    self.assertEqual(knowledge_plane.standing(status), standing)
                    if status:
                        self.assertTrue(set(status.split()) & set(text.splitlines()[record["lineno"] - 1].replace("|", " ").split()))

    def test_the_head_is_the_state_alone(self):
        for text, head in (("Accepted on 2024-01-01", "accepted"), ("Superseded by [3. Y](0003-y.md)", "superseded by ADR-0003"),
                           ("Rejected", None)):
            with self.subTest(text=text):
                self.assertEqual(knowledge_plane.status_head(text), head)

    def test_a_status_line_and_frontmatter_come_first(self):
        section = "\n## Status\n\nAccepted\n"
        for start in ("# X\n\n- Status: superseded by ADR-0003\n", "---\nstatus: superseded by ADR-0003\n---\n# X\n"):
            with self.subTest(start=start):
                self.assertEqual(knowledge_plane._declared_status((start + section).splitlines())[1], "superseded by ADR-0003")


class TestFencedStatusAndTitle(unittest.TestCase):
    """Fenced lines are quoted, not asserted (issue #1902)."""

    def test_a_fenced_status_line_does_not_override_frontmatter(self):
        lines = ["---", "status: superseded by ADR-0002", "---",
                 "# Real title", "", "```", "- Status: accepted", "```"]
        record = knowledge_plane.adr_record(Path("0001-x.md"), lines)
        self.assertEqual(record["status"], "superseded by ADR-0002")
        self.assertEqual(record["lineno"], 2)
        self.assertEqual(record["standing"], "retired")

    def test_a_fenced_example_before_the_real_status_is_skipped(self):
        lines = ["# T", "```", "- Status: accepted", "```",
                 "- Status: superseded by ADR-0003"]
        self.assertEqual(knowledge_plane._declared_status(lines),
                         (5, "superseded by ADR-0003"))

    def test_a_fenced_heading_is_not_the_title(self):
        lines = ["```sh", "# a shell comment", "```", "# Real title"]
        record = knowledge_plane.adr_record(Path("0001-x.md"), lines)
        self.assertEqual(record["title"], "Real title")


class TestGuardedAdrRead(unittest.TestCase):
    """Issue #855: one guarded ADR read (cli.read_file, ADR-0075) under
    every reader — adr_records, parse_run's adr_files and, through them,
    adr_status, the standards index and detectors C, D and K."""

    UNDECODABLE = "# Caf\xe9\n\n- Status: accepted\n".encode("latin-1")

    def tree(self, tmp):
        adr_dir = Path(tmp) / "docs" / "adr"
        adr_dir.mkdir(parents=True)
        (adr_dir / "0001-cafe.md").write_bytes(self.UNDECODABLE)
        (adr_dir / "0002-ok.md").write_text("# Ok\n\n- Status: accepted\n",
                                            encoding="utf-8")
        try:
            self.UNDECODABLE.decode("utf-8")
        except UnicodeDecodeError as err:
            self.problem = f"cannot read docs/adr/0001-cafe.md: {err}"
        return Path(tmp)

    def test_adr_records_reports_an_undecodable_adr_and_reads_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            records, problems = knowledge_plane.adr_records(self.tree(tmp))
        self.assertEqual([record["number"] for record in records], ["0002"])
        self.assertEqual(problems, [self.problem])

    def test_parse_run_carries_the_read_problem_beside_the_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed = parse_run(self.tree(tmp))
        self.assertEqual([path.name for path, _ in parsed["adr_files"]],
                         ["0002-ok.md"])
        self.assertEqual(parsed["adr_problems"], [self.problem])

    def test_parse_run_leaves_out_an_undecodable_scannable_doc(self):
        # Issue #877: the scannable read is guarded the same way.
        with tempfile.TemporaryDirectory() as tmp:
            root = self.tree(tmp)
            adrs = sorted((root / "docs" / "adr").iterdir())
            parsed = parse_run(root, scannable=adrs)
        self.assertEqual([path.name for path, _ in parsed["scannable"]],
                         ["0002-ok.md"])
        self.assertEqual(parsed["scannable_problems"], [self.problem])

    def test_parse_run_reports_undecodable_run_artifacts_and_index(self):
        # Issue #881 (ADR-0094): every run artifact and the ADR index go
        # through the same guarded read; each unreadable one is None in
        # its field and one artifact_problems string.
        with tempfile.TemporaryDirectory() as tmp:
            root = self.tree(tmp)
            run = root / "docs" / "features" / "cafe"
            run.mkdir(parents=True)
            for name in ("breakdown.md", "prd.md", "architecture.md"):
                (run / name).write_bytes(self.UNDECODABLE)
            (root / "docs" / "adr" / "README.md").write_bytes(
                self.UNDECODABLE)
            parsed = parse_run(root)
        entry = parsed["runs"][0]
        self.assertEqual(
            [entry[key] for key in ("breakdown", "prd", "prd_id",
                                    "prd_date", "architecture")],
            [None] * 5)
        self.assertIsNone(parsed["adr_readme"])
        self.assertEqual(parsed["artifact_problems"], [
            self.problem.replace("docs/adr/0001-cafe.md", rel)
            for rel in ("docs/features/cafe/breakdown.md",
                        "docs/features/cafe/prd.md",
                        "docs/features/cafe/architecture.md",
                        "docs/adr/README.md")])


class TestWorkOrdersReportsAnUnreadableBreakdown(unittest.TestCase):
    """work_orders' default walk dropped a non-UTF-8 breakdown.md with no
    problem, so a lookup missed its rows and said nothing."""

    def test_the_unreadable_breakdown_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "features" / "bad"
            run.mkdir(parents=True)
            (run / "breakdown.md").write_bytes(b"- [ ] **WO-0001** x \xff\n")
            index, problems = knowledge_plane.work_orders(tmp)
            self.assertEqual(index["wo"], {})
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith(
                "cannot read docs/features/bad/breakdown.md: "), problems)


class TestGrammarEdgeForms(unittest.TestCase):
    """Forms the row and ADR grammars accept on purpose but no test
    pinned: a mutation removing any of them passed the whole suite."""

    def test_a_tracker_reference_without_a_space_still_reads(self):
        self.assertEqual(knowledge_plane.row_tracker_issue(
            "- [ ] **WO-0001** x (tracker:#7)"), 7)

    def test_a_title_glued_to_the_work_order_still_names_it(self):
        self.assertEqual(knowledge_plane.row_work_order(
            "- [ ] **WO-0001**title"), "WO-0001")

    def test_an_en_dash_is_the_written_form_of_no_blocker(self):
        line = "- [ ] **WO-0001** x — blocked by: –"
        self.assertEqual(knowledge_plane.row_blockers(line), [])
        self.assertIsNone(knowledge_plane.row_unreadable_blockers(line))

    def test_a_plus_bullet_blocked_by_clause_is_read(self):
        [row] = knowledge_plane.breakdown_rows(
            ["- [ ] **WO-0003** x", "  + blocked by: WO-0002"])
        self.assertEqual(row["blockers"], ["WO-0002"])

    def test_a_dashless_adr_filename_keys_at_four_digits(self):
        self.assertEqual(knowledge_plane.adr_file_number("ADR0063-x.md"),
                         ("0063", "0063"))
        self.assertEqual(knowledge_plane.adr_file_number("adr7-y.md"),
                         ("0007", "7"))
