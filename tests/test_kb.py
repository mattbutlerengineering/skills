"""kb.py (ADR-0078, issue #625): the knowledge-base skill's shipped tool —
the inline index it writes into the always-loaded file, and the lint that
keeps docs/kb/ honest.

Pinned against tempfile fixture trees, and for staleness against a real
throwaway git repo (the assembler tests' pattern): the claim under test
is "a cited source changed since the verified commit", which only git
can answer.
"""
import contextlib
import io
import json
import socket
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import git_repo  # noqa: E402
import kb  # noqa: E402
import locked  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def page(summary="Why the cache is keyed by tenant.", sources="src/a.py",
         verified="abc1234", related="", body="Body.\n"):
    fields = {"summary": summary, "sources": sources,
              "verified": verified, "related": related}
    lines = "\n".join(f"{key}: {value}" for key, value in fields.items()
                      if value is not None)
    return f"---\n{lines}\n---\n\n# Title\n\n{body}"


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.com",
         "-c", "user.name=Tester", "-c", "commit.gpgsign=false", *args],
        check=True, capture_output=True, text=True).stdout.strip()


def run_main(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = kb.main(argv)
    return code, out.getvalue()


class Tree(unittest.TestCase):
    """A repo root with a CLAUDE.md and a source file every page cites."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        write(self.root / "CLAUDE.md", "# Notes\n\nKeep this.\n")
        write(self.root / "src" / "a.py", "x = 1\n")

    def kb_page(self, slug, **fields):
        write(self.root / "docs" / "kb" / f"{slug}.md", page(**fields))

    def lint(self):
        return kb.lint(self.root, git=lambda args: "")


class TestIndex(Tree):
    def test_no_kb_directory_is_the_one_problem(self):
        self.assertEqual(kb.index(self.root), [
            "kb: no docs/kb/ directory — the knowledge-base skill's"
            " setup flow creates it"])

    def test_index_also_updates_gemini_md_when_present(self):
        write(self.root / "GEMINI.md", "# Antigravity notes\n")
        self.kb_page("cache-key")
        self.assertEqual(kb.index(self.root), [])
        self.assertIn("docs/kb/cache-key.md",
                      (self.root / "GEMINI.md").read_text(encoding="utf-8"))

    def test_no_always_loaded_file_is_a_problem(self):
        (self.root / "CLAUDE.md").unlink()
        self.kb_page("cache")
        self.assertEqual(kb.index(self.root), [
            "kb: none of CLAUDE.md, AGENTS.md or GEMINI.md exists to hold"
            " the index"])

    def test_writes_one_line_per_page_between_markers(self):
        self.kb_page("cache")
        self.kb_page("auth", summary="Tokens are minted by the gateway.")
        self.assertEqual(kb.index(self.root), [])
        text = (self.root / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Notes\n\nKeep this.\n"))
        block = text[text.index(kb.BEGIN):]
        self.assertTrue(block.rstrip("\n").endswith(kb.END))
        self.assertIn("- docs/kb/auth.md: Tokens are minted by the"
                      " gateway.\n- docs/kb/cache.md: Why the cache is"
                      " keyed by tenant.\n", block)

    def test_index_is_idempotent(self):
        self.kb_page("cache")
        kb.index(self.root)
        once = (self.root / "CLAUDE.md").read_text(encoding="utf-8")
        kb.index(self.root)
        self.assertEqual(
            (self.root / "CLAUDE.md").read_text(encoding="utf-8"), once)
        self.assertEqual(once.count(kb.BEGIN), 1)

    def test_rewrites_the_block_in_place_and_keeps_what_follows(self):
        self.kb_page("cache")
        kb.index(self.root)
        path = self.root / "CLAUDE.md"
        path.write_text(path.read_text(encoding="utf-8") + "\n## After\n",
                        encoding="utf-8")
        self.kb_page("cache", summary="Changed summary.")
        kb.index(self.root)
        text = path.read_text(encoding="utf-8")
        self.assertIn("- docs/kb/cache.md: Changed summary.\n", text)
        self.assertNotIn("keyed by tenant", text)
        self.assertTrue(text.endswith("\n## After\n"))

    def test_writes_every_always_loaded_file_present(self):
        write(self.root / "AGENTS.md", "# Agents\n")
        self.kb_page("cache")
        self.assertEqual(kb.index(self.root), [])
        for name in ("CLAUDE.md", "AGENTS.md"):
            self.assertIn("- docs/kb/cache.md:",
                          (self.root / name).read_text(encoding="utf-8"))

    def test_refuses_a_page_without_a_summary(self):
        self.kb_page("cache", summary=None)
        self.assertEqual(kb.index(self.root), [
            "kb: docs/kb/cache.md is missing frontmatter field 'summary'"])
        self.assertNotIn(kb.BEGIN, (self.root / "CLAUDE.md").read_text(
            encoding="utf-8"))

    def test_refuses_an_index_over_budget(self):
        for n in range(40):
            self.kb_page(f"page-{n:02d}", summary="x" * 60)
        size = len(kb.render_index(kb.pages(self.root)).encode("utf-8"))
        self.assertEqual(kb.index(self.root), [
            f"kb: the index is {size} bytes, over its {kb.INDEX_BUDGET}-byte"
            " budget — shorten summaries or merge pages"])
        self.assertNotIn(kb.BEGIN, (self.root / "CLAUDE.md").read_text(
            encoding="utf-8"))


    def test_a_nested_map_summary_is_refused_not_written(self):
        # #1971: the dict repr used to land in CLAUDE.md
        self.kb_page("cache", summary="\n  a: b")
        self.assertEqual(kb.index(self.root), [
            "kb: docs/kb/cache.md field 'summary' is a nested map, not a"
            " comma-separated list"])
        self.assertNotIn("{'a'", (self.root / "CLAUDE.md").read_text(
            encoding="utf-8"))


class TestLint(Tree):
    def indexed(self, *slugs):
        for slug in slugs:
            self.kb_page(slug)
        self.assertEqual(kb.index(self.root), [])

    def test_clean_tree_has_no_problems(self):
        self.indexed("cache")
        self.assertEqual(self.lint(), [])

    def test_no_kb_directory(self):
        self.assertEqual(self.lint(), [
            "kb: no docs/kb/ directory — the knowledge-base skill's"
            " setup flow creates it"])

    def test_missing_frontmatter_block_and_fields(self):
        self.indexed("cache")
        write(self.root / "docs" / "kb" / "bare.md", "# No frontmatter\n")
        self.kb_page("partial", sources="", verified=None, related=None)
        self.assertEqual(self.lint(), [
            "kb: docs/kb/bare.md has no frontmatter block",
            "kb: docs/kb/partial.md is missing frontmatter field 'sources'",
            "kb: docs/kb/partial.md is missing frontmatter field 'verified'",
            "kb: docs/kb/partial.md is missing frontmatter field 'related'",
            "kb: docs/kb/bare.md is an orphan: the index in CLAUDE.md"
            " does not list it — run kb.py index",
            "kb: docs/kb/partial.md is an orphan: the index in CLAUDE.md"
            " does not list it — run kb.py index",
        ])

    def test_no_index_block(self):
        self.kb_page("cache")
        self.assertEqual(self.lint(), [
            "kb: CLAUDE.md has no knowledge-base index — run kb.py index"])

    def test_a_nested_map_summary_is_a_problem_not_a_crash(self):
        # #1971: lint raised AttributeError on dict.encode
        self.kb_page("cache", summary="\n  a: b")
        self.assertIn(
            "kb: docs/kb/cache.md field 'summary' is a nested map, not a"
            " comma-separated list", self.lint())

    def test_a_page_whose_filename_has_a_space_is_listed(self):
        # #1972: ENTRY excluded whitespace, so the page was an orphan forever
        self.kb_page("my page")
        self.assertEqual(kb.index(self.root), [])
        self.assertEqual(self.lint(), [])

    def test_orphan_and_dangling_entries(self):
        self.indexed("cache", "gone")
        (self.root / "docs" / "kb" / "gone.md").unlink()
        self.kb_page("fresh")
        self.assertEqual(self.lint(), [
            "kb: docs/kb/fresh.md is an orphan: the index in CLAUDE.md"
            " does not list it — run kb.py index",
            "kb: the index in CLAUDE.md lists docs/kb/gone.md, which does"
            " not exist",
        ])

    def test_out_of_date_summary(self):
        self.indexed("cache")
        self.kb_page("cache", summary="A new summary.")
        self.assertEqual(self.lint(), [
            "kb: the index in CLAUDE.md is out of date with the page"
            " summaries — run kb.py index"])

    def test_over_budget(self):
        self.indexed("cache")
        for n in range(40):
            self.kb_page(f"page-{n:02d}", summary="x" * 60)
        size = len(kb.render_index(kb.pages(self.root)).encode("utf-8"))
        problems = self.lint()
        self.assertEqual(problems[0],
                         f"kb: the index is {size} bytes, over its"
                         f" {kb.INDEX_BUDGET}-byte budget — shorten"
                         " summaries or merge pages")

    def test_summary_over_its_cap(self):
        self.indexed("cache")
        self.kb_page("long", summary="y" * (kb.SUMMARY_CAP + 1))
        self.assertEqual(self.lint()[0],
                         f"kb: docs/kb/long.md summary is"
                         f" {kb.SUMMARY_CAP + 1} bytes, over its"
                         f" {kb.SUMMARY_CAP}-byte cap — say the one fact")

    def test_summary_at_its_cap_passes(self):
        self.indexed("cache")
        self.kb_page("long", summary="y" * kb.SUMMARY_CAP)
        self.assertEqual(kb.index(self.root), [])
        self.assertEqual(self.lint(), [])

    def test_broken_sources_related_and_links(self):
        self.kb_page("cache", sources="src/a.py, src/missing.py",
                     related="auth, nowhere",
                     body="See [auth](auth.md), [gone](gone.md),"
                          " [web](https://example.com) and [top](#top).\n")
        self.indexed("auth")
        self.assertEqual(self.lint(), [
            "kb: docs/kb/cache.md cites source 'src/missing.py', which"
            " does not exist",
            "kb: docs/kb/cache.md relates to 'nowhere', which is not a"
            " page in docs/kb/",
            "kb: docs/kb/cache.md links to 'gone.md', which does not exist",
        ])

    def test_titled_and_angle_bracket_links_resolve(self):
        write(self.root / "docs" / "my notes.md", "x\n")
        self.kb_page("cache", body='See [auth](auth.md "Auth") and'
                     ' [n](<../my notes.md>) and [g](<gone.md> "G").\n')
        self.indexed("auth")
        self.assertEqual([p for p in self.lint() if "links to" in p], [
            "kb: docs/kb/cache.md links to 'gone.md', which does not exist"])

    def test_bracketed_lists_parse_like_bare_ones(self):
        self.kb_page("cache", sources="[src/a.py]", related="[auth]")
        self.indexed("auth")
        self.assertEqual(self.lint(), [])


def aged(extra, **fields):
    """page()'s text with the extra frontmatter lines (ADR-0125's
    optional outside-check fields) after the four required ones."""
    head, rest = page(**fields).split("\n---\n", 1)
    return f"{head}\n{extra}\n---\n{rest}"


class TestAnUndecodablePage(Tree):
    """A page saved in another encoding is a problem naming it, not a
    UnicodeDecodeError out of lint, and out of stats (which read it a
    second time without a guard)."""

    def bad_page(self):
        path = self.root / "docs" / "kb" / "latin.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"---\nsummary: caf\xe9\n---\n")
        return path

    def test_lint_names_the_unreadable_page_once(self):
        self.kb_page("good")
        self.bad_page()
        problems = [p for p in self.lint() if "latin.md" in p]
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith(
            "kb: docs/kb/latin.md cannot be read: "), problems)

    def test_an_undecodable_claude_md_is_a_lint_problem(self):
        # the always-loaded file the index lives in, saved in another
        # encoding: lint raised out of _index_problems
        self.kb_page("good")
        (self.root / "CLAUDE.md").write_bytes(b"# Caf\xe9\n")
        problems = [p for p in self.lint() if "CLAUDE.md" in p]
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith(
            "kb: cannot read CLAUDE.md: "), problems)

    def test_index_refuses_to_write_into_an_undecodable_file(self):
        self.kb_page("good")
        raw = b"# Caf\xe9\n"
        (self.root / "CLAUDE.md").write_bytes(raw)
        problems = kb.index(self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith(
            "kb: cannot update CLAUDE.md: "), problems)
        self.assertEqual((self.root / "CLAUDE.md").read_bytes(), raw)

    def test_stats_refuses_with_the_same_problem(self):
        self.kb_page("good")
        self.bad_page()
        stats, problems = kb.stats(self.root)
        self.assertIsNone(stats)
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith(
            "kb: docs/kb/latin.md cannot be read: "), problems)


class TestLockedFolder(Tree):
    def test_a_folder_that_cannot_be_opened_is_not_an_empty_one(self):
        """The index would be emptied, and lint would call each page gone."""
        self.kb_page("cache")
        self.assertEqual(kb.index(self.root), [])
        before = (self.root / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("docs/kb/cache.md", before)
        folder = self.root / "docs" / "kb"
        problem = f"kb: cannot read docs/kb: [Errno 13] Permission denied: '{folder}'"
        for rel in ("docs/kb", "docs"):
            for silent, lock in locked.both(self.root / rel):
                with self.subTest(rel, silent=silent), lock:
                    self.assertEqual(kb.index(self.root), [problem])
                    self.assertEqual(self.lint(), [problem])
                    self.assertEqual(kb.stats(self.root), (None, [problem]))
        self.assertEqual((self.root / "CLAUDE.md").read_text(encoding="utf-8"), before)


class TestAge(Tree):
    """ADR-0125: a page declares what it was checked against, when, and
    for how long; lint ages that declaration against an injected today
    and runs nothing to do it."""

    FRESH = ("checked-against: the GitHub API; not GitHub's docs\n"
             "checked: 2026-10-01\nmax-age: 30d")

    def setUp(self):
        super().setUp()
        self.kb_page("cache")

    def declare(self, extra, slug="gh"):
        write(self.root / "docs" / "kb" / f"{slug}.md", aged(extra))
        self.assertEqual(kb.index(self.root), [])

    def lint_on(self, today):
        return kb.lint(self.root, git=lambda args: "", today=today)

    def page_named(self, slug):
        return next(p for p in kb.pages(self.root) if p["slug"] == slug)

    def test_one_day_past_due_is_one_problem(self):
        self.declare(self.FRESH)
        self.assertEqual(self.lint_on(date(2026, 11, 1)), [
            "kb: docs/kb/gh.md is past its declared age: checked"
            " 2026-10-01, max-age 30d, due 2026-10-31 — re-check it"])

    def test_on_the_due_date_it_is_still_fresh(self):
        self.declare(self.FRESH)
        self.assertEqual(self.lint_on(date(2026, 10, 31)), [])

    def test_age_problems_reads_one_page(self):
        self.declare(self.FRESH)
        gh = self.page_named("gh")
        self.assertEqual(kb.age_problems(gh, date(2026, 10, 31)), [])
        self.assertEqual(kb.age_problems(gh, date(2026, 12, 1)), [
            "kb: docs/kb/gh.md is past its declared age: checked"
            " 2026-10-01, max-age 30d, due 2026-10-31 — re-check it"])

    def test_checked_without_max_age_names_the_missing_field(self):
        self.declare("checked-against: the GitHub API\nchecked: 2026-10-01")
        self.assertEqual(self.lint_on(date(2026, 10, 2)), [
            "kb: docs/kb/gh.md declares an outside check but is missing"
            " field 'max-age'"])

    def test_max_age_alone_names_both_missing_fields(self):
        self.declare("max-age: 30d")
        self.assertEqual(self.lint_on(date(2026, 10, 2)), [
            "kb: docs/kb/gh.md declares an outside check but is missing"
            " field 'checked-against'",
            "kb: docs/kb/gh.md declares an outside check but is missing"
            " field 'checked'"])

    def test_empty_checked_against(self):
        self.declare("checked-against:\nchecked: 2026-10-01\nmax-age: 30d")
        self.assertEqual(self.lint_on(date(2026, 10, 2)), [
            "kb: docs/kb/gh.md has an empty 'checked-against'"])

    def test_checked_that_is_not_a_date(self):
        for value in ("yesterday", "2026-13-01", "2026/10/01"):
            with self.subTest(value=value):
                self.declare("checked-against: the GitHub API\n"
                             f"checked: {value}\nmax-age: 30d")
                self.assertEqual(self.lint_on(date(2026, 10, 2)), [
                    f"kb: docs/kb/gh.md checked {value!r} is not a"
                    " YYYY-MM-DD date"])

    def test_checked_after_today(self):
        self.declare(self.FRESH)
        self.assertEqual(self.lint_on(date(2026, 9, 30)), [
            "kb: docs/kb/gh.md checked 2026-10-01 is after today"
            " (2026-09-30)"])

    def test_the_default_today_is_the_utc_date_not_the_local_one(self):
        """The cloud routines write `checked:` in UTC; a local default
        flagged their page 'after today' for up to a day by timezone."""
        self.declare(self.FRESH)
        with mock.patch.object(kb, "utc_today", return_value=date(2026, 9, 30)):
            problems = kb.lint(self.root, git=lambda args: "")
        self.assertEqual(problems, [
            "kb: docs/kb/gh.md checked 2026-10-01 is after today"
            " (2026-09-30)"])

    def test_max_age_that_is_not_whole_days(self):
        for value in ("0d", "30", "thirty"):
            with self.subTest(value=value):
                self.declare("checked-against: the GitHub API\n"
                             f"checked: 2026-10-01\nmax-age: {value}")
                self.assertEqual(self.lint_on(date(2027, 10, 2)), [
                    f"kb: docs/kb/gh.md max-age {value!r} is not a whole"
                    " number of days like 30d"])

    def test_an_age_past_the_calendar_is_never_due(self):
        self.declare("checked-against: the GitHub API\n"
                     "checked: 2026-10-01\nmax-age: 999999999d")
        self.assertEqual(self.lint_on(date(2036, 1, 1)), [])

    def test_an_absurd_max_age_is_a_problem_not_a_crash(self):
        value = "1" + "0" * 12 + "d"
        self.declare("checked-against: the GitHub API\n"
                     f"checked: 2026-10-01\nmax-age: {value}")
        self.assertEqual(self.lint_on(date(2026, 10, 2)), [
            f"kb: docs/kb/gh.md max-age {value!r} is not a whole"
            " number of days like 30d"])

    def test_checked_against_alone_never_ages(self):
        self.declare("checked-against: macOS zsh with gh 2.62; not Linux CI")
        self.assertEqual(self.lint_on(date(2036, 1, 1)), [])

    def test_a_page_with_none_of_the_fields_has_no_age(self):
        self.assertEqual(kb.index(self.root), [])
        self.assertEqual(self.lint_on(date(2036, 1, 1)), [])
        self.assertEqual(
            kb.age_problems(self.page_named("cache"), date(2036, 1, 1)), [])

    def test_the_index_line_never_carries_the_fields(self):
        self.declare(self.FRESH)
        block = kb.render_index(kb.pages(self.root))
        for field in ("checked-against", "checked", "max-age", "30d"):
            self.assertNotIn(field, block)

    def test_the_age_check_runs_nothing(self):
        self.declare(self.FRESH)
        self.declare("max-age: thirty", slug="bad")

        def refuse(*args, **kwargs):
            raise AssertionError("the age check ran something")

        with mock.patch.object(kb.cli, "runner", refuse), \
                mock.patch.object(socket, "socket", refuse):
            problems = self.lint_on(date(2026, 11, 1))
            direct = (kb.age_problems(self.page_named("bad"),
                                      date(2026, 11, 1))
                      + kb.age_problems(self.page_named("gh"),
                                        date(2026, 11, 1)))
        expected = [
            "kb: docs/kb/bad.md declares an outside check but is missing"
            " field 'checked-against'",
            "kb: docs/kb/bad.md declares an outside check but is missing"
            " field 'checked'",
            "kb: docs/kb/bad.md max-age 'thirty' is not a whole number of"
            " days like 30d",
            "kb: docs/kb/gh.md is past its declared age: checked"
            " 2026-10-01, max-age 30d, due 2026-10-31 — re-check it"]
        self.assertEqual(problems, expected)
        self.assertEqual(direct, expected)


class TestHiddenFiles(Tree):
    """macOS, editors and Obsidian leave hidden files beside the pages."""

    def test_they_are_no_pages(self):
        write(self.root / "docs/kb/.trash/old.md", page())
        (self.root / "docs/kb/._tenant-cache.md").write_bytes(b"\0\5\x16\7\0\2\0\0Mac OS X\xff")
        os.symlink("me@host.123:1", self.root / "docs/kb/.#tenant-cache.md")
        write(self.root / "docs/kb/notes/.trash/old.md", page())
        self.kb_page("tenant-cache")
        self.assertEqual(run_main(["index", str(self.root)]), (0, "kb: 0 problem(s)\n"))
        self.assertEqual(self.lint(), [])
        self.assertEqual([p["slug"] for p in kb.pages(self.root)], ["tenant-cache"])

    def test_a_project_in_a_hidden_folder_is_checked(self):
        root = self.root / ".worktrees/x"
        write(root / "docs/kb/notes/old.md", page())
        self.assertIn("kb: docs/kb/notes/old.md is in a subdirectory", "\n".join(kb.lint(root, git=lambda args: "")))

    def test_a_page_cannot_relate_to_one(self):
        write(self.root / "docs/kb/.draft.md", page())
        self.kb_page("tenant-cache", related=".draft")
        run_main(["index", str(self.root)])
        self.assertEqual(len(self.lint()), 1)
        self.assertIn(".draft", self.lint()[0])


class TestPageShapes(Tree):
    """The rubric's new page shapes are guidance, not lint rules: each
    lints clean, and so does a page without it (PRD 15, 17, 22, 24)."""

    def test_new_shapes_lint_clean_both_ways(self):
        write(self.root / "src" / "b.py", "y = 1\n")
        write(self.root / "src" / "c.py", "z = 1\n")
        self.kb_page("absent-is-not-zero",
                     summary="A missing reading is not a zero: three"
                     " readers once treated it as one.",
                     sources="src/a.py, src/b.py, src/c.py",
                     body="Rule: absent is not zero.\n\n"
                     "- src/a.py reads it as 0.\n- src/b.py reads it as"
                     " 0.\n- src/c.py reads it as 0.\n")
        self.kb_page("topic-summary", summary="Notes about the cache.")
        self.kb_page("pair", summary="`make check` exits 0 on a skipped"
                     " suite: run it with -v.",
                     body="Wrong: `make check`\n\nRight: `make check -v`\n")
        self.kb_page("no-pair")
        self.assertEqual(kb.index(self.root), [])
        self.assertEqual(self.lint(), [])


class TestStale(unittest.TestCase):
    """Freshness against a real git history: a page is stale once any
    source it cites changed between its verified commit and HEAD."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        git_repo.init(self.root)
        write(self.root / "CLAUDE.md", "# Notes\n")
        write(self.root / "src" / "a.py", "x = 1\n")
        write(self.root / "src" / "b.py", "y = 1\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "one")
        self.sha = git(self.root, "rev-parse", "HEAD")

    def indexed(self, **fields):
        write(self.root / "docs" / "kb" / "cache.md", page(**fields))
        self.assertEqual(kb.index(self.root), [])

    def test_unchanged_sources_are_fresh(self):
        self.indexed(sources="src/a.py", verified=self.sha)
        write(self.root / "src" / "b.py", "y = 2\n")
        git(self.root, "commit", "-qam", "two")
        self.assertEqual(kb.lint(self.root), [])

    def test_changed_source_makes_the_page_stale(self):
        self.indexed(sources="src/a.py, src/b.py", verified=self.sha)
        write(self.root / "src" / "a.py", "x = 2\n")
        git(self.root, "commit", "-qam", "two")
        self.assertEqual(kb.lint(self.root), [
            f"kb: docs/kb/cache.md is stale: src/a.py changed since"
            f" verified {self.sha[:7]} — re-verify it"])

    def test_a_cited_directory_goes_stale_with_the_files_in_it(self):
        write(self.root / "srcs" / "x.py", "x\n")
        self.indexed(sources="src/, src/b.py", verified=self.sha)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "beside it")
        self.assertEqual(kb.lint(self.root), [])
        write(self.root / "src" / "a.py", "x = 2\n")
        git(self.root, "commit", "-qam", "two")
        self.assertEqual(kb.lint(self.root), [
            "kb: docs/kb/cache.md is stale: src/ (src/a.py) changed since"
            f" verified {self.sha[:7]} — re-verify it"])
        write(self.root / "src" / "b.py", "y = 2\n")
        write(self.root / "src" / "sub" / "c.py", "z\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "three")
        self.assertEqual(kb.lint(self.root), [
            "kb: docs/kb/cache.md is stale: src/ (src/a.py and 2 more),"
            f" src/b.py changed since verified {self.sha[:7]} — re-verify"
            " it"])

    def test_a_cited_directory_holding_the_page_can_be_verified(self):
        for source in ("docs/", "."):
            with self.subTest(source=source):
                write(self.root / "docs" / "guide.md", f"for {source}\n")
                git(self.root, "add", "-A")
                git(self.root, "commit", "-qm", "guide")
                sha = git(self.root, "rev-parse", "HEAD")
                self.indexed(sources=source, verified=sha,
                             summary=f"cites {source}")
                git(self.root, "add", "-A")
                git(self.root, "commit", "-qm", "re-verify")
                self.assertEqual(kb.lint(self.root), [])
                write(self.root / "docs" / "guide.md", "changed\n")
                git(self.root, "commit", "-qam", "edit")
                self.assertEqual(len(kb.lint(self.root)), 1)

    def test_a_source_written_with_a_leading_dot_goes_stale(self):
        self.indexed(sources="./src/a.py", verified=self.sha)
        write(self.root / "src" / "a.py", "x = 2\n")
        git(self.root, "commit", "-qam", "two")
        self.assertEqual(kb.lint(self.root), [
            f"kb: docs/kb/cache.md is stale: src/a.py changed since"
            f" verified {self.sha[:7]} — re-verify it"])

    def test_a_project_below_the_repo_root_goes_stale(self):
        root = self.root / "app"
        write(root / "CLAUDE.md", "# App\n")
        write(root / "a.py", "x = 1\n")
        write(root / "b.py", "def f():\n    return 1\n\n\ny = 1\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "app")
        sha = git(self.root, "rev-parse", "HEAD")
        write(root / "docs" / "kb" / "cache.md",
              page(sources="a.py, b.py#f", verified=sha))
        self.assertEqual(kb.index(root), [])
        write(root / "b.py", "def f():\n    return 1\n\n\ny = 2\n")
        git(self.root, "commit", "-qam", "outside f")
        self.assertEqual(kb.lint(root), [])
        git(self.root, "mv", "app/a.py", "app/c.py")
        write(root / "b.py", "def f():\n    return 2\n")
        git(self.root, "commit", "-qam", "both")
        self.assertEqual(kb.lint(root)[1:], [
            "kb: docs/kb/cache.md is stale: a.py (renamed to c.py), b.py#f"
            f" changed since verified {sha[:7]} — re-verify it"])

    def test_a_page_in_a_subdirectory_is_reported(self):
        self.indexed(sources="src/a.py", verified=self.sha)
        write(self.root / "docs" / "kb" / "api" / "auth.md", page())
        write(self.root / "docs" / "kb" / "api" / "raw.md", "# Notes\n")
        write(self.root / "docs" / "kb" / "raw" / "clip.md",
              "---\ntitle: Clip\nsummary: a saved article\n---\n")
        self.assertEqual(kb.lint(self.root), [
            "kb: docs/kb/api/auth.md is in a subdirectory, which the index"
            " does not read — move it to docs/kb/"])

    def test_a_page_whose_name_the_index_does_not_match_is_reported(self):
        self.indexed(sources="src/a.py", verified=self.sha)
        folder = self.root / "docs" / "kb"
        for name in ("auth.MD", "cache.markdown", "api/deploy.Markdown"):
            write(folder / name, page())
        # Notes, hidden files and other kinds are no pages.
        for name, text in (("notes.markdown", "# Notes\n"), (".old.MD", page()), ("page.txt", page()), ("page.md.bak", page())):
            write(folder / name, text)
        self.assertEqual(kb.lint(self.root), [
            "kb: docs/kb/auth.MD does not end in .md, so the index does not read it — rename it to docs/kb/auth.md",
            "kb: docs/kb/cache.markdown does not end in .md, so the index does not read it — rename it to docs/kb/cache.md",
            "kb: docs/kb/api/deploy.Markdown is in a subdirectory, which the index does not read — move it to docs/kb/deploy.md"])

    def test_what_cannot_be_read_in_a_subdirectory_is_reported(self):
        self.indexed(sources="src/a.py", verified=self.sha)
        folder = self.root / "docs" / "kb"
        write(folder / "shut" / "auth.md", page())
        write(folder / "api" / "deploy.md", page())
        (folder / "api" / "deploy.md").write_bytes(b"\xff" + page().encode())
        (folder / "api" / "folder.md").mkdir()
        problems = kb.lint(self.root)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(problems[0].startswith("kb: docs/kb/api/deploy.md cannot be read: 'utf-8' codec"), problems)
        for silent, lock in locked.both(folder / "shut"):
            with self.subTest(silent=silent), lock:
                self.assertIn(f"kb: docs/kb/shut cannot be read: [Errno 13] Permission denied: '{folder / 'shut'}", "\n".join(kb.lint(self.root)))

    def test_sources_with_spaces_and_non_ascii_keep_their_names(self):
        # Issue #1882: split() broke "my notes.md" in two and git
        # C-quotes a non-ASCII path unless asked for -z.
        write(self.root / "src" / "my notes.md", "a\n")
        write(self.root / "src" / "caf\u00e9.md", "a\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "named")
        sha = git(self.root, "rev-parse", "HEAD")
        self.indexed(sources="src/my notes.md, src/caf\u00e9.md",
                     verified=sha)
        write(self.root / "src" / "my notes.md", "b\n")
        write(self.root / "src" / "caf\u00e9.md", "b\n")
        git(self.root, "commit", "-qam", "edit")
        self.assertEqual(kb.lint(self.root), [
            f"kb: docs/kb/cache.md is stale: src/caf\u00e9.md, src/my notes.md"
            f" changed since verified {sha[:7]} — re-verify it"])

    def test_renamed_source_names_where_it_went(self):
        self.indexed(sources="src/a.py", verified=self.sha)
        git(self.root, "mv", "src/a.py", "src/c.py")
        git(self.root, "commit", "-qm", "rename")
        self.assertEqual(kb.lint(self.root), [
            "kb: docs/kb/cache.md cites source 'src/a.py', which does not"
            " exist",
            f"kb: docs/kb/cache.md is stale: src/a.py (renamed to"
            f" src/c.py) changed since verified {self.sha[:7]} — re-verify"
            " it"])

    def test_deleted_source_has_no_rename_hint(self):
        self.indexed(sources="src/a.py", verified=self.sha)
        git(self.root, "rm", "-q", "src/a.py")
        git(self.root, "commit", "-qm", "delete")
        self.assertEqual(kb.lint(self.root)[1],
                         f"kb: docs/kb/cache.md is stale: src/a.py changed"
                         f" since verified {self.sha[:7]} — re-verify it")

    def test_unknown_verified_sha(self):
        self.indexed(verified="0" * 40)
        self.assertEqual(kb.lint(self.root), [
            f"kb: docs/kb/cache.md verified {'0' * 40!r} is not a commit"
            " in this repository"])

    def test_a_verified_commit_beyond_a_shallow_clone_names_the_fetch(self):
        # Issue #2428: cloud sessions clone shallow, so a real commit on
        # main older than the depth does not resolve. Saying it is "not
        # a commit" sent agents to rewrite a correct `verified:`.
        self.indexed(verified=self.sha)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "two")
        outer = tempfile.TemporaryDirectory()
        self.addCleanup(outer.cleanup)
        clone = Path(outer.name) / "clone"
        git_repo.clone(self.root.as_uri(), clone, "--depth", "1")
        self.assertEqual(kb.lint(clone), [
            f"kb: docs/kb/cache.md verified {self.sha[:7]} is not in this"
            " shallow clone — run `git fetch --unshallow`, then lint"
            " again"])

    def test_a_verified_commit_fetched_into_a_shallow_clone_names_the_fetch(self):
        # Issue #2438: `git fetch origin <sha>` in a shallow clone makes
        # the commit resolve as its own shallow root, so --is-ancestor
        # fails for a real commit on main. "Not in HEAD's history" sent
        # agents to re-verify a correct `verified:`.
        self.indexed(verified=self.sha)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "two")
        outer = tempfile.TemporaryDirectory()
        self.addCleanup(outer.cleanup)
        clone = Path(outer.name) / "clone"
        git_repo.clone(self.root.as_uri(), clone, "--depth", "1")
        git(clone, "-c", "protocol.file.allow=always", "fetch", "-q",
            "origin", self.sha)
        git(clone, "rev-parse", "--verify", f"{self.sha}^{{commit}}")
        self.assertEqual(kb.lint(clone), [
            f"kb: docs/kb/cache.md verified {self.sha[:7]} is past this"
            " shallow clone's history — run `git fetch --unshallow`, then"
            " lint again"])

    def test_a_verified_commit_off_heads_history_is_refused(self):
        # A squash-merged branch's commit exists locally, so rev-parse
        # passed, but every clone of main says it is no commit at all.
        git(self.root, "checkout", "-q", "-b", "side")
        write(self.root / "src" / "b.py", "y = 9\n")
        git(self.root, "commit", "-qam", "side")
        side = git(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "-q", "-")
        self.indexed(verified=side)
        self.assertEqual(kb.lint(self.root), [
            f"kb: docs/kb/cache.md verified {side[:7]} is not in HEAD's"
            " history — re-verify against a commit on it"])

    def test_a_verified_ref_name_is_not_a_sha(self):
        # HEAD resolves, and `git diff HEAD HEAD` is always empty: the
        # page would never go stale.
        self.indexed(verified="HEAD")
        self.assertEqual(kb.lint(self.root), [
            "kb: docs/kb/cache.md verified 'HEAD' is not a commit sha —"
            " use `git rev-parse HEAD`"])

    def test_a_source_cited_in_the_wrong_case_does_not_exist(self):
        # macOS's exists() finds src/A.py for src/a.py, but git's pathspec
        # is case-sensitive, so the page could never go stale.
        self.indexed(sources="src/A.py", verified=self.sha)
        self.assertEqual(kb.lint(self.root), [
            "kb: docs/kb/cache.md cites source 'src/A.py', which does not"
            " exist"])

    def test_a_source_outside_the_repo_hides_no_other_finding(self):
        write(self.root.parent / f"{self.root.name}-outside.md", "x\n")
        self.addCleanup(
            (self.root.parent / f"{self.root.name}-outside.md").unlink)
        write(self.root / "docs" / "kb" / "aaa.md",
              page(sources=f"../{self.root.name}-outside.md",
                   verified=self.sha))
        self.indexed(sources="src/a.py", verified=self.sha)
        write(self.root / "src" / "a.py", "x = 2\n")
        git(self.root, "commit", "-qam", "two")
        self.assertEqual(kb.lint(self.root), [
            f"kb: docs/kb/aaa.md cites source '../{self.root.name}"
            "-outside.md', which is outside the repo",
            f"kb: docs/kb/cache.md is stale: src/a.py changed since"
            f" verified {self.sha[:7]} — re-verify it"])

    def test_a_nested_verified_map_is_a_problem_not_a_crash(self):
        write(self.root / "docs" / "kb" / "cache.md",
              page(verified="\n  sha: abc1234"))
        problems = kb.lint(self.root)
        self.assertTrue(any("is not a commit sha" in p for p in problems),
                        problems)

    def test_a_block_scalar_summary_is_refused(self):
        for indicator in (">", "|-", ">2", "|2-", ">-2", "| # c"):
            with self.subTest(indicator=indicator):
                write(self.root / "docs" / "kb" / "cache.md",
                      page(summary=indicator, verified=self.sha))
                problems = kb.index(self.root)
                self.assertEqual(problems, [
                    "kb: docs/kb/cache.md summary must be one plain line,"
                    " not a YAML block scalar"])

    def test_git_unavailable_is_a_problem_not_a_traceback(self):
        self.indexed(verified=self.sha)

        def broken(args):
            raise OSError("No such file or directory: 'git'")

        self.assertEqual(kb.lint(self.root, git=broken), [
            "kb: git is unavailable: No such file or directory: 'git'"])


class TestMain(Tree):
    def test_lint_reports_through_the_problem_contract(self):
        code, out = run_main(["lint", str(self.root)])
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines()[-1], "kb: 1 problem(s)")

    def test_index_then_stats(self):
        self.kb_page("cache")
        code, out = run_main(["index", str(self.root)])
        self.assertEqual((code, out), (0, "kb: 0 problem(s)\n"))
        code, out = run_main(["stats", str(self.root)])
        self.assertEqual(code, 0)
        stats = json.loads(out)
        self.assertEqual(stats["pages"], 1)
        self.assertEqual(stats["index_budget"], kb.INDEX_BUDGET)
        self.assertEqual(
            stats["index_bytes"],
            len(kb.render_index(kb.pages(self.root)).encode("utf-8")))
        self.assertEqual(stats["page_lines"], {"cache": 10})

    def test_a_flag_is_never_read_as_the_root(self):
        for verb in ("index", "lint", "stats"):
            code, out = run_main([verb, "--json"])
            self.assertEqual((code, out.splitlines()[0]), (2, "usage: python3 tools/kb.py index|lint|stats|drift [root]"))

    def test_usage(self):
        code, out = run_main(["frobnicate"])
        self.assertEqual(code, 2)
        self.assertIn("usage: python3 tools/kb.py", out)


class TestSymbolScopedSources(unittest.TestCase):
    """path/to/file.py#symbol scopes staleness to one Python symbol so
    unrelated edits elsewhere in the file do not trigger false-positive
    re-verifies, while changes or deletions of the symbol still fire."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = git_repo.init(Path(tmp.name) / "repo")
        write(self.root / "CLAUDE.md", "# Notes\n")
        write(self.root / "src" / "mod.py", (
            "CONST = 1\n\n"
            "def keep():\n"
            "    return 10\n\n"
            "def other():\n"
            "    return 20\n\n"
            "class Box:\n"
            "    def method(self):\n"
            "        return 30\n"
        ))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "one")
        self.sha = git(self.root, "rev-parse", "HEAD")

    def write_page(self, sources, verified=None):
        write(self.root / "docs" / "kb" / "note.md",
              page(sources=sources, verified=verified or self.sha))
        self.assertEqual(kb.index(self.root), [])

    def test_unrelated_edit_in_same_file_is_not_stale(self):
        self.write_page("src/mod.py#keep, src/mod.py#Box.method, src/mod.py#CONST")
        # Add lines above and edit `other()`, leaving cited symbols intact.
        write(self.root / "src" / "mod.py", (
            "# added comment\n"
            "EXTRA = 99\n"
            "CONST = 1\n\n"
            "def keep():\n"
            "    return 10\n\n"
            "def other():\n"
            "    return 999\n\n"
            "class Box:\n"
            "    def method(self):\n"
            "        return 30\n"
        ))
        git(self.root, "commit", "-qam", "edit other")
        self.assertEqual(kb.lint(self.root), [])

    def test_edit_to_cited_symbol_marks_page_stale(self):
        self.write_page("src/mod.py#keep")
        write(self.root / "src" / "mod.py", (
            "CONST = 1\n\n"
            "def keep():\n"
            "    return 42\n\n"
            "def other():\n"
            "    return 20\n"
        ))
        git(self.root, "commit", "-qam", "change keep")
        self.assertEqual(kb.lint(self.root), [
            f"kb: docs/kb/note.md is stale: src/mod.py#keep changed since"
            f" verified {self.sha[:7]} — re-verify it"])

    def test_edit_to_cited_method_marks_page_stale(self):
        self.write_page("src/mod.py#Box.method")
        write(self.root / "src" / "mod.py", (
            "CONST = 1\n\n"
            "def keep():\n"
            "    return 10\n\n"
            "class Box:\n"
            "    def method(self):\n"
            "        return 31\n"
        ))
        git(self.root, "commit", "-qam", "change method")
        self.assertEqual(kb.lint(self.root), [
            f"kb: docs/kb/note.md is stale: src/mod.py#Box.method changed"
            f" since verified {self.sha[:7]} — re-verify it"])

    def test_missing_empty_and_non_py_symbols_are_problems(self):
        self.write_page("src/mod.py#missing, src/mod.py#, CLAUDE.md#Notes")
        problems = kb.lint(self.root)
        self.assertEqual(problems, [
            "kb: docs/kb/note.md cites symbol 'missing' in 'src/mod.py',"
            " which does not exist",
            "kb: docs/kb/note.md cites source 'src/mod.py#' with an empty"
            " symbol",
            "kb: docs/kb/note.md cites symbol 'Notes' in 'CLAUDE.md'"
            " — symbol scoping supports .py files only",
        ])

    def test_deleted_symbol_reports_both_link_and_stale(self):
        self.write_page("src/mod.py#keep")
        write(self.root / "src" / "mod.py", "CONST = 1\n")
        git(self.root, "commit", "-qam", "delete keep")
        problems = kb.lint(self.root)
        self.assertIn(
            "kb: docs/kb/note.md cites symbol 'keep' in 'src/mod.py',"
            " which does not exist", problems)
        self.assertIn(
            f"kb: docs/kb/note.md is stale: src/mod.py#keep changed since"
            f" verified {self.sha[:7]} — re-verify it", problems)


if __name__ == "__main__":
    unittest.main()
