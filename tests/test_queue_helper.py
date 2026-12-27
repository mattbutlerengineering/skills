"""Unit tests for tools/queue_helper.py."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
import queue_helper as qh  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class TestQueueHelper(unittest.TestCase):
    def test_check_profile_flags_unknown_and_missing_hooks(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / "implement-queue.md"
            prof.write_text("---\nbogus_key: 1\n---\n\n## bogus_hook\n", encoding="utf-8")
            code, out = cli_contract.capture(
                qh.main, ["check-profile", str(prof), "--skill-root", str(ROOT), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            self.assertIn("bogus_key", data["unknown_keys"])
            self.assertIn("bogus_hook", data["unknown_hooks"])
            self.assertIn("verdict", data["missing_hooks"])

    def test_parse_verdict(self):
        body = (
            "Head: abcdef123456\n"
            "reviewer-verdict: flag (score 5.5/10)\n"
            "specialist-verdict: block\n\n"
            "## Issues\n\n- Missing null check\n- Flaky assertion\n"
        )
        res = qh.parse_verdict(body)
        self.assertEqual(res["head"], "abcdef123456")
        self.assertEqual(res["reviewer_verdict"], "flag")
        self.assertEqual(res["score"], 5.5)
        self.assertTrue(res["blocked"])
        self.assertEqual(res["issues"], ["Missing null check", "Flaky assertion"])

    def test_classify_ci_environment_patch_and_ambiguous(self):
        self.assertEqual(qh.classify_ci("HTTP 503 service unavailable")["classification"], "environment")
        self.assertEqual(qh.classify_ci("AssertionError: 1 != 2")["classification"], "patch")
        self.assertEqual(qh.classify_ci("HTTP 503 and AssertionError")["classification"], "ambiguous")
        self.assertEqual(qh.classify_ci("weird crash")["classification"], "ambiguous")

    def test_batch_plan_respects_priority_deps_and_file_overlap(self):
        issues = [
            {"number": 10, "title": "Low", "labels": ["p2"], "body": "Touches `src/a.py`"},
            {"number": 11, "title": "High", "labels": ["p1"], "body": "Touches `src/a.py`"},
            {"number": 12, "title": "Blocked", "labels": ["p1"], "body": "Depends on: #11\nTouches `src/b.py`"},
            {"number": 13, "title": "Free", "labels": ["p2"], "body": "Touches `src/c.py`"},
        ]
        plan = qh.batch_plan(issues, priorities=("p1", "p2"), max_items=3)
        self.assertEqual([i["number"] for i in plan["selected"]], [11, 13])
        skipped = {s["number"]: s["reason"] for s in plan["skipped"]}
        self.assertIn("overlap", skipped[10])
        self.assertIn("dep", skipped[12])

    def test_classify_ci_never_calls_a_patch_failure_environment(self):
        for text in ("lint: 12 problem(s)", "drift: 30 problem(s)",
                     "FAIL: test_x (tests.test_x)", "error TS2322: Type 'string'"):
            with self.subTest(text=text):
                self.assertEqual(qh.classify_ci(text)["classification"], "patch")
                self.assertEqual(
                    qh.classify_ci(f"{text}\nconnection timed out")["classification"], "ambiguous")

    def test_classify_ci_reads_status_codes_not_bare_numbers(self):
        for text in ("API rate limited", "returned error: 503", "status code 502", "504 Gateway Timeout"):
            with self.subTest(text=text):
                self.assertEqual(qh.classify_ci(text)["classification"], "environment")
        self.assertEqual(qh.classify_ci("ran 502 tests")["classification"], "ambiguous")

    def test_parse_verdict_malformed_score_and_word(self):
        res = qh.parse_verdict("reviewer-verdict: pass (score 8.5.1/10)")
        self.assertEqual((res["reviewer_verdict"], res["score"]), ("pass", None))
        self.assertIsNone(qh.parse_verdict("reviewer-verdict: passing")["reviewer_verdict"])

    def _selected(self, *bodies):
        issues = [{"number": n, "body": body} for n, body in enumerate(bodies, 1)]
        return [i["number"] for i in qh.batch_plan(issues, max_items=9)["selected"]]

    def test_batch_plan_reads_dependencies_as_people_write_them(self):
        for body in ("**Depends on:** #2", "Depends on #2", "Depends on: #9 and #2",
                     "Depends on: #9, and #2", "Depends on: [#9](https://x/9), [#2](https://x/2)",
                     "Depends on:\n- #9\n- #2"):
            with self.subTest(body=body):
                self.assertEqual(self._selected(body, "free"), [2])

    def test_batch_plan_reports_dependencies_it_cannot_see(self):
        plan = qh.batch_plan([{"number": 1, "body": "Depends on: #9, #8"}, {"number": 2}])
        self.assertEqual([i["unverified_deps"] for i in plan["selected"]], [[8, 9], []])

    def test_batch_plan_sees_the_same_file_written_differently(self):
        for one, other in (("README.md", "README.md"), ("Makefile", "Makefile"),
                           ("a/b.py:12", "a/b.py"), ("./a/b.py", "a/b.py:3-9"),
                           ("a/b.py#L4-L9", "a/b.py"), ("src/pay/", "src/pay/x.py"),
                           ("src/pay/x.py", "src/"), ("app/[id]/page.tsx", "app/[id]/page.tsx")):
            with self.subTest(one=one, other=other):
                self.assertEqual(self._selected(f"`{one}`", f"`{other}`"), [1])
        for one, other in (("os.path", "os.path"), ("src/pay/", "src/payments/x.py")):
            with self.subTest(one=one, other=other):
                self.assertEqual(self._selected(f"`{one}`", f"`{other}`"), [1, 2])

    def test_usage_error(self):
        code, out = cli_contract.capture(qh.main, [])
        self.assertEqual(code, 2)
        self.assertIn("queue-helper: usage:", out)


if __name__ == "__main__":
    unittest.main()
