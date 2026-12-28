"""Every product adapter that shells out reads the child's output as UTF-8.

`text=True` alone decodes with the locale's codec, so under an ASCII locale
a gh or git line holding an em dash (issue titles, commit subjects, paths)
raised a UnicodeDecodeError that CLI_FAILURES does not name, and under a
Latin-1 locale it read as mojibake. The repo's other I/O passes
encoding="utf-8" everywhere; these adapters are the subprocess half of the
same convention. The probe runs in a child interpreter with UTF-8 mode and
locale coercion switched off, because the test runner's own locale is the
one thing the assertion must not depend on.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DASH = chr(0x2014)

# Run in the child: each entry maps an adapter to the text it returned for
# a program that wrote an em dash as UTF-8 bytes.
PROBE = r"""
import atexit, json, os, shutil, stat, sys, tempfile
sys.path.insert(0, sys.argv[1])
import cli, reap_worktrees

EMIT = "import sys; sys.stdout.buffer.write(chr(0x2014).encode('utf-8'))"
ECHO = ("import sys; sys.stdout.buffer.write("
        "sys.stdin.buffer.read())")
argv = [sys.executable, "-c", EMIT]
scratch = tempfile.mkdtemp()
atexit.register(shutil.rmtree, scratch, True)
script = os.path.join(scratch, "fakebin")
with open(script, "w", encoding="utf-8") as handle:
    handle.write("#!/bin/sh\nprintf '\\342\\200\\224'\n")
os.chmod(script, os.stat(script).st_mode | stat.S_IXUSR)
out = {
    "cli.runner stdout": cli.runner(sys.executable)(["-c", EMIT]).stdout,
    "cli.runner stdin": cli.runner(sys.executable)(
        ["-c", ECHO], input=chr(0x2014)).stdout,
    "cli.version": cli.version(script),
    "reap_worktrees.run": reap_worktrees.run(argv).stdout,
}
print(json.dumps(out))
"""


class TestAdaptersReadUtf8UnderAnAsciiLocale(unittest.TestCase):
    def test_every_adapter_returns_the_em_dash_intact(self):
        env = {**os.environ, "PYTHONUTF8": "0",
               "PYTHONCOERCECLOCALE": "0", "LC_ALL": "C", "LANG": "C"}
        env.pop("PYTHONIOENCODING", None)
        run = subprocess.run([sys.executable, "-c", PROBE, str(ROOT / "tools")],
                             capture_output=True, env=env)
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
        got = json.loads(run.stdout.decode("ascii"))
        self.assertEqual(len(got), 4)
        self.assertEqual(got, {name: DASH for name in got})


class TestOutputThatTheEncodingCannotHold(unittest.TestCase):
    """Windows writes a pipe in an older code page, cp1252 for one, with the
    `surrogateescape` handler. A tool that prints an arrow there ended in a
    traceback, and exit 1 with it, which reads as "problems found"."""

    TEXT = "\u2192 \u65e5\u672c caf\u00e9"

    def run_tool(self, *argv, encoding):
        env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": encoding}
        return subprocess.run([sys.executable, *argv], capture_output=True, env=env)

    def test_the_character_is_escaped_and_the_exit_code_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "docs").mkdir()
            (Path(tmp) / "docs" / "backlog.md").write_text(
                f"- {self.TEXT} (from: feature:a)\n", encoding="utf-8")
            for encoding, text in (("cp1252:surrogateescape", "\\u2192 \\u65e5\\u672c caf\u00e9"),
                                   ("cp1252", "\\u2192 \\u65e5\\u672c caf\u00e9"),
                                   ("ascii", "\\u2192 \\u65e5\\u672c caf\\xe9"),
                                   ("utf-8", self.TEXT)):
                with self.subTest(encoding):
                    run = self.run_tool(str(ROOT / "tools" / "pipeline.py"), "backlog", "list", tmp, encoding=encoding)
                    self.assertEqual((run.returncode, run.stderr), (0, b""))
                    self.assertIn(text, run.stdout.decode(encoding.partition(":")[0]))

    def test_a_choice_the_user_made_is_kept(self):
        code = "import sys; sys.path.insert(0, sys.argv[1]); import cli; print(sys.stdout.errors)"
        run = self.run_tool("-c", code, str(ROOT / "tools"), encoding="ascii:replace")
        self.assertEqual(run.stdout.decode().strip(), "replace")

    def test_a_byte_that_was_not_text_is_still_written_as_it_was(self):
        code = "import sys; sys.path.insert(0, sys.argv[1]); import cli; print('\\udce9\\u2192\\udce9x')"
        for encoding, out in (("cp1252:surrogateescape", b"\xe9\\u2192\xe9x"), ("ascii:surrogateescape", b"\xe9\\u2192\xe9x"),
                              ("utf-8:surrogateescape", b"\xe9\xe2\x86\x92\xe9x"), ("utf-8", b"\\udce9\xe2\x86\x92\\udce9x")):
            with self.subTest(encoding):
                run = self.run_tool("-c", code, str(ROOT / "tools"), encoding=encoding)
                self.assertEqual((run.returncode, run.stdout.strip()), (0, out))

    def test_a_stream_that_is_not_a_file_is_left_alone(self):
        code = ("import io, sys, types; sys.path.insert(0, sys.argv[1]); sys.stdout = {}; import cli;"
                " cli.runner")
        for stream in ("io.StringIO()", "None", "types.SimpleNamespace(errors='strict', flush=str)"):
            with self.subTest(stream):
                run = self.run_tool("-c", code.format(stream), str(ROOT / "tools"), encoding="ascii")
                self.assertEqual((run.returncode, run.stderr), (0, b""))


if __name__ == "__main__":
    unittest.main()
