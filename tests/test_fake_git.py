"""tests/fake_git.py — the shared fake at the git port.

Ten hand-written git ports once restated git's exit codes, and disagreed
with real git and with each other (#781): one answered `config
--get-regexp` with exit 0 where real git exits 1, so a mutant treating
any non-zero exit as failure passed. These pin FakeGit's contract against
git's own documented failures.
"""
import subprocess
import sys
import unittest
from pathlib import Path

import cli

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_git import FakeGit, default_error  # noqa: E402


class TestAnAnswerIsWhatGitPrinted(unittest.TestCase):
    def test_it_returns_what_cli_runner_returns(self):
        git = FakeGit(answers={("log",): "one\n"})
        done = git(["log", "--format=%s", "a..b"])
        self.assertIsInstance(done, subprocess.CompletedProcess)
        self.assertEqual((done.returncode, done.stdout), (0, "one\n"))

    def test_the_longest_matching_prefix_wins(self):
        git = FakeGit(answers={("rev-parse",): "c0ffee\n",
                               ("rev-parse", "--git-common-dir"): "/r\n"})
        self.assertEqual(git(["rev-parse", "--git-common-dir"]).stdout,
                         "/r\n")
        self.assertEqual(git(["rev-parse", "b"]).stdout, "c0ffee\n")

    def test_a_callable_answer_sees_the_whole_argv(self):
        git = FakeGit(answers={("diff",): lambda args: args[-1] + "\n"})
        self.assertEqual(git(["diff", "--name-only", "x"]).stdout, "x\n")

    def test_an_unanswered_command_succeeds_printing_nothing(self):
        """The one unknown-argv policy: git ran and printed nothing —
        what push, commit, add, diff, log and ls-tree of an absent path
        do — never an AssertionError outside cli.CLI_FAILURES."""
        for args in (["push", "origin", "b"], ["diff", "--name-only"],
                     ["ls-tree", "--name-only", "origin/main", "--", "x"],
                     ["log", "--format=%s"], ["worktree", "add", "x"]):
            self.assertEqual(FakeGit()(args).stdout, "", args)


class TestNothingFoundFailsAsGitDoes(unittest.TestCase):
    """The reads whose "nothing" real git reports as a failure: each
    unanswered one raises what real git exits with."""

    def raised(self, args, git=None):
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            (git or FakeGit())(args)
        err = caught.exception
        return err.returncode, err.cmd, err.stderr

    def test_config_get_regexp_with_no_match_exits_1(self):
        self.assertEqual(self.raised(
            ["-C", "/wt", "config", "--get-regexp", "^remote"]),
            (1, "git", ""))

    def test_grep_with_no_match_exits_1(self):
        self.assertEqual(self.raised(
            ["grep", "-h", "-o", "-E", "PRD", "origin/main", "--", "docs"]),
            (1, "git", ""))

    def test_show_of_a_missing_path_exits_128(self):
        self.assertEqual(self.raised(["show", "origin/main:docs/x.jsonl"]), (
            128, "git", "fatal: path 'docs/x.jsonl' does not exist in"
            " 'origin/main'\n"))

    def test_rev_parse_of_an_unknown_revision_exits_128(self):
        code, cmd, stderr = self.raised(["rev-parse", "conductor/b1-12"])
        self.assertEqual((code, cmd), (128, "git"))
        self.assertTrue(stderr.startswith(
            "fatal: ambiguous argument 'conductor/b1-12': unknown"
            " revision"), stderr)

    def test_an_answer_of_nothing_is_nothing_found(self):
        """Git never prints nothing and exits 0 for these reads, so an
        empty answer cannot claim it did."""
        git = FakeGit(answers={("show",): ""})
        self.assertEqual(self.raised(["show", "r:p"], git)[0], 128)

    def test_a_found_read_answers(self):
        git = FakeGit(answers={("show", "r:p"): "text\n"})
        self.assertEqual(git(["show", "r:p"]).stdout, "text\n")


class TestAFailingPrefix(unittest.TestCase):
    def test_the_default_error_is_a_failed_git(self):
        err = default_error()
        self.assertIsInstance(err, subprocess.CalledProcessError)
        self.assertEqual((err.returncode, err.cmd, err.stderr),
                         (128, "git", "fatal: rejected\n"))

    def test_only_the_failing_prefix_raises_and_names_git(self):
        git = FakeGit(failing=["-C", "/wt", "push"])
        self.assertEqual(git(["-C", "/wt", "commit"]).stdout, "")
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            git(["-C", "/wt", "push", "-u", "origin", "b"])
        self.assertEqual(cli.detail(caught.exception), "fatal: rejected")

    def test_a_suite_states_another_error_explicitly(self):
        git = FakeGit(failing=["rev-parse"], error=OSError("no git"))
        with self.assertRaises(OSError):
            git(["rev-parse", "HEAD"])

    def test_every_failure_is_one_the_callers_catch(self):
        for git, args in ((FakeGit(), ["grep", "x"]),
                          (FakeGit(), ["show", "a:b"]),
                          (FakeGit(failing=["push"]), ["push"])):
            with self.assertRaises(cli.CLI_FAILURES):
                git(args)


class TestRecordThenComputeThenRaise(unittest.TestCase):
    def test_a_failing_call_is_recorded_and_computed_before_it_raises(self):
        computed = []

        def answer(args):
            computed.append(list(args))
            return ""

        git = FakeGit(answers={("push",): answer}, failing=["push"])
        with self.assertRaises(subprocess.CalledProcessError):
            git(["push", "origin"])
        self.assertEqual((git.calls, computed),
                         ([["push", "origin"]], [["push", "origin"]]))

    def test_a_nothing_found_read_is_recorded_before_it_raises(self):
        git = FakeGit()
        with self.assertRaises(subprocess.CalledProcessError):
            git(["show", "a:b"])
        self.assertEqual(git.calls, [["show", "a:b"]])

    def test_called_filters_the_record_by_prefix(self):
        git = FakeGit()
        git(["-C", "/wt", "push"])
        git(["log"])
        self.assertEqual(git.called("-C", "/wt"), [["-C", "/wt", "push"]])


if __name__ == "__main__":
    unittest.main()
