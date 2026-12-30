"""Unit tests for tools/doctor.py."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import cli_contract  # noqa: E402
import doctor  # noqa: E402
import locked  # noqa: E402
import protocol  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_plugin(root, version="0.40.0"):
    write(root / "docs/pipeline-protocol.md", "# Protocol\n")
    write(root / ".claude-plugin/plugin.json", json.dumps({"name": "idea-to-prod", "version": version}))
    for slug in protocol.ALL_SKILLS:
        write(
            root / "skills" / slug / "SKILL.md",
            f"---\nname: {slug}\ndescription: Desc for {slug}.\n---\n",
        )


def make_npx_runtime(parent_dir, version="0.40.0"):
    rt = parent_dir / "idea-to-prod-runtime"
    write(rt / "docs/pipeline-protocol.md", "# Protocol\n")
    write(rt / ".claude-plugin/plugin.json", json.dumps({"name": "idea-to-prod", "version": version}))
    for slug in protocol.ALL_SKILLS:
        write(
            parent_dir / slug / "SKILL.md",
            f"---\nname: {slug}\ndescription: Desc for {slug}.\n---\n",
        )
    return rt


class TestDoctor(cli_contract.ReportContract,
                 cli_contract.CliContract,
                 unittest.TestCase):
    summary_line = "doctor: 0 problem(s) — tier 0 ok"
    usage_fragment = "doctor: usage:"
    bad_argv = ("--bogus",)

    def clean_cli(self):
        self._clean_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._clean_tmp.cleanup)
        return cli_contract.capture(doctor.main, [self._clean_tmp.name, "--plugin-root", str(ROOT)])

    def run_cli(self, argv):
        return cli_contract.capture(doctor.main, argv)

    def test_greenfield_repo_against_real_plugin_is_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = cli_contract.capture(doctor.main, [tmp, "--plugin-root", str(ROOT)])
            self.assertEqual(code, 0, out)
            self.assertIn("plugin: idea-to-prod ", out)
            self.assertEqual(out.splitlines()[-1], "doctor: 0 problem(s) — tier 0 ok")

    def test_a_folder_that_cannot_be_opened_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "docs/fixes/bug/defect.md",
                  "---\nstage: capture\nrun: maintenance:bug\ndate: 2026-12-20\nre-entry: implement\n---\n")
            for rel in ("docs", "docs/fixes", "docs/fixes/bug"):
                for silent, lock in locked.both(root / rel):
                    with self.subTest(rel, silent=silent), lock:
                        code, out = cli_contract.capture(doctor.main, [str(root), "--plugin-root", str(ROOT)])
                        self.assertEqual(code, 1, out)
                        self.assertIn(f"\nDOCTOR [tier 0]: cannot open {rel}: [Errno 13] Permission denied:"
                                      f" '{root / rel}' — make the folder readable\n", out)
                        self.assertIn("orient: no active runs that can be read\n", out)
                        self.assertTrue(out.endswith("doctor: 1 problem(s) — tier 0 1 problem(s)\n"), out)

    def test_docs_that_open_but_do_not_list_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "docs/fixes/bug/defect.md", "x\n")
            write(root / "docs/spec/web/Bad_Name.md", "x\n")
            write(root / "docs/backlog.md", "- no origin\n")
            _, whole = cli_contract.capture(doctor.main, [str(root), "--plugin-root", str(ROOT)])
            with locked.listing(root / "docs"):
                self.assertEqual(cli_contract.capture(doctor.main, [str(root), "--plugin-root", str(ROOT)])[1], whole)
            for part in ("orient: docs/fixes/bug -> ", "Bad_Name", "backlog"):
                self.assertIn(part, whole)

    def test_an_open_item_that_was_not_counted_is_named(self):
        head = "---\nstage: capture\nrun: maintenance:bug\ndate: 2026-12-20\nre-entry: implement\n---\n"
        note = "orient: docs/fixes/bug/defect.md:9: an open checkbox not read as a work item"
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/fixes/zed/defect.md", head.replace(":bug", ":zed") + "\n- [ ] One\n")
            for box, stage in (("x", "verify"), (" ", "implement")):
                with self.subTest(stage):
                    write(Path(tmp) / "docs/fixes/bug/defect.md", f"{head}\n- [{box}] One\n1. [ ] Two\n")
                    code, out = cli_contract.capture(doctor.main, [tmp, "--plugin-root", str(ROOT)])
                    self.assertEqual(code, 0, out)
                    (self.assertIn if box == "x" else self.assertNotIn)(
                        f"orient: docs/fixes/bug -> {stage}\n{note}", out)

    def test_a_repo_whose_folders_all_open_has_no_active_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "docs").mkdir()
            _, out = cli_contract.capture(doctor.main, [tmp, "--plugin-root", str(ROOT)])
            self.assertIn("orient: no active runs -> idea\n", out)

    def test_flags_bad_artifact_and_bad_backlog_and_skips_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "docs" / "features" / "bad" / "prd.md",
                  "---\nstage: prd\nrun: feature:bad\ndate: 2026-12-20\n---\n")
            write(root / "docs" / "features" / "done" / "retro.md",
                  "---\nstage: operate\nrun: feature:done\ndate: 2026-12-20\nusers-observed: 0\nsignal-source: day-0\n---\n")
            write(root / "docs" / "backlog.md", "- broken line without origin\n")
            code, out = cli_contract.capture(doctor.main, [str(root), "--plugin-root", str(ROOT)])
            self.assertEqual(code, 1, out)
            self.assertIn("has no ux: field", out)
            self.assertIn("backlog: line 1", out)
            self.assertIn("skipped 1 complete run(s)", out)
            self.assertIn("doctor: 2 problem(s) — tier 0 2 problem(s)", out)

    def prds(self, *rows):
        """Doctor's problem lines for a repo of feature runs, one prd.md
        each: (slug, run, date, id)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for slug, run, date, typed_id in rows:
                write(root / "docs" / "features" / slug / "prd.md",
                      f"---\nid: {typed_id}\nstage: prd\nrun: {run}\n"
                      f"date: {date}\nux: required\n---\n")
            write(root / "docs" / "features" / "done" / "prd.md",
                  "---\nid: PRD-0009\nstage: prd\nrun: feature:done\n"
                  "date: 2026-12-01\nux: required\n---\n")
            write(root / "docs" / "features" / "done" / "retro.md",
                  "---\nstage: operate\nrun: feature:done\n"
                  "date: 2026-12-20\nusers-observed: 0\n"
                  "signal-source: day-0\n---\n")
            _code, out = cli_contract.capture(
                doctor.main, [str(root), "--plugin-root", str(ROOT)])
        return [line for line in out.splitlines()
                if line.startswith("DOCTOR")]

    def test_two_prds_with_one_id_are_a_problem(self):
        self.assertEqual(self.prds(
            ("login", "feature:login", "2026-12-01", "PRD-0001"),
            ("pay", "feature:pay", "2026-12-02", "PRD-0001"),
            ("late", "feature:late", "2026-12-02", "PRD-0009"),
            ("own", "feature:own", "2026-12-02", "PRD-0002")), [
            "DOCTOR [tier 0]: PRD-0009 is the id of docs/features/done/prd.md"
            " and docs/features/late/prd.md — give the newer one an unused id",
            "DOCTOR [tier 0]: PRD-0001 is the id of docs/features/login/prd.md"
            " and docs/features/pay/prd.md — give the newer one an unused id"])

    def test_prds_without_an_id_do_not_collide(self):
        for typed_id in ("", "TBD", "PRD-####"):
            with self.subTest(typed_id=typed_id):
                self.assertEqual(self.prds(
                    ("a", "feature:a", "2026-12-01", typed_id),
                    ("b", "feature:b", "2026-12-01", typed_id)), [])

    def test_a_symlinked_run_is_read_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            features = Path(tmp) / "docs" / "features"
            write(features / "real" / "prd.md",
                  "---\nid: PRD-0001\nstage: prd\nrun: feature:real\n"
                  "date: 2026-12-01\nux: required\n---\n")
            (features / "alias").symlink_to("real")
            code, out = cli_contract.capture(
                doctor.main, [tmp, "--plugin-root", str(ROOT)])
        self.assertEqual(code, 0, out)

    def test_a_run_naming_another_directory_is_a_problem(self):
        self.assertEqual(self.prds(
            ("pay", "feature:login", "2026-12-01", "PRD-0001")), [
            "DOCTOR [tier 0]: docs/features/pay/prd.md has run:"
            " 'feature:login', expected 'feature:pay' — fix frontmatter"])

    def test_a_directory_name_no_run_can_spell_is_not_compared(self):
        self.assertEqual(self.prds(
            ("My_Run", "feature:my-run", "2026-12-01", "PRD-0001")), [])

    def test_a_date_that_is_not_a_day_is_a_problem(self):
        for date in ("yesterday", "2026-02-31", "12/01/2026"):
            with self.subTest(date=date):
                self.assertEqual(self.prds(
                    ("a", "feature:a", date, "PRD-0001")), [
                    "DOCTOR [tier 0]: docs/features/a/prd.md has date:"
                    f" {date!r} — write a real day as YYYY-MM-DD"])

    def test_npx_runtime_works_under_any_parent_directory_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            custom_parent = base / "custom-agent-dir"
            rt = make_npx_runtime(custom_parent)
            repo = base / "repo"
            repo.mkdir()

            code, out = cli_contract.capture(doctor.main, [str(repo), "--plugin-root", str(rt)])
            self.assertEqual(code, 0, out)
            self.assertEqual(out.splitlines()[-1], "doctor: 0 problem(s) — tier 0 ok")

            # Remove one sibling skill -> must fail naming missing sibling
            (custom_parent / "lean" / "SKILL.md").unlink()
            code2, out2 = cli_contract.capture(doctor.main, [str(repo), "--plugin-root", str(rt)])
            self.assertEqual(code2, 1, out2)
            self.assertIn("lean", out2)
            self.assertIn("missing", out2)

    def test_multi_harness_manifest_lockstep_and_traps(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            plugin = base / "plugin"
            repo = base / "repo"
            repo.mkdir()
            make_plugin(plugin, version="0.40.0")

            # Mismatched version on codex, forbidden experimental on agy
            write(
                plugin / ".antigravity-plugin/plugin.json",
                json.dumps({"name": "idea-to-prod", "version": "0.39.0", "experimental": {}}),
            )
            write(
                plugin / ".codex-plugin/plugin.json",
                json.dumps({"name": "idea-to-prod", "version": "0.38.0"}),
            )
            write(plugin / "package.json", json.dumps({"pi": {"skills": ["./missing-skills"]}}))

            code, out = cli_contract.capture(doctor.main, [str(repo), "--plugin-root", str(plugin)])
            self.assertEqual(code, 1, out)
            self.assertIn(".antigravity-plugin/plugin.json", out)
            self.assertIn("0.39.0", out)
            self.assertIn("experimental", out)
            self.assertIn(".codex-plugin/plugin.json", out)
            self.assertIn("0.38.0", out)
            self.assertIn("pi.skills", out)
            self.assertIn("./missing-skills", out)

        # Malformed JSON on sibling manifests
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            plugin = base / "plugin"
            repo = base / "repo"
            repo.mkdir()
            make_plugin(plugin, version="0.40.0")
            write(plugin / ".antigravity-plugin/plugin.json", "{bad json")
            write(plugin / ".codex-plugin/plugin.json", "{bad json")

            code, out = cli_contract.capture(doctor.main, [str(repo), "--plugin-root", str(plugin)])
            self.assertEqual(code, 1, out)
            self.assertIn("cannot parse", out)
            self.assertIn(".antigravity-plugin/plugin.json", out)
            self.assertIn(".codex-plugin/plugin.json", out)

    def test_validates_opt_in_docs_spec_via_spec_lint(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            write(repo / "docs/spec/app/demo.md", "# Demo\n\n## Requirements\n\n- REQ-001: unlinked\n")
            code, out = cli_contract.capture(doctor.main, [str(repo), "--plugin-root", str(ROOT)])
            self.assertEqual(code, 1, out)
            self.assertIn("DOCTOR [tier 0]: spec-lint:", out)

            write(repo / "tests/test_demo.py", "")
            write(
                repo / "docs/spec/app/demo.md",
                "# Demo\n\n## Current shipped behavior\n\nWorks.\n\n"
                "## Invariants\n\nSafe.\n\n"
                "## Requirements\n\n- REQ-001: covered by `tests/test_demo.py`.\n",
            )
            code2, out2 = cli_contract.capture(doctor.main, [str(repo), "--plugin-root", str(ROOT)])
            self.assertEqual(code2, 0, out2)

    def test_artifact_conditionals_all_runs_and_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            write(
                repo / "docs/features/ux-gap/prd.md",
                "---\nstage: prd\nrun: feature:ux-gap\ndate: 2026-12-20\nux: not-applicable\n---\n",
            )
            write(
                repo / "docs/fixes/bad-fix/defect.md",
                "---\nstage: capture\nrun: maintenance:bad-fix\ndate: 2026-12-20\nre-entry: bogus\n---\n",
            )
            write(
                repo / "docs/features/done/retro.md",
                "---\nstage: operate\nrun: feature:done\nusers-observed: 0\nsignal-source: day-0\n---\n",
            )

            # Default mode skips complete retro.md, returns JSON
            code, out = cli_contract.capture(doctor.main, [str(repo), "--plugin-root", str(ROOT), "--json"])
            self.assertEqual(code, 1, out)
            payload = json.loads(out)
            self.assertIn("version", payload)
            self.assertIn("info", payload)
            joined = "\n".join(payload["problems"])
            self.assertIn("ux-reason:", joined)
            self.assertIn("re-entry:", joined)
            self.assertNotIn("done/retro.md", joined)

            # --all-runs catches missing date: in completed retro.md
            code2, out2 = cli_contract.capture(
                doctor.main, [str(repo), "--plugin-root", str(ROOT), "--all-runs", "--json"]
            )
            self.assertEqual(code2, 1, out2)
            self.assertIn("done/retro.md", "\n".join(json.loads(out2)["problems"]))

    def test_clean_json_output_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = cli_contract.capture(doctor.main, [tmp, "--plugin-root", str(ROOT), "--json"])
            self.assertEqual(code, 0, out)
            payload = json.loads(out)
            self.assertEqual(payload["problems"], [])
            self.assertTrue(payload["version"])

    def test_worktree_absolute_hooks_path_flagged_and_relative_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            main_wt = base / "main"
            linked_wt = base / "linked"
            main_wt.mkdir()
            linked_wt.mkdir()
            outside = base / "other-hooks"

            def fake_git(args):
                if "worktree" in args and "list" in args:
                    self.assertIn("-z", args, "doctor must pass -z to match reap_worktrees.parse_worktrees")
                    out = f"worktree {main_wt}\0HEAD aaa\0\0worktree {linked_wt}\0HEAD bbb\0\0"
                    return subprocess.CompletedProcess(args, 0, out, "")
                if "config" in args and "core.hooksPath" in args:
                    return subprocess.CompletedProcess(args, 0, str(outside) + "\n", "")
                return subprocess.CompletedProcess(args, 0, "", "")

            _ver, _info, probs = doctor.run_check(main_wt, plugin_root=ROOT, git=fake_git)
            self.assertTrue(any("absolute core.hooksPath" in p for p in probs), probs)

            def fake_git_rel(args):
                if "worktree" in args and "list" in args:
                    self.assertIn("-z", args)
                    out = f"worktree {main_wt}\0HEAD aaa\0\0worktree {linked_wt}\0HEAD bbb\0\0"
                    return subprocess.CompletedProcess(args, 0, out, "")
                if "config" in args and "core.hooksPath" in args:
                    return subprocess.CompletedProcess(args, 0, ".husky/_\n", "")
                return subprocess.CompletedProcess(args, 0, "", "")

            _ver2, _info2, probs2 = doctor.run_check(main_wt, plugin_root=ROOT, git=fake_git_rel)
            self.assertEqual(probs2, [])

    def test_usage_and_missing_root(self):
        for bad in (["--bogus"], ["--plugin-root"], ["--plugin-root", ".", "--plugin-root", "."]):
            with self.subTest(bad=bad):
                code, out = cli_contract.capture(doctor.main, bad)
                self.assertEqual(code, 2, out)
                self.assertIn("doctor: usage:", out)
        code, out = cli_contract.capture(doctor.main, ["/nonexistent/doctor-root"])
        self.assertEqual(code, 1)
        self.assertIn("DOCTOR [tier 0]:", out)


if __name__ == "__main__":
    unittest.main()
