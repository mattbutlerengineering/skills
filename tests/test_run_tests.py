"""run_tests.py — the parallel test runner (faster-sdlc #903).

Every case drives main() through a fake spawn port: what each module's
`python3 -m unittest tests.<module>` child would print and exit with is
declared per case, so no case here forks a Python. The one live pin is
discovery against the real tests/ directory, which is cheap (a glob).
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import run_tests

# discover puts tests/ on sys.path; selective package-style runs need it
# added for the sibling helper import
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]

PASSING = "...\n" + "-" * 70 + "\nRan 3 tests in 0.010s\n\nOK\n"
FAILING = ("F\n" + "=" * 70 + "\nFAIL: test_x (tests.test_b.T.test_x)\n"
           + "-" * 70 + "\nRan 1 test in 0.002s\n\nFAILED (failures=1)\n")


class FakeSpawn:
    """The runner's subprocess port:
    `spawn(cmd, cwd, env) -> (code, output)`. `answers` maps a module
    name to the (exit code, combined output) its child prints; an
    unlisted module passed with PASSING's three tests. Every call lands
    in `calls` as (cmd, cwd), and its env (None: inherit the runner's)
    in `envs`, with whether the env's TMPDIR existed while it ran."""

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.calls = []
        self.envs = []
        self.tmp_existed = []

    def __call__(self, cmd, cwd, env):
        self.calls.append((list(cmd), cwd))
        self.envs.append(env)
        self.tmp_existed.append(
            env is not None and Path(env["TMPDIR"]).is_dir())
        return self.answers.get(cmd[-1], (0, PASSING))


def tree(root, *names):
    """A repo root whose tests/ holds the named files (plus a fixtures
    directory and a helper, which discovery must skip)."""
    tests = root / "tests"
    (tests / "fixtures" / "orientation").mkdir(parents=True)
    (tests / "fixtures" / "orientation" / "test_not_a_module.py").write_text(
        "", encoding="utf-8")
    (tests / "helper.py").write_text("", encoding="utf-8")
    for name in names:
        (tests / name).write_text("", encoding="utf-8")
    return root


class TreeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tree(Path(tmp.name), "test_b.py", "test_a.py",
                         "test_c_long.py")
        self.spawn = FakeSpawn()

    def run_cli(self, argv, spawn=None, cpu_count=lambda: 4, environ=None,
                shm=None):
        """No RAM disk unless a case plants one: shm defaults to a path
        that does not exist, so the children inherit the runner's env."""
        return cli_contract.capture(
            run_tests.main, argv, spawn=spawn or self.spawn, root=self.root,
            cpu_count=cpu_count,
            environ={} if environ is None else environ,
            shm=shm or self.root / "no-shm")


class TestRamDiskScratch(TreeCase):
    """Children's temp files go to a RAM disk when one is there (#2399).
    Most modules build fixture trees under tempfile; on the container's
    ext4 the creates, writes and removes dominated: test_lint took 2.5s
    on /tmp and 0.85s on /dev/shm."""

    def setUp(self):
        super().setUp()
        self.shm = self.root / "shm"
        self.shm.mkdir()

    def test_each_child_gets_its_own_fresh_tmpdir_under_one_run_dir(self):
        code, _ = self.run_cli([], environ={"KEEP": "1"}, shm=self.shm)
        self.assertEqual(code, 0)
        tmpdirs = [Path(env["TMPDIR"]) for env in self.spawn.envs]
        self.assertEqual(len(set(tmpdirs)), 3)
        self.assertEqual({tmpdir.parent.parent for tmpdir in tmpdirs},
                         {self.shm})
        self.assertEqual(len({tmpdir.parent for tmpdir in tmpdirs}), 1)
        self.assertEqual(self.spawn.tmp_existed, [True] * 3)
        self.assertTrue(all(env["KEEP"] == "1" for env in self.spawn.envs))

    def test_the_tmpdir_is_removed_after_the_run_even_with_leftovers(self):
        def leaky(cmd, cwd, env):
            (Path(env["TMPDIR"]) / "left").mkdir(parents=True)
            return 0, PASSING
        code, _ = self.run_cli([], spawn=leaky, shm=self.shm)
        self.assertEqual(code, 1)
        self.assertEqual(list(self.shm.iterdir()), [])

    def test_the_tmpdir_is_removed_when_a_spawn_raises(self):
        def broken(cmd, cwd, env):
            raise OSError("no python3")
        with self.assertRaises(OSError):
            self.run_cli([], spawn=broken, shm=self.shm)
        self.assertEqual(list(self.shm.iterdir()), [])

    def test_a_module_leaving_entries_in_its_tmpdir_is_a_problem(self):
        """Issue #2423: a serial discover left 77 entries in $TMPDIR per
        run, from three modules no check watched. A child's leftovers
        are its own leak, so any module's is caught where it starts."""
        def leaky(cmd, cwd, env):
            if cmd[-1] == "tests.test_b":
                (Path(env["TMPDIR"]) / "tmpab-wt-other").mkdir()
                (Path(env["TMPDIR"]) / "tmpcd.md").write_text("")
            return 0, PASSING
        code, out = self.run_cli([], spawn=leaky, shm=self.shm)
        self.assertEqual(code, 1)
        lines = out.splitlines()
        self.assertEqual(
            lines[:-1],
            ["tests: tests.test_b left 2 temp entries in its TMPDIR:"
             " tmpab-wt-other, tmpcd.md"])
        self.assertRegex(
            lines[-1],
            r"^tests: 9 tests across 3 modules in \d+\.\ds on 6 workers,"
            r" 1 problem\(s\)$")

    def test_a_long_leak_lists_five_names_and_counts_the_rest(self):
        def leaky(cmd, cwd, env):
            if cmd[-1] == "tests.test_a":
                for n in range(7):
                    (Path(env["TMPDIR"]) / f"tmp{n}").write_text("")
            return 0, PASSING
        code, out = self.run_cli([], spawn=leaky, shm=self.shm)
        self.assertEqual(code, 1)
        self.assertIn(
            "tests: tests.test_a left 7 temp entries in its TMPDIR:"
            " tmp0, tmp1, tmp2, tmp3, tmp4, and 2 more\n", out)

    def test_a_failing_module_that_also_leaks_is_one_problem(self):
        def leaky(cmd, cwd, env):
            if cmd[-1] == "tests.test_b":
                (Path(env["TMPDIR"]) / "tmpx").write_text("")
                return 1, FAILING
            return 0, PASSING
        code, out = self.run_cli([], spawn=leaky, shm=self.shm)
        self.assertEqual(code, 1)
        self.assertIn("tests: tests.test_b failed\n" + FAILING
                      + "tests: tests.test_b left 1 temp entry in its"
                      " TMPDIR: tmpx\n", out)
        self.assertTrue(out.splitlines()[-1].endswith(", 1 problem(s)"))

    def test_a_run_dir_too_deep_to_remove_loses_no_result(self):
        def leaky(cmd, cwd, env):
            (Path(env["TMPDIR"]) / "deep").mkdir()
            return 0, PASSING
        with mock.patch.object(run_tests.shutil, "rmtree", side_effect=RecursionError):
            code, out = self.run_cli([], spawn=leaky, shm=self.shm)
        self.assertEqual(code, 1)
        left, = self.shm.iterdir()
        self.assertIn(f"tests: cannot remove {left}: too deep\n", out)
        self.assertIn("tests: tests.test_b left 1 temp entry in its TMPDIR: deep\n", out)

    def test_an_empty_tmpdir_is_unset_and_uses_the_ram_disk(self):
        code, _ = self.run_cli([], environ={"TMPDIR": ""}, shm=self.shm)
        self.assertEqual(code, 0)
        self.assertEqual(
            {Path(env["TMPDIR"]).parent.parent for env in self.spawn.envs},
            {self.shm})

    def test_a_tmpdir_of_slash_tmp_is_no_choice_and_uses_the_ram_disk(self):
        """Cloud containers export TMPDIR=/tmp, tempfile's own default."""
        code, _ = self.run_cli([], environ={"TMPDIR": "/tmp/"}, shm=self.shm)
        self.assertEqual(code, 0)
        self.assertEqual(
            {Path(env["TMPDIR"]).parent.parent for env in self.spawn.envs},
            {self.shm})

    def test_an_explicit_tmpdir_is_honoured(self):
        code, _ = self.run_cli([], environ={"TMPDIR": "/elsewhere"},
                               shm=self.shm)
        self.assertEqual(code, 0)
        self.assertEqual(self.spawn.envs, [None] * 3)
        self.assertEqual(list(self.shm.iterdir()), [])

    def test_no_ram_disk_means_the_children_inherit(self):
        code, _ = self.run_cli([], shm=self.root / "absent")
        self.assertEqual(code, 0)
        self.assertEqual(self.spawn.envs, [None] * 3)

    def test_an_unwritable_ram_disk_means_the_children_inherit(self):
        self.assertIsNone(run_tests.scratch_base(
            {}, self.shm, access=lambda path, mode: False))


class TestResultCount(unittest.TestCase):
    def test_the_count_is_the_last_ran_line_not_a_quoted_one(self):
        # Issue #1898: a failure report quoting a `Ran 3 tests` line was
        # counted ahead of unittest's own summary.
        out = ("F\n" + "=" * 70 + "\nFAIL: test_x (tests.test_run_tests.T."
               "test_x)\n" + "-" * 70 + "\nAssertionError: 'a' != '...\n"
               "Ran 3 tests in 0.010s\n\nOK\n'\n\n" + "-" * 70
               + "\nRan 41 tests in 0.200s\n\nFAILED (failures=1)\n")
        self.assertEqual(
            run_tests.Result("tests.test_run_tests", 1, out, 0.2).count, 41)


class TestDiscover(TreeCase):
    def test_every_test_module_directly_under_tests_in_module_form(self):
        self.assertEqual(run_tests.discover(self.root),
                         ["tests.test_a", "tests.test_b", "tests.test_c_long"])

    def test_the_live_tree_discovers_this_suite_and_only_real_files(self):
        modules = run_tests.discover(REPO_ROOT)
        self.assertIn("tests.test_run_tests", modules)
        self.assertIn("tests.test_lint", modules)
        for module in modules:
            self.assertTrue(
                (REPO_ROOT / module.replace(".", "/")).with_suffix(".py")
                .is_file(), module)


class TestSchedule(unittest.TestCase):
    MODULES = ["tests.test_a", "tests.test_b", "tests.test_c"]

    def test_longest_first_from_the_timings(self):
        self.assertEqual(
            run_tests.schedule(self.MODULES, {"tests.test_c": 20.5,
                                              "tests.test_a": 1.0,
                                              "tests.test_b": 7.4}),
            ["tests.test_c", "tests.test_b", "tests.test_a"])

    def test_no_timings_means_alphabetical(self):
        self.assertEqual(run_tests.schedule(list(reversed(self.MODULES)), {}),
                         self.MODULES)

    def test_untimed_modules_run_before_the_timed_ones_alphabetically(self):
        self.assertEqual(
            run_tests.schedule(["tests.test_new", "tests.test_a",
                                "tests.test_b"], {"tests.test_a": 2.0}),
            ["tests.test_b", "tests.test_new", "tests.test_a"])


class TestLoadTimings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "timings.json"

    def test_a_committed_file_is_read(self):
        self.path.write_text(json.dumps({"tests.test_a": 1.5}),
                             encoding="utf-8")
        self.assertEqual(run_tests.load_timings(self.path),
                         {"tests.test_a": 1.5})

    def test_absent_is_empty(self):
        self.assertEqual(run_tests.load_timings(self.path), {})

    def test_unreadable_is_empty(self):
        for text in ("not json", "[1, 2]", '{"tests.test_a": "slow"}'):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                self.assertEqual(run_tests.load_timings(self.path), {})
        self.path.write_bytes(b"\xff\xfe")
        self.assertEqual(run_tests.load_timings(self.path), {})


class TestMain(cli_contract.CliContract, TreeCase):
    usage_fragment = "python3 tools/run_tests.py"

    def test_each_module_runs_as_its_own_unittest_child_in_the_root(self):
        code, _ = self.run_cli([])
        self.assertEqual(code, 0)
        self.assertEqual(
            sorted(self.spawn.calls),
            [([sys.executable, "-m", "unittest", module], self.root)
             for module in ("tests.test_a", "tests.test_b",
                            "tests.test_c_long")])

    def test_a_clean_run_prints_the_total_test_count_and_exits_0(self):
        code, out = self.run_cli([])
        self.assertEqual(code, 0)
        self.assertRegex(
            out.splitlines()[-1],
            r"^tests: 9 tests across 3 modules in \d+\.\ds on 6 workers,"
            r" 0 problem\(s\)$")

    def test_a_planted_failure_exits_1_and_names_the_module_then_its_output(
            self):
        spawn = FakeSpawn({"tests.test_b": (1, FAILING)})
        code, out = self.run_cli([], spawn=spawn)
        self.assertEqual(code, 1)
        self.assertIn("tests: tests.test_b failed\n" + FAILING, out)
        self.assertNotIn("tests.test_a failed", out)
        self.assertTrue(out.splitlines()[-1].endswith(", 1 problem(s)"))

    def test_a_child_that_never_reports_a_count_is_a_failure(self):
        spawn = FakeSpawn({"tests.test_a": (0, "Segmentation fault\n")})
        code, out = self.run_cli([], spawn=spawn)
        self.assertEqual(code, 1)
        self.assertIn("tests: tests.test_a failed\nSegmentation fault\n",
                      out)
        self.assertIn("tests: 6 tests across 3 modules", out)

    def test_a_module_that_ran_no_test_is_a_failure(self):
        none = "-" * 70 + "\nRan 0 tests in 0.000s\n\n"
        for tail, expected in (("OK\n", 1), ("NO TESTS RAN\n", 1),
                               ("OK (skipped=2)\n", 0),
                               ("\x1b[32mOK\x1b[0m (\x1b[33mskipped=2\x1b[0m)\n", 0)):
            with self.subTest(tail):
                spawn = FakeSpawn({"tests.test_b": (0, none + tail)})
                code, out = self.run_cli([], spawn=spawn)
                self.assertEqual(code, expected)
                self.assertEqual("tests: tests.test_b failed\n" in out,
                                 bool(expected))

    def test_no_test_module_at_all_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree(Path(tmp))
            timings = Path(tmp) / "tests" / "timings.json"
            timings.write_text('{"tests.test_a": 1.0}', encoding="utf-8")
            self.root = Path(tmp)
            for argv in ([], ["--record"]):
                code, out = self.run_cli(argv)
                self.assertEqual(code, 1)
                self.assertRegex(
                    out, r"^tests: no test module under tests/\n"
                    r"tests: 0 tests across 0 modules in .*, 1 problem\(s\)\n$")
            self.assertEqual(timings.read_text(encoding="utf-8"),
                             '{"tests.test_a": 1.0}')

    def test_skipped_tests_are_counted_by_module(self):
        def ran(tail):
            return (0, "Ran 9 tests in 0.1s\n\nOK (skipped=7)\nRan 3 tests in"
                    " 0.010s\n\n" + tail + "\n")
        _, out = self.run_cli([])
        self.assertNotIn("skipped", out)
        spawn = FakeSpawn({
            "tests.test_a": ran("OK (skipped=2, expected failures=1)"),
            "tests.test_b": ran("OK"),
            # Python 3.14 with FORCE_COLOR=1
            "tests.test_c_long": ran(
                "\x1b[1;31mFAILED\x1b[0m (\x1b[36mexpected failures=1\x1b[0m,"
                " \x1b[33mskipped=12\x1b[0m)")})
        code, out = self.run_cli([], spawn=spawn)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[-2], "tests: 14 test(s) skipped:"
                         " tests.test_a 2, tests.test_c_long 12")
        spawn = FakeSpawn({"tests.test_b": (1, ran("FAILED (failures=1, skipped=1)")[1])})
        self.assertIn("tests: 1 test(s) skipped: tests.test_b 1\n",
                      self.run_cli([], spawn=spawn)[1])

    def test_an_unrecorded_module_is_spawned_before_the_longest_recorded_one(
            self):
        (self.root / "tests" / "timings.json").write_text(
            json.dumps({"tests.test_c_long": 20.0, "tests.test_a": 1.0}),
            encoding="utf-8")
        self.run_cli(["-j", "1"])
        self.assertEqual([cmd[-1] for cmd, _ in self.spawn.calls],
                         ["tests.test_b", "tests.test_c_long",
                          "tests.test_a"])

    def test_unrecorded_modules_are_reported_before_the_summary(self):
        (self.root / "tests" / "timings.json").write_text(
            json.dumps({"tests.test_a": 1.0}), encoding="utf-8")
        code, out = self.run_cli([])
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(
            lines[-2],
            "tests: 2 module(s) have no recorded timing and ran first"
            " (python3 tools/run_tests.py --record refreshes tests/timings.json)")
        self.assertRegex(
            lines[-1],
            r"^tests: 9 tests across 3 modules in \d+\.\ds on 6 workers,"
            r" 0 problem\(s\)$")

    def test_no_timings_file_reports_no_staleness(self):
        _, out = self.run_cli([])
        self.assertNotIn("no recorded timing", out)

    def test_dash_j_overrides_the_cpu_count(self):
        code, out = self.run_cli(["-j", "2"])
        self.assertEqual(code, 0)
        self.assertIn(" on 2 workers,", out.splitlines()[-1])

    def test_the_default_oversubscribes_the_cpu_count_by_half(self):
        # Issue #2397: test_cli, test_charter_replay and
        # test_cli_process_reaping sleep on subprocess timeouts and hold
        # a slot at ~0 CPU, so one worker per core left cores idle.
        for cpus, workers in ((12, 18), (4, 6), (3, 4), (2, 3), (1, 1)):
            with self.subTest(cpus=cpus):
                _, out = self.run_cli([], cpu_count=lambda: cpus)
                self.assertIn(f" on {workers} workers,",
                              out.splitlines()[-1])

    def test_an_unknown_cpu_count_runs_one_worker(self):
        _, out = self.run_cli([], cpu_count=lambda: None)
        self.assertIn(" on 1 workers,", out.splitlines()[-1])

    def test_a_bad_dash_j_prints_usage_and_exits_2(self):
        for argv in (["-j"], ["-j", "x"], ["-j", "0"], ["-j", "-1"]):
            with self.subTest(argv=argv):
                code, out = self.run_cli(argv)
                self.assertEqual(code, 2)
                self.assertIn(self.usage_fragment, out)
        self.assertEqual(self.spawn.calls, [])

    def test_record_writes_the_timings_file_after_a_clean_run(self):
        path = self.root / "tests" / "timings.json"
        code, _ = self.run_cli(["--record"])
        self.assertEqual(code, 0)
        timings = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(sorted(timings),
                         ["tests.test_a", "tests.test_b", "tests.test_c_long"])
        for value in timings.values():
            self.assertIsInstance(value, float)

    def test_record_leaves_the_timings_alone_after_a_failure(self):
        path = self.root / "tests" / "timings.json"
        path.write_text('{"tests.test_a": 1.0}', encoding="utf-8")
        spawn = FakeSpawn({"tests.test_b": (1, FAILING)})
        code, _ = self.run_cli(["--record"], spawn=spawn)
        self.assertEqual(code, 1)
        self.assertEqual(path.read_text(encoding="utf-8"),
                         '{"tests.test_a": 1.0}')


if __name__ == "__main__":
    unittest.main()
