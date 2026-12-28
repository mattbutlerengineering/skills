"""tests/linear_time.py: the CPU-time limit of the speed tests."""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linear_time  # noqa: E402


class TestQuick(unittest.TestCase):
    def test_time_spent_waiting_is_not_counted(self):
        with linear_time.quick(0.1):
            time.sleep(0.2)

    def test_work_past_the_limit_fails_and_says_how_much(self):
        with self.assertRaisesRegex(AssertionError, r"^took 0\.\d\d s of CPU time, over the limit of 0\.05 s$"):
            with linear_time.quick(0.05):
                started = time.process_time()
                while time.process_time() - started < 0.06:
                    pass

    def test_a_failure_inside_is_the_one_reported(self):
        with self.assertRaisesRegex(ValueError, "^a$"), linear_time.quick(0):
            raise ValueError("a")


if __name__ == "__main__":
    unittest.main()
