"""worker_context reads one subagent transcript and reports the worker's
peak context and compaction count (#2404). A value the transcript does not
carry is null, never an estimated or a false zero."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import worker_context


def reply(fresh, written, read, output):
    return {"type": "assistant", "message": {"usage": {
        "input_tokens": fresh, "cache_creation_input_tokens": written,
        "cache_read_input_tokens": read, "output_tokens": output}}}


def boundary(pre):
    return {"type": "system", "subtype": "compact_boundary",
            "compactMetadata": {"trigger": "auto", "preTokens": pre}}


class WorkerContext(unittest.TestCase):
    def run_main(self, rows=None, argv=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent-a1.jsonl"
            if rows is not None:
                path.write_text("".join(
                    (row if isinstance(row, str) else json.dumps(row)) + "\n"
                    for row in rows), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = worker_context.main(
                    [str(path)] if argv is None else argv)
            return code, out.getvalue().replace(str(path), "T")

    def report(self, rows):
        code, out = self.run_main(rows)
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def test_peak_is_the_largest_request_not_the_sum(self):
        self.assertEqual(
            self.report([reply(1, 20, 300, 4), reply(2, 30, 4000, 5),
                         reply(1, 1, 10, 1)]),
            {"peak_context_tokens": 4037, "compactions": 0})

    def test_compactions_are_counted_and_pre_tokens_can_be_the_peak(self):
        self.assertEqual(
            self.report([reply(1, 0, 100, 1), boundary(9000),
                         reply(1, 0, 50, 1), boundary(8000)]),
            {"peak_context_tokens": 9000, "compactions": 2})

    def test_no_usage_reports_null_for_both_never_zero(self):
        self.assertEqual(
            self.report([{"type": "user"}, "[1]", "not json"]),
            {"peak_context_tokens": None, "compactions": None})

    def test_malformed_values_are_skipped(self):
        self.assertEqual(
            self.report([
                {"type": "assistant", "message": "text"},
                {"type": "assistant", "message": {"usage": {
                    "input_tokens": "9", "output_tokens": True}}},
                reply(1, 2, 3, 4),
                {"subtype": "compact_boundary", "compactMetadata": None}]),
            {"peak_context_tokens": 10, "compactions": 1})

    def test_a_missing_transcript_is_a_problem(self):
        self.assertEqual(self.run_main(),
                         (1, "worker-context: no transcript at T\n"))

    def test_usage_and_help(self):
        for argv, expected in (([], 2), (["a", "b"], 2), (["--help"], 0)):
            with self.subTest(argv=argv):
                code, out = self.run_main(argv=argv)
                self.assertEqual(code, expected)
                self.assertIn("usage", out)

    def test_the_skill_hands_both_fields_to_the_telemetry_hook(self):
        text = (ROOT / "skills/implement-queue/references/worker-finish.md"
                ).read_text(encoding="utf-8")
        for name in ("peak_context_tokens", "compactions",
                     "tools/worker_context.py"):
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()
