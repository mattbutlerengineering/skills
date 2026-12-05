"""Parallel test runner: one `python3 -m unittest tests.<module>` child per
test module, across a pool of workers (faster-sdlc #903).

`python3 -m unittest discover tests` ran the suite serially: 82.5s on
origin/main 8528b1d at 73% of one core. The modules are independent —
each builds its own fixture tree or temp git repo, and tests/README.md
pins the flat layout — so each runs in its own process. Modules with no
entry in tests/timings.json (written by `--record`) start first: a new
module's duration is unknown, and starting an unknown late is what let
two 20–40s modules run last. The recorded ones follow longest-first, so
the slowest module starts early and the wall time approaches the
longest module rather than the sum; without a readable timings file the
order is alphabetical.

The child command is the literal `python3 -m unittest tests.<module>`,
so a module here collects exactly what discover collects there, and the
total printed equals discover's count on the same tree.

Children write their temp files to a RAM disk when one is there: with
TMPDIR unset or /tmp and /dev/shm a writable directory, every child gets
one fresh TMPDIR under it, removed after the run with whatever the
tests leaked beside their own temp dirs. Most modules build fixture
trees under tempfile, and on a disk-backed /tmp those creates, writes
and removes dominated: on a 4-core ext4 container, 3 interleaved runs
each, the suite took 19.1-19.4s before and 12.9-13.2s after (#2399). An
explicit TMPDIR elsewhere wins, and with no /dev/shm (macOS) nothing changes.

Root-only (ADR-0060's rule: mirrored iff a payload tool imports it);
factory_init.product_form respells the root Makefile's line back to the
serial discover command, so stamped repos are unchanged. Stdlib only.
"""
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import subprocess

TIMINGS = Path("tests") / "timings.json"
SHM = Path("/dev/shm")
# A TMPDIR naming tempfile's own default picks no place of its own (cloud
# containers export it), so it does not opt out of the RAM disk.
DEFAULT_TMP = "/tmp"
# unittest's own summary line, the one fact a child reports about size.
RAN = re.compile(r"^Ran (\d+) tests? in [\d.]+s$", re.MULTILINE)
USAGE = ("usage: python3 tools/run_tests.py [-j N] [--record]\n"
         "  -j N      workers in flight at once (default: 1.5x"
         " os.cpu_count())\n"
         "  --record  rewrite tests/timings.json from this run's timings,"
         " when every module passed")


def discover(root):
    """Every `tests/test_*.py` directly under root, as the module name
    its child is told to run, alphabetical. Helpers carry no `test_`
    prefix and fixture trees sit in subdirectories, so neither is here
    — the same selection discover makes with its default pattern."""
    return [f"tests.{path.stem}"
            for path in sorted((Path(root) / "tests").glob("test_*.py"))]


def load_timings(path):
    """{module: seconds} from a committed timings file; {} when the file
    is absent, undecodable, not an object, or holds a non-numeric value
    — any of which just means the alphabetical fallback."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in data.values()):
        return {}
    return {module: float(seconds) for module, seconds in data.items()}


def schedule(modules, timings):
    """Unrecorded modules first, alphabetical among themselves, then the
    recorded ones longest-first by seconds. A new module's duration is
    unknown, and starting an unknown late is what let two 20–40s modules
    run last. Ties and the no-timings case fall back to alphabetical."""
    return sorted(modules, key=lambda m: (-timings.get(m, math.inf), m))


@dataclass(frozen=True)
class Result:
    module: str
    code: int
    output: str
    seconds: float

    @property
    def count(self):
        """The child's test count, or None when it never printed one —
        a crash before unittest's summary, which is a failure too. The summary
        is the LAST `Ran N tests` line: a failure report may quote one."""
        matches = RAN.findall(self.output)
        return int(matches[-1]) if matches else None

    @property
    def failed(self):
        return self.code != 0 or self.count is None


def spawn_child(cmd, cwd, env):
    """The real subprocess port: (exit code, stdout and stderr merged),
    stderr merged because unittest writes its report there. env None
    inherits the runner's environment."""
    process = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace")
    return process.returncode, process.stdout


def run_module(module, spawn, root, env):
    started = time.monotonic()
    code, output = spawn(["python3", "-m", "unittest", module], root, env)
    return Result(module, code, output, time.monotonic() - started)


def run_all(modules, spawn, workers, root, env=None):
    """Results in schedule order; the pool starts them in that order."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda m: run_module(m, spawn, root, env),
                             modules))


def scratch_base(environ, shm, access=os.access):
    """The RAM disk to put the children's TMPDIR under, or None: the
    caller set TMPDIR to somewhere other than /tmp (their choice wins;
    empty is unset, as tempfile reads it),
    or shm is not a directory this process can create entries in."""
    if (environ.get("TMPDIR") or DEFAULT_TMP).rstrip("/") != DEFAULT_TMP:
        return None
    if not Path(shm).is_dir() or not access(shm, os.W_OK | os.X_OK):
        return None
    return Path(shm)


def run_in_scratch(modules, spawn, workers, root, environ, shm):
    """run_all, with one fresh TMPDIR under the RAM disk for every child
    when scratch_base finds one, removed afterwards whatever the
    children left in it; otherwise the children inherit the env."""
    base = scratch_base(environ, shm)
    if base is None:
        return run_all(modules, spawn, workers, root)
    tmpdir = tempfile.mkdtemp(prefix="run_tests-", dir=base)
    try:
        return run_all(modules, spawn, workers, root,
                       dict(environ, TMPDIR=tmpdir))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def record_timings(path, results):
    path.write_text(json.dumps(
        {result.module: round(result.seconds, 3)
         for result in sorted(results, key=lambda r: r.module)},
        indent=2) + "\n", encoding="utf-8")


def parse_args(argv, cpu_count):
    """(workers, record) or None when argv is not this tool's."""
    workers, record, rest = None, False, list(argv)
    while rest:
        flag = rest.pop(0)
        if flag == "--record":
            record = True
        elif flag == "-j" and rest and rest[0].isdigit() and int(rest[0]) > 0:
            workers = int(rest.pop(0))
        else:
            return None
    return workers or default_workers(cpu_count()), record


def default_workers(cpus):
    """One and a half workers per core, rounded down; 1 when the count
    is unknown. A slot per core left cores idle: test_cli,
    test_charter_replay and test_cli_process_reaping spend ~15s of wall
    asleep on subprocess timeouts at ~0.5s of CPU between them, and the
    suite is otherwise CPU-bound. On 4 cores, 3 runs or more each: -j 4
    took 23.1-26.3s, -j 6 took 20.8-22.7s (issue #2397)."""
    cpus = cpus or 1
    return cpus + cpus // 2


def main(argv, spawn=spawn_child, root=None, cpu_count=os.cpu_count,
         environ=os.environ, shm=SHM):
    """Exit 0 only when every module passed. Each failing module is
    reported as `tests: <module> failed` followed by its own output, so
    the failure reads as it would have under discover; the last line
    carries the total test count in the summary grammar."""
    if argv in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    parsed = parse_args(argv, cpu_count)
    if parsed is None:
        print(USAGE)
        return 2
    workers, record = parsed
    root = Path(root or Path(__file__).resolve().parent.parent)
    started = time.monotonic()
    timings = load_timings(root / TIMINGS)
    modules = schedule(discover(root), timings)
    results = run_in_scratch(modules, spawn, workers, root, environ, shm)
    wall = time.monotonic() - started
    failed = [result for result in results if result.failed]
    for result in failed:
        print(f"tests: {result.module} failed")
        print(result.output, end="" if result.output.endswith("\n") else "\n")
    total = sum(result.count or 0 for result in results)
    unrecorded = sum(module not in timings for module in modules)
    if unrecorded and timings:
        print(f"tests: {unrecorded} module(s) have no recorded timing and"
              " ran first (python3 tools/run_tests.py --record refreshes"
              " tests/timings.json)")
    print(f"tests: {total} tests across {len(results)} modules in {wall:.1f}s"
          f" on {workers} workers, {len(failed)} problem(s)")
    if record and not failed:
        record_timings(root / TIMINGS, results)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
