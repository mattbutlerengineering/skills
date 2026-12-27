"""eval_append_only.py (ADR-0151): only additions to the eval records
pass. Every case runs against a real temp git repo whose origin/main is a
ref, because the merge base and git's own diff are what is under test.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
import eval_append_only  # noqa: E402
import git_repo  # noqa: E402

TRIGGER = "evals/results/trigger-2026-01-01.json"
PLUGIN = "plugin-evals/records/2026-01-01.json"
TAIL = "; an eval record is append-only, so add a new dated one"


class TestEvalAppendOnly(cli_contract.CliContract,
                         cli_contract.ReportContract, unittest.TestCase):
    usage_fragment = "usage: python3 tools/eval_append_only.py"
    summary_line = "eval-append-only: 0 problem(s)"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = git_repo.init(Path(tmp.name) / "repo", "-b", "main")
        for path in (TRIGGER, PLUGIN, "evals/README.md"):
            self.write(path, "one\ntwo\nthree\n")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "-b", "work")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), "-c", "user.name=t", "-c",
             "user.email=t@example.com", "-c", "commit.gpgsign=false",
             *args], check=True, capture_output=True, text=True).stdout

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")

    def run_cli(self, argv):
        return cli_contract.capture(eval_append_only.main, argv,
                                    root=self.root)

    def clean_cli(self):
        return self.run_cli([])

    def assert_problems(self, *expected):
        code, out = self.run_cli([])
        self.assertEqual(out.splitlines()[:-1],
                         [f"eval-append-only: {line}" for line in expected])
        self.assertEqual(code, 1 if expected else 0)

    def test_a_new_record_and_an_edit_elsewhere_pass(self):
        self.write("evals/results/trigger-2026-01-02.json", "new\n")
        self.write("evals/README.md", "edited\n")
        self.commit()
        self.assert_problems()

    def test_a_rewritten_and_a_deleted_record_are_named(self):
        self.write(TRIGGER, "changed\n")
        (self.root / PLUGIN).unlink()
        self.commit()
        self.assert_problems(f"{TRIGGER} is rewritten{TAIL}",
                             f"{PLUGIN} is deleted{TAIL}")

    def test_an_uncommitted_edit_is_caught_before_the_commit(self):
        self.write(TRIGGER, "changed\n")
        self.assert_problems(f"{TRIGGER} is rewritten{TAIL}")

    def test_a_rename_is_a_deletion(self):
        self.git("mv", TRIGGER, "evals/results/trigger-é.json")
        self.commit()
        self.assert_problems(f"{TRIGGER} is deleted{TAIL}")

    def test_a_change_main_made_since_is_not_this_branchs(self):
        self.git("checkout", "-q", "main")
        self.write(TRIGGER, "main's change\n")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "work")
        self.assert_problems()

    def test_a_missing_base_is_a_problem_never_a_pass(self):
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        code, out = self.run_cli([])
        self.assertEqual(code, 1)
        self.assertIn("cannot find where this branch left origin/main", out)
        self.assertIn("run `git fetch origin main`", out)


if __name__ == "__main__":
    unittest.main()
