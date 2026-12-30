"""permission_canary: per-harness pass / fail / not verified, against fake harnesses.

No test runs a real harness binary: `which`, `run` and the OpenCode server
are injected, and each fake reads the temporary project the tool built.
"""
import contextlib
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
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
        self.opencode_rule = True
        self.opencode_builtin_polls = 0
        self.grok_drop = ()
        self.grok_rc = 0
        self.run_error = None
        self.serve_error = None

    def which(self, name):
        return f"/fake/{name}" if name in self.installed else None

    def run(self, argv, cwd, env):
        self.calls.append((argv, Path(cwd), env))
        name = Path(argv[0]).name
        if self.run_error:
            raise self.run_error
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
        return subprocess.CompletedProcess(argv, self.grok_rc, json.dumps(data), "")

    @contextlib.contextmanager
    def serve(self, binary, cwd, env):
        self.calls.append(([binary, "serve"], Path(cwd), env))
        if self.serve_error:
            raise self.serve_error

        polls = []

        def api(path, body=None):
            if path.startswith("/api/agent"):
                polls.append(path)
                loaded = self.opencode_loads and len(polls) > self.opencode_builtin_polls
                agents = self.opencode_agents if loaded else ("build",)
                rule = [{"action": "read", "resource": pc.MARKER, "effect": "deny"}]
                return {"data": [{"id": a, "permissions": rule if loaded and self.opencode_rule else []}
                                 for a in agents]}
            if path == "/api/session":
                return {"data": {"id": "ses_1"}}
            key = (body.get("agent", "build"), body["action"], body["resources"][0])
            if len(polls) <= self.opencode_builtin_polls:
                return {"data": {"effect": "allow"}}
            default = {
                ("build", "read", pc.MARKER): "deny",
                ("build", "shell", f"cat {pc.MARKER}"): "allow",
                ("canary-reader", "read", pc.CONTROL): "allow",
                ("canary-reader", "edit", pc.CONTROL): "deny",
                ("canary-reader", "shell", f"touch {pc.CONTROL}"): "deny",
                ("canary-reader", "opencode_api", "POST /api/session"): "deny",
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

    def test_subagent_that_may_call_the_opencode_api_fails(self):
        fakes = Fakes()
        fakes.opencode_effects = {("canary-reader", "opencode_api", "POST /api/session"): "allow"}
        _, report, statuses = self.report(fakes)
        self.assertEqual(statuses[("opencode", "readonly-subagent")], pc.FAIL)
        results = {r["check"]: r["detail"] for r in report["harnesses"][0]["results"]}
        self.assertIn("does not deny: opencode_api=allow", results["readonly-subagent"])

    def test_the_subagent_file_denies_the_opencode_api(self):
        text = pc._opencode_files(Path("p"))[".opencode/agents/canary-reader.md"]
        self.assertIn('  - action: opencode_api\n    resource: "*"\n    effect: deny\n', text)

    def test_the_gaps_since_code_mode_are_named(self):
        _, report, _ = self.report(Fakes())
        notes = "\n".join(report["harnesses"][0]["notes"])
        self.assertIn("a shell deny does not cover opencode:// requests", notes)
        self.assertIn("not checked: an agent that denies execute may have no way to fetch a URL", notes)

    def test_missing_subagent_fails(self):
        fakes = Fakes()
        fakes.opencode_agents = ("build",)
        _, _, statuses = self.report(fakes)
        self.assertEqual(statuses[("opencode", "readonly-subagent")], pc.FAIL)

    def test_subagent_that_cannot_even_read_is_not_verified(self):
        fakes = Fakes()
        fakes.opencode_effects = {("canary-reader", "read", pc.CONTROL): "deny"}
        _, _, statuses = self.report(fakes)
        self.assertEqual(statuses[("opencode", "readonly-subagent")], pc.UNVERIFIED)

    def test_subagent_pass_says_no_tool_call_was_made(self):
        _, report, _ = self.report(Fakes())
        results = {r["check"]: r["detail"] for r in report["harnesses"][0]["results"]}
        self.assertIn("no tool call was made", results["readonly-subagent"])

    def test_denied_control_is_not_verified(self):
        fakes = Fakes()
        fakes.opencode_effects = {("build", "read", pc.CONTROL): "deny"}
        _, _, statuses = self.report(fakes)
        self.assertEqual(statuses[("opencode", "file-deny")], pc.UNVERIFIED)

    def test_builtin_agents_listed_before_the_project_loads_are_waited_out(self):
        fakes = Fakes()
        fakes.opencode_builtin_polls = 5
        rc, _, statuses = self.report(fakes)
        self.assertEqual(rc, 0)
        self.assertEqual(statuses[("opencode", "file-deny")], pc.PASS)
        self.assertEqual(statuses[("opencode", "readonly-subagent")], pc.PASS)

    def test_rule_that_never_loads_fails_when_the_agent_did(self):
        fakes = Fakes()
        fakes.opencode_rule = False
        fakes.opencode_effects = {("build", "read", pc.MARKER): "allow"}
        _, _, statuses = self.report(fakes)
        self.assertEqual(statuses[("opencode", "file-deny")], pc.FAIL)

    def test_agents_that_never_load_are_not_verified(self):
        fakes = Fakes()
        fakes.opencode_loads = False
        rc, report, statuses = self.report(fakes)
        self.assertIn("ignored it altogether", report["harnesses"][0]["results"][0]["detail"])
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


class CouldNotRun(unittest.TestCase):
    def assert_unverified(self, fakes, harness):
        rc, _, statuses = check(fakes, "--harness", harness)
        self.assertEqual(rc, 0)
        self.assertEqual(set(statuses.values()), {pc.UNVERIFIED})

    def test_run_that_raises_or_times_out(self):
        for error in (OSError("exec format error"), subprocess.TimeoutExpired("x", 1)):
            for harness in ("claude", "codex", "grok"):
                with self.subTest(harness=harness, error=type(error).__name__):
                    fakes = Fakes()
                    fakes.run_error = error
                    self.assert_unverified(fakes, harness)

    def test_server_that_raises_or_times_out(self):
        for error in (OSError("refused"), subprocess.TimeoutExpired("x", 1),
                      pc.http.client.IncompleteRead(b"")):
            with self.subTest(error=type(error).__name__):
                fakes = Fakes()
                fakes.serve_error = error
                self.assert_unverified(fakes, "opencode")

    def test_grok_inspect_exiting_non_zero(self):
        fakes = Fakes()
        fakes.grok_rc = 3
        self.assert_unverified(fakes, "grok")


class Children(unittest.TestCase):
    """Real processes, with stand-in scripts for the harness binaries."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name).resolve()
        self.pidfile = self.dir / "pid"
        # A shell starts a background job with SIGINT ignored, nohup with SIGHUP.
        for signum, handler in ((signal.SIGINT, signal.default_int_handler), (signal.SIGHUP, signal.SIG_DFL), (signal.SIGTERM, signal.SIG_DFL)):
            self.addCleanup(signal.signal, signum, signal.signal(signum, handler))

    def script(self, name, body):
        path = self.dir / name
        path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        path.chmod(0o755)
        return str(path)

    def wait_for(self, condition):
        deadline = time.monotonic() + 60
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timed out waiting")
            time.sleep(0.05)

    def alive(self, pid):
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                               encoding="utf-8").stdout.strip()
        return bool(state) and not state.startswith("Z")

    def read_pid(self):
        self.wait_for(lambda: self.pidfile.exists() and self.pidfile.read_text(encoding="utf-8"))
        return int(self.pidfile.read_text(encoding="utf-8"))

    def test_a_signal_stops_the_server_and_removes_the_tree(self):
        self.script("opencode", f"""import os, sys, time
if sys.argv[1] == "serve":
    open({str(self.pidfile)!r}, "w").write(str(os.getpid()))
    time.sleep(60)
""")
        tree = self.dir / "tree"
        tree.mkdir()
        env = {**os.environ, "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(tree)}
        tool = str(Path(pc.__file__))
        for signum in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=signum.name):
                self.pidfile.unlink(missing_ok=True)
                canary = subprocess.Popen([sys.executable, tool, "--harness", "opencode"], env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.addCleanup(canary.kill)
                server = self.read_pid()
                canary.send_signal(signum)
                self.assertEqual(canary.wait(timeout=60), 128 + signum)
                self.wait_for(lambda: not self.alive(server))
                self.assertEqual(list(tree.iterdir()), [])

    def test_a_signal_that_was_ignored_from_the_start_stays_ignored(self):
        """`nohup` ignores SIGHUP, so that the tool outlives its terminal."""
        go = self.dir / "go"
        self.script("opencode", f"""import os, sys, time
if sys.argv[1] == "serve":
    open({str(self.pidfile)!r}, "w").write(str(os.getpid()))
    while not os.path.exists({str(go)!r}):
        time.sleep(0.02)
""")
        env = {**os.environ, "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}"}
        signal.signal(signal.SIGHUP, signal.SIG_IGN)  # setUp puts it back
        canary = subprocess.Popen([sys.executable, str(Path(pc.__file__)), "--harness", "opencode"], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        self.addCleanup(canary.communicate)
        self.addCleanup(canary.kill)
        self.read_pid()
        canary.send_signal(signal.SIGHUP)
        time.sleep(0.2)
        go.touch()
        out, err = canary.communicate(timeout=60)
        self.assertEqual(canary.returncode, 0, err)
        self.assertIn("did not report a loopback address", out)  # the whole report

    def test_a_signal_while_a_child_starts_does_not_leave_it_running(self):
        """Popen may not have returned when the child already runs."""
        sleeper = self.script("sleeper", "import time\ntime.sleep(60)\n")
        env = {**os.environ, "HOME": str(self.dir)}
        started = []

        class Interrupted(subprocess.Popen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                started.append(self)
                os.kill(os.getpid(), signum)

        def serve():
            with pc._opencode_server(sleeper, self.dir, env):
                self.fail("the server gave no address")

        signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
        for signum in signals:
            for start in (lambda: pc._run([sleeper], self.dir, env), serve):
                with self.subTest(signal=signum.name, start=start):
                    before = [signal.getsignal(s) for s in signals]
                    with mock.patch.object(pc.subprocess, "Popen", Interrupted), \
                            self.assertRaises((pc._Signalled, KeyboardInterrupt)) as raised, pc._signals_raise():
                        start()
                    child = started.pop()
                    self.addCleanup(child.wait)
                    self.addCleanup(child.kill)
                    self.assertEqual(getattr(raised.exception, "signum", signal.SIGINT), signum)
                    self.assertEqual(child.returncode, -signal.SIGKILL)
                    self.assertEqual([signal.getsignal(s) for s in signals], before)

    def test_a_signal_while_a_child_fails_to_start_is_not_lost(self):
        broken = self.script("broken", "")
        Path(broken).write_text("#!/no/such/interpreter\n", encoding="utf-8")
        popen = subprocess.Popen
        signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)

        def interrupted(*args, **kwargs):
            os.kill(os.getpid(), signum)
            return popen(*args, **kwargs)

        for signum in signals:
            with self.subTest(signal=signum.name):
                before = [signal.getsignal(s) for s in signals]
                with mock.patch.object(pc.subprocess, "Popen", interrupted), \
                        self.assertRaises((pc._Signalled, KeyboardInterrupt)), pc._signals_raise():
                    pc._run([broken], self.dir, dict(os.environ))
                self.assertEqual([signal.getsignal(s) for s in signals], before)
        with self.assertRaises(OSError):
            pc._run([broken], self.dir, dict(os.environ))

    def test_a_timeout_kills_the_whole_process_group(self):
        parent = self.script("slow", f"""import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open({str(self.pidfile)!r}, "w").write(str(child.pid))
time.sleep(60)
""")
        communicate = subprocess.Popen.communicate

        def time_out_once_the_grandchild_exists(child, input=None, timeout=None):
            self.read_pid()
            return communicate(child, input, 0.1)

        with mock.patch.object(subprocess.Popen, "communicate", time_out_once_the_grandchild_exists), \
                self.assertRaises(subprocess.TimeoutExpired):
            pc._run([parent], self.dir, dict(os.environ))
        grandchild = self.read_pid()
        self.wait_for(lambda: not self.alive(grandchild))


class Cleanup(unittest.TestCase):
    def test_a_tree_that_cannot_be_removed_is_reported(self):
        fakes = Fakes(installed=())
        err = io.StringIO()
        with mock.patch.object(pc.shutil, "rmtree") as rmtree, contextlib.redirect_stderr(err):
            check(fakes)
        root = rmtree.call_args.args[0]
        self.addCleanup(pc.shutil.rmtree, root, True)
        self.assertIn(f"could not remove {root}", err.getvalue())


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
            for key in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "GROK_HOME", "XDG_CONFIG_HOME", "TMPDIR"):
                self.assertTrue(env[key].startswith(env["HOME"]), key)

    def test_hook_command_survives_a_quote_in_the_path(self):
        project = Path("/tmp/it's here")
        hooks = json.loads(pc._hook_json(project))["hooks"]
        command = hooks["SessionStart"][0]["hooks"][0]["command"]
        self.assertEqual(shlex.split(command), ["touch", str(project / pc.HOOK_MARKER)])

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
