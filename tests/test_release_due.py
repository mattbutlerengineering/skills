"""release_due.py: is a plugin release owed, and to which version.

Pure over an injected git runner (same shape as cli.runner("git")), so
nothing here touches a real repository. Tests assert the exact strings
the workflow prints and the version it computes.
"""
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

import release_due

PLUGIN_JSON = json.dumps({"name": "idea-to-prod", "version": "0.29.0"})
RS = "\x1e"


def log(*commits):
    """git log --format=%x1e%s --name-only output: each commit is a
    (subject, [files]) pair."""
    return "".join(f"{RS}{subject}\n\n" + "\n".join(files) + "\n"
                   for subject, files in commits)


def fake_git(base="abc123", plugin=PLUGIN_JSON, commits=()):
    seen = []

    def run(args):
        seen.append(args)
        if args[0] == "show":
            return SimpleNamespace(stdout=plugin)
        if "-G" in " ".join(args) or args[:2] == ["log", "-1"]:
            return SimpleNamespace(stdout=base + "\n" if base else "")
        return SimpleNamespace(stdout=log(*commits))
    run.seen = seen
    return run


class TestPlan(unittest.TestCase):
    def test_docs_only_changes_owe_no_release(self):
        git = fake_git(commits=[("docs: a note", ["docs/kb/x.md"]),
                                ("test: more", ["tests/test_x.py"])])
        self.assertEqual(release_due.plan(git), (None, []))

    def test_no_commits_since_the_bump_owe_no_release(self):
        self.assertEqual(release_due.plan(fake_git()), (None, []))

    def test_a_fix_under_tools_owes_a_patch(self):
        git = fake_git(commits=[("fix: a stall (#1)", ["tools/gates.py",
                                                       "tests/test_gates.py"])])
        result, problems = release_due.plan(git)
        self.assertEqual(problems, [])
        self.assertEqual(result, {"current": "0.29.0", "new": "0.29.1",
                                  "commits": 1})

    def test_a_feat_under_skills_owes_a_minor(self):
        git = fake_git(commits=[("fix: a", ["tools/x.py"]),
                                ("feat(deepen): a brief (#2)",
                                 ["skills/deepen/SKILL.md"])])
        result, _ = release_due.plan(git)
        self.assertEqual(result["new"], "0.30.0")
        self.assertEqual(result["commits"], 2)

    def test_only_shipped_commits_are_counted(self):
        git = fake_git(commits=[("fix: shipped", ["skills/a/SKILL.md"]),
                                ("docs: not shipped", ["docs/a.md"])])
        result, _ = release_due.plan(git)
        self.assertEqual(result["commits"], 1)

    def test_a_feat_that_ships_nothing_does_not_force_a_minor(self):
        git = fake_git(commits=[("feat: a doc-only feature", ["docs/a.md"]),
                                ("fix: shipped", ["tools/a.py"])])
        result, _ = release_due.plan(git)
        self.assertEqual(result["new"], "0.29.1")

    def test_no_prior_bump_is_a_problem(self):
        result, problems = release_due.plan(fake_git(base=""))
        self.assertIsNone(result)
        self.assertEqual(problems, [
            "release: no commit ever changed the plugin version in"
            " .claude-plugin/plugin.json"])

    def test_a_malformed_version_is_a_problem(self):
        git = fake_git(plugin=json.dumps({"version": "v1"}),
                       commits=[("fix: a", ["tools/a.py"])])
        result, problems = release_due.plan(git)
        self.assertIsNone(result)
        self.assertEqual(problems, [
            "release: plugin version 'v1' is not MAJOR.MINOR.PATCH"])

    def test_antigravity_and_codex_manifest_changes_owe_a_release(self):
        for path in (".antigravity-plugin/plugin.json",
                     ".codex-plugin/plugin.json",
                     ".agents/plugins/marketplace.json"):
            with self.subTest(path=path):
                git = fake_git(commits=[("feat: harness manifest", [path])])
                result, problems = release_due.plan(git)
                self.assertEqual(problems, [])
                self.assertEqual(result["new"], "0.30.0")

    def test_a_failed_git_call_is_a_problem(self):
        def broken(args):
            raise subprocess.CalledProcessError(1, "git", stderr="boom\n")
        result, problems = release_due.plan(broken)
        self.assertIsNone(result)
        self.assertEqual(problems, ["release: git failed: boom"])

    def test_protocol_and_runtime_root_files_owe_a_release(self):
        for path in ("docs/pipeline-protocol.md", "CONTEXT.md",
                     "package.json"):
            with self.subTest(path=path):
                git = fake_git(commits=[("fix: runtime doc", [path])])
                result, problems = release_due.plan(git)
                self.assertEqual(problems, [])
                self.assertEqual(result["new"], "0.29.1")

    def test_malformed_or_non_object_plugin_json_is_a_problem(self):
        for raw, fragment in (("not json", "not valid JSON"),
                              ("[]", "not a JSON object")):
            with self.subTest(raw=raw):
                result, problems = release_due.plan(fake_git(plugin=raw))
                self.assertIsNone(result)
                self.assertTrue(any(fragment in p for p in problems), problems)

    def test_unicode_decode_error_from_git_is_a_problem(self):
        def bad_utf8(args):
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")
        result, problems = release_due.plan(bad_utf8)
        self.assertIsNone(result)
        self.assertTrue(any("release: git failed:" in p for p in problems),
                        problems)


class TestReleaseWorkflow(unittest.TestCase):
    """GitHub did not apply `Closes #N` when the workflow's own token
    merged the release PR (#2480), so the workflow closes it itself, and
    dispatches npx-branch.yml after merge because GITHUB_TOKEN pushes
    start no push workflows."""

    def test_it_closes_the_release_issue_after_merging(self):
        text = (Path(__file__).resolve().parents[1]
                / ".github/workflows/release.yml").read_text(encoding="utf-8")
        merge = text.index('gh pr merge "$NUMBER"')
        self.assertIn("closingIssuesReferences", text[merge:])
        self.assertIn('gh issue close "$issue"', text[merge:])
        self.assertIn("gh workflow run npx-branch.yml", text[merge:])

    def test_harness_manifests_are_shipped_in_goal_metrics_and_gated(self):
        import fast_path
        import goal_metrics
        for path in (release_due.PLUGIN, *release_due.PLUGIN_MIRRORS,
                     ".agents/plugins/marketplace.json",
                     ".claude-plugin/marketplace.json"):
            with self.subTest(path=path):
                self.assertTrue(goal_metrics.is_shipped(path))
                self.assertTrue(fast_path.is_gate_path(path))
                self.assertTrue(path.startswith(release_due.SHIPPED_PREFIXES))


class TestArguments(unittest.TestCase):
    def run_main(self, *argv):
        out = io.StringIO()
        plan = {"current": "0.1.0", "new": "0.2.0", "commits": 3}
        with (mock.patch.object(release_due, "plan", return_value=(plan, [])) as asked, mock.patch.object(release_due, "apply") as wrote,
              contextlib.redirect_stdout(out)):
            code = release_due.main(list(argv))
        return code, out.getvalue(), asked.called, wrote.called

    def test_only_apply_alone_writes(self):
        due = "due: 0.1.0 -> 0.2.0 (3 commit(s))\n"
        self.assertEqual(self.run_main(), (0, due, True, False))
        self.assertEqual(self.run_main("--apply"), (0, due, True, True))

    def test_help_and_a_wrong_argument_print_usage_and_do_nothing(self):
        usage = "release: usage: python3 tools/release_due.py [--apply]\n"
        for code, argv in ((0, ["-h"]), (0, ["--help"]), (2, ["--aply"]), (2, ["--apply", "--dry-run"]), (2, ["--apply", "--help"]), (2, ["x"])):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_main(*argv), (code, usage, False, False))


class TestApplyVersion(unittest.TestCase):
    def test_only_the_version_line_changes(self):
        text = '{\n  "name": "x",\n  "version": "0.29.0",\n  "a": "0.29.0"\n}\n'
        self.assertEqual(
            release_due.at_version(text, "0.30.0"),
            '{\n  "name": "x",\n  "version": "0.30.0",\n  "a": "0.29.0"\n}\n')

    def test_apply_bumps_all_present_plugin_manifests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in (".claude-plugin/plugin.json",
                        ".antigravity-plugin/plugin.json",
                        ".codex-plugin/plugin.json"):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('{\n  "name": "x",\n  "version": "0.29.0"\n}\n',
                                encoding="utf-8")
            release_due.apply({"current": "0.29.0", "new": "0.30.0"},
                              root=root)
            for rel in (".claude-plugin/plugin.json",
                        ".antigravity-plugin/plugin.json",
                        ".codex-plugin/plugin.json"):
                self.assertEqual(
                    json.loads((root / rel).read_text(encoding="utf-8"))["version"],
                    "0.30.0")


if __name__ == "__main__":
    unittest.main()
