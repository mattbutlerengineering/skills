"""A test module leaves nothing behind in `$TMPDIR`.

`tools/run_tests.py` sweeps a per-run scratch dir, but a serial
`python3 -m unittest discover tests` (what a stamped repo runs) or a
single-module run writes straight into `/tmp`, so a fixture that makes a
sibling of its TemporaryDirectory, a `delete=False` file it never
unlinks, or a bare `mkdtemp()` leaks on every run (#2423). Each module
named here once leaked; it runs in a child with a fresh, empty TMPDIR
that must still be empty when the child exits.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ONCE_LEAKED = (
    "tests.test_reap_worktrees",
    "tests.test_protocol_frontmatter",
    "tests.test_subprocess_utf8",
)


class TestModulesLeaveTmpdirEmpty(unittest.TestCase):
    def test_each_once_leaking_module_cleans_up_after_itself(self):
        for module in ONCE_LEAKED:
            with self.subTest(module=module), \
                    tempfile.TemporaryDirectory() as scratch:
                env = {**os.environ, "TMPDIR": scratch}
                run = subprocess.run(
                    [sys.executable, "-m", "unittest", module],
                    cwd=ROOT, env=env, capture_output=True, text=True,
                    encoding="utf-8")
                self.assertEqual(run.returncode, 0, run.stderr[-2000:])
                self.assertEqual(sorted(os.listdir(scratch)), [])


if __name__ == "__main__":
    unittest.main()
