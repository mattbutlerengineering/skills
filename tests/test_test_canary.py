"""test_canary.py — offline vacuous-test canary tests.

Exercises target selection, survivor/error reporting, CLI exit codes
through an injected probe, and real child-process isolation against a
temporary module fixture (proving killed vs survived vs error without
ever mutating repo files).
"""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import test_canary

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402


class TestSelectTargets(unittest.TestCase):
    REGISTRY = (
        ("alpha", "ITEMS", ("tests.test_alpha",)),
        ("beta", "RULES", ("tests.test_beta",)),
    )

    def test_empty_spec_returns_full_registry(self):
        chosen, problems = test_canary.select_targets([], self.REGISTRY)
        self.assertEqual(chosen, list(self.REGISTRY))
        self.assertEqual(problems, [])

    def test_filters_by_module_dot_attr(self):
        chosen, problems = test_canary.select_targets(
            ["beta.RULES"], self.REGISTRY)
        self.assertEqual(chosen, [("beta", "RULES", ("tests.test_beta",))])
        self.assertEqual(problems, [])

    def test_unknown_target_returns_problem(self):
        chosen, problems = test_canary.select_targets(
            ["nope.MISSING"], self.REGISTRY)
        self.assertEqual(chosen, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("canary: unknown target 'nope.MISSING'", problems[0])


class TestRunCanary(unittest.TestCase):
    REGISTRY = (
        ("alpha", "ITEMS", ("tests.test_alpha",)),
        ("beta", "RULES", ("tests.test_beta",)),
    )

    def test_all_killed_produces_zero_problems(self):
        def fake_probe(root, mod, attr, tests):
            return {"status": "killed", "tests_run": 5, "failures": 2,
                    "errors": 0}
        outcomes, problems = test_canary.run_canary(
            Path("."), self.REGISTRY, probe=fake_probe, workers=1)
        self.assertEqual(len(outcomes), 2)
        self.assertEqual(problems, [])

    def test_survivor_becomes_a_vacuous_coverage_problem(self):
        def fake_probe(root, mod, attr, tests):
            if mod == "beta":
                return {"status": "survived", "tests_run": 7, "failures": 0,
                        "errors": 0}
            return {"status": "killed", "tests_run": 5, "failures": 1,
                    "errors": 0}
        _, problems = test_canary.run_canary(
            Path("."), self.REGISTRY, probe=fake_probe, workers=1)
        self.assertEqual(problems, [
            "canary: beta.RULES SURVIVED empty (7 test(s) still passed)"
            " — vacuous test coverage"])

    def test_probe_error_fails_closed(self):
        def fake_probe(root, mod, attr, tests):
            return {"status": "error", "detail": "zero tests ran"}
        _, problems = test_canary.run_canary(
            Path("."), self.REGISTRY[:1], probe=fake_probe, workers=1)
        self.assertEqual(problems, [
            "canary: alpha.ITEMS probe error: zero tests ran"])


class TestMain(unittest.TestCase):
    REGISTRY = (("alpha", "ITEMS", ("tests.test_alpha",)),)

    def test_exits_zero_when_all_killed(self):
        code, out = cli_contract.capture(
            test_canary.main, ["--workers", "1"], root=Path("."),
            registry=self.REGISTRY,
            probe=lambda r, m, a, t: {"status": "killed", "tests_run": 3,
                                      "failures": 1, "errors": 0})
        self.assertEqual(code, 0)
        self.assertIn("KILLED   alpha.ITEMS", out)
        self.assertIn("canary: 1 collection(s), 0 problem(s)", out)

    def test_exits_one_on_survivor(self):
        code, out = cli_contract.capture(
            test_canary.main, ["--workers", "1"], root=Path("."),
            registry=self.REGISTRY,
            probe=lambda r, m, a, t: {"status": "survived", "tests_run": 4,
                                      "failures": 0, "errors": 0})
        self.assertEqual(code, 1)
        self.assertIn("SURVIVED alpha.ITEMS", out)
        self.assertIn("canary: 1 collection(s), 1 problem(s)", out)

    def test_invalid_workers_exits_two(self):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            code = test_canary.main(["--workers", "0"], registry=self.REGISTRY)
        self.assertEqual(code, 2)
        self.assertIn("--workers must be >= 1", err.getvalue())


class TestSubprocessIsolation(unittest.TestCase):
    """Real child execution against a temp tree: proves killed, survived,
    and non-collection error end to end without touching repo files."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "tools").mkdir()
        (self.root / "tests").mkdir()
        (self.root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (self.root / "tools" / "sample.py").write_text(
            "REAL = ('a', 'b')\n"
            "UNUSED = ('x', 'y')\n"
            "SCALAR = 42\n",
            encoding="utf-8")
        (self.root / "tests" / "test_sample.py").write_text(
            "import unittest\n"
            "import sample\n"
            "class T(unittest.TestCase):\n"
            "    def test_real_nonempty(self):\n"
            "        self.assertIn('a', sample.REAL)\n",
            encoding="utf-8")

    def test_detects_killed_survived_and_error_in_real_children(self):
        killed = test_canary.probe_subprocess(
            self.root, "sample", "REAL", ("tests.test_sample",))
        self.assertEqual(killed["status"], "killed")
        self.assertEqual(killed["failures"], 1)

        survived = test_canary.probe_subprocess(
            self.root, "sample", "UNUSED", ("tests.test_sample",))
        self.assertEqual(survived["status"], "survived")
        self.assertEqual(survived["tests_run"], 1)

        bad = test_canary.probe_subprocess(
            self.root, "sample", "SCALAR", ("tests.test_sample",))
        self.assertEqual(bad["status"], "error")
        self.assertIn("not a collection", bad["detail"])


    def error(self, *test_modules):
        found = test_canary.probe_subprocess(self.root, "sample", "REAL", test_modules)
        self.assertEqual(found["status"], "error", found)
        return found["detail"]

    def test_tests_that_fail_anyway_prove_nothing(self):
        path = self.root / "tests" / "test_sample.py"
        path.write_text(path.read_text(encoding="utf-8") + "    def test_broken(self):\n        self.assertEqual(sample.SCALAR, 41)\n",
                        encoding="utf-8")
        self.assertEqual(self.error("tests.test_sample"),
                         "the tests fail with the collection intact too: 1 failure(s), 0 error(s) — AssertionError: 42 != 41")

    def test_a_reason_holds_no_colour(self):
        (self.root / "tests" / "test_sample.py").write_text(
            "import os\nraise ValueError(os.environ.get('PYTHON_COLORS'), os.environ.get('KEPT'))\n", encoding="utf-8")
        with mock.patch.dict(os.environ, FORCE_COLOR="1", PYTHON_COLORS="1", KEPT="x"):
            self.assertRegex(self.error("tests.test_sample"), r" — ValueError: \('0', 'x'\)$")

    def test_a_test_module_that_does_not_load_proves_nothing(self):
        for modules in (("tests.test_gone",), ("tests.test_sample", "tests.test_gone"), ("gone.test_x",)):
            with self.subTest(modules):
                self.assertRegex(self.error(*modules), r"^the tests fail with the collection intact too: 0 failure\(s\), 1 error\(s\) — .*(gone|test_gone)")
        (self.root / "tests" / "test_early.py").write_text("import sample\nFIRST = sample.REAL[5]\n", encoding="utf-8")
        self.assertIn("IndexError: tuple index out of range", self.error("tests.test_early"))

    def test_a_module_that_only_loads_with_the_collection_is_killed(self):
        (self.root / "tests" / "test_first.py").write_text(
            "import unittest\nimport sample\nFIRST = sample.REAL[0]\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n",
            encoding="utf-8")
        self.assertEqual(test_canary.probe_subprocess(self.root, "sample", "REAL", ("tests.test_first",))["status"], "killed")


class TestRegistryIntegrity(unittest.TestCase):
    """Every registered collection in test_canary.COLLECTIONS names a real
    collection and real test modules."""

    ROOT = Path(__file__).resolve().parent.parent

    def test_every_entry_points_at_existing_module_and_tests(self):
        self.assertTrue(test_canary.COLLECTIONS)
        for mod, attr, test_mods in test_canary.COLLECTIONS:
            with self.subTest(target=f"{mod}.{attr}"):
                self.assertTrue((self.ROOT / "tools" / f"{mod}.py").is_file())
                self.assertTrue(test_mods)
                for tm in test_mods:
                    rel = tm.replace(".", "/") + ".py"
                    self.assertTrue((self.ROOT / rel).is_file(), rel)


if __name__ == "__main__":
    unittest.main()
