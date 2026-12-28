#!/usr/bin/env python3
"""test_canary: empty each registered collection in an isolated child and
confirm the test suite fails on it (docs/kb/verification-survey-2026-12.md).

    python3 tools/test_canary.py [--target module.ATTR ...]

Free, offline, read-only (never edits source files on disk). For each
registered (module, attribute, test_modules) entry, spawns a Python child
that imports the target module, empties the collection in memory before
loading the tests, and runs the named test modules:

  - test failure/error -> KILLED (the suite detects an empty collection),
    if the same tests pass in a second child that leaves it as it is
  - all tests pass     -> SURVIVED (vacuous coverage: a problem string)
  - zero tests / error -> ERROR (fail-closed: a problem string)

On demand only, never a CI gate. Exits 0 when every target is killed,
1 on any survivor or error, 2 on bad usage. Stdlib only.
"""
import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cli import report

LABEL = "canary"
USAGE = "python3 tools/test_canary.py [--target module.ATTR ...]"
TIMEOUT = 60

# (module, attr, test_modules): registered collections whose emptiness
# must break their owning test suite.
COLLECTIONS = (
    ("lint", "CHECKERS", ("tests.test_lint",)),
    ("lint", "DOC_GLOBS", ("tests.test_lint",)),
    ("lint", "ROUTER_CONDITIONALS", ("tests.test_lint",)),
    ("protocol", "STAGES", ("tests.test_protocol_orientation",
                            "tests.test_lint")),
    ("protocol", "UTILITY_SKILLS", ("tests.test_lint",)),
    ("protocol", "STAGE_ARTIFACTS", ("tests.test_protocol_orientation",
                                     "tests.test_lint")),
    ("protocol", "MAINTENANCE_STAGE_ARTIFACTS",
     ("tests.test_protocol_maintenance_orientation", "tests.test_lint")),
    ("factory", "VERBS", ("tests.test_factory_cli",)),
    ("fast_path", "GATE_PREFIXES", ("tests.test_fast_path",)),
    ("fast_path", "GATE_FILES", ("tests.test_fast_path",)),
    ("npx_bundle", "TREES", ("tests.test_npx_bundle",)),
    ("kb_drift", "BUILTINS", ("tests.test_kb_drift",)),
    ("kb_drift", "INSTRUCTION_FILES", ("tests.test_kb_drift",)),
    ("release_due", "SHIPPED_PREFIXES", ("tests.test_release_due",)),
    ("release_due", "SHIPPED_FILES", ("tests.test_release_due",)),
    ("goal_metrics", "SHIPPED_PREFIXES", ("tests.test_goal_metrics",)),
    ("eval_schema", "KINDS", ("tests.test_eval_schema",)),
    ("eval_schema", "OUTPUT_FIELDS", ("tests.test_eval_schema",)),
)

# Executed in a fresh child process so emptying a module global never
# mutates source files or leaks across targets.
_CHILD = r"""
import importlib, io, json, sys, unittest

root, mod_name, attr, tests_json, intact = sys.argv[1:6]
test_modules = json.loads(tests_json)
sys.path.insert(0, root)
sys.path.insert(0, root + "/tools")

def emit(status, **extra):
    print(json.dumps({"status": status, **extra}))

try:
    mod = importlib.import_module(mod_name)
    original = getattr(mod, attr)
except Exception as err:
    emit("error", detail=f"cannot load {mod_name}.{attr}: {err}")
    sys.exit(2)

empties = {tuple: (), list: [], dict: {}, set: set, frozenset: frozenset()}
kind = type(original)
if kind not in empties:
    emit("error", detail=f"{mod_name}.{attr} is {kind.__name__}, not a collection")
    sys.exit(2)
if len(original) == 0:
    emit("error", detail=f"{mod_name}.{attr} is already empty")
    sys.exit(2)

empty = empties[kind]() if callable(empties[kind]) else empties[kind]
if not intact:
    if hasattr(original, "clear"):
        original.clear()
    setattr(mod, attr, empty)

try:
    suite = unittest.defaultTestLoader.loadTestsFromNames(test_modules)
except Exception as err:
    emit("killed", tests_run=0, failures=0, errors=1,
         reason=f"{type(err).__name__}: {err}")
    sys.exit(1)

stream = io.StringIO()
result = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)
if result.testsRun == 0:
    emit("error", detail=f"zero tests ran for {', '.join(test_modules)}")
    sys.exit(2)
if result.wasSuccessful():
    emit("survived", tests_run=result.testsRun, failures=0, errors=0)
    sys.exit(0)
reasons = [text.strip().splitlines()[-1] for _, text in result.errors + result.failures]
emit("killed", tests_run=result.testsRun, failures=len(result.failures),
     errors=len(result.errors), reason=(reasons or ["an unexpected success"])[0])
sys.exit(1)
"""


def probe_subprocess(root, module, attr, test_modules, timeout=TIMEOUT):
    """The outcome of the tests with the collection empty. Tests that fail
    with it intact too, or do not load, prove nothing: an error."""
    outcome = _run_child(root, module, attr, test_modules, timeout)
    if outcome["status"] != "killed":
        return outcome
    intact = _run_child(root, module, attr, test_modules, timeout, intact=True)
    if intact["status"] == "survived":
        return outcome
    if intact["status"] == "killed":
        intact["detail"] = (f"the tests fail with the collection intact too: {intact['failures']} failure(s),"
                            f" {intact['errors']} error(s) — {intact['reason']}")
    return {**intact, "status": "error"}


def _run_child(root, module, attr, test_modules, timeout, intact=False):
    """Run _CHILD in an isolated Python process and parse its JSON line."""
    try:
        completed = subprocess.run(
            [sys.executable, "-c", _CHILD, str(root), module, attr,
             json.dumps(list(test_modules)), "intact" if intact else ""],
            cwd=str(root), capture_output=True, text=True,
            env={**os.environ, "PYTHON_COLORS": "0"},
            encoding="utf-8", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"status": "error", "detail": f"timed out after {timeout}s"}
    except OSError as err:
        return {"status": "error", "detail": f"cannot spawn child: {err}"}
    lines = [ln.strip() for ln in completed.stdout.splitlines() if ln.strip()]
    if not lines:
        err = (completed.stderr or "").strip().splitlines()
        tail = err[-1] if err else f"exit {completed.returncode} with no output"
        return {"status": "error", "detail": tail}
    try:
        data = json.loads(lines[-1])
    except ValueError as err:
        return {"status": "error", "detail": f"unparseable child output: {err}"}
    if not isinstance(data, dict) or "status" not in data:
        return {"status": "error", "detail": "child returned no status"}
    return data


def select_targets(specs, registry=COLLECTIONS):
    """(selected entries, problems) for CLI `--target module.ATTR` filters."""
    if not specs:
        return list(registry), []
    by_key = {f"{m}.{a}": (m, a, tests) for m, a, tests in registry}
    chosen, problems = [], []
    for spec in specs:
        if spec in by_key:
            chosen.append(by_key[spec])
        else:
            problems.append(
                f"{LABEL}: unknown target {spec!r} — registered targets:"
                f" {', '.join(sorted(by_key))}")
    return chosen, problems


def run_canary(root, targets, probe=probe_subprocess, workers=4):
    """(results, problems) over TARGETS using PROBE.

    Every entry whose empty collection still passes all tests, or whose
    probe errors, becomes a `canary:` problem string."""
    def one(entry):
        module, attr, test_modules = entry
        outcome = probe(root, module, attr, test_modules)
        return (f"{module}.{attr}", outcome)

    if workers <= 1 or len(targets) <= 1:
        outcomes = [one(entry) for entry in targets]
    else:
        with ThreadPoolExecutor(max_workers=min(workers, len(targets))) as pool:
            outcomes = list(pool.map(one, targets))

    problems = []
    for name, outcome in outcomes:
        status = outcome.get("status")
        if status == "survived":
            ran = outcome.get("tests_run", 0)
            problems.append(
                f"{LABEL}: {name} SURVIVED empty ({ran} test(s) still passed)"
                " — vacuous test coverage")
        elif status != "killed":
            detail = outcome.get("detail") or f"unexpected status {status!r}"
            problems.append(f"{LABEL}: {name} probe error: {detail}")
    return outcomes, problems


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="test_canary.py", usage=USAGE,
        description=__doc__.splitlines()[0], add_help=True)
    parser.add_argument(
        "--target", action="append", default=[],
        help="module.ATTR to test (repeatable; default: all registered)")
    parser.add_argument(
        "--workers", type=int, default=4,
        help="parallel worker count (default: 4)")
    try:
        return parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code


def main(argv, root=None, registry=COLLECTIONS, probe=probe_subprocess):
    parsed = parse_args(argv)
    if isinstance(parsed, int):
        return parsed
    if parsed.workers < 1:
        print(f"{LABEL}: --workers must be >= 1", file=sys.stderr)
        return 2
    root = Path(root) if root is not None else Path(__file__).resolve().parent.parent
    targets, problems = select_targets(parsed.target, registry=registry)
    if problems:
        return report(LABEL, problems)
    outcomes, problems = run_canary(root, targets, probe=probe,
                                    workers=parsed.workers)
    for name, outcome in outcomes:
        status = outcome.get("status", "error").upper()
        if status == "KILLED":
            f, e = outcome.get("failures", 0), outcome.get("errors", 0)
            print(f"  {status:8s} {name} ({f} failure(s), {e} error(s))")
        elif status == "SURVIVED":
            print(f"  {status:8s} {name} ({outcome.get('tests_run', 0)} passed)")
    return report(LABEL, problems,
                  prefix=f"{len(outcomes)} collection(s), ")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
