"""tests/linear_time.py: the CPU-time limit of the speed tests."""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linear_time  # noqa: E402


def burn(seconds):
    started = time.process_time()
    while time.process_time() - started < seconds:
        pass


class TestQuick(unittest.TestCase):
    def test_time_spent_waiting_is_not_counted(self):
        with linear_time.quick(0.1):
            time.sleep(0.2)

    def test_work_past_the_limit_fails_and_says_how_much(self):
        with mock.patch.object(linear_time, "slowdown", return_value=1.0):
            with self.assertRaisesRegex(AssertionError, r"^took 0\.\d\d s of CPU time, over the limit of 0\.05 s$"):
                with linear_time.quick(0.05):
                    burn(0.06)

    def test_a_slow_machine_gets_a_wider_limit_but_not_any(self):
        for slow, work, passes in ((4.0, 0.06, True), (1.1, 0.12, False), (0.2, 0.06, False), (1000.0, 0.9, False)):
            with self.subTest(slow=slow), mock.patch.object(linear_time, "slowdown", return_value=slow):
                try:
                    with linear_time.quick(0.05):
                        burn(work)
                    passed = True
                except AssertionError as err:
                    passed = False
                    if slow > 1:
                        self.assertRegex(str(err), r"over the limit of 0\.05 s, and of 0\.\d+ s for a machine this slow$")
                self.assertEqual(passed, passes)

    def test_the_machine_is_measured_only_when_the_limit_is_passed(self):
        with mock.patch.object(linear_time, "slowdown", side_effect=ZeroDivisionError), linear_time.quick(5):
            pass

    def test_the_machine_is_measured_in_a_moment(self):
        started = time.process_time()
        self.assertGreater(linear_time.slowdown(), 0)
        self.assertLess(time.process_time() - started, 5)

    def test_a_failure_inside_is_the_one_reported(self):
        with self.assertRaisesRegex(ValueError, "^a$"), linear_time.quick(0):
            raise ValueError("a")


if __name__ == "__main__":
    unittest.main()
