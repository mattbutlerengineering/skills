"""A tool run without a root from a folder inside the repo reads the repo,
not that folder: an empty answer there read as "nothing is wrong", and
`adr_status.py --next-number` said 0001."""
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import adr_status  # noqa: E402
import assembly_line  # noqa: E402
import board  # noqa: E402
import cli  # noqa: E402
import cli_contract  # noqa: E402
import doctor  # noqa: E402
import git_repo  # noqa: E402
import kb  # noqa: E402
import pipeline  # noqa: E402
import queue_helper  # noqa: E402
import review_preflight  # noqa: E402
import spec_lint  # noqa: E402


# board and assembly_line stamp the second they ran.
CLOCK = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}[+-][0-9]{2}:[0-9]{2}")


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class Repo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.said = io.StringIO()
        quiet = contextlib.redirect_stderr(self.said)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.root = Path(tmp.name).resolve() / "repo"
        self.root.mkdir()
        git_repo.init(self.root)
        write(self.root / "docs/adr/0007-x.md", "# X\n\n- Status: accepted\n- Date: 2026-01-01\n")
        write(self.root / "docs/spec/app/Bad_Name.md", "x\n")
        write(self.root / "docs/features/demo/idea.md", "---\nstage: idea\n---\n\n# Idea\n")
        write(self.root / "docs/kb/page.md", "---\nsummary: A fact.\nsources: src/a.py\nverified: abc\nrelated:\n---\n\n# Page\n")
        write(self.root / ".claude/implement-queue.md", "---\nmerge: Auto\n---\n")
        write(self.root / "docs/backlog.md", "# Backlog\n\n- An idea (from: feature:demo)\n- no origin\n")
        write(self.root / "CLAUDE.md", "Read `src/gone.py`.\n")
        write(self.root / "src/deep/a.py", "x = 1\n")

    def run_in(self, where, main, *argv):
        with contextlib.chdir(self.root / where):
            return cli_contract.capture(main, list(argv))


class TestTools(Repo):
    def test_a_subfolder_gives_the_answer_of_the_top(self):
        for main, *argv in ((adr_status.main,), (adr_status.main, "--next-number"), (adr_status.main, "--check-index"),
                            (spec_lint.main,), (doctor.main,), (pipeline.main, "orient"), (pipeline.main, "backlog", "list"),
                            (pipeline.main, "backlog", "check"), (board.main,), (assembly_line.main, "--summary", "--out", str(self.root.parent / "line.html")),
                            (kb.main, "lint"), (kb.main, "stats"), (kb.main, "drift"), (queue_helper.main, "check-profile")):
            with self.subTest(tool=main.__module__, argv=argv):
                code, out = self.run_in(".", main, *argv)
                there, said = self.run_in("src/deep", main, *argv)
                said = said.replace(f"{self.root}/", "").replace(str(self.root), ".")
                self.assertEqual((there, CLOCK.sub("", said)), (code, CLOCK.sub("", out)))

    def test_the_next_number_and_the_real_problems_are_seen(self):
        self.assertEqual(self.run_in("src/deep", adr_status.main, "--next-number"), (0, "0008\n"))
        self.assertIn("docs/adr/README.md", self.run_in("src", adr_status.main, "--check-index")[1])
        self.assertIn("Bad_Name", self.run_in("src", spec_lint.main)[1])

    def test_an_idea_is_filed_in_the_repos_backlog(self):
        code, _ = self.run_in("src/deep", pipeline.main, "backlog", "append", "--from", "session:2026-01-02", "Try it")
        self.assertEqual(code, 0)
        self.assertIn("Try it", (self.root / "docs/backlog.md").read_text(encoding="utf-8"))
        self.assertFalse((self.root / "src/deep/docs").exists())

    def test_a_review_sees_the_specs_a_change_breaks(self):
        subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-qm", "base"], check=True)
        write(self.root / "docs/spec/app/Bad_Name.md", "y\n")
        self.assertIn("Bad_Name", self.run_in("src/deep", review_preflight.main, "HEAD")[1])

    def test_a_run_is_named_from_where_the_tool_runs_or_from_the_top(self):
        want = self.run_in(".", pipeline.main, "orient", "--run", "docs/features/demo")
        self.assertIn("feature:demo", want[1])
        for where, name in (("src", "../docs/features/demo"), ("docs", "features/demo"), ("docs/features/demo", "."),
                            ("src/deep", "docs/features/demo"), ("src", str(self.root / "docs/features/demo"))):
            with self.subTest(where=where, name=name):
                self.assertEqual(self.run_in(where, pipeline.main, "orient", "--run", name), want)
        self.assertEqual(self.run_in("src", pipeline.main, "orient", "--run", "docs/features/none")[0], 1)

    def test_a_package_with_any_instruction_file_is_the_one_audited(self):
        for name in ("CLAUDE.md", "AGENTS.md", "GEMINI.md", ".claude/CLAUDE.md", ".claude/rules/a.md", ".agents/rules/a.md"):
            package = self.root / "packages" / name.replace("/", "_")
            write(package / name, "Read `src/package_only.py`.\n")
            with self.subTest(name):
                self.assertIn("package_only", self.run_in(package.relative_to(self.root), kb.main, "drift")[1])

    def test_the_move_is_said_on_stderr_only(self):
        self.run_in("src/deep", adr_status.main, "--next-number")
        self.run_in(".", adr_status.main, "--next-number")
        self.assertEqual(self.said.getvalue(), f"reading {self.root}, the project around this folder\n")

    def test_a_root_that_is_given_is_the_one_read(self):
        self.assertEqual(self.run_in("src", adr_status.main, "--next-number", "."), (0, "0001\n"))


class TestProjectRoot(Repo):
    def at(self, where, *holds):
        with contextlib.chdir(where):
            return cli.project_root(*holds)

    def test_the_nearest_folder_that_holds_the_thing_else_the_top(self):
        write(self.root / "packages/a/docs/adr/0001-y.md", "x\n")
        write(self.root / "packages/a/src/b.py", "x\n")
        self.assertEqual(self.at(self.root / "packages/a/src", "docs/adr"), str(self.root / "packages/a"))
        self.assertEqual(self.at(self.root / "packages/a", "docs/adr"), ".")
        self.assertEqual(self.at(self.root / "packages/a", "docs/kb"), str(self.root))
        self.assertEqual(self.at(self.root / "src/deep", "docs/none"), str(self.root))
        self.assertEqual(self.at(self.root, "docs/none"), ".")

    def test_it_never_leaves_the_checkout(self):
        write(self.root.parent / "docs/adr/0001-z.md", "x\n")
        inner = self.root / "vendored"
        inner.mkdir()
        write(inner / ".git", "gitdir: elsewhere\n")  # a worktree or submodule
        self.assertEqual(self.at(inner, "docs/adr"), ".")
        with mock.patch.dict(os.environ, HOME=str(self.root)):  # a home folder kept in git
            self.assertEqual(self.at(self.root / "src", "docs/adr"), ".")
        gone = self.root / "gone"
        gone.mkdir()
        with contextlib.chdir(gone):
            gone.rmdir()
            self.assertEqual(cli.project_root("docs/adr"), ".")
            os.chdir(self.root)
        outside = self.root.parent / "plain"
        outside.mkdir()
        self.assertEqual(self.at(outside, "docs/adr"), ".")


if __name__ == "__main__":
    unittest.main()
