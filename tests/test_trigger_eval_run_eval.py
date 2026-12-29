"""run_eval fan-out seam, claude harness: the shared contract lives in
harness_contract.RunEvalContract; this twin supplies the fake `claude`
executable and the claude-only seam tests (invocation flags,
registry-vocabulary consistency). Crashed-run accounting is harness-
independent and lives in the contract.

The fake lists the isolated project's .claude/commands/ dir (run_single_query
sets it as cwd) and echoes back the command stem matching the slug named in
the query, driving the real detection state machine.
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import threading
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
# discover puts tests/ on sys.path; selective package-style runs
# (python3 -m unittest tests.test_trigger_eval_run_eval) need it added for the
# sibling harness_contract import
sys.path.insert(0, str(ROOT / "tests"))

import eval_schema  # noqa: E402
import trigger_eval  # noqa: E402
from harness_contract import RunEvalContract, case  # noqa: E402
from trigger_eval import _claude_invocation  # noqa: E402

# Query protocol: "fire:<slug>" -> emit that slug's command stem;
# "fire:none" -> emit nothing tool-related.
FAKE_CLAUDE = r"""#!/bin/sh
query="$2"
slug="${query#fire:}"
if [ "$slug" = "auth-error" ]; then
  echo '{"type":"assistant","error":"oauth_org_not_allowed"}'
  exit 1
fi
if [ "$slug" = "result-error" ]; then
  echo '{"type":"result","subtype":"success","is_error":true}'
  exit 1
fi
if [ "$slug" = "silent-exit" ]; then
  echo 'not logged in' >&2
  exit 1
fi
if [ "$slug" = "none" ]; then
  echo '{"type": "result"}'
  exit 0
fi
name=$(ls .claude/commands/ | grep "^${slug}-skill-" | head -1)
name="${name%.md}"
printf '%s\n' '{"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "tool_use", "name": "Skill"}}}'
# Backslashes in printf FORMAT strings get escape-processed by /bin/sh's
# printf (eating the \" needed inside partial_json), so pass the JSON
# pieces as %s arguments, which are emitted verbatim.
prefix='{"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": "{\"skill\": \"'
suffix='\"}"}}}'
printf '%s%s%s\n' "$prefix" "$name" "$suffix"
"""


class FakeClaudeTest(RunEvalContract, unittest.TestCase):
    FAKE = FAKE_CLAUDE
    HARNESS = "claude"

    def test_cli_errors_cannot_pass_distractors(self):
        cases = [case(kind, None, kind, kind="distractor")
                 for kind in ("auth-error", "result-error", "silent-exit")]
        output, _ = self.run_quiet(
            cases, {"idea": "d"}, workers=2, runs_per_query=1,
            timeout=10, threshold=0.5, model=None, isolate=True)
        self.assertEqual(output["summary"]["errors"], 3)
        self.assertEqual(output["summary"]["passed"], 0)
        self.assertEqual(output["confusion"], {})


class TestHarnessRegistry(unittest.TestCase):
    """trigger_eval.HARNESSES is the runner's per-harness registration
    (ADR-0038); eval_schema.HARNESSES is the vocabulary (results grammar,
    --harness choices). One drifting past the other would let the CLI
    accept a harness with no adapter, or ship an adapter no flag can
    reach — so the key sets are pinned to each other."""

    def test_registry_keys_match_the_harness_vocabulary(self):
        self.assertEqual(set(trigger_eval.HARNESSES),
                         set(eval_schema.HARNESSES))


class TestClaudeInvocation(unittest.TestCase):
    """The isolation-critical flags of the claude invocation, pinned.

    An eval run's whole validity rests on these flags: without
    --setting-sources project, the user's global skills leak into the run
    and the eval discriminates among the wrong candidates. The e2e fakes
    above never see the flags (the fake claude ignores them), so an
    accidental deletion would pass every other test — this is the internal
    seam test that would catch it."""

    def invoke(self, isolate):
        project_dir, cmd = _claude_invocation(
            "a query", {"idea": "d"}, "run1234", None, isolate)
        self.addCleanup(shutil.rmtree, project_dir, ignore_errors=True)
        return cmd

    def test_isolate_pins_setting_sources_to_project(self):
        cmd = self.invoke(isolate=True)
        index = cmd.index("--setting-sources")
        self.assertEqual(cmd[index + 1], "project")

    def test_no_isolate_omits_setting_sources(self):
        self.assertNotIn("--setting-sources", self.invoke(isolate=False))

    def test_a_model_lands_after_its_flag(self):
        project_dir, cmd = _claude_invocation(
            "a query", {"idea": "d"}, "run1234", "claude-haiku-4-5", True)
        self.addCleanup(shutil.rmtree, project_dir, ignore_errors=True)
        index = cmd.index("--model")
        self.assertEqual(cmd[index + 1], "claude-haiku-4-5")



class Stopping(unittest.TestCase):
    """The tool as its own process, with a `claude` that logs its pid and waits."""

    WORKERS = 2

    def setUp(self):
        # A shell starts a background job with SIGINT ignored, nohup with SIGHUP.
        for signum, handler in ((signal.SIGINT, signal.default_int_handler), (signal.SIGHUP, signal.SIG_DFL), (signal.SIGTERM, signal.SIG_DFL)):
            self.addCleanup(signal.signal, signum, signal.signal(signum, handler))

    def start(self, *prefix):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.log, self.left = folder / "log", folder / "tmp"
        self.log.touch()
        self.left.mkdir()
        fake = folder / "claude"
        fake.write_text(f"#!/bin/sh\n[ \"$1\" = --version ] && exit\necho $$ >> '{self.log}'\nexec sleep 60\n", encoding="utf-8")
        fake.chmod(0o755)
        tool = subprocess.Popen(
            [*prefix, sys.executable, trigger_eval.__file__, "--num-workers", str(self.WORKERS), "--timeout", "60"],
            env={**os.environ, "PATH": f"{folder}:{os.environ['PATH']}", "TMPDIR": str(self.left)},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", start_new_session=True)
        self.addCleanup(tool.communicate)
        self.addCleanup(self.kill, tool.pid, self.log)
        deadline = time.monotonic() + 60
        while len(self.runs()) < self.WORKERS:
            self.assertLess(time.monotonic(), deadline, "the runs did not start")
            time.sleep(0.02)
        return tool

    def kill(self, tool, log):
        for group in (tool, *map(int, log.read_text(encoding="utf-8").split())):
            try:
                os.killpg(group, signal.SIGKILL)
            except OSError:
                pass

    def runs(self):
        return [int(pid) for pid in self.log.read_text(encoding="utf-8").split()]

    def test_a_signal_stops_the_runs_and_starts_no_other(self):
        """A run costs money. Ctrl-C and a closed terminal reach the whole
        process group, `kill` and `timeout` only the tool."""
        for signum, send in ((signal.SIGINT, os.killpg), (signal.SIGINT, os.kill), (signal.SIGTERM, os.kill),
                             (signal.SIGTERM, os.killpg), (signal.SIGHUP, os.killpg)):
            with self.subTest(signal=signum.name, send=send.__name__):
                tool = self.start()
                send(tool.pid, signum)
                out, err = tool.communicate(timeout=30)
                self.assertEqual((tool.returncode, out), (128 + signum, ""), err)
                self.assertEqual(err.strip(), f"stopped by {signum.name}: no further run is started and nothing is recorded")
                self.assertEqual(len(self.runs()), self.WORKERS)
                for run in self.runs():
                    with self.assertRaises(ProcessLookupError):
                        os.kill(run, 0)
                with self.assertRaises(ProcessLookupError):  # the workers
                    os.killpg(tool.pid, 0)
                self.assertEqual(list(self.left.iterdir()), [])

    def test_a_signal_raises_nothing_where_it_comes(self):
        """An exception from the handler would be dropped in a finalizer, and
        in the thread pool it would leave locks taken."""
        class Finalized:
            def __del__(self):
                os.kill(os.getpid(), signal.SIGTERM)

        handlers = [signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)]
        with self.assertRaises(trigger_eval._Stopped) as raised:
            with trigger_eval._pool(1) as (executor, runs):
                child = runs.spawn(["sleep", "60"], start_new_session=True)
                self.addCleanup(child.kill)
                Finalized()
                self.assertEqual(child.wait(timeout=30), -signal.SIGKILL)
                with self.assertRaises(RuntimeError):
                    runs.spawn(["sleep", "60"], start_new_session=True)
        self.assertEqual(raised.exception.args, (signal.SIGTERM,))
        self.assertEqual([signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)], handlers)

    def test_a_later_signal_ends_the_tool_at_once(self):
        code = ("import os, signal, sys, time; sys.path.insert(0, sys.argv[1]); import trigger_eval\n"
                "with trigger_eval._pool(1):\n"
                "    os.kill(os.getpid(), signal.SIGTERM); os.kill(os.getpid(), signal.SIGHUP); print('on', flush=True)\n"
                "    time.sleep(1.1); os.kill(os.getpid(), signal.SIGHUP); print('not here', flush=True)\n")
        done = subprocess.run([sys.executable, "-c", code, str(ROOT / "tools")], capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual((done.returncode, done.stdout), (-signal.SIGHUP, "on\n"), done.stderr)

    def test_a_later_signal_ends_the_tool_while_a_run_never_starts(self):
        code = ("import os, signal, sys, threading, time; sys.path.insert(0, sys.argv[1]); import trigger_eval\n"
                "def stuck(runs, held):\n"
                "    with runs._lock:\n"
                "        held.set(); time.sleep(60)\n"
                "with trigger_eval._pool(1) as (executor, runs):\n"
                "    held = threading.Event(); threading.Thread(target=stuck, args=(runs, held), daemon=True).start(); held.wait()\n"
                "    threading.Timer(1.3, os.kill, (os.getpid(), signal.SIGHUP)).start()\n"
                "    os.kill(os.getpid(), signal.SIGTERM)\n")
        done = subprocess.run([sys.executable, "-c", code, str(ROOT / "tools")], capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, -signal.SIGHUP, done.stderr)

    def test_a_signal_that_wakes_nothing_is_noticed_before_a_run_ends(self):
        """One that comes just before the main thread starts to wait does not
        end the wait. Sent to another thread, it does the same every time."""
        def run(*args):
            child = args[-1](["sleep", "30"], start_new_session=True)
            self.addCleanup(child.kill)
            time.sleep(0.3)
            signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
            child.wait()

        begun = time.monotonic()
        with mock.patch.object(trigger_eval, "run_single_query", run), self.assertRaises(trigger_eval._Stopped):
            trigger_eval.run_eval([{"id": "a", "query": "q"}], {}, 1, 1, 60, 0.5, None, False)
        self.assertLess(time.monotonic() - begun, 20)

    def test_a_signal_while_the_pool_ends_is_not_lost(self):
        with self.assertRaises(trigger_eval._Stopped):
            with trigger_eval._pool(1) as (executor, runs):
                executor.submit(lambda: (time.sleep(0.2), os.kill(os.getpid(), signal.SIGTERM)))

    def test_a_signal_while_the_runs_are_stopped_does_not_hang(self):
        with self.assertRaises(trigger_eval._Stopped):
            with trigger_eval._pool(1) as (executor, runs):
                with runs._lock:
                    os.kill(os.getpid(), signal.SIGTERM)

    def test_an_exception_in_the_eval_stops_its_runs(self):
        with self.assertRaises(ZeroDivisionError):
            with trigger_eval._pool(1) as (executor, runs):
                child = runs.spawn(["sleep", "60"], start_new_session=True)
                self.addCleanup(child.kill)
                started = threading.Event()
                busy = executor.submit(lambda: (started.set(), child.wait())[1])
                waiting = executor.submit(child.wait)
                self.assertTrue(started.wait(30))
                1 / 0
        self.assertEqual(busy.result(), -signal.SIGKILL)
        self.assertTrue(waiting.cancelled())

    def test_a_signal_that_was_ignored_from_the_start_stays_ignored(self):
        """nohup: the eval goes on when its terminal is closed."""
        tool = self.start("nohup")
        os.killpg(tool.pid, signal.SIGHUP)
        with self.assertRaises(subprocess.TimeoutExpired):
            tool.wait(timeout=0.3)
        os.kill(tool.pid, signal.SIGTERM)
        self.assertEqual(tool.wait(timeout=30), 128 + signal.SIGTERM)


if __name__ == "__main__":
    unittest.main()
