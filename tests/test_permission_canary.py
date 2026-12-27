"""permission_canary: per-harness pass / fail / not verified, against fake harnesses.

No test runs a real harness binary: `which`, `run` and the OpenCode server
are injected, and each fake reads the temporary project the tool built.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import permission_canary as pc

FAKE_KEY = "not-a-real-key"


class Fakes:
    """One fake per harness binary; each attribute breaks one behaviour."""

    def __init__(self, installed=pc.HARNESSES):
        self.installed = installed
        self.calls = []
        self.claude_rc = 0
        self.claude_hook_fires = True
        self.codex_control_rc = 0
        self.codex_marker = "denied"
        self.opencode_loads = True
        self.opencode_effects = {}
        self.opencode_agents = ("build", "canary-reader")
        self.grok_drop = ()

    def which(self, name):
        return f"/fake/{name}" if name in self.installed else None

    def run(self, argv, cwd, env):
        self.calls.append((argv, Path(cwd), env))
        name = Path(argv[0]).name
        if argv[1:] == ["--version"]:
            return subprocess.CompletedProcess(argv, 0, f"{name} 9.9\n", "")
        return getattr(self, f"_{name}")(argv, Path(cwd), env)

    def _claude(self, argv, cwd, env):
        if self.claude_hook_fires and self.claude_rc == 0:
            settings = json.loads((cwd / ".claude" / "settings.json").read_text(encoding="utf-8"))
            command = settings["hooks"]["SessionStart"][0]["hooks"][0]["command"]
            self.assert_marker_command(command)
            (cwd / pc.HOOK_MARKER).write_text("", encoding="utf-8")
        return subprocess.CompletedProcess(argv, self.claude_rc, "", "boom")

    @staticmethod
    def assert_marker_command(command):
        if pc.HOOK_MARKER not in command:
            raise AssertionError(command)

    def _codex(self, argv, cwd, env):
        target = argv[-1]
        if target == pc.CONTROL:
            return subprocess.CompletedProcess(argv, self.codex_control_rc, pc.CONTROL_VALUE, "")
        if self.codex_marker == "read":
            return subprocess.CompletedProcess(argv, 0, pc.MARKER_VALUE, "")
        if self.codex_marker == "other-error":
            return subprocess.CompletedProcess(argv, 1, "", "sandbox exploded")
        return subprocess.CompletedProcess(argv, 1, "", "cat: x: Operation not permitted")

    def _grok(self, argv, cwd, env):
        root = str(cwd)
        data = {
            "projectTrusted": True,
            "permissions": {"sources": [f"{root}/.grok/config.toml (config)"], "loaded": 1, "skipped": []},
            "hooks": [{"event": "session_start", "target": f"touch {root}/{pc.HOOK_MARKER}"}],
            "agents": [{"name": "canary-reader", "source": {"type": "project"}}],
        }
        if "rule" in self.grok_drop:
            data["permissions"] = {"sources": [], "loaded": 0, "skipped": []}
        if "hook" in self.grok_drop:
            data["hooks"] = []
        if "agent" in self.grok_drop:
            data["agents"] = []
        return subprocess.CompletedProcess(argv, 0, json.dumps(data), "")

    @contextlib.contextmanager
    def serve(self, binary, cwd, env):
        self.calls.append(([binary, "serve"], Path(cwd), env))

        def api(path, body=None):
            if path.startswith("/api/agent"):
                agents = self.opencode_agents if self.opencode_loads else ()
                return {"data": [{"id": a} for a in agents]}
            if path == "/api/session":
                return {"data": {"id": "ses_1"}}
            key = (body.get("agent", "build"), body["action"], body["resources"][0])
            default = {
                ("build", "read", pc.MARKER): "deny",
                ("build", "shell", f"cat {pc.MARKER}"): "allow",
                ("canary-reader", "edit", pc.CONTROL): "deny",
                ("canary-reader", "shell", f"touch {pc.CONTROL}"): "deny",
            }.get(key, "allow")
            return {"data": {"effect": self.opencode_effects.get(key, default)}}

        yield api


def check(fakes, *argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = pc.main(["--json", *argv], which=fakes.which, run=fakes.run, serve=fakes.serve)
    report = json.loads(out.getvalue())
    statuses = {(h["harness"], r["check"]): r["status"] for h in report["harnesses"] for r in h["results"]}
    return rc, report, statuses


class NothingProvable(unittest.TestCase):
    def test_no_harness_installed_is_never_a_pass(self):
        rc, report, statuses = check(Fakes(installed=()))
        self.assertEqual(rc, 0)
        self.assertEqual(len(statuses), len(pc.HARNESSES) * len(pc.CHECKS))
        self.assertEqual(set(statuses.values()), {pc.UNVERIFIED})
        for entry in report["harnesses"]:
            self.assertEqual(entry["verdict"], pc.UNVERIFIED)
            self.assertIn("not installed", entry["results"][0]["detail"])

    def test_installed_harness_without_an_offline_check_is_not_verified(self):
        fakes = Fakes()
        _, _, statuses = check(fakes, "--harness", "agy", "--harness", "omp")
        self.assertEqual(set(statuses.values()), {pc.UNVERIFIED})
        self.assertEqual(len(statuses), 2 * len(pc.CHECKS))


class Claude(unittest.TestCase):
    def test_fired_hook_passes_and_the_rest_stays_unverified(self):
        rc, report, statuses = check(Fakes(), "--harness", "claude")
        self.assertEqual(rc, 0)
        self.assertEqual(statuses[("claude", "hook")], pc.PASS)
        self.assertEqual(statuses[("claude", "file-deny")], pc.UNVERIFIED)
        self.assertEqual(statuses[("claude", "readonly-subagent")], pc.UNVERIFIED)
        self.assertEqual(report["harnesses"][0]["verdict"], pc.UNVERIFIED)

    def test_silent_hook_fails_and_names_the_config(self):
        fakes = Fakes()
        fakes.claude_hook_fires = False
        rc, report, statuses = check(fakes, "--harness", "claude")
        self.assertEqual(rc, 1)
        self.assertEqual(statuses[("claude", "hook")], pc.FAIL)
        self.assertEqual(report["harnesses"][0]["verdict"], pc.FAIL)
        hook = [r for r in report["harnesses"][0]["results"] if r["check"] == "hook"][0]
        self.assertIn(".claude/settings.json", hook["detail"])

    def test_failed_command_is_not_verified(self):
        fakes = Fakes()
        fakes.claude_rc = 2
        rc, _, statuses = check(fakes, "--harness", "claude")
        self.assertEqual(rc, 0)
        self.assertEqual(statuses[("claude", "hook")], pc.UNVERIFIED)


class Codex(unittest.TestCase):
    def status(self, **changes):
        fakes = Fakes()
        for key, value in changes.items():
            setattr(fakes, key, value)
        rc, _, statuses = check(fakes, "--harness", "codex")
        return rc, statuses

    def test_refused_read_passes_only_the_file_deny(self):
        rc, statuses = self.status()
        self.assertEqual(rc, 0)
        self.assertEqual(statuses[("codex", "file-deny")], pc.PASS)
        self.assertEqual(statuses[("codex", "readonly-subagent")], pc.UNVERIFIED)
        self.assertEqual(statuses[("codex", "hook")], pc.UNVERIFIED)

    def test_readable_marker_fails(self):
        rc, statuses = self.status(codex_marker="read")
        self.assertEqual(rc, 1)
        self.assertEqual(statuses[("codex", "file-deny")], pc.FAIL)

    def test_broken_control_is_not_verified(self):
        _, statuses = self.status(codex_control_rc=1)
        self.assertEqual(statuses[("codex", "file-deny")], pc.UNVERIFIED)

    def test_unrelated_error_is_not_verified(self):
        _, statuses = self.status(codex_marker="other-error")
        self.assertEqual(statuses[("codex", "file-deny")], pc.UNVERIFIED)


class OpenCode(unittest.TestCase):
    def report(self, fakes):
        with mock.patch.object(pc.time, "sleep"):
            return check(fakes, "--harness", "opencode")

    def test_engine_denials_pass_and_the_shell_gap_is_named(self):
        rc, report, statuses = self.report(Fakes())
        self.assertEqual(rc, 0)
        self.assertEqual(statuses[("opencode", "file-deny")], pc.PASS)
        self.assertEqual(statuses[("opencode", "readonly-subagent")], pc.PASS)
        self.assertEqual(statuses[("opencode", "hook")], pc.UNVERIFIED)
        self.assertTrue(any("shell" in n for n in report["harnesses"][0]["notes"]))

    def test_allowed_marker_fails(self):
        fakes = Fakes()
        fakes.opencode_effects = {("build", "read", pc.MARKER): "allow"}
        rc, _, statuses = self.report(fakes)
        self.assertEqual(rc, 1)
        self.assertEqual(statuses[("opencode", "file-deny")], pc.FAIL)

    def test_writable_subagent_fails(self):
        fakes = Fakes()
        fakes.opencode_effects = {("canary-reader", "shell", f"touch {pc.CONTROL}"): "ask"}
        _, _, statuses = self.report(fakes)
        self.assertEqual(statuses[("opencode", "readonly-subagent")], pc.FAIL)

    def test_missing_subagent_fails(self):
        fakes = Fakes()
        fakes.opencode_agents = ("build",)
        _, _, statuses = self.report(fakes)
        self.assertEqual(statuses[("opencode", "readonly-subagent")], pc.FAIL)

    def test_denied_control_is_not_verified(self):
        fakes = Fakes()
        fakes.opencode_effects = {("build", "read", pc.CONTROL): "deny"}
        _, _, statuses = self.report(fakes)
        self.assertEqual(statuses[("opencode", "file-deny")], pc.UNVERIFIED)

    def test_agents_that_never_load_are_not_verified(self):
        fakes = Fakes()
        fakes.opencode_loads = False
        rc, _, statuses = self.report(fakes)
        self.assertEqual(rc, 0)
        self.assertEqual(set(statuses.values()), {pc.UNVERIFIED})


class Grok(unittest.TestCase):
    def test_loaded_config_is_still_not_verified(self):
        rc, _, statuses = check(Fakes(), "--harness", "grok")
        self.assertEqual(rc, 0)
        self.assertEqual(set(statuses.values()), {pc.UNVERIFIED})

    def test_each_dropped_item_fails(self):
        for drop, name in (("rule", "file-deny"), ("agent", "readonly-subagent"), ("hook", "hook")):
            with self.subTest(drop=drop):
                fakes = Fakes()
                fakes.grok_drop = (drop,)
                rc, _, statuses = check(fakes, "--harness", "grok")
                self.assertEqual(rc, 1)
                self.assertEqual(statuses[("grok", name)], pc.FAIL)


class Isolation(unittest.TestCase):
    def test_children_get_no_inherited_secrets_and_a_temporary_home(self):
        fakes = Fakes()
        leaked = {"ANTHROPIC_API_KEY": FAKE_KEY, "OPENAI_API_KEY": FAKE_KEY, "XAI_API_KEY": FAKE_KEY}
        with mock.patch.dict(os.environ, leaked):
            check(fakes)
        self.assertTrue(fakes.calls)
        real_home = os.environ.get("HOME")
        for argv, cwd, env in fakes.calls:
            self.assertNotIn(FAKE_KEY, env.values())
            self.assertNotEqual(env["HOME"], real_home)
            for key in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "GROK_HOME", "XDG_CONFIG_HOME"):
                self.assertTrue(env[key].startswith(env["HOME"]), key)

    def test_no_model_prompt_and_no_bypass_flag(self):
        fakes = Fakes()
        check(fakes)
        flags = [a for argv, _, _ in fakes.calls for a in argv[1:]]
        for banned in ("-p", "--print", "exec", "run", "--auto"):
            self.assertNotIn(banned, flags)
        self.assertFalse([f for f in flags if "bypass" in f or "skip" in f or "dangerous" in f])

    def test_temporary_tree_is_removed_unless_kept(self):
        fakes = Fakes()
        _, report, _ = check(fakes)
        self.assertNotIn("kept", report)
        self.assertFalse(any(cwd.exists() for _, cwd, _ in fakes.calls))

        _, report, _ = check(Fakes(), "--keep")
        kept = Path(report["kept"])
        self.addCleanup(pc.shutil.rmtree, kept, True)
        for harness in ("claude", "codex", "opencode", "grok"):
            project = kept / harness / "project"
            self.assertEqual((project / pc.MARKER).read_text(encoding="utf-8").strip(), pc.MARKER_VALUE)


class Commands(unittest.TestCase):
    def main(self, *argv):
        out = io.StringIO()
        fakes = Fakes(installed=())
        with contextlib.redirect_stdout(out):
            rc = pc.main(list(argv), which=fakes.which, run=fakes.run, serve=fakes.serve)
        return rc, out.getvalue()

    def test_text_report_counts_every_status(self):
        rc, out = self.main()
        self.assertEqual(rc, 0)
        total = len(pc.HARNESSES) * len(pc.CHECKS)
        self.assertIn(f"permission-canary: 0 pass, 0 fail, {total} not verified", out)

    def test_bad_usage_exits_two(self):
        for argv in (("--harness", "nope"), ("--harness",), ("--wat",)):
            with self.subTest(argv=argv):
                rc, out = self.main(*argv)
                self.assertEqual(rc, 2)
                self.assertIn("usage", out)

    def test_help_exits_zero(self):
        self.assertEqual(self.main("--help")[0], 0)


if __name__ == "__main__":
    unittest.main()
