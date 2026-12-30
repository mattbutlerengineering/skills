"""trace.py (ADR-0092, issue #878): the derived, never-committed trace
view of ticket -> requirement -> decision -> feedback for one key.

Pinned through its public interface — main(argv, run, environ) and the
CLI — against a real throwaway git repo with dated commits (the history
under test is git's), and with the gh port stubbed by tests/fake_gh.py
so no test touches the network.
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import linear_time  # noqa: E402
from fake_gh import FakeGh  # noqa: E402
import git_repo  # noqa: E402
import locked  # noqa: E402

# Loaded by path: the stdlib has a `trace` module, and a plain import
# would take whichever one sys.path or sys.modules reached first.
_SPEC = importlib.util.spec_from_file_location("trace_view",
                                               ROOT / "tools" / "trace.py")
trace_view = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(trace_view)

CI = {"CI": "true"}
ISSUES = "repos/{owner}/{repo}/issues"
TIMELINE = f"{ISSUES}/12/timeline"
SEARCH = ("api", "-X", "GET", "search/issues")


def rest_issue(number, title, created, closed=None, body=None):
    """One issue in the shape GitHub's REST API returns."""
    return {"number": number, "title": title,
            "state": "closed" if closed else "open", "created_at": created,
            "closed_at": closed, "body": body}


def search_page(items, total=None):
    return json.dumps({"total_count": len(items) if total is None else total,
                       "incomplete_results": False, "items": items})


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(root, when, message):
    env = {**os.environ, "GIT_AUTHOR_DATE": when,
           "GIT_COMMITTER_DATE": when}
    for args in (["add", "-A"],
                 ["-c", "user.email=t@example.com", "-c", "user.name=T",
                  "-c", "commit.gpgsign=false", "commit", "-q", "-m",
                  message]):
        subprocess.run(["git", "-C", str(root), *args], check=True,
                       capture_output=True, env=env)
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
        check=True, capture_output=True, text=True).stdout.strip()


def adr(status, date, title):
    return f"# {title}\n\n- Status: {status}\n- Date: {date}\n\nBody.\n"


class Repo(unittest.TestCase):
    """One feature run and one maintenance run, four dated commits."""

    @classmethod
    def setUpClass(cls):
        """Make the repo once: git takes most of this suite's time."""
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "repo"
        cls.run_dir = cls.root / "docs" / "features" / "demo"
        git_repo.init(cls.root)
        cls.build()

    def setUp(self):
        """A copy of its own for each test."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        made, self.root = self.root, Path(tmp.name)
        self.run_dir = self.root / self.run_dir.relative_to(made)
        shutil.copytree(made, self.root, symlinks=True, dirs_exist_ok=True)

    @classmethod
    def build(cls):
        run = cls.run_dir
        write(run / "idea.md", "---\nstage: idea\n---\n\n# Idea\n")
        write(run / "prd.md", "---\nstage: prd\nid: PRD-0001\n---\n\n# P\n")
        write(cls.root / "docs" / "adr" / "0001-old.md",
              adr("superseded by ADR-0002", "2025-12-01", "Old"))
        write(cls.root / "docs" / "adr" / "0002-new.md",
              adr("accepted", "2026-01-02", "New"))
        write(cls.root / "docs" / "fixes" / "bug" / "defect.md",
              "# Defect\n\nSee ADR-0002.\n")
        write(cls.root / "docs" / "kb" / "page.md",
              "---\nsummary: A fact.\nsources: docs/adr/0002-new.md\n"
              "verified: abc\nrelated:\n---\n\n# Page\n")
        cls.a = commit(cls.root, "2026-01-01T10:00:00+00:00",
                        "add idea and prd")
        write(run / "architecture.md",
              "# Arch\n\nPer ADR-0001 and ADR-0002.\n\n```\nADR-0003\n```\n")
        write(run / "breakdown.md",
              "# Breakdown\n\n- [x] **WO-0001** Build it (tracker: #12)\n")
        cls.b = commit(cls.root, "2026-01-02T10:00:00+00:00", "design")
        write(run / "prd.md",
              "---\nstage: prd\nid: PRD-0001\n---\n\n# P\n\nMore.\n")
        cls.c = commit(cls.root, "2026-01-04T10:00:00+00:00", "tweak prd")
        write(run / "release.md", "# Release\n\nCloses #13\n")
        write(run / "retro.md", "# Retro\n")
        cls.d = commit(cls.root, "2026-01-05T10:00:00+00:00", "ship")

    def trace(self, *argv, run=None, environ=CI):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = trace_view.main([*argv, "--root", str(self.root)],
                                   run=run or FakeGh(), environ=environ)
        return code, out.getvalue()

    def offline_report(self, header, since="2026-01-01"):
        return "\n".join([
            f"{header} as of {self.d}",
            "note: issue history not read (CI is set)",
            "TICKETS",
            "  ----------  #12 tracker of WO-0001",
            "  ----------  #13 Closes line in release.md",
            "REQUIREMENTS",
            f"  2026-01-01  idea.md created  {self.a}",
            f"  2026-01-01  prd.md created (PRD-0001)  {self.a}",
            f"  2026-01-02  breakdown.md created  {self.b}",
            f"  2026-01-04  prd.md changed, 2 commits  {self.c}",
            "DECISIONS",
            "  2025-12-01  ADR-0001 superseded by ADR-0002 (2026-01-02),"
            " cited by architecture.md",
            "  2026-01-02  ADR-0002 accepted, cited by architecture.md",
            f"  2026-01-02  architecture.md created  {self.b}",
            "FEEDBACK",
            f"  2026-01-05  release.md created  {self.d}",
            f"  2026-01-05  retro.md created  {self.d}",
            f"CHANGES SINCE {since}",
        ])


class TestRunReport(Repo):
    def test_a_run_ref_prints_four_dated_sections_offline(self):
        code, out = self.trace("feature:demo")
        self.assertEqual(code, 0)
        self.assertEqual(out, self.offline_report(
            "feature:demo (PRD-0001)") + "\n" + "\n".join([
                f"  2026-01-01  idea.md: add idea and prd  {self.a}",
                f"  2026-01-01  prd.md: add idea and prd  {self.a}",
                f"  2026-01-02  architecture.md: design  {self.b}",
                f"  2026-01-02  breakdown.md: design  {self.b}",
                f"  2026-01-04  prd.md: tweak prd  {self.c}",
                f"  2026-01-05  release.md: ship  {self.d}",
                f"  2026-01-05  retro.md: ship  {self.d}",
            ]) + "\n")

    def test_since_narrows_only_the_changes_list(self):
        code, out = self.trace("feature:demo", "--since", "2026-01-04")
        self.assertEqual(code, 0)
        self.assertEqual(out, self.offline_report(
            "feature:demo (PRD-0001)", since="2026-01-04") + "\n" +
            "\n".join([
                f"  2026-01-04  prd.md: tweak prd  {self.c}",
                f"  2026-01-05  release.md: ship  {self.d}",
                f"  2026-01-05  retro.md: ship  {self.d}",
            ]) + "\n")

    def test_a_malformed_since_is_a_problem_string(self):
        code, out = self.trace("feature:demo", "--since", "last week")
        self.assertEqual(code, 1)
        self.assertEqual(out, "trace: --since takes YYYY-MM-DD, not"
                              " 'last week'\ntrace: 1 problem(s)\n")

    def test_an_unreadable_kb_page_key_is_a_problem_string(self):
        page = self.root / "docs" / "kb" / "bad.md"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_bytes(b"---\nsources: x\n---\n\xff\n")
        code, out = self.trace("docs/kb/bad.md")
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith(
            "trace: cannot read docs/kb/bad.md: "), out)

    def test_an_impossible_since_date_is_a_problem_string(self):
        for bad in ("2026-13-01", "2026-02-30"):
            code, out = self.trace("feature:demo", "--since", bad)
            self.assertEqual(code, 1)
            self.assertEqual(out, "trace: --since takes YYYY-MM-DD, not"
                                  f" {bad!r}\ntrace: 1 problem(s)\n")

    def test_the_budget_caps_the_report_in_bytes(self):
        code, out = self.trace("feature:demo", "--budget", "200")
        self.assertEqual(code, 0)
        self.assertLessEqual(len(out.encode("utf-8")), 200)
        self.assertTrue(out.endswith(
            "... cut at 200 bytes; raise --budget\n"), out)
        self.assertTrue(out.startswith(
            f"feature:demo (PRD-0001) as of {self.d}\n"))

    def view(self, **sections):
        lists = {name: [trace_view.event("", "2026-01-01", f"{name} {n:03}") for n in range(count)] for name, count in sections.items()}
        return {"key": "k", "run": None, "prd": None, "head": "h", "since": "s", "notes": [], "decisions": [], "requirements": [], "tickets": [],
                "feedback": [], "changes": [], **lists}

    def test_a_cut_report_keeps_some_of_every_section(self):
        view = self.view(decisions=50, pages=2, requirements=9, feedback=4, changes=60)
        whole = "".join(f"{line}\n" for line in trace_view.render(view))
        self.assertEqual(trace_view.fit(view, len(whole)), whole)
        for budget in (900, 1500, 2500, len(whole) - 1):
            with self.subTest(budget):
                out = trace_view.fit(view, budget)
                self.assertLessEqual(len(out), budget)
                self.assertGreater(len(out), budget - 80)
                self.assertTrue(out.endswith(f"... cut at {budget} bytes; raise --budget\n"))
                self.assertIn("DECISIONS\n  2026-01-01  decisions 000\n  2026-01-01  decisions 001\n  2026-01-01  decisions 002\n", out)
                self.assertIn("PAGES\n  2026-01-01  pages 000\n  2026-01-01  pages 001\nREQUIREMENTS\n", out)
                self.assertIn("  2026-01-01  requirements 008\nTICKETS\nFEEDBACK\n", out)
                self.assertIn("  2026-01-01  changes 059\n... cut", out)
                shown = [int(line.split()[-1]) for line in out.splitlines() if " changes " in line]
                self.assertEqual(shown, list(range(60 - len(shown), 60)))
                self.assertIn(f"CHANGES SINCE s\n  ... {60 - len(shown)} earlier\n", out)
        # What room there is goes to the first section first.
        out = trace_view.fit(view, 1500)
        self.assertEqual(out.count(" changes "), 3)
        self.assertGreater(out.count(" decisions "), 8)
        self.assertIn(f"  ... {50 - out.count(' decisions ')} more\nPAGES\n", out)

    def test_a_run_and_a_change_keep_the_right_end_of_each_list(self):
        view = {**self.view(tickets=9, requirements=9, decisions=9, changes=30), "run": "feature:x", "meetings": []}
        out = trace_view.fit(view, 600)
        self.assertRegex(out, "TICKETS\n  ... [0-9] earlier\n(  .*\n)*  2026-01-01  tickets 008\nREQUIREMENTS\n  ... 6 earlier\n")
        self.assertIn("  2026-01-01  decisions 008\nFEEDBACK\n", out)
        view = {**self.view(changes=1), "message": [f"m{n}" for n in range(90)], "files": [f"f{n}" for n in range(90)]}
        out = trace_view.fit(view, 400)
        self.assertIn("MESSAGE\n  m0\n  m1\n", out)
        self.assertIn("FILES\n  f0\n  f1\n  f2\n  ... 87 more\n... cut", out)

    def test_a_cut_list_by_date_keeps_what_has_no_date(self):
        view = {**self.view(feedback=20, changes=30), "run": "feature:x", "meetings": []}
        view["feedback"].insert(0, trace_view.event("", None, "retro.md not committed"))
        out = trace_view.fit(view, 700)
        self.assertRegex(out, "FEEDBACK\n  ... [0-9]+ earlier\n(  2026.*\n)*  2026-01-01  feedback 019\n  -{10}  retro.md not committed\nCHANGES")

    def test_a_cut_report_counts_bytes_and_the_item_that_comes_next(self):
        view = self.view(pages=9, changes=40)
        for n, item in enumerate(view["changes"]):
            item["text"] = f"changes {'é' * (n * 7 % 60)} {n:03}"
        for budget in range(700, 1500, 7):
            out = trace_view.fit(view, budget)
            self.assertLessEqual(len(out.encode()), budget)
            self.assertIn("PAGES\n  2026-01-01  pages 000\n", out)
            self.assertIn("  2026-01-01  changes ", out)
            self.assertIn(" 039\n... cut", out)

    def test_a_topic_keeps_its_best_matches_and_newest_commits(self):
        view = self.view(decisions=10, requirements=10, meetings=10, changes=10)
        del view["tickets"], view["feedback"]
        out = trace_view.fit(view, 700)
        for name in ("decisions", "requirements", "meetings"):
            self.assertIn(f"{name.upper()}\n  2026-01-01  {name} 000\n", out)
        self.assertIn("  2026-01-01  changes 009\n... cut", out)

    def test_a_maintenance_run_cites_its_adr_and_has_no_prd(self):
        code, out = self.trace("maintenance:bug")
        self.assertEqual(code, 0)
        self.assertEqual(out, "\n".join([
            f"maintenance:bug as of {self.d}",
            "note: issue history not read (CI is set)",
            "TICKETS",
            "REQUIREMENTS",
            f"  2026-01-01  defect.md created  {self.a}",
            "DECISIONS",
            "  2026-01-02  ADR-0002 accepted, cited by defect.md",
            "FEEDBACK",
            "CHANGES SINCE 2026-01-01",
            f"  2026-01-01  defect.md: add idea and prd  {self.a}",
        ]) + "\n")


class TestAShallowClone(Repo):
    """Git shows the oldest commit it has as one that added every file."""

    def clone(self, depth):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = git_repo.clone(self.root.as_uri(), Path(tmp.name) / "c", "--depth", str(depth))

    def test_a_run_claims_nothing_of_the_edge_commit(self):
        self.clone(3)  # design is the edge
        lines = self.trace("feature:demo")[1].splitlines()
        self.assertIn(f"  2026-01-02  prd.md created (PRD-0001) in this commit or an earlier one  {self.b}", lines)
        self.assertIn(f"  2026-01-04  prd.md changed, 1 in this shallow clone  {self.c}", lines)
        self.assertNotIn("idea.md changed", " ".join(lines))
        self.assertTrue(any("release.md created" in line and self.d in line for line in lines), lines)
        self.assertEqual(lines[lines.index("CHANGES SINCE 2026-01-02") + 1:], [
            f"  2026-01-04  prd.md: tweak prd  {self.c}", f"  2026-01-05  release.md: ship  {self.d}",
            f"  2026-01-05  retro.md: ship  {self.d}"])

    def test_a_file_was_not_changed_by_the_edge_commit(self):
        self.clone(1)
        code, out = self.trace("docs/adr/0002-new.md")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.endswith("CHANGES SINCE 2026-01-05\n"), out)

    def test_words_do_not_date_a_run_by_the_edge_commit(self):
        write(self.run_dir / "idea.md", "# Zebra one\n")
        edge = commit(self.root, "2026-01-06T10:00:00+00:00", "one")
        write(self.root / "docs" / "features" / "new" / "idea.md", "# Zebra two\n")
        last = commit(self.root, "2026-01-07T10:00:00+00:00", "two")
        self.clone(2)
        out = self.trace("zebra")[1]
        self.assertIn(f"feature:demo (PRD-0001): Zebra one (in its title), from this commit or an earlier one  {edge}\n", out)
        self.assertIn(f"  2026-01-07  feature:new: Zebra two (in its title)  {last}\n", out)

    def test_a_run_with_one_file_from_the_edge_is_older(self):
        git = ["git", "-C", str(self.root), "-c", "user.email=t@example.com", "-c", "user.name=T", "-c", "commit.gpgsign=false"]
        run = self.root / "docs" / "features" / "z"
        write(run / "prd.md", "# P\n")
        commit(self.root, "2026-01-06T10:00:00+00:00", "prd")
        subprocess.run([*git, "checkout", "-qb", "side"], check=True)
        for day, path in ((7, self.root / "x.md"), (8, run / "idea.md")):
            write(path, "# Zebra\n")
            commit(self.root, f"2026-01-0{day}T10:00:00+00:00", "side")
        subprocess.run([*git, "checkout", "-q", "-"], check=True)
        for day in (9, 10):
            write(self.root / "docs" / "notes.md", str(day))  # else git reads only the side
            commit(self.root, f"2026-01-{day:02}T10:00:00+00:00", "main")
        env = {**os.environ, "GIT_AUTHOR_DATE": "2026-01-11T10:00:00+00:00", "GIT_COMMITTER_DATE": "2026-01-11T10:00:00+00:00"}
        subprocess.run([*git, "merge", "-q", "--no-ff", "-m", "both", "side"], check=True, env=env)
        self.assertNotIn("earlier one", self.trace("zebra")[1])
        self.clone(3)
        self.assertRegex(self.trace("zebra")[1], "  2026-01-08  feature:z: Zebra .*, from this commit or an earlier one  ")

    def test_a_merge_leaves_two_edges(self):
        git = ["git", "-C", str(self.root), "-c", "user.email=t@example.com", "-c", "user.name=T", "-c", "commit.gpgsign=false"]
        idea = self.run_dir / "idea.md"
        write(idea, "# Idea\n" + "\nline\n" * 9)
        commit(self.root, "2026-01-06T10:00:00+00:00", "longer")
        subprocess.run([*git, "checkout", "-qb", "side"], check=True)
        write(idea, "# Side\n" + "\nline\n" * 9)
        commit(self.root, "2026-01-07T10:00:00+00:00", "side")
        subprocess.run([*git, "checkout", "-q", "-"], check=True)
        write(idea, "# Idea\n" + "\nline\n" * 9 + "\nend\n")
        commit(self.root, "2026-01-08T10:00:00+00:00", "ours")
        env = {**os.environ, "GIT_AUTHOR_DATE": "2026-01-09T10:00:00+00:00", "GIT_COMMITTER_DATE": "2026-01-09T10:00:00+00:00"}
        subprocess.run([*git, "merge", "-q", "--no-ff", "-m", "both", "side"], check=True, env=env)
        self.clone(2)
        code, out = self.trace("feature:demo")
        self.assertEqual(code, 0, out)
        lines = [line for line in out.splitlines() if "idea.md" in line]
        self.assertEqual([line for line in lines if "created in this commit or an earlier one" not in line], [])
        self.assertEqual(len(lines), 1, out)
        self.assertTrue(out.endswith("CHANGES SINCE 2026-01-07\n"), out)

    def test_a_clone_that_holds_the_root_commit_says_it_all(self):
        whole = self.trace("feature:demo")[1]
        self.clone(9)
        self.assertEqual(self.trace("feature:demo")[1], whole)


class TestKeyResolution(Repo):
    def header(self, key):
        code, out = self.trace(key)
        self.assertEqual(code, 0, out)
        return out.splitlines()[0]

    def test_every_key_kind_resolves_to_its_run(self):
        expected = f"feature:demo (PRD-0001) as of {self.d}"
        for key in ("feature:demo", "PRD-0001", "WO-0001",
                    "#12", "#13", "docs/kb/page.md"):
            with self.subTest(key=key):
                self.assertEqual(self.header(key), expected)

    def test_a_decisions_number_shows_the_decision(self):
        code, out = self.trace("ADR-0002")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines()[0], f"ADR-0002 as of {self.d}")
        self.assertIn("DECISIONS\n  2026-01-02  ADR-0002 accepted: New (this decision", out)
        self.assertIn("note: mentioned, but not changed, by feature:demo, maintenance:bug\n", out)
        path = "docs/adr/0002-new.md"
        self.assertEqual(out, self.trace(path)[1].replace(f"{path} as of", "ADR-0002 as of"))

    def test_a_number_two_decisions_hold_names_the_other(self):
        write(self.root / "docs/adr/0002-other.md", adr("accepted", "2026-01-04", "Other"))
        code, out = self.trace("ADR-0002")
        self.assertEqual(code, 0, out)
        self.assertIn("note: this is docs/adr/0002-new.md; ADR-0002 is also docs/adr/0002-other.md\n", out)
        self.assertIn("note: mentioned, but not changed, by feature:demo, maintenance:bug\n", out)
        self.assertIn("DECISIONS\n  2026-01-02  ADR-0002 accepted: New (this decision", out)

    def test_an_unreadable_decision_still_names_the_runs_that_cite_it(self):
        (self.root / "docs/adr/0002-new.md").write_bytes(b"\xff")
        self.assertIn("note: mentioned, but not changed, by feature:demo, maintenance:bug\n", self.trace("ADR-0002")[1])

    def test_a_run_changed_with_the_decision_is_not_only_a_mention(self):
        write(self.root / "docs/adr/0002-new.md", adr("accepted", "2026-01-02", "New") + "\nMore.\n")
        write(self.root / "docs/fixes/bug/defect.md", "# Defect\n\nSee ADR-0002 again.\n")
        commit(self.root, "2026-01-06T10:00:00+00:00", "both")
        out = self.trace("ADR-0002")[1]
        self.assertIn("note: mentioned, but not changed, by feature:demo\n", out)
        self.assertIn("maintenance:bug: Defect (changed in the same commit)", out)

    def test_a_cited_number_with_no_file_shows_a_run_that_cites_it(self):
        write(self.run_dir / "idea.md", "# Idea\n\nADR-0005\n")
        write(self.root / "docs/fixes/bug/notes.md", "ADR-0005\n")
        self.assertEqual(self.header("ADR-0005"), f"feature:demo (PRD-0001) as of {self.d}")
        self.assertNotIn("the decision itself", self.trace("ADR-0005")[1])

    def test_an_issue_read_through_a_cited_decision_names_its_file(self):
        gh = FakeGh({("api", f"{ISSUES}/30"): json.dumps(rest_issue(
            30, "Bug", "2026-01-06T00:00:00Z", body="Against ADR-0002."))})
        out = self.trace("#30", run=gh, environ={})[1]
        self.assertIn("note: ADR-0002 is also cited by maintenance:bug\n"
                      "note: this is a run that cites ADR-0002; for the decision itself trace docs/adr/0002-new.md\n", out)

    def test_the_other_citing_runs_are_capped_at_five(self):
        runs = [{"ref": f"feature:r{n}"} for n in range(8)]
        self.assertEqual(trace_view.pick("ADR-0001", None, runs), (
            runs[0], ["ADR-0001 is also cited by feature:r1, feature:r2,"
                      " feature:r3, feature:r4, feature:r5 and 2 more"]))

    def test_unresolvable_keys_are_exact_problem_strings(self):
        cases = {
            "banana": "trace: banana is not a run ref, typed id, issue"
                      " number (#N), docs/kb/ page or file git knows",
            "feature:nope": "trace: feature:nope names no run directory",
            # docs/ is a candidate directory but holds no run artifact
            # here: no product run, not an empty view and exit 0.
            "product": "trace: product names no run directory",
            "ADR-0009": "trace: ADR-0009 is declared or cited by no run",
            "docs/adr": "trace: docs/adr is a directory; name one file",
            "../out.py": "trace: ../out.py is not a run ref, typed id,"
                         " issue number (#N), docs/kb/ page or file git"
                         " knows",
            "docs/kb/none.md": "trace: docs/kb/none.md does not exist",
            "#30": "trace: #30 has no tracker row or Closes line in any"
                   " run, and issue history was not read (CI is set)",
            # The issue key has no leading zero (cost_ledger.ISSUE_KEY).
            "#0": "trace: #0 is not a run ref, typed id, issue number"
                  " (#N), docs/kb/ page or file git knows",
            "#012": "trace: #012 is not a run ref, typed id, issue number"
                    " (#N), docs/kb/ page or file git knows",
        }
        for key, problem in cases.items():
            with self.subTest(key=key):
                self.assertEqual(self.trace(key),
                                 (1, f"{problem}\ntrace: 1 problem(s)\n"))

    def origin(self, url):
        subprocess.run(["git", "-C", str(self.root), "remote", "add", "origin", url], check=True)

    def test_a_key_reads_the_same_however_people_write_it(self):
        self.origin("https://github.com/acme/app.git")
        page = "docs/kb/page.md"
        for key, forms in {
                "#12": ("12", " #12 ", "issue 12", "PR #12", "GH-12", "pull/12", "acme/app#12", "Acme/App#12",
                        "https://github.com/acme/app/issues/12", "https://github.com/acme/app/pull/12/files#r1",
                        "github.com/acme/app/pull/12?x=1"),
                "ADR-0002": ("adr-0002", "ADR-2", "adr 2", "ADR0002", "adr_002"),
                "PRD-0001": ("prd-1",), "WO-0001": ("wo-0001",),
                "feature:demo": ("demo", "Demo", "docs/features/demo", "docs/features/demo/", "./docs/features/demo",
                                 str(self.root / "docs/features/demo")),
                "maintenance:bug": ("docs/fixes/bug", "bug"),
                page: ("docs/kb/page", f"{page}:3", f"{page}#L3", "./" + page, str(self.root / page)),
                "docs/adr/0001-old.md": ("docs/adr/0001-old.md:12", "docs/adr/0001-old.md:12:5", "docs/adr/0001-old.md:3-9",
                                         "docs/adr/0001-old.md#L3-L9", "docs/adr/0001-old.md#L1C2-L3C4", "docs\\adr\\0001-old.md", "`docs/adr/0001-old.md`",
                                         "https://github.com/acme/app/blob/main/docs/adr/0001-old.md?plain=1#L3")}.items():
            want = self.trace(key)
            self.assertEqual(want[0], 0, want)
            for form in forms:
                with self.subTest(form):
                    self.assertEqual(self.trace(form), want)

    def test_a_name_that_exists_is_never_read_as_something_else(self):
        for name in ("12", "demo", "adr-2", "x.py:12"):
            write(self.root / name, "x\n")
        commit(self.root, "2026-01-08T10:00:00+00:00", "odd names")
        for name in ("12", "demo", "adr-2", "x.py:12"):
            with self.subTest(name):
                self.assertRegex(self.trace(name)[1], rf"^{name} as of ")

    def test_a_deleted_name_is_never_read_as_something_else(self):
        names = ("12", "demo", "adr-2", "x.py:12", "docs/adr/gone.md", "tools/same.py", "tools/`q`")
        for name in (*names, "x.py", "same.py"):
            write(self.root / name, "x\n")
        commit(self.root, "2026-01-08T10:00:00+00:00", "odd names")
        for name in names:
            (self.root / name).unlink()
        commit(self.root, "2026-01-09T10:00:00+00:00", "drop them")
        (self.root / "tools").mkdir(exist_ok=True)
        for name in names:
            with self.subTest(name):
                out = self.trace(name)[1]
                self.assertRegex(out, rf"^{name} as of ")
                self.assertIn(f"{name} is no longer in the tree", out)
        for where, key, want in (("docs/adr", "gone.md", "docs/adr/gone.md"), ("tools", "same.py", "tools/same.py"),
                                 ("tools", "same.py:4", "tools/same.py"), ("tools", "`same.py`", "tools/same.py"),
                                 ("tools", "x.py", "x.py")):
            with self.subTest(where=where, key=key):
                self.assertEqual(self.trace_from(where, key), self.trace(want))

    def test_a_file_that_moved_is_traced_where_it_is_now(self):
        body = "".join(f"line {n}\n" for n in range(9))
        write(self.root / "one.py", body)
        write(self.root / "gone.py", body.replace("line", "word"))
        commit(self.root, "2026-01-08T10:00:00+00:00", "first")
        for n, (old, new) in enumerate((("one.py", "lib/two.py"), ("lib/two.py", "tools/a b\u00e9.py"), ("gone.py", "lib/last.py"))):
            write(self.root / new, (self.root / old).read_text(encoding="utf-8"))
            (self.root / old).unlink()
            commit(self.root, f"2026-01-09T1{n}:00:00+00:00", "move")
        (self.root / "lib/last.py").unlink()
        commit(self.root, "2026-01-10T10:00:00+00:00", "drop")
        head, *rest = self.trace("tools/a b\u00e9.py")[1].splitlines()
        for key in ("one.py", "lib/two.py", "one.py:3", "`one.py`"):
            with self.subTest(key):
                old = key.strip("`").removesuffix(":3")
                self.assertEqual(self.trace(key)[1].splitlines(), [head, f"note: {old} is now tools/a b\u00e9.py", *rest])
        out = self.trace("gone.py")[1]
        self.assertRegex(out, "^lib/last.py as of ")
        self.assertIn("\nnote: gone.py is now lib/last.py\n", out)
        self.assertIn("\nnote: lib/last.py is no longer in the tree\n", out)
        write(self.root / "one.py", "another\n")
        self.assertRegex(self.trace("one.py")[1], "^one.py as of ")

    def test_a_moved_file_keeps_what_its_old_path_had(self):
        body = "".join(f"line {n}\n" for n in range(9))
        for n, name in enumerate("abc", 1):  # alike, so `--follow` may take another one's past
            write(self.root / f"old/{name}/same.json", body)
            commit(self.root, f"2026-01-0{n}T10:00:00+00:00", f"add {name}")
        write(self.root / "docs/adr/0071-one.md", "# ADR-0071: One\n\n- Status: accepted\n- Date: 2026-01-04\n\n`old/c/same.json` stays.\n")
        commit(self.root, "2026-01-04T10:00:00+00:00", "decide")
        for name in "abc":
            write(self.root / f"new/{name}/same.json", body)
            (self.root / f"old/{name}/same.json").unlink()
        commit(self.root, "2026-01-05T10:00:00+00:00", "move all")
        write(self.root / "new/c/same.json", body + "more\n")
        commit(self.root, "2026-01-06T10:00:00+00:00", "edit c")
        out = self.trace("old/c/same.json")[1]
        self.assertRegex(out, "^new/c/same.json as of ")
        self.assertRegex(out, r"ADR-0071 .*\(it names the file\)")
        self.assertEqual(re.findall(r"  (add [bc]|move all|edit c)  ", out), ["add c", "move all", "edit c"])

    def test_a_moved_file_leaves_out_who_had_its_name_before(self):
        write(self.root / "app.py", "old\n")
        commit(self.root, "2026-01-08T10:00:00+00:00", "old app")
        write(self.root / "v2/app.py", "".join(f"line {n}\n" for n in range(9)))
        commit(self.root, "2026-01-09T10:00:00+00:00", "new app")
        (self.root / "app.py").unlink()
        commit(self.root, "2026-01-10T10:00:00+00:00", "drop the old app")
        (self.root / "v2/app.py").rename(self.root / "app.py")
        commit(self.root, "2026-01-11T10:00:00+00:00", "move")
        self.assertEqual(re.findall(r"  (old app|new app|drop the old app|move)  ", self.trace("v2/app.py")[1]), ["new app", "move"])

    def test_a_file_that_moved_into_docs_kb_is_still_a_file(self):
        write(self.root / "notes.md", "".join(f"line {n}\n" for n in range(9)))
        commit(self.root, "2026-01-08T10:00:00+00:00", "add notes")
        (self.root / "notes.md").rename(self.root / "docs/kb/notes.md")
        commit(self.root, "2026-01-09T10:00:00+00:00", "move")
        code, out = self.trace("notes.md")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, "^docs/kb/notes.md as of ")
        self.assertIn("  add notes  ", out)

    def test_a_page_no_run_is_behind_is_traced_as_a_file(self):
        page = "---\nsummary: x\nsources: src/a.py\nverified: abc\nrelated:\n---\n\n# Verdict\n\nPer ADR-0002.\n"
        write(self.root / "docs/kb/verdict.md", page)
        sha = commit(self.root, "2026-01-08T10:00:00+00:00", "add the verdict")
        gh = FakeGh()
        code, out = self.trace("docs/kb/verdict.md", run=gh, environ={})
        self.assertEqual((code, gh.calls), (0, []), out)
        self.assertRegex(out, "^docs/kb/verdict.md as of ")
        self.assertIn("ADR-0002 accepted: New (the file cites it", out)
        self.assertIn(f"  2026-01-08  add the verdict  {sha}\n", out)
        self.assertEqual(self.trace("docs/kb/verdict.md:3")[1], out)
        (self.root / "docs/kb/verdict.md").rename(self.root / "docs/kb/moved.md")
        commit(self.root, "2026-01-09T10:00:00+00:00", "move it")
        out = self.trace("docs/kb/verdict.md")[1]
        self.assertIn("note: docs/kb/verdict.md is now docs/kb/moved.md\n", out)
        self.assertIn("  add the verdict  ", out)
        write(self.root / "docs/kb/draft.md", page)
        self.assertIn("note: docs/kb/draft.md is not committed\n", self.trace("docs/kb/draft.md")[1])
        # One whose sources lead to a run is still that run.
        self.assertRegex(self.trace("docs/kb/page.md")[1], "^(feature|maintenance):")
        self.assertIn("note: this is a run that cites ADR-0002; for the decision itself trace docs/adr/0002-new.md\n", self.trace("docs/kb/page.md")[1])
        write(self.root / "docs/kb/direct.md", page.replace("src/a.py", "docs/features/demo/prd.md"))
        out = self.trace("docs/kb/direct.md")[1]
        self.assertRegex(out, "^feature:demo ")
        for text in (out, self.trace("PRD-0001")[1], self.trace("WO-0001")[1], self.trace("feature:demo")[1]):
            self.assertNotIn("for the decision itself", text)

    def test_a_page_that_moved_is_traced_where_it_is_now(self):
        (self.root / "docs/kb/new.md").write_bytes((self.root / "docs/kb/page.md").read_bytes())
        (self.root / "docs/kb/page.md").unlink()
        commit(self.root, "2026-01-09T10:00:00+00:00", "rename the page")
        want = self.trace("docs/kb/new.md")[1]
        for key in ("docs/kb/page.md", "docs/kb/page"):
            out, note = self.trace(key)[1], "note: docs/kb/page.md is now docs/kb/new.md\n"
            self.assertIn(note, out)
            self.assertEqual(out.replace(note, ""), want)

    def test_a_name_that_only_one_file_has_is_that_file(self):
        for name in ("lib/deep/only.py", "a/both.py", "b/both.py", "lib/demo.md", "x/Makefile"):
            write(self.root / name, "x\n")
        commit(self.root, "2026-01-08T10:00:00+00:00", "files")
        want = self.trace("lib/deep/only.py")
        for key in ("only.py", "deep/only.py", "only.py:4", "`only.py`", "deep\\only.py"):
            with self.subTest(key):
                self.assertEqual(self.trace(key), want)
        for key in ("both.py", "eep/only.py", "nly.py", "Makefile", "*.py"):
            with self.subTest(key):
                self.assertEqual(self.trace(key)[0], 1)
        self.assertEqual(self.trace("demo"), self.trace("feature:demo"))

    def test_a_file_and_a_name_in_it_is_the_file(self):
        write(self.root / "src/a.py", "x\n")
        commit(self.root, "2026-01-08T10:00:00+00:00", "files")
        want = self.trace("src/a.py")
        for key in ("src/a.py#run", "src/a.py#Case.run", "`src/a.py#run`", "a.py#run"):
            with self.subTest(key):
                self.assertEqual(self.trace(key), want)
        self.assertEqual(self.trace("docs/adr/0001-old.md#the-decision"), self.trace("docs/adr/0001-old.md"))
        self.assertEqual(self.trace("nope.py#run")[0], 1)

    def test_what_nothing_knows_is_said_as_typed(self):
        for key in ("zz.py:12", "nope#L3", "docs/kb/none:3"):
            with self.subTest(key):
                self.assertEqual(self.trace(key), (1, f"trace: {key} is not a run ref, typed id, issue number (#N), docs/kb/"
                                                   " page or file git knows\ntrace: 1 problem(s)\n"))
        self.assertEqual(self.trace("maintenance:3")[1].splitlines()[0], "trace: maintenance:3 names no run directory")

    def test_a_run_slug_that_reads_like_an_issue_is_the_run(self):
        write(self.root / "docs/fixes/issue-12/defect.md", "# Defect\n")
        self.assertEqual(self.trace("issue-12"), self.trace("maintenance:issue-12"))

    def test_a_link_to_a_branch_with_a_slash(self):
        self.origin("https://github.com/acme/app.git")
        for name in ("tools/README.md", "README.md"):
            write(self.root / name, "x\n")
        commit(self.root, "2026-01-08T10:00:00+00:00", "readmes")
        link = "https://github.com/acme/app/blob/{}/tools/README.md"
        self.assertEqual(self.trace(link.format("a1b2c3d4")), self.trace("tools/README.md"))
        self.assertEqual(self.trace(link.format("gone").replace("tools/README", "docs/adr/0001-old"))[0], 0)
        self.assertEqual(self.trace("https://github.com/acme/app/blob/feat/tools/README.md"), (
            1, "trace: https://github.com/acme/app/blob/feat/tools/README.md names a branch this checkout does not have:"
               " give the path\ntrace: 1 problem(s)\n"))
        subprocess.run(["git", "-C", str(self.root), "branch", "feat/tools"], check=True)
        self.assertEqual(self.trace("https://github.com/acme/app/blob/feat/tools/README.md"), self.trace("README.md"))

    def test_a_key_of_another_repository_is_refused(self):
        said = "trace: {} names another repository than origin\ntrace: 1 problem(s)\n"
        for url in ("https://github.com/acme/app", "git@github.com:acme/app.git", "http://p@127.0.0.1:80/git/acme/app"):
            with self.subTest(url):
                self.origin(url)
                for key in ("other/app#12", "https://github.com/acme/other/issues/12", "https://github.com/acme/app2/blob/m/a.py"):
                    self.assertEqual(self.trace(key), (1, said.format(key)))
                self.assertEqual(self.trace("acme/app#12")[0], 0)
                subprocess.run(["git", "-C", str(self.root), "remote", "remove", "origin"], check=True)
        self.assertEqual(self.trace("acme/app#12"), (1, said.format("acme/app#12")))

    def test_a_slug_two_runs_share_names_both(self):
        write(self.root / "docs/fixes/demo/defect.md", "# Defect\n")
        self.assertEqual(self.trace("demo"), (1, "trace: demo names more than one run: feature:demo, maintenance:demo\n"
                                              "trace: 1 problem(s)\n"))

    def trace_from(self, where, key):
        out = io.StringIO()
        with contextlib.chdir(self.root / where), contextlib.redirect_stdout(out):
            return trace_view.main([key], run=FakeGh(), environ=CI), out.getvalue()

    def test_from_a_subfolder_it_reads_the_whole_repo(self):
        for key, want in (("0001-old.md", "docs/adr/0001-old.md"), ("docs/adr/0001-old.md", "docs/adr/0001-old.md"),
                          ("../adr/0001-old.md:4", "docs/adr/0001-old.md"), ("../kb/page.md", "docs/kb/page.md"),
                          ("../features/demo", "feature:demo"), ("ADR-0002", "ADR-0002")):
            with self.subTest(key):
                self.assertEqual(self.trace_from("docs/adr", key), self.trace(want))

    def test_an_issue_resolves_online_through_the_run_its_body_cites(self):
        gh = FakeGh({("api", f"{ISSUES}/30"): json.dumps(rest_issue(
            30, "Bug", "2026-01-06T00:00:00Z",
            body="Follow-up to maintenance:bug."))})
        code, out = self.trace("#30", run=gh, environ={})
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines()[0], f"maintenance:bug as of {self.d}")


    def test_an_issue_no_run_tracks_shows_what_cites_it(self):
        write(self.root / "docs/meetings/2026-01-07-plan.md", "# Plan\n\n- To do: evict (#45)\n- not other/repo#46, #450\n")
        write(self.root / "docs/kb/evict.md", "---\nsummary: Eviction is manual (#45).\n---\n\n# Evict\n")
        sha = commit(self.root, "2026-01-07T10:00:00+00:00", "note #45")
        code, out = self.trace("#45")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines(), [
            f"#45 as of {sha}",
            "note: no run tracks #45, so this is what cites it; open or trace one",
            "note: issue history not read (CI is set)",
            "DECISIONS",
            "PAGES",
            "  2026-01-07  docs/kb/evict.md: Eviction is manual (#45). (in its text)",
            "REQUIREMENTS",
            "MEETINGS",
            "  2026-01-07  Plan (in its text)",
            "CHANGES SINCE 2026-01-07",
            f"  2026-01-07  note #45  {sha}",
        ])
        self.assertEqual(self.trace("issue 45")[1], out)
        gh = FakeGh({("api", f"{ISSUES}/45"): json.dumps(rest_issue(45, "Evict", "2026-01-06T00:00:00Z", body="x"))})
        self.assertNotIn("issue history", self.trace("#45", run=gh, environ={})[1])
        self.assertIn("  Plan (in its text)\n", self.trace("#45", run=gh, environ={})[1])
        view = json.loads(self.trace("#45", "--since", "2026-02-01", "--json", run=gh, environ={})[1])
        self.assertEqual((view["issue_history"], view["changes"]), ("read", []))
        self.assertEqual(self.trace("#46")[0], 1)

    def test_a_meeting_that_cites_a_runs_issue_is_in_its_view(self):
        write(self.root / "docs/meetings/2026-01-07-plan.md", "# Plan\n\n- To do: evict (#12)\n")
        write(self.root / "docs/meetings/2026-01-08-other.md", "# Other\n\n- other/repo#12, #120\n")
        write(self.root / "docs/meetings/2026-01-09-both.md", "# Both\n\n- ADR-0001 and #12\n")
        for key in ("feature:demo", "#12"):
            out = self.trace(key)[1]
            self.assertIn("  2026-01-07  Plan (cites its issue)\n  2026-01-09  Both (cites ADR-0001; cites its issue)\n", out)
            self.assertNotIn("Other", out)
        write(self.root / "docs/meetings/2026-01-10-second.md", "# Second\n\n- shipped (#13)\n")
        self.assertIn("  Second (cites its issue)\n", self.trace("feature:demo")[1])
        self.assertNotIn("MEETINGS", self.trace("maintenance:bug")[1])

    def test_the_pages_about_a_file_are_in_its_view(self):
        page = "---\nsummary: {}\nsources: {}\nverified: abc\nrelated:\n---\n\n# T\n\n{}\n"
        kb = self.root / "docs/kb"
        write(self.root / "src/gate.py", "x = 1\n")
        write(kb / "a.md", page.format("Named.", "docs/adr/0001-old.md", "See `src/gate.py`."))
        write(kb / "b.md", page.format("Sourced.", "src/other.py, src/gate.py#check", "x"))
        write(kb / "c.md", page.format("Listed.", "\n  - src/gate.py", "A [link](../../src/gate.py)."))
        write(kb / "d.md", page.format("Another.", "src/gate.pyi, lib/src/gate.py, src/gate", "x"))
        commit(self.root, "2026-01-07T10:00:00+00:00", "add the gate (#50)")
        want = ("PAGES\n  2026-01-07  docs/kb/b.md: Sourced. (its sources name the file)\n"
                "  2026-01-07  docs/kb/c.md: Listed. (its sources name the file; it names the file)\n"
                "  2026-01-07  docs/kb/a.md: Named. (it names the file)\nREQUIREMENTS\n")
        self.assertIn(want, self.trace("src/gate.py")[1])
        write(kb / "self.md", page.format("Mine.", "src/none.py, ./src/other.py", "This is docs/kb/self.md."))
        self.assertNotIn("PAGES", self.trace("docs/kb/self.md")[1])
        write(self.root / "src/other.py", "x = 2\n")
        write(kb / "z.md", page.format("Later.", "src/other.py", "x"))
        commit(self.root, "2026-01-07T12:00:00+00:00", "two more")
        write(kb / "z.md", page.format("Later.", "src/other.py", "y"))
        commit(self.root, "2026-01-07T09:00:00-05:00", "touch z")  # 14:00 in UTC
        self.assertEqual(re.findall(r"docs/kb/(.*?).md: ", self.trace("src/other.py")[1]), ["z", "self", "b"])
        (self.root / "src/gate.py").rename(self.root / "src/door.py")
        commit(self.root, "2026-01-08T10:00:00+00:00", "rename the gate")
        self.assertIn(want, self.trace("src/gate.py")[1])  # by its old name
        self.assertNotIn("PAGES", self.trace("src/door.py")[1])
        write(kb / "e.md", page.format("Why the gate.", "src/x.py", "From #50, not #500."))
        self.assertIn("PAGES\n  ----------  docs/kb/e.md: Why the gate. (cites #50)\nREQUIREMENTS\n", self.trace("#50")[1])
        self.assertNotIn("PAGES", self.trace("docs/features/demo/idea.md")[1])
        self.assertEqual(json.loads(self.trace("docs/features/demo/idea.md", "--json")[1])["pages"], [])


class TestGhRoot(Repo):
    """Issue #1875: gh reads run in --root, not the process cwd."""

    def test_default_gh_runs_with_root_as_cwd(self):
        seen = []

        real = trace_view.runner

        def fake_runner(binary, **options):
            if binary != "gh":
                return real(binary, **options)

            def run(args, input=None, cwd=None):
                seen.append((binary, cwd))
                raise OSError("no gh in this test")
            return run

        out = io.StringIO()
        with mock.patch.object(trace_view, "runner", fake_runner), \
                contextlib.redirect_stdout(out):
            code = trace_view.main(["feature:demo", "--root",
                                    str(self.root)], environ={})
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(seen, [("gh", self.root.resolve())])


class TestNonUtf8Artifact(Repo):
    """Issue #1876: one Latin-1 artifact must not crash every trace."""

    def test_skips_the_artifact_and_notes_it(self):
        (self.run_dir / "architecture.md").write_bytes(b"# caf\xe9\n")
        code, out = self.trace("feature:demo")
        self.assertEqual(code, 0, out)
        self.assertIn("note: cannot read docs/features/demo/architecture.md:"
                      " 'utf-8' codec can't decode byte 0xe9 in position 5:"
                      " invalid continuation byte", out.splitlines())


class TestLockedFolder(Repo):
    """A folder that cannot be opened is named, and the rest is traced."""

    def locked(self, rel, *argv):
        """(exit code, report lines), the same on each kind of Python."""
        found = []
        for silent, lock in locked.both(self.root / rel):
            with self.subTest(rel, silent=silent), lock:
                code, out = self.trace(*argv)
                found.append((code, out.replace(str(self.root), "ROOT").splitlines()))
        self.assertEqual(found[0], found[1])
        return found[0]

    def denied(self, rel):
        return f"cannot read {rel}: [Errno 13] Permission denied: 'ROOT/{rel}'"

    def test_a_locked_folder_is_one_note(self):
        _, before = self.trace("feature:demo")
        for rel in ("docs/fixes", "docs/fixes/bug"):
            code, lines = self.locked(rel, "feature:demo")
            note = f"note: {self.denied(rel)}"
            self.assertEqual((code, lines.count(note)), (0, 1), lines)
            self.assertEqual([line for line in lines if line != note], before.splitlines())

    def test_locked_docs_are_a_problem(self):
        for key in ("feature:demo", "PRD-0001"):
            code, lines = self.locked("docs", key)
            self.assertEqual(code, 1, lines)
            self.assertIn(f"trace: {self.denied('docs')}", lines)

    def test_a_locked_run_is_still_a_run(self):
        code, lines = self.locked("docs/fixes/bug", "maintenance:bug")
        self.assertEqual(code, 0, lines)
        self.assertIn(f"note: {self.denied('docs/fixes/bug')}", lines)

    def test_a_key_that_may_be_in_a_locked_folder_says_so(self):
        for key in ("maintenance:bug", "bug", "zebra words"):
            code, lines = self.locked("docs/fixes", key)
            self.assertEqual((code, lines[1:]), (1, [
                f"trace: {self.denied('docs/fixes')}", "trace: 2 problem(s)"]), lines)

    def test_a_file_in_a_locked_folder_is_traced_from_git(self):
        rel = "docs/fixes/bug/defect.md"
        code, lines = self.locked("docs/fixes", rel)
        self.assertEqual(code, 0, lines)
        self.assertIn(f"note: {self.denied(rel)}", lines)
        self.assertNotIn(f"note: {rel} is no longer in the tree", lines)

    def test_decisions_and_meetings_that_cannot_be_read_are_noted(self):
        write(self.root / "docs" / "meetings" / "2026-01-03-sync.md", "# Sync\n\nADR-0002\n")
        write(self.root / "a.py", "# ADR-0002\n")
        for rel in ("docs/adr", "docs/meetings"):
            for key in ("feature:demo", "a.py", "add idea"):
                code, lines = self.locked(rel, key)
                self.assertEqual((code, lines.count(f"note: {self.denied(rel)}")), (0, 1), lines)

    def test_a_page_in_a_locked_folder_is_not_called_absent(self):
        for key in ("docs/kb/page.md", "docs/kb/none.md"):
            code, lines = self.locked("docs/kb", key)
            self.assertEqual((code, lines), (1, [f"trace: {self.denied(key)}", "trace: 1 problem(s)"]))

    def test_a_page_whose_folder_does_not_list_is_still_read(self):  # chmod 111
        real = os.scandir

        def scandir(path="."):
            if str(path).endswith("kb"):
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)
        _, before = self.trace("docs/kb/page.md")
        with mock.patch.object(os, "scandir", scandir):
            self.assertEqual(self.trace("docs/kb/page.md"), (0, before))

    def test_a_decision_key_says_when_the_decisions_are_locked(self):
        code, lines = self.locked("docs/adr", "ADR-0009")
        self.assertEqual(code, 1)
        self.assertEqual(lines[1:], [f"trace: {self.denied('docs/adr')}", "trace: 2 problem(s)"])

    def test_a_refusal_is_not_called_a_missing_git(self):
        with mock.patch.object(trace_view, "read_key", side_effect=PermissionError(13, "Permission denied", "/x")):
            code, out = self.trace("feature:demo")
        self.assertEqual((code, out.splitlines()[0]), (1, "trace: cannot read: [Errno 13] Permission denied: '/x'"))

    def test_only_what_is_surely_not_there_is_called_missing(self):
        write(self.root / "notes.md", "See maintenance:bug, maintenance:no and PRD-0099.\n")
        said = "note: it cites {}: not among the ADRs in docs/adr/ and the runs here"
        for rel, note in (("docs/none", [said.format("PRD-0099 and maintenance:no")]), ("docs/fixes", []),
                          ("docs/fixes/bug", [said.format("maintenance:no")])):
            code, lines = self.locked(rel, "notes.md")
            self.assertEqual((code, [line for line in lines if "it cites" in line]), (0, note))


class TestIssueHistory(Repo):
    def online_gh(self):
        ship = rest_issue(13, "Ship it", "2026-01-03T13:00:00Z",
                          "2026-01-05T11:00:00Z")
        return FakeGh({
            ("api", f"{ISSUES}/12"): json.dumps(rest_issue(
                12, "Build it", "2026-01-02T13:00:00Z",
                "2026-01-05T09:00:00Z")),
            ("api", f"{ISSUES}/13"): json.dumps(ship),
            ("api", TIMELINE): json.dumps([[
                {"event": "labeled", "label": {"name": "wo:ready"},
                 "created_at": "2026-01-03T00:00:00Z"}]]),
            ("api", f"{ISSUES}/13/timeline"): "[[]]",
            ("api", "repos/{owner}/{repo}"): '{"full_name": "o/r"}',
            SEARCH: search_page([ship, rest_issue(
                20, "Retro on\nfeature:demo", "2026-01-06T00:00:00Z")]),
        })

    def test_online_tickets_and_citing_issues_are_dated(self):
        gh = self.online_gh()
        code, out = self.trace("feature:demo", run=gh, environ={})
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[1:8], [
            "TICKETS",
            "  2026-01-02  #12 opened (tracker of WO-0001): Build it",
            "  2026-01-03  #12 labeled wo:ready",
            "  2026-01-03  #13 opened (Closes line in release.md): Ship it",
            "  2026-01-05  #12 closed",
            "  2026-01-05  #13 closed",
            "REQUIREMENTS",
        ])
        feedback = lines[lines.index("FEEDBACK"):
                         lines.index("CHANGES SINCE 2026-01-01")]
        self.assertEqual(feedback[-1],
                         "  2026-01-06  #20 cites the run (open):"
                         " Retro on feature:demo")
        self.assertIn([*SEARCH, "-f", 'q=repo:o/r is:issue'
                       ' "feature:demo" OR "PRD-0001"',
                       "-f", "per_page=100"], gh.calls)

    def test_every_gh_read_is_rest(self):
        # gh's issue and pr commands use GraphQL, which Claude Code cloud
        # sessions refuse, so issue history was never read there.
        gh = self.online_gh()
        self.trace("feature:demo", run=gh, environ={})
        self.assertEqual({c[0] for c in gh.calls}, {"api"})

    def test_a_search_with_more_results_than_one_page_says_so(self):
        gh = self.online_gh()
        gh.answers[SEARCH] = search_page([rest_issue(
            20, "Retro", "2026-01-06T00:00:00Z")], total=140)
        _, out = self.trace("feature:demo", run=gh, environ={})
        self.assertIn("note: 140 issues cite the run; only the first 1"
                      " were read\n", out)

    def test_a_search_reply_that_is_not_a_full_result_says_so(self):
        unread = "note: issues citing the run were not read (gh api" \
                 " search/issues returned no result list)\n"
        partial = "note: GitHub's issue search timed out, so issues citing" \
                  " the run may be missing\n"
        cases = {
            '{"message": "x"}': unread,
            '{"total_count": null, "items": []}': unread,
            '{"total_count": 1, "items": [null]}': "note: 1 issues cite the"
            " run; only the first 0 were read\n",
            '{"total_count": 0, "incomplete_results": true, "items": []}':
            partial,
        }
        for reply, note in cases.items():
            with self.subTest(reply=reply):
                gh = self.online_gh()
                gh.answers[SEARCH] = reply
                code, out = self.trace("feature:demo", run=gh, environ={})
                self.assertEqual(code, 0)
                self.assertIn(note, out)

    def test_an_answer_with_no_issue_fields_is_not_read_as_history(self):
        for reply in ('{"message": "odd"}',
                      '{"number": 12, "created_at": 5}'):
            with self.subTest(reply=reply):
                gh = self.online_gh()
                gh.answers[("api", f"{ISSUES}/12")] = reply
                code, out = self.trace("feature:demo", run=gh, environ={})
                self.assertEqual(code, 0)
                self.assertIn("note: issue history not read (gh api issue"
                              " #12 returned no issue)\n", out)

    def test_the_product_run_never_searches_for_the_bare_word(self):
        gh = FakeGh()
        found = trace_view.citing_events({"ref": "product", "prd": None},
                                         {}, {"skipped": None, "notes": []},
                                         gh)
        self.assertEqual(found, [])
        self.assertEqual(gh.calls, [])

    def test_the_product_run_still_searches_for_its_prd_id(self):
        gh = FakeGh({("api", "repos/{owner}/{repo}"):
                     '{"full_name": "o/r"}', SEARCH: search_page([])})
        trace_view.citing_events({"ref": "product", "prd": "PRD-0009"},
                                 {}, {"skipped": None, "notes": []}, gh)
        self.assertEqual([c[5] for c in gh.called(*SEARCH)],
                         ['q=repo:o/r is:issue "PRD-0009"'])

    def test_events_order_by_utc_instant_across_offsets(self):
        """20:00+09:00 is 11:00Z, before 12:00Z, and on the same UTC day;
        02:00+09:00 on the 6th is still the 5th in UTC."""
        events = [
            trace_view.event("2026-01-01T12:00:00Z", "2026-01-01", "gh"),
            trace_view.event("2026-01-01T20:00:00+09:00", "2026-01-01",
                             "git"),
            trace_view.event("2026-01-06T02:00:00+09:00", "2026-01-06",
                             "late"),
        ]
        ordered = trace_view._ordered(events)
        self.assertEqual([(e["text"], e["date"]) for e in ordered], [
            ("git", "2026-01-01"), ("gh", "2026-01-01"),
            ("late", "2026-01-05")])

    def test_an_unreachable_gh_is_one_stated_line_and_exit_zero(self):
        gh = FakeGh(failing=["api"])
        code, out = self.trace("feature:demo", run=gh, environ={})
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[1],
                         "note: issue history not read"
                         " (gh api issue #12 failed: boom)")
        self.assertEqual(len(gh.calls), 1)
        self.assertIn("  ----------  #12 tracker of WO-0001",
                      out.splitlines())

    def test_ci_makes_no_gh_call(self):
        gh = FakeGh()
        self.trace("feature:demo", run=gh)
        self.assertEqual(gh.calls, [])


class TestJson(Repo):
    def test_json_carries_the_same_events_for_renderers(self):
        code, out = self.trace("feature:demo", "--json")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(sorted(report), [
            "changes", "decisions", "feedback", "head", "issue_history",
            "key", "meetings", "notes", "prd", "requirements", "run",
            "since", "tickets"])
        self.assertEqual(
            (report["key"], report["run"], report["prd"], report["head"],
             report["since"], report["issue_history"]),
            ("feature:demo", "feature:demo", "PRD-0001", self.d,
             "2026-01-01", "not read (CI is set)"))
        self.assertEqual(report["decisions"][0], {
            "date": "2025-12-01", "commit": None, "ref": "ADR-0001",
            "text": "ADR-0001 superseded by ADR-0002 (2026-01-02),"
                    " cited by architecture.md"})
        self.assertEqual(report["tickets"][0], {
            "date": None, "commit": None, "ref": "#12",
            "text": "#12 tracker of WO-0001"})
        self.assertEqual(report["requirements"][1]["ref"],
                         "docs/features/demo/prd.md")


class TestFileView(Repo):
    """Why is this file the way it is (ADR-0150): links from a file to
    decisions, runs and meetings, each with its evidence."""

    @classmethod
    def build(cls):
        super().build()
        adrs = cls.root / "docs" / "adr"
        write(cls.root / "src" / "cache.py", "# Keyed by tenant: ADR-0002\n")
        write(cls.run_dir / "breakdown.md", "# Breakdown\n\nBuilt.\n")
        write(adrs / "0003-co.md", adr("accepted", "2026-01-03", "Changed"))
        write(cls.root / "docs" / "fixes" / "bug" / "verification.md",
              "# V\n\nRan `src/cache.py`.\n")
        cls.e = commit(cls.root, "2026-01-06T10:00:00+00:00",
                        "add cache\n\nCloses #40, closes #41\nPer ADR-0001.")
        write(adrs / "0004-names.md",
              adr("accepted", "2026-01-07", "Names it").replace(
                  "Body.", "`cache.py` stays small."))
        write(adrs / "0005-fenced.md",
              adr("accepted", "2026-01-07", "Quotes it").replace(
                  "Body.", "```\ncache.py\n```\nand my_cache.py"))
        cls.f = commit(cls.root, "2026-01-07T10:00:00+00:00", "more adrs")

    def test_a_file_lists_its_links_with_the_strongest_evidence_first(self):
        code, out = self.trace("src/cache.py")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines(), [
            f"src/cache.py as of {self.f}",
            "DECISIONS",
            "  2026-01-02  ADR-0002 accepted: New (the file cites it)",
            "  2026-01-07  ADR-0004 accepted: Names it (it names the file)",
            "  2026-01-03  ADR-0003 accepted: Changed (changed in the same"
            " commit)",
            "  2025-12-01  ADR-0001 superseded by ADR-0002 (2026-01-02): Old"
            " (a commit message cites it)",
            "REQUIREMENTS",
            f"  2026-01-06  feature:demo (PRD-0001): Idea (changed in the"
            f" same commit)  {self.e}",
            f"  2026-01-06  maintenance:bug: Defect (changed in the same"
            f" commit)  {self.e}",
            "TICKETS",
            f"  2026-01-06  #40, #41 closed by a commit to this file"
            f"  {self.e}",
            "FEEDBACK",
            "  2026-01-06  maintenance:bug names it in verification.md",
            "CHANGES SINCE 2026-01-06",
            f"  2026-01-06  add cache  {self.e}",
        ])

    def test_a_file_view_never_calls_gh(self):
        gh = FakeGh()
        self.assertEqual(self.trace("src/cache.py", run=gh, environ={})[0], 0)
        self.assertEqual(gh.calls, [])

    def test_a_run_that_only_mentions_the_file_is_a_note(self):
        write(self.root / "docs" / "features" / "other" / "idea.md",
              "# Other\n\nRun `python3 src/cache.py`.\n")
        _, out = self.trace("src/cache.py")
        self.assertIn("note: mentioned, but not changed, by feature:other\n",
                      out)
        self.assertNotIn("feature:other:", out)

    def test_a_commit_with_no_parent_links_nothing(self):
        # The root commit added idea.md, both ADRs and the kb page at
        # once; so does the edge commit of a shallow clone.
        _, out = self.trace("docs/features/demo/idea.md")
        self.assertNotIn("changed in the same commit", out)

    def test_a_shallow_clone_says_older_commits_are_not_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            clone = Path(tmp) / "c"
            git_repo.clone(f"file://{self.root}", clone, "--depth", "1")
            self.root = clone
            _, out = self.trace("src/cache.py")
        self.assertIn("note: the clone is shallow, so older commits are not"
                      " read (git fetch --unshallow)\n", out)
        self.assertNotIn("changed in the same commit", out)

    def test_the_edge_commits_message_links_nothing(self):
        write(self.root / "other.txt", "x\n")
        commit(self.root, "2026-01-08T10:00:00+00:00",
               "unrelated ADR-0003\n\nCloses #99")
        with tempfile.TemporaryDirectory() as tmp:
            clone = Path(tmp) / "c"
            git_repo.clone(f"file://{self.root}", clone, "--depth", "1")
            self.root = clone
            _, out = self.trace("src/cache.py")
        self.assertNotIn("a commit message cites it", out)
        self.assertNotIn("#99", out)

    def test_a_file_name_that_is_not_utf8_elsewhere_does_no_harm(self):
        try:
            with open(os.fsencode(self.root) + b"/caf\xe9.txt", "w"):
                pass
        except OSError:
            self.skipTest("this filesystem takes only UTF-8 names")
        write(self.root / "src" / "cache.py", "# changed\n")
        commit(self.root, "2026-01-08T10:00:00+00:00", "both")
        code, out = self.trace("src/cache.py")
        self.assertEqual(code, 0, out)
        self.assertIn("2026-01-08  both", out)

    def test_a_name_that_is_not_utf8_fits_the_budget(self):
        lines = ["feature:caf\udce9", "x" * 60]
        self.assertEqual(trace_view.cap(lines, 900), "\n".join(lines) + "\n")
        self.assertEqual(trace_view.cap(lines, 70), "feature:caf\udce9\n... cut at 70 bytes; raise --budget\n")

    def test_a_kb_file_that_is_no_page_is_traced_as_a_file(self):
        write(self.root / "docs" / "kb" / "map.svg", "<svg/>\n")
        for key in ("docs/kb/map.svg", "./docs/kb/page.md"):
            with self.subTest(key=key):
                code, out = self.trace(key)
                self.assertEqual(code, 0, out)

    def test_a_relative_link_names_the_file(self):
        write(self.root / "docs" / "adr" / "0006-link.md",
              adr("accepted", "2026-01-08", "Links").replace(
                  "Body.", "See [it](../../src/cache.py)."))
        self.assertIn("ADR-0006 accepted: Links (it names the file)",
                      self.trace("src/cache.py")[1])

    def test_a_link_names_the_file_it_resolves_to(self):
        for folder in (".", "docs", "docs/adr"):
            write(self.root / folder / "README.md", "# R\n")
        for number, target in ((6, "README.md"), (7, "../README.md"),
                               (8, "../../README.md#top")):
            write(self.root / "docs" / "adr" / f"000{number}-l.md",
                  adr("accepted", "2026-01-08", "L").replace(
                      "Body.", f"See [it]({target})."))
        for key, number in (("docs/adr/README.md", 6),
                            ("docs/README.md", 7), ("README.md", 8)):
            with self.subTest(key=key):
                _, out = self.trace(key)
                self.assertEqual(
                    [n for n in (6, 7, 8) if f"ADR-000{n} " in out],
                    [number])

    def test_a_key_that_is_not_utf8_is_one_problem_line(self):
        code, out = self.trace("caf\udce9.txt")
        self.assertEqual((code, out.encode("utf-8").decode()), (
            1, "trace: caf\ufffd.txt is not a run ref, typed id, issue"
            " number (#N), docs/kb/ page or file git knows\n"
            "trace: 1 problem(s)\n"))

    def test_a_shared_name_does_not_link_an_adr(self):
        write(self.root / "lib" / "cache.py", "")
        commit(self.root, "2026-01-08T10:00:00+00:00", "second cache.py")
        self.assertNotIn("ADR-0004", self.trace("src/cache.py")[1])

    def test_a_deleted_file_is_still_traced(self):
        (self.root / "src" / "cache.py").unlink()
        gone = commit(self.root, "2026-01-08T10:00:00+00:00", "drop cache")
        code, out = self.trace("src/cache.py")
        self.assertEqual(code, 0, out)
        self.assertIn("note: src/cache.py is no longer in the tree\n", out)
        self.assertIn(f"  2026-01-08  drop cache  {gone}\n", out)

    def test_an_uncommitted_file_says_so(self):
        write(self.root / "src" / "new.py", "# ADR-0002\n")
        code, out = self.trace("src/new.py")
        self.assertEqual(code, 0, out)
        self.assertIn("note: src/new.py is not committed\n", out)
        self.assertIn("ADR-0002 accepted: New (the file cites it)", out)

    def test_an_adr_no_run_cites_is_read_as_its_own_file(self):
        write(self.root / "docs" / "adr" / "0006-later.md",
              adr("accepted", "2026-01-08", "Later").replace(
                  "Body.", "Extends ADR-0004."))
        code, out = self.trace("ADR-0004")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines()[:4], [
            f"ADR-0004 as of {self.f}",
            "DECISIONS",
            "  2026-01-07  ADR-0004 accepted: Names it (this decision)",
            "  2026-01-08  ADR-0006 accepted: Later (it cites this"
            " decision)"])

    def test_an_adr_from_another_template_keeps_its_date_and_status(self):
        write(self.root / "docs" / "adr" / "0007-nygard.md", "# 7. Nygard\n\nDate: 2026-01-09\n\n## Status\n\n"
              "Superseded by [8. Bold](0008-bold.md)\n\n## Context\n\nExtends ADR-0004.\n")
        write(self.root / "docs" / "adr" / "0008-bold.md",
              "# Bold\n\n**Status:** Proposed\n**Date:** 2026-01-10\n\nExtends ADR-0004.\n")
        code, out = self.trace("ADR-0004")
        self.assertEqual(code, 0, out)
        self.assertIn("  2026-01-09  ADR-0007 superseded by ADR-0008 (2026-01-10): 7. Nygard (it cites", out)
        self.assertIn("  2026-01-10  ADR-0008 Proposed: Bold (it cites", out)


class TestChangeView(Repo):
    """What a pull request's number, as `git blame` shows it, leads to."""

    @classmethod
    def build(cls):
        super().build()
        write(cls.root / "src" / "cache.py", "x = 1\n")
        write(cls.root / "docs" / "adr" / "0003-co.md", adr("accepted", "2026-01-03", "Changed"))
        write(cls.run_dir / "ux.md", "# UX\n")
        cls.e = commit(cls.root, "2026-01-06T10:00:00+00:00",
                        "add cache (#50)\n\nReads were slow.\nTrade-off: memory.\n\nCloses #40\nPer ADR-0001.\n\n---------\n\nCo-authored-by: T <t@example.com>\nChange-Id: I1")
        write(cls.root / "docs" / "adr" / "0004-later.md", adr("accepted", "2026-01-07", "Later").replace("Body.", "After #50."))
        write(cls.root / "docs" / "meetings" / "2026-01-05-plan.md", "# Plan\n\nAgreed: #50.\n")
        cls.f = commit(cls.root, "2026-01-07T10:00:00+00:00", 'Revert "add cache (#50)" (#51)')

    def test_a_pull_request_shows_its_change_and_why(self):
        gh = FakeGh()
        code, out = self.trace("#50", run=gh, environ={})
        self.assertEqual(code, 0, out)
        self.assertEqual(gh.calls, [])
        self.assertEqual(out.splitlines(), [
            f"#50 as of {self.f}",
            "DECISIONS",
            "  2026-01-07  ADR-0004 accepted: Later (it cites #50)",
            "  2026-01-03  ADR-0003 accepted: Changed (changed in the same commit)",
            "  2025-12-01  ADR-0001 superseded by ADR-0002 (2026-01-02): Old (a commit message cites it)",
            "REQUIREMENTS",
            f"  2026-01-06  feature:demo (PRD-0001): Idea (changed in the same commit)  {self.e}",
            "MEETINGS",
            "  2026-01-05  Plan (cites #50)",
            "TICKETS",
            f"  2026-01-06  #40 closed by this change  {self.e}",
            "FEEDBACK",
            f'  2026-01-07  later commit cites it: Revert "add cache (#50)" (#51)  {self.f}',
            "CHANGES SINCE 2026-01-06",
            f"  2026-01-06  add cache (#50)  {self.e}",
            "MESSAGE",
            "  Reads were slow.",
            "  Trade-off: memory.",
            "  Closes #40",
            "  Per ADR-0001.",
            "FILES",
            "  docs/adr/0003-co.md",
            "  docs/features/demo/ux.md",
            "  src/cache.py",
        ])

    def test_a_link_and_a_bare_number_read_the_same(self):
        self.assertEqual(self.trace("PR 50")[1], self.trace("#50")[1])

    def test_a_revert_is_its_own_change(self):
        _, out = self.trace("#51")
        self.assertIn(f'CHANGES SINCE 2026-01-07\n  2026-01-07  Revert "add cache (#50)" (#51)  {self.f}\n', out)
        self.assertNotIn("0003-co.md", out)

    def test_an_issue_that_a_commit_closed_shows_that_commit(self):
        code, out = self.trace("#40")
        self.assertEqual(code, 0, out)
        self.assertIn(f"TICKETS\n  2026-01-06  #40 closed by this change  {self.e}\n", out)
        self.assertIn("  src/cache.py\n", out)

    def test_an_issue_that_a_run_tracks_still_shows_the_run(self):
        commit_only = self.root / "src" / "cache.py"
        write(commit_only, "x = 2\n")
        commit(self.root, "2026-01-08T10:00:00+00:00", "more\n\nCloses #12")
        self.assertIn("feature:demo (PRD-0001) as of", self.trace("#12")[1])

    def change(self, message, name="src/cache.py", when="2026-01-08T10:00:00+00:00"):
        write(self.root / name, message)
        return commit(self.root, when, message)

    def test_a_longer_number_or_another_repo_is_not_it(self):
        self.change("Merge pull request #60 from x/y")
        self.change("b\n\nFixes x/y#6, a-#6, &#6; and #66.")
        self.assertEqual(self.trace("#6")[0], 1)
        self.change("c\n\nCloses #6")
        self.assertIn("CHANGES SINCE 2026-01-08\n  2026-01-08  c  ", self.trace("#6")[1])
        self.assertNotIn("cites it", self.trace("#6")[1])

    def test_a_citing_commit_is_told_by_its_place_in_history(self):
        # The later one has the earlier date: a clock is no evidence.
        first = self.change("part\n\nPart of #80", when="2026-01-09T10:00:00+00:00")
        self.change("done (#81)\n\nCloses #80", when="2026-01-10T10:00:00+00:00")
        last = self.change("after\n\nSince #80", when="2026-01-08T10:00:00+00:00")
        _, out = self.trace("#80")
        self.assertIn("FEEDBACK\n"
                      f"  2026-01-08  later commit cites it: after  {last}\n"
                      f"  2026-01-09  earlier commit cites it: part  {first}\n", out)

    def test_a_citing_commit_on_a_parallel_branch_is_not_placed(self):
        git = ["git", "-C", str(self.root), "-c", "user.email=t@example.com", "-c", "user.name=T", "-c", "commit.gpgsign=false"]

        def run(*args):
            subprocess.run([*git, *args], check=True, capture_output=True)
        run("branch", "main-line")
        run("checkout", "-q", "-b", "feat")
        self.change("start, for #90", "src/feat.py")
        run("checkout", "-q", "main-line")
        self.change("land base (#90)", "src/base.py")
        run("checkout", "-q", "feat")
        self.change("go on, for #90", "src/feat.py")
        run("merge", "-q", "--no-ff", "-m", "Merge main into feat", "main-line")
        self.change("use it, from #90", "src/feat.py")
        run("checkout", "-q", "main-line")
        run("merge", "-q", "--no-ff", "-m", "Merge pull request #91 from t/feat", "feat")
        _, out = self.trace("#90")
        for line in ("  commit cites it: start, for #90", "  commit cites it: go on, for #90", "  later commit cites it: use it, from #90"):
            self.assertIn(line, out)

    def test_a_run_and_a_meeting_are_reached_through_the_change(self):
        write(self.root / "docs" / "meetings" / "2026-01-04-old.md", "# Old plan\n\nLed to ADR-0001.\n")
        write(self.root / "docs" / "fixes" / "bug" / "review.md", "# R\n\nSee #50.\n")
        _, out = self.trace("#50")
        self.assertIn("  Old plan (cites ADR-0001)\n", out)
        self.assertIn("note: cited, but not changed, by maintenance:bug\n", out)

    def test_a_commit_that_closes_what_another_landed_says_so(self):
        self.change("start (#82)")
        self.change("finish (#83)\n\nCloses #82")
        self.assertIn("later commit closes it: finish (#83)", self.trace("#82")[1])

    def test_a_why_that_looks_like_a_trailer_is_kept(self):
        self.change("c (#84)\n\nCaused-by: a stale cache\nRequested-by: support\nSigned-off-by: T <t@example.com>")
        self.assertEqual(json.loads(self.trace("#84", "--json")[1])["message"],
                         ["Caused-by: a stale cache", "Requested-by: support"])

    def test_a_run_or_requirement_that_the_message_cites_is_linked(self):
        self.change("c (#85)\n\nFor maintenance:bug and PRD-0001.")
        _, out = self.trace("#85")
        self.assertIn("  maintenance:bug: Defect (a commit message cites it)\n", out)
        self.assertIn("  feature:demo (PRD-0001): Idea (a commit message cites it)\n", out)

    def test_since_cuts_the_changes(self):
        self.change("a (#86)")
        self.change("b (#86)", when="2026-01-09T10:00:00+00:00")
        self.assertIn("CHANGES SINCE 2026-01-08\n  2026-01-08  a (#86)", self.trace("#86")[1])
        self.assertNotIn("  a (#86)", self.trace("#86", "--since", "2026-01-09")[1])

    def test_a_shallow_clone_is_noted(self):
        self.change("a (#87)")
        with tempfile.TemporaryDirectory() as tmp:
            self.root = git_repo.clone(self.root.as_uri(), Path(tmp), "--depth", "2")
            self.assertIn("note: the clone is shallow", self.trace("#87")[1])

    def test_a_merge_commit_shows_what_it_brought(self):
        git = ["git", "-C", str(self.root), "-c", "user.email=t@example.com", "-c", "user.name=T", "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "checkout", "-q", "-b", "side"], check=True)
        write(self.root / "src" / "side.py", "")
        commit(self.root, "2026-01-08T10:00:00+00:00", "side work")
        subprocess.run([*git, "checkout", "-q", "-"], check=True)
        subprocess.run([*git, "merge", "-q", "--no-ff", "-m", "Merge pull request #60 from t/side", "side"], check=True)
        for way in ("separate", "off", "combined"):
            with self.subTest(way):
                subprocess.run([*git, "config", "log.diffMerges", way], check=True)
                code, out = self.trace("#60")
                self.assertEqual(code, 0, out)
                self.assertTrue(out.endswith("FILES\n  src/side.py\n"), out)

    def test_json_carries_the_message_and_files(self):
        view = json.loads(self.trace("#50", "--json")[1])
        self.assertEqual(view["message"], ["Reads were slow.", "Trade-off: memory.", "Closes #40", "Per ADR-0001."])
        self.assertEqual(view["files"], ["docs/adr/0003-co.md", "docs/features/demo/ux.md", "src/cache.py"])
        self.assertNotIn("message", json.loads(self.trace("src/cache.py", "--json")[1]))

    def test_a_message_cannot_steer_the_terminal(self):
        self.change("c \x1b[31mred (#70)\n\nred \x1b[31mtext", "src/a\x1bb.py")
        self.assertNotIn("\x1b", self.trace("#70")[1])


class TestWrongCitations(Repo):
    """An id that names nothing is said, not dropped."""
    MEETING = "docs/meetings/2026-01-05-plan.md"

    def test_a_record_that_cites_what_is_not_here_says_so(self):
        write(self.root / self.MEETING, "# Plan\n\n- a (ADR-0002)\n- b (ADR-0099, ADR-0098)\n- c (PRD-0009)\n- d (feature:nosuch)\n"
              "- e (feature:demo, PRD-0001)\n- f (maintenance:<slug>, #45, WO-0099)\n\n```\nADR-0097 feature:quoted\n```\n")
        self.assertIn("note: it cites ADR-0098, ADR-0099, PRD-0009 and feature:nosuch: not among the ADRs in docs/adr/ and the runs here\n",
                      self.trace(self.MEETING)[1])

    def test_a_record_whose_ids_are_all_here_has_no_note(self):
        write(self.root / self.MEETING, "# Plan\n\nADR-0002, PRD-0001, maintenance:bug, feature:demo.\n")
        self.assertNotIn("it cites", self.trace(self.MEETING)[1])

    def test_code_is_checked_for_ids_and_not_for_run_refs(self):
        write(self.root / "a.py", "# ADR-0099 feature:flag\n")
        self.assertIn("note: it cites ADR-0099: not among the ADRs in docs/adr/ and the runs here\n", self.trace("a.py")[1])

    def test_a_run_that_cites_a_missing_adr_says_so(self):
        write(self.run_dir / "architecture.md", "# Arch\n\nPer ADR-0001 and ADR-0099.\n")
        self.assertIn("note: it cites ADR-0099: not among the ADRs in docs/adr/ and the runs here\n", self.trace("feature:demo")[1])
        self.assertNotIn("it cites", self.trace("maintenance:bug")[1])

    def test_a_run_is_there_when_its_folder_is(self):
        runs = self.root / "docs"
        write(runs / "fixes" / "small" / "summary.md", "# Compacted\n")
        write(runs / "features" / "brief" / "autorun-brief.md", "# Brief\n")
        write(self.root / self.MEETING, "# Plan\n\nmaintenance:small, feature:brief.\n")
        self.assertNotIn("it cites", self.trace(self.MEETING)[1])

    def test_only_the_ref_itself_is_read(self):
        for text in ("_see feature:demo_", "__feature:demo__", "feature:demo-", "feature:demo.", "(feature:demo)", "feature:demo's", "`feature:demo`",
                     "x-feature:no", "x/feature:no", "a:feature:no", "myfeature:no", "https://x.io/?label=feature:no", "feature:v1.2-x",
                     "feature:<slug>", "feature:"):
            with self.subTest(text):
                write(self.root / self.MEETING, f"# Plan\n\n{text}\n")
                self.assertNotIn("it cites", self.trace(self.MEETING)[1])
        for text, ref in (("_see feature:no_", "feature:no"), ("maintenance:a-b_c2.", "maintenance:a-b_c2"), ("feature:2nd, x", "feature:2nd"),
                          ("a\nfeature:x", "feature:x"), ("feature:no/prd.md", "feature:no")):
            with self.subTest(text):
                write(self.root / self.MEETING, f"# Plan\n\n{text}\n")
                self.assertIn(f"it cites {ref}: not", self.trace(self.MEETING)[1])

    def test_a_requirement_that_cannot_be_read_is_not_called_missing(self):
        write(self.root / "docs" / "features" / "bad" / "idea.md", "# Bad\n")
        (self.root / "docs" / "features" / "bad" / "prd.md").write_bytes(b"---\nid: PRD-0009\n---\ncaf\xe9\n")
        write(self.root / self.MEETING, "# Plan\n\nPRD-0009.\n")
        self.assertNotIn("it cites", self.trace(self.MEETING)[1])

    def test_a_long_list_is_cut(self):
        write(self.root / self.MEETING, "# Plan\n\n" + " ".join(f"ADR-{n:04}" for n in range(90, 100)) + "\n")
        self.assertIn("note: it cites ADR-0090, ADR-0091, ADR-0092, ADR-0093, ADR-0094 and 5 more: not", self.trace(self.MEETING)[1])

    def test_a_run_that_cites_a_missing_requirement_says_so(self):
        write(self.run_dir / "architecture.md", "# Arch\n\nPer PRD-0001 and PRD-0099.\n")
        self.assertIn("note: it cites PRD-0099: not", self.trace("feature:demo")[1])

    def test_a_kind_the_repo_keeps_elsewhere_is_not_checked(self):
        write(self.root / "a.md", "ADR-0099, PRD-0009, feature:nosuch\n")
        shutil.rmtree(self.root / "docs" / "adr")
        self.assertIn("note: it cites PRD-0009 and feature:nosuch: not", self.trace("a.md")[1])
        shutil.rmtree(self.root / "docs")
        self.assertNotIn("it cites", self.trace("a.md")[1])

    def test_an_adr_that_cannot_be_read_is_not_called_missing(self):
        (self.root / "docs" / "adr" / "0002-new.md").write_bytes(b"# caf\xe9\n")
        write(self.root / self.MEETING, "# Plan\n\nADR-0002.\n")
        self.assertNotIn("it cites", self.trace(self.MEETING)[1])


class TestTopicView(Repo):
    """Words that name no key lead to the keys that hold them."""

    @classmethod
    def build(cls):
        super().build()
        adrs = cls.root / "docs" / "adr"
        write(adrs / "0003-q.md", adr("accepted", "2026-01-03", "Use a merge queue"))
        write(adrs / "0004-two.md", adr("accepted", "2026-01-04", "Other").replace("Body.", "Merge-queue, merge\nqueue."))
        write(adrs / "0005-one.md", adr("accepted", "2026-01-05", "Another").replace("Body.", "The Merge Queues wait."))
        write(adrs / "0006-half.md", adr("accepted", "2026-01-06", "Merge, then queue").replace("Body.", "submerge queue"))
        write(cls.run_dir / "idea.md", "# Idea\n\nA merge queue.\n")
        write(cls.root / "docs" / "meetings" / "2026-01-05-plan.md", "# Merge queue plan\n\nAgreed.\n")
        cls.e = commit(cls.root, "2026-01-06T10:00:00+00:00", "turn on the merge queue (#50)")

    def test_words_lead_to_what_holds_them_titles_first(self):
        gh = FakeGh()
        code, out = self.trace("merge-queue", run=gh, environ={})
        self.assertEqual(code, 0, out)
        self.assertEqual(gh.calls, [])
        self.assertEqual(out.splitlines(), [
            f"merge-queue as of {self.e}",
            "note: merge-queue is no key, so these are what holds its words; open or trace one",
            "DECISIONS",
            "  2026-01-03  ADR-0003 accepted: Use a merge queue (in its title)",
            "  2026-01-04  ADR-0004 accepted: Other (in its text)",
            "  2026-01-05  ADR-0005 accepted: Another (in its text)",
            "REQUIREMENTS",
            f"  2026-01-01  feature:demo (PRD-0001): Idea (in its text)  {self.a}",
            "MEETINGS",
            "  2026-01-05  Merge queue plan (in its title)",
            "CHANGES SINCE 2026-01-06",
            f"  2026-01-06  turn on the merge queue (#50)  {self.e}",
        ])

    def test_every_word_must_be_there_in_any_order(self):
        _, out = self.trace("queue merge")
        self.assertIn("ADR-0006", out)
        self.assertIn("ADR-0003", out)
        self.assertEqual(self.trace("merge zebra")[0], 1)

    def test_a_question_is_read_as_the_words_it_asks_about(self):
        for key, kept in (("why the merge\u2019s queue", "merge, queue"),
                          ("why do we use a merge queue?", "merge, queue"), ("What did we decide about the merge queue", "merge, queue"), ("why isn't the merge queue on?", "merge, queue"), ("\u201cwhy\u201d merge\u2026 \u2018queue\u2019", "merge, queue"),
                          ("how was the merge-queue chosen", "merge-queue")):
            with self.subTest(key):
                want, out = (self.trace(each)[1].splitlines() for each in (kept.replace(",", ""), key))
                self.assertEqual(out[1], f"note: {key} is no key, so these are what holds {kept}; open or trace one")
                self.assertEqual(out[2:], want[2:])
        self.assertNotIn("\x1b", self.trace("why merge \x1bqueue")[1])
        # Words that say nothing are all there is to look for here.
        self.assertIn("ADR-0003", self.trace("use a")[1])
        self.assertEqual(self.trace("why zebra")[0], 1)

    def test_words_need_no_quotes(self):
        want = self.trace("why the merge queue")
        self.assertEqual(want[0], 0)
        self.assertEqual(self.trace("why", "the", "merge", "queue"), want)
        self.assertEqual(self.trace("--json", "merge", "queue"), self.trace("merge queue", "--json"))
        self.assertEqual(self.trace("adr", "2"), self.trace("ADR-0002"))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.trace("merge", "--nosuch")

    def test_words_nothing_holds_together_say_which_are_here(self):
        for key, said in (("why use zebra for the merge queue", "nothing here holds all of zebra, merge, queue; it has merge and queue, but not zebra"),
                          ("zebra lion merge", "nothing here holds all of zebra, lion, merge; it has merge, but not zebra or lion"),
                          ("zebra lion", "nothing here holds zebra or lion"),
                          ("zebra \x1blion tiger", "nothing here holds zebra, lion or tiger"),
                          ("accepted turn", "nothing here holds all of accepted, turn; each is here, but not together")):
            with self.subTest(key):
                self.assertEqual(self.trace(key), (1, f"trace: {said}\ntrace: 1 problem(s)\n"))
        self.change("lion tamer")
        self.assertEqual(self.trace("lion tamer")[0], 0)
        self.assertIn("each is here, but not together since 2027-01-01\n", self.trace("lion tamer", "--since", "2027-01-01")[1])
        self.assertIn("zebra is not a run ref", self.trace("why zebra")[1])

    def test_what_could_not_be_read_is_named_when_nothing_is_found(self):
        (self.root / "docs/kb/zebra.md").write_bytes(b"# Zebra caf\xe9 lion\n")
        write(self.root / "docs/meetings/notes.md", "# Zebra lion\n")
        out = self.trace("zebra lion")[1]
        self.assertIn("trace: nothing here holds zebra or lion\ntrace: ", out)
        self.assertIn("\ntrace: cannot read docs/kb/zebra.md: ", out)
        self.assertIn("\ntrace: docs/meetings/notes.md is not read: its name does not start with a YYYY-MM-DD- date\n", out)

    def test_a_word_is_found_in_its_other_forms(self):
        for asked, there in (("evals", "Eval records"), ("retired", "Retire it"), ("retiring", "Retired"), ("dependency", "Dependencies"), ("dependencies", "Dependency"),
                             ("branches", "Branch"), ("shipping", "Ship it"), ("shipped", "Ships"), ("bumps", "Bump"), ("releases", "Releasing"), ("append-only-records", "Append-only record"),
                             ("processes", "A process"), ("caching", "Cached"), ("statuses", "Status"), ("verified", "Verify"), ("copied", "Copies"), ("mapped", "Mapping"), ("maps", "Mapped"), ("creating", "Creation"),
                             ("removing", "Removal"), ("validate", "Validator"), ("passes", "Pass"), ("caf\u00e9", "Caf\u00e9s"), ("tested", "Test"), ("naming", "Named"), ("meetings", "We meet"), ("typed", "Types"), ("boxes", "Box"), ("copies", "Copy"), ("merged-queues", "Merge queue"), ("release", "Releasing"), ("Policies", "policy")):
            with self.subTest(asked):
                write(self.root / "docs/adr/0070-z.md", adr("accepted", "2026-01-07", there))
                self.assertRegex(self.trace(asked)[1], r"ADR-0070 .*\(in its title\)")
        for asked, there in (("notes", "Not"), ("noted", "Not"), ("role", "Rolled"), ("files", "Fill"), ("need", "Net"), ("bus", "Buy"), ("string", "Strict"), ("string", "Street"), ("state", "Static"), ("state", "Status"), ("typed", "Typical"), ("speed", "Special"), ("x-ray", "Xylo ray"), ("axes", "Axiom"), ("policy", "Police"), ("process", "Proceed"), ("bring", "Brag"), ("speed", "Spectrum"), ("this", "Thin")):
            with self.subTest(asked):
                write(self.root / "docs/adr/0070-z.md", adr("accepted", "2026-01-07", there))
                self.assertNotIn("ADR-0070", self.trace(asked)[1])

    def test_what_is_written_as_a_key_is_not_read_as_words(self):
        self.change("Merge queue: src/queue.py and queue.py:12, docs, _ x_y, feature:queue, ADR-0099", "src/x.py")
        for key in ("src/queue.py", "queue.py", "`queue.py`", "queue.py:12", "`queue.py:12`", '"queue.py"', "queue.py,", "src\\queue", "feature:queue",
                    "`feature:queue`", "Feature:queue", "ADR-0099", "docs/queue", "#77", "...", "docs", "_"):
            with self.subTest(key):
                code, out = self.trace(key)
                self.assertEqual(code, 1, out)
                self.assertNotIn("DECISIONS", out)

    def change(self, message, name="src/cache.py", when="2026-01-08T10:00:00+00:00"):
        write(self.root / name, message)
        return commit(self.root, when, message)

    def test_runs_are_listed_newest_first_and_the_oldest_cut(self):
        for n in range(1, 13):
            write(self.root / "docs" / "features" / f"r{n:02}" / "idea.md", f"# Zebra {n:02}\n")
            self.change(f"run {n}", when=f"2026-02-{n:02}T10:00:00+00:00")
        moved = self.root / "docs" / "features"
        (moved / "r12").rename(moved / "a12")
        self.change("move", when="2026-03-01T10:00:00+00:00")
        _, out = self.trace("zebra")
        self.assertEqual([line.split()[0] + line.split("Zebra ")[1][:2] for line in out.splitlines() if "Zebra " in line],
                         [f"2026-02-{n:02}{n:02}" for n in range(12, 2, -1)])
        self.assertIn("note: more requirements that hold it: 2\n", out)

    def test_a_number_after_a_colon_is_a_word(self):
        self.change("run on zebra:18")
        self.assertEqual(self.trace("zebra:20")[0], 1)
        self.assertEqual(self.trace("zebra:18")[0], 0)

    def test_a_run_that_takes_a_dead_ones_name_has_its_own_date(self):
        runs = self.root / "docs" / "features"
        write(runs / "x" / "idea.md", "# Lion\n")
        self.change("a", when="2026-02-01T10:00:00+00:00")
        write(runs / "new" / "idea.md", "# Zebra new\n\nLong enough to be told from the other.\n")
        self.change("b", when="2026-02-02T10:00:00+00:00")
        (runs / "x" / "idea.md").unlink()
        self.change("c", when="2026-02-03T10:00:00+00:00")
        (runs / "x").rmdir()
        (runs / "new").rename(runs / "x")
        self.change("d", when="2026-02-04T10:00:00+00:00")
        self.assertIn("  2026-02-02  feature:x: Zebra new", self.trace("zebra")[1])

    def test_history_is_read_for_dates_only_when_a_run_holds_it(self):
        calls = []

        def git(args):
            calls.append(args)
            return trace_view._git(args)
        self.change("zebra")
        with contextlib.redirect_stdout(io.StringIO()):
            for key in ("zebra", "merge queue"):
                trace_view.main([key, "--root", str(self.root)], run=FakeGh(), environ=CI, git=git)
                calls.append(key)
        dated = ["--name-status" in args for args in calls]
        self.assertFalse(any(dated[:calls.index("zebra")]))
        self.assertEqual(dated.count(True), 1)

    def test_words_may_be_shared_by_the_name_and_the_title(self):
        self.assertIn("ADR-0003 accepted: Use a merge queue (in its name)", self.trace("0003 merge")[1])

    def test_the_knowledge_pages_that_hold_the_words_are_listed(self):
        page = "---\nsummary: {}\nsources: docs/zebra.md\nverified: abc\nrelated: lion\n---\n\n# {}\n\n{}\n"
        kb = self.root / "docs" / "kb"
        write(kb / "gate.md", page.format("Main has no \x1bgate.", "Main is open", "The zebra waits."))
        write(kb / "bare.md", "# Zebra\n\nNo fields.\n")
        write(kb / "map.md", "---\nsummary:\n  a: b\n---\n\n# Zebra map\n")
        write(kb / "sub" / "deep.md", "# Zebra deep\n")
        self.change("pages", when="2026-01-07T10:00:00+00:00")
        write(kb / "new.md", page.format("Tiger, not yet committed.", "New", "x"))
        (kb / "bad.md").write_bytes(b"# zebra \xff\n")
        _, out = self.trace("zebra")
        self.assertIn("\nPAGES\n  2026-01-07  docs/kb/bare.md: Zebra (in its title)\n  2026-01-07  docs/kb/map.md: Zebra map (in its title)\n"
                      "  2026-01-07  docs/kb/gate.md: Main has no gate. (in its text)\nREQUIREMENTS\n", out)
        self.assertIn("note: cannot read docs/kb/bad.md: ", out)
        self.assertIn("  ----------  docs/kb/new.md: Tiger, not yet committed. (in its text)\n", self.trace("tiger")[1])
        self.assertIn("  docs/kb/gate.md: Main has no gate. (in its name)\n", self.trace("why is the gate open")[1])
        self.assertEqual(self.trace("lion")[0], 1)  # what a page is linked to is not what it says
        self.assertNotIn("PAGES", self.trace("merge queue")[1])
        self.assertEqual(json.loads(self.trace("tiger", "--json")[1])["pages"],
                         [{"date": None, "text": "docs/kb/new.md: Tiger, not yet committed. (in its text)", "commit": None, "ref": "docs/kb/new.md"}])

    def test_a_page_has_the_date_of_its_own_last_change(self):
        kb = self.root / "docs" / "kb"
        for day, name in ((7, "b.md"), (8, "[b].md"), (9, "c.md"), (10, "b.md")):
            write(kb / name, f"# Zebra {day}\n")
            self.change(f"day {day}", when=f"2026-01-{day:02}T10:00:00+00:00")
        write(kb / ".hidden.md", "# Zebra\n")
        dates = re.findall("(2026-\\S+)  docs/kb/(.*?).md: ", self.trace("zebra")[1])
        self.assertEqual(dates, [("2026-01-10", "b"), ("2026-01-09", "c"), ("2026-01-08", "[b]")])

    def test_a_page_older_than_a_shallow_clone_says_so(self):
        write(self.root / "docs" / "kb" / "zebra.md", "# Zebra\n")
        self.change("page")
        self.change("later", when="2026-01-09T10:00:00+00:00")
        cut = self.root / "cut"
        git_repo.clone(self.root.as_uri(), cut, "--depth", "1")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            trace_view.main(["zebra", "--root", str(cut)], run=FakeGh(), environ=CI)
        self.assertIn("  2026-01-09  docs/kb/zebra.md: Zebra (in its title), from this commit or an earlier one\n", out.getvalue())

    def test_a_topic_only_a_meeting_holds_is_found(self):
        write(self.root / "docs" / "meetings" / "2026-01-06-zebra.md", "# Plan\n\nx\n")
        self.assertIn("  2026-01-06  Plan (in its name)\n", self.trace("zebra")[1])

    def test_commits_keep_the_newest_and_count_the_rest(self):
        for n in range(1, 13):
            self.change(f"zebra {n:02}", when=f"2026-02-{n:02}T10:00:00+00:00")
        _, out = self.trace("zebra")
        self.assertIn("note: older commits that hold it: 2\n", out)
        self.assertEqual([line.split()[2] for line in out.splitlines() if "  zebra " in line], [f"{n:02}" for n in range(3, 13)])

    def test_a_number_or_a_file_name_finds_what_it_names(self):
        write(self.run_dir.parent / "lion-tamer" / "idea.md", "# Untitled\n")
        self.assertIn("  ADR-0004 accepted: Other (in its name)\n", self.trace("0004")[1])
        self.assertIn("  ADR-0004 accepted: Other (in its name)\n", self.trace("0004-two")[1])
        self.assertIn("  feature:lion-tamer: Untitled (in its name)\n", self.trace("lion")[1])

    def test_a_subject_with_odd_characters_is_read(self):
        self.change("zebra \u2028 one \x0b two\x0c")
        code, out = self.trace("zebra")
        self.assertEqual(code, 0, out)
        self.assertIn("  zebra one two  ", out)

    def test_a_subfolder_lists_only_its_own_commits(self):
        self.change("zebra out", "other/a.py")
        self.change("zebra in", "pkg/a.py")
        self.root = self.root / "pkg"
        write(self.root / "docs" / "features" / "zed" / "idea.md", "# Zebra\n")
        self.change("run", when="2026-02-01T10:00:00+00:00")
        _, out = self.trace("zebra")
        self.assertIn("  2026-02-01  feature:zed: Zebra", out)
        self.assertIn("zebra in", out)
        self.assertNotIn("zebra out", out)

    def test_a_hostile_key_is_quick(self):
        self.change("x", "docs/fixes/bug/review.md")
        write(self.root / "docs" / "fixes" / "bug" / "review.md", "_" * 2000 + "\n" + "a " * 100_000)
        with linear_time.quick(10):
            for key in ("_-_-_-_-_-x", " ".join(["a"] * 200), " ".join(f"a{n}" for n in range(200))):
                self.trace(key)

    def test_a_long_list_is_cut_and_says_so(self):
        for n in range(10, 25):
            write(self.root / "docs" / "adr" / f"00{n}-z.md", adr("accepted", "2026-01-02", f"Zebra {n}"))
        _, out = self.trace("zebra")
        self.assertEqual(out.count("Zebra "), 10)
        self.assertIn("note: more decisions that hold it: 5\n", out)

    def test_since_and_json_apply(self):
        self.assertNotIn("turn on", self.trace("merge queue", "--since", "2026-02-01")[1])
        view = json.loads(self.trace("merge queue", "--json")[1])
        self.assertEqual([e["ref"] for e in view["decisions"]], ["ADR-0006", "ADR-0003", "ADR-0004", "ADR-0005"])
        self.assertEqual(view["changes"][0]["ref"], "#50")

    def test_a_topic_cannot_steer_the_terminal(self):
        self.assertNotIn("\x1b", self.trace("merge\x1b[31m queue")[1])


class TestMeetings(Repo):
    @classmethod
    def build(cls):
        super().build()
        folder = cls.root / "docs" / "meetings"
        write(folder / "2026-01-03-sync.md",
              "# Tenant sync\n\n- Accepted ADR-0002 for feature:demo.\n")
        write(folder / "README.md", "# Meetings\n")

    def test_a_run_lists_the_meetings_that_cite_it_or_its_decisions(self):
        _, out = self.trace("feature:demo")
        self.assertIn(
            "MEETINGS\n  2026-01-03  Tenant sync (cites ADR-0002,"
            " feature:demo)\nDECISIONS\n", out)

    def test_a_file_reaches_the_meeting_behind_its_decision(self):
        write(self.root / "a.py", "# ADR-0002\n")
        self.assertIn("MEETINGS\n  2026-01-03  Tenant sync (cites"
                      " ADR-0002)\n", self.trace("a.py")[1])

    def test_a_meeting_key_shows_what_it_decided(self):
        code, out = self.trace("docs/meetings/2026-01-03-sync.md")
        self.assertEqual(code, 0, out)
        self.assertIn("ADR-0002 accepted: New (the file cites it)", out)
        self.assertIn("feature:demo (PRD-0001): Idea (the file cites it)",
                      out)
        self.assertNotIn("MEETINGS", out)

    def test_a_meeting_with_no_real_date_in_its_name_is_noted(self):
        for name in ("sync.md", "2026-02-30-sync.md"):
            write(self.root / "docs" / "meetings" / name, "# ADR-0002\n")
        _, out = self.trace("feature:demo")
        for name in ("sync.md", "2026-02-30-sync.md"):
            self.assertIn(f"note: docs/meetings/{name} is not read: its name"
                          " does not start with a YYYY-MM-DD- date\n", out)
        self.assertNotIn("README", out)


class TestCli(Repo):
    def cli(self, *argv):
        env = {**os.environ, "CI": "true"}
        return subprocess.run(
            [sys.executable, str(ROOT / "tools" / "trace.py"), *argv,
             "--root", str(self.root)],
            capture_output=True, text=True, env=env)

    def test_the_cli_prints_the_report_and_exits_zero(self):
        result = self.cli("feature:demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith(
            f"feature:demo (PRD-0001) as of {self.d}\n"))

    def test_the_cli_exits_nonzero_on_an_unknown_key(self):
        result = self.cli("banana")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stdout.endswith("trace: 1 problem(s)\n"))

    def test_a_root_that_is_not_a_directory_is_named_not_the_key(self):
        missing = self.root / "nope"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = trace_view.main(["feature:demo", "--root", str(missing)],
                              run=lambda args: "", environ={})
        self.assertEqual((code, out.getvalue().splitlines()), (1, [
            f"trace: --root '{missing}' is not a directory",
            "trace: 1 problem(s)"]))


if __name__ == "__main__":
    unittest.main()
