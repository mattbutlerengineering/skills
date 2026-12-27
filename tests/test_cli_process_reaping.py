"""run_single_query must signal the entire claude process group and
close its stdout pipe — early detection returns before the CLI exits,
so without a group kill the CLI's own children are orphaned. The group
must be signalled whether the leader is still running or already
exited: a dead leader's grandchildren keep the group alive and would
otherwise outlive the run. Signalled, not reaped — killed grandchildren
are collected by init, hence the grace loops.

Fake `claude` shell scripts on PATH stand in for the real CLI; no API
calls are made. setUp installs a poison fake so even a test that
forgets install_fake can never reach a real `claude`.
"""
import itertools
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import cli  # noqa: E402
from trigger_eval import run_single_query  # noqa: E402
# The reap window has one owner, test_cli (beads wo-0wu).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cli import REAP_GRACE  # noqa: E402

# The fakes publish the PID file by rename, never by writing it in
# place: `>` creates the file before echo fills it, so a poller can find
# it present and empty, and a watcher that reads '' dies on int() and
# reports a fake that did start as one that never did.
FAKE_CLAUDE = """#!/bin/sh
# Spawn a grandchild that outlives us unless the caller kills our group.
sleep 300 &
echo $! > "$PID_FILE.tmp" && mv "$PID_FILE.tmp" "$PID_FILE"
sleep 300
"""

FAKE_EXITING_CLAUDE = """#!/bin/sh
# Leader exits immediately; the grandchild inherits the stdout pipe and
# keeps the process group alive after the leader is gone.
sleep 300 &
echo $! > "$PID_FILE.tmp" && mv "$PID_FILE.tmp" "$PID_FILE"
exit 0
"""

FAKE_VANISHING_CLAUDE = """#!/bin/sh
# Exit with nothing spawned and nothing written: the whole group is
# gone by cleanup time.
exit 0
"""

FAKE_POISON = """#!/bin/sh
exit 97
"""


_PROC_STAT = Path("/proc/self/stat").is_file()


def process_state(pid):
    """The scheduler state letter for `pid`, or None when no process
    table entry exists at all. Linux publishes it in /proc; everywhere
    else `ps` reports it."""
    if _PROC_STAT:
        try:
            data = Path(f"/proc/{pid}/stat").read_bytes()
        except OSError:
            return None
        # comm sits in parentheses and may itself contain spaces and
        # parentheses, so state is the first field after the final ")".
        return data.rsplit(b")", 1)[1].split()[0].decode()
    listing = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                             capture_output=True, text=True)
    return listing.stdout.strip() or None


def pid_alive(pid):
    """True only while `pid` is still running.

    `os.kill(pid, 0)` asks whether a process-table entry exists, and a
    zombie — terminated, not yet collected — still has one. The grace
    loops below poll this predicate to decide whether a killed
    grandchild is gone, so counting a zombie as alive reports a
    grandchild that is already dead as a survivor.

    Nor is a process its reaper is already collecting: Linux reports it
    as X (EXIT_DEAD, `x` on 2.6.33-3.13 kernels) between the reaper
    claiming the zombie and release_task unhashing it, so a grandchild
    seen as Z can read X a moment later (beads wo-cha).
    """
    state = process_state(pid)
    return state is not None and state[0] not in "ZXx"


class ReadinessGatedClock:
    """Stands in for cli's `time` module so a harness timeout counts
    from the fake's readiness, not from its spawn.

    A timeout counted from spawn races the fake's own startup: under
    load a cold spawn can outlast it, the harness group-kills a fake
    that has not yet written anything, and no poll afterwards can find a
    file that will now never appear. This clock holds still until
    `marker` exists (the fake's readiness handshake), then runs at real
    speed from where it stood, so the fake always gets its whole timeout
    after it is set up. A fake that never gets ready releases the clock
    after `ceiling` real seconds, so the test fails instead of hanging.
    """

    def __init__(self, marker, ceiling=60):
        self.marker = marker
        self.ceiling = ceiling
        self.start = time.monotonic()
        self.held = None  # seconds spent holding still, once released

    def monotonic(self):
        now = time.monotonic()
        if self.held is None:
            waiting = now - self.start < self.ceiling
            if waiting and not self.marker.is_file():
                return self.start
            self.held = now - self.start
        return now - self.held


class TestProcessTreeReaping(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="reap-"))
        self.addCleanup(self._cleanup)
        self.pid_file = self.dir / "grandchild.pid"
        self.old_path = os.environ["PATH"]
        os.environ["PATH"] = f"{self.dir}:{self.old_path}"
        os.environ["PID_FILE"] = str(self.pid_file)
        self.install_fake(FAKE_POISON)

    def install_fake(self, script):
        fake = self.dir / "claude"
        fake.write_text(script, encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)

    def _cleanup(self):
        os.environ["PATH"] = self.old_path
        os.environ.pop("PID_FILE", None)
        if self.pid_file.is_file():
            pid = int(self.pid_file.read_text())
            # pid_alive then kill is a race: a grandchild that exits between
            # the two raises ProcessLookupError, and a dead one needs no kill.
            if pid_alive(pid):
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def watch_for_grandchild(self, budget):
        """Starts polling for the grandchild's PID file NOW, in a
        background thread — running WHILE run_single_query's own timeout
        is still live, not only after it returns. Issue #446: a poll that
        only starts after the call returns can never see a fake the
        harness already killed before it got to write the file under
        load (spawn latency exceeding the timeout beats the write), so
        the search has to be looking during the window the file could
        still appear in, not just after the group kill's grace period."""
        found = {}

        def watch():
            deadline = time.time() + budget
            while time.time() < deadline and not self.pid_file.is_file():
                time.sleep(0.02)
            if self.pid_file.is_file():
                found["pid"] = int(self.pid_file.read_text())

        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        return thread, found

    def assert_grandchild_reaped(self, watcher):
        thread, found = watcher
        thread.join(timeout=2)
        self.assertIn("pid", found, "fake claude never started")
        pid = found["pid"]
        # grace for the kill to land: REAP_GRACE explains the window
        deadline = time.monotonic() + REAP_GRACE
        # Decide on the observation the loop exited on: asking again
        # can disagree with it (beads wo-cha), and dead stays dead.
        alive = pid_alive(pid)
        while alive and time.monotonic() < deadline:
            time.sleep(0.05)
            alive = pid_alive(pid)
        self.assertFalse(alive,
                         "grandchild survived run_single_query")

    def test_a_death_the_grace_loop_saw_is_not_asked_again(self):
        """The grace loop decides on the observation it exited on. Asking
        again after the loop turned a dead grandchild into a survivor
        whenever the second look disagreed with the first (a Z read as X
        mid-collection, beads wo-cha); a process seen dead stays dead."""
        watcher = (threading.Thread(target=lambda: None), {"pid": 424242})
        watcher[0].start()
        states = itertools.chain(["Z"], itertools.repeat("S"))
        with mock.patch.object(sys.modules[__name__], "process_state",
                               side_effect=lambda pid: next(states)):
            self.assert_grandchild_reaped(watcher)

    def test_grandchild_is_dead_after_timeout_return(self):
        self.install_fake(FAKE_CLAUDE)
        # The timeout clock starts at the PID file, not at the spawn:
        # the kill under test can only land on a grandchild that exists,
        # and no timeout counted from spawn is wide enough to promise one
        # does under load (issue #446, beads wo-hdl).
        watcher = self.watch_for_grandchild(budget=70)
        with mock.patch.object(cli, "time",
                               ReadinessGatedClock(self.pid_file)):
            with self.assertRaisesRegex(RuntimeError, "verdict"):
                run_single_query("q", {"idea": "d"}, timeout=2,
                                 model=None, isolate=False)
        self.assert_grandchild_reaped(watcher)

    def test_grandchild_of_an_exited_leader_is_still_reaped(self):
        # Deterministic by control flow, not timing: the fake writes
        # nothing and its grandchild holds the stdout write end open, so
        # the reader can only leave its loop by observing the exit — the
        # cleanup therefore always runs against a dead leader.
        # The timeout clock starts at the PID file, as in the test above:
        # under load a spawn slower than the 2 s timeout let the harness
        # kill the group before the fake wrote its file, which read as
        # "fake claude never started" (#761).
        self.install_fake(FAKE_EXITING_CLAUDE)
        watcher = self.watch_for_grandchild(budget=70)
        with mock.patch.object(cli, "time",
                               ReadinessGatedClock(self.pid_file)):
            with self.assertRaisesRegex(RuntimeError, "verdict"):
                run_single_query("q", {"idea": "d"}, timeout=2,
                                 model=None, isolate=False)
        self.assert_grandchild_reaped(watcher)

    def test_a_fully_exited_group_is_tolerated(self):
        # No grandchild: the reader's poll reaps the leader, leaving the
        # group empty, so the cleanup's group kill has nothing to signal
        # and must swallow the lookup failure rather than crash the run.
        self.install_fake(FAKE_VANISHING_CLAUDE)
        with self.assertRaisesRegex(RuntimeError, "verdict"):
            run_single_query("q", {"idea": "d"}, timeout=2,
                             model=None, isolate=False)


if __name__ == "__main__":
    unittest.main()


class TestPidAlivePredicate(unittest.TestCase):
    """`pid_alive` must answer "is it running", not "does the PID exist".

    A terminated process keeps its process-table entry until something
    collects it, and `os.kill(pid, 0)` succeeds for that entry — so a
    predicate built on the signal alone calls a dead process alive. The
    grace loops above poll this predicate to decide whether a killed
    grandchild is gone, which is why that error surfaces as "grandchild
    survived" on a grandchild that is already dead.
    """

    def zombie(self):
        """A pid that has exited and has NOT been collected.

        `waitid(WEXITED | WNOWAIT)` is the synchronisation: it returns
        once the child has terminated and leaves it waitable, so the
        table entry under test survives. The earlier sync, a pipe EOF,
        arrives when exit closes the child's fds, which on Linux is
        before the task is marked a zombie, so under load the predicate
        read the still-exiting child as alive (PR #913's CI run).
        """
        pid = os.fork()
        if pid == 0:                      # child
            os._exit(0)
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
        self.addCleanup(self._collect, pid)
        return pid

    def _collect(self, pid):
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass

    def test_an_uncollected_dead_process_is_not_alive(self):
        pid = self.zombie()
        # Precondition: the table entry survives, so the naive predicate
        # has something to be wrong about. Without this the test could
        # pass for the uninteresting reason that the pid is fully gone.
        os.kill(pid, 0)
        self.assertFalse(pid_alive(pid),
                         "a terminated process must read as dead")

    def test_a_process_its_reaper_is_collecting_is_not_alive(self):
        """Linux reports a zombie its reaper has claimed as X (EXIT_DEAD)
        until release_task unhashes it, so a grandchild seen as Z can read
        X a moment later. Counting X as alive turned that Z->X step into
        "grandchild survived" on CI (beads wo-cha)."""
        with mock.patch.object(sys.modules[__name__], "process_state",
                               return_value="X"):
            self.assertFalse(pid_alive(424242),
                             "a process being collected must read as dead")
