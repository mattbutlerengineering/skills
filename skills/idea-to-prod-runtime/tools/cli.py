#!/usr/bin/env python3
"""cli: the shared adapter over an external CLI and local files (ADR-0037).

A tool that shells out to a binary turns its failures into problem
strings. The failure vocabulary (CLI_FAILURES) and its one-line form
(detail) live here once; each caller keeps its own problem-string label.
runner makes a stdout port over a binary, gh_runner is the one over gh,
and tests inject a fake so they never touch a real CLI. gh_read is the
whole gh read above it: run, catch, parse, shape-check, window, prefix.

The harness half (ADR-0053): child_env nests a harness under Claude Code,
version is a provenance probe, decode_events is the one JSON-lines decode
every harness stream shares, and harness_run is the spawn-watch-reap
lifecycle of a `-p` child (own process group, drain-after-exit reader,
unconditional group kill). harness_run is POSIX-only (select on pipes,
os.killpg).

report is the caller half of the problem-string contract: print the
problems, print `<label>: N problem(s)` with a computed count, return the
exit code (ADR-0051). read_file is the guarded local-file read (ADR-0075):
unreadable, undecodable, unparsable, or the wrong top-level shape is an
unlabelled problem string, and absence is left to the caller.
project_root is the root a tool reads when it is given none. Importing this
module makes stdout escape a character its encoding lacks.
"""
import codecs
import contextlib
import json
import math
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
from collections import namedtuple
from pathlib import Path


def _escape(err):
    """The `surrogateescape` handler, with an escape for each character it
    would raise for."""
    one = UnicodeEncodeError(err.encoding, err.object, err.start, err.start + 1, err.reason)
    try:
        return codecs.lookup_error("surrogateescape")(one)
    except UnicodeEncodeError:
        return codecs.lookup_error("backslashreplace")(one)


# Almost every tool that prints imports this module, and a repo's own text may
# hold a character the output's encoding cannot (an arrow, in cp1252): escape
# it, not end in a traceback whose exit code 1 reads as "problems found".
# `surrogateescape` is Python's own choice on Windows and in the C locale.
codecs.register_error("cli.escape", _escape)
_ERRORS = {"strict": "backslashreplace", "surrogateescape": "cli.escape"}
if getattr(sys.stdout, "errors", None) in _ERRORS and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors=_ERRORS[sys.stdout.errors])

# A failed or missing binary raises one of these, as does one that
# outlives its runner's timeout, or whose output is not UTF-8 (runner
# decodes strictly: a Latin-1 file at a ref, a non-UTF-8 path from
# `diff -z`); callers turn that into a label-prefixed problem string
# instead of a traceback.
# one-owner: release_due.FAILURES (ADR-0091) — release_due is root-only and avoids importing mirrored cli.py
CLI_FAILURES = (subprocess.CalledProcessError, subprocess.TimeoutExpired,
                OSError, UnicodeDecodeError)


def finite(number):
    """True when `number` is a finite float or converts to one: an int
    too large for a float makes math.isfinite raise OverflowError, and
    any sum of it with a float raises too, so it is not a cost."""
    try:
        return math.isfinite(number)
    except OverflowError:
        return False

def child_env():
    """The environment for a harness child process: the caller's environ
    minus CLAUDECODE, so an eval run or charter replay can nest
    `claude -p` inside a Claude Code session — the guard exists for
    interactive terminal conflicts, not child runs. Returns a copy;
    mutating it never touches os.environ."""
    return {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}


def detail(err, every_line=False):
    """One-line detail for a failed CLI call's problem string: the
    command's own stderr when it ran, else the OS error (e.g. the binary
    not installed). Its last line by default; with every_line, every
    non-blank line, stripped and joined on " | ", for a command like git
    merge whose reason sits above "Aborting" (#726)."""
    stderr = getattr(err, "stderr", None) or ""
    if isinstance(stderr, bytes):
        # subprocess.run attaches a timed-out child's output undecoded,
        # even in text mode.
        stderr = stderr.decode("utf-8", errors="replace")
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    if not lines:
        return str(err)
    return " | ".join(lines if every_line else lines[-1:])


def report(label, problems, prefix="", suffix=""):
    """The caller half of the problem-string contract (the checker half
    is CLAUDE.md's: checkers return label-prefixed problem strings).
    Print each problem, then the summary every tool's main ends with —
    `<label>: <prefix><N> problem(s)<suffix>`, the count always computed
    from the list, never a hand-typed literal — and return the exit code
    (1 with problems, else 0). Printing and code computation only, never
    sys.exit: mains return this to their __main__ sys.exit, the way
    every tool is already structured. The two decorations are the two
    observed in shipped summaries, one on each side of the count —
    prefix carries sweeps' `N issue(s) filed, ` clause, suffix lint's
    ` across N skills` coda."""
    for problem in problems:
        print(problem)
    print(f"{label}: {prefix}{len(problems)} problem(s){suffix}")
    return 1 if problems else 0


def version(binary):
    """The binary's --version line, or None when the probe fails.

    Provenance metadata for results snapshots, not a dependency check —
    a missing or hanging binary must never turn the probe into a crash,
    so failure is None rather than a CLI_FAILURES raise.
    """
    try:
        proc = subprocess.run([binary, "--version"], capture_output=True,
                              text=True, encoding="utf-8", timeout=15)
        return proc.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def decode_events(lines):
    """Decode an iterable of JSON-lines into event dicts. Blank and
    undecodable lines, and JSON that is no object, are skipped — harness streams interleave noise
    with events, and a half-written trailing line must not abort the
    run. The one decode every harness stream shares (ADR-0053); the
    per-harness registry (trigger_eval.HARNESSES) names it so recorders
    and runners cannot fork their own copies."""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):  # ADR-0075's parse guard
            continue
        if isinstance(event, dict):
            yield event


class EventStream:
    """Decoded JSON-lines events from a live harness pipe, until the
    process exits AND its buffered output is drained, the stream closes,
    or timeout elapses. `timed_out` flips True when the reader abandoned
    the run on the clock — how a consumer that read the stream to its
    end tells a completed run from a truncated one.

    The drain-after-exit order is load-bearing: a harness that writes its
    whole stream and exits within milliseconds is often dead before the
    reader's first poll, and breaking on exit alone silently drops
    whatever is still in the pipe — a fired run scores 'none' (observed
    as a CI-only flake in the fake-harness suite). After exit the reader
    stops the first time the pipe reads empty, so an orphaned child
    holding the write end open but idle costs nothing; one that keeps
    writing is bounded by the overall timeout. A trailing line with no
    newline is dropped — harness streams are newline-terminated."""

    def __init__(self, process, timeout):
        self.timed_out = False
        self._iter = decode_events(self._lines(process, timeout))

    def __iter__(self):
        return self._iter

    def _lines(self, process, timeout):
        start_time = time.monotonic()
        buffer = ""
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while True:
            if time.monotonic() - start_time >= timeout:
                self.timed_out = True
                return
            exited = process.poll() is not None
            ready, _, _ = select.select([process.stdout], [], [],
                                        0 if exited else 1.0)
            if not ready:
                if exited:
                    return
                continue

            chunk = os.read(process.stdout.fileno(), 8192)
            if not chunk:
                return
            buffer += decoder.decode(chunk)

            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                yield line


@contextlib.contextmanager
def harness_run(cmd, cwd, timeout, env=None, spawn=None):
    """Run a harness command in its own process group and yield its
    EventStream; on the way out, SIGKILL the whole group unconditionally
    — early detection returns before the CLI exits, and a dead leader's
    grandchildren keep the group alive and would otherwise outlive the
    run (burning API budget). start_new_session makes the leader's pid
    the pgid, and the kernel keeps that pgid alive while any grandchild
    survives, so the group is signalled whether the leader is running,
    exited with survivors, or setpgid itself away (the leader-only kill
    covers the last; an empty group's lookup failure is swallowed). The
    pipe is closed after the wait, so no fd leaks per run.

    env defaults to child_env(); spawn is the injectable substitute
    (tests pass a fake instead of monkeypatching subprocess). A spawn
    that never starts raises straight into the caller's catch — there
    is nothing to clean up."""
    process = (spawn or subprocess.Popen)(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=cwd,
        env=child_env() if env is None else env,
        start_new_session=True,
    )
    try:
        yield EventStream(process, timeout)
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            # Group empty (then Popen.kill is a no-op — poll already
            # recorded the exit) or a leader that setpgid itself out
            # of the group; the leader-only kill covers the latter.
            process.kill()
        process.wait()
        process.stdout.close()


def write_atomic(path, text):
    """Replace PATH's contents with TEXT in one rename, so a concurrent
    reader sees the old file or the new one, never a truncated one, and
    a crash mid-write leaves the old file whole. The temp file sits in
    PATH's own directory (os.replace cannot cross filesystems), takes
    the target's mode — or, for a new file, the umask default, not the
    0600 NamedTemporaryFile creates — and is removed if anything fails.
    Raises OSError like write_text; the caller words it.

    A symlink (or a path through one) is written THROUGH: the rename
    lands on the real file, so `CLAUDE.md -> AGENTS.md` keeps its link
    and both names see the new text."""
    path = Path(os.path.realpath(path))
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=path.parent, delete=False,
                prefix=f".{path.name}.") as handle:
            temp = handle.name
            handle.write(text)
        try:
            mode = path.stat().st_mode & 0o7777
        except FileNotFoundError:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        if temp:
            Path(temp).unlink(missing_ok=True)
        raise


def append_line(path, line):
    """Append LINE and its newline to PATH, creating it. When the file
    already ends without a newline (a hand edit, an editor that strips
    the last one) the new line starts on its own: written straight on,
    it would fuse onto the last row and leave one line of invalid JSON
    in a JSONL ledger, unreadable for every later reader."""
    with open(path, "ab+") as handle:
        lead = b""
        if handle.seek(0, os.SEEK_END):
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                lead = b"\n"
        handle.write(lead + line.encode("utf-8") + b"\n")


def read_file(path, shown, kind):
    """(value, problem) for one local file — the guarded read every
    reader of a repo file shares (ADR-0075). kind is what the caller
    needs back: str (the text), dict (a JSON object) or list (a JSON
    array). Any other kind is a ValueError at the call, before the file
    is touched: a slip in the caller, never a failure of the file.

    (None, None) when no regular file is at path: absence is a fact, not
    an error, and each caller keeps its own meaning for it (a "missing"
    problem, an empty result, a skip).
    Otherwise exactly one of the pair is None: value is an instance of
    kind, or problem is one unlabelled string naming the file as
    `shown`, which the caller prefixes with its own label (ADR-0051):

      cannot read <shown>: <err>        any OSError; bytes that are not
                                        UTF-8, when kind is str
      <shown> is not valid JSON: <err>  a parse failure; bytes that are
                                        not UTF-8, when kind is JSON
      <shown> is not a JSON object      kind dict, any other top level
      <shown> is not a JSON array       kind list, any other top level

    A byte order mark, which some Windows editors write first, is no
    part of a text; a JSON file that starts with one is not valid.

    Never raises for a local-file failure: the existence check sits
    inside the guard because Path.is_file raises PermissionError under
    an unsearchable parent before Python 3.14, and the parse guard takes
    ValueError and RecursionError, not JSONDecodeError alone, because an
    integer literal past the interpreter's digit limit and nesting past
    its recursion limit raise those. A reader whose shape wording or
    null wording is its own does not adopt: it gets its missing arm by
    hand (ADR-0075 decision 5)."""
    if kind not in (str, dict, list):
        raise ValueError(
            f"read_file kind must be str, dict or list, not {kind!r}")
    path = Path(path)
    try:
        if not path.is_file():
            return None, None
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        return None, f"cannot read {shown}: {err}"
    except UnicodeDecodeError as err:
        if kind is str:
            return None, f"cannot read {shown}: {err}"
        return None, f"{shown} is not valid JSON: {err}"
    if kind is str:
        return text.removeprefix("\ufeff"), None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError) as err:
        return None, f"{shown} is not valid JSON: {err}"
    if kind is dict and not isinstance(value, dict):
        return None, f"{shown} is not a JSON object"
    if kind is list and not isinstance(value, list):
        return None, f"{shown} is not a JSON array"
    return value, None


def checkout():
    """The top of the git checkout around the working directory, None
    outside one. A worktree or a submodule is a checkout of its own."""
    try:
        here = Path.cwd()
    except OSError:  # the working directory is gone
        return None
    return next((folder for folder in (here, *here.parents) if (folder / ".git").exists()), None)


def project_root(*holds):
    """The root a tool reads when it is given none: the working directory
    when it holds one of HOLDS, else the nearest folder above it in the same
    checkout that does, else the checkout's top. A move is said on stderr, so
    an empty answer is never about a folder nobody named. A home folder kept
    in git is not the project of the folders in it."""
    top = checkout()
    if top is None or top in (here := Path.cwd(), Path(os.path.realpath(os.path.expanduser("~")))):
        return "."
    inside = [here, *here.parents]
    inside = inside[:inside.index(top) + 1]
    root = next((folder for folder in inside if any((folder / name).exists() for name in holds)), top)
    if root == here:
        return "."
    print(f"reading {root}, the project around this folder", file=sys.stderr)
    return str(root)


def place(root, git):
    """Where ROOT stands in its repo, as `packages/app/`, or "" for the top
    and outside a repo. Git names a changed file from the top, whatever
    folder it is run in. GIT returns a completed git command."""
    try:
        return git(["-C", str(root), "rev-parse", "--show-prefix"]).stdout.removesuffix("\n")
    except CLI_FAILURES:
        return ""


def shallow_edges(root, git):
    """The full shas of the commits that a shallow clone ends at. Git shows
    each as one with no parent, which added every file; what it changed
    cannot be known here. GIT returns the output of a git command."""
    path = Path(root) / git(["-C", str(root), "rev-parse", "--git-path", "shallow"]).strip()
    try:
        return path.read_text(encoding="utf-8").split()
    except (OSError, UnicodeDecodeError):
        return []


def _command(binary):
    """How BINARY is started. With the user's diff.relative git lists only
    the changes below the working directory, and says nothing of the rest."""
    return [binary, "-c", "diff.relative=false"] if binary == "git" else [binary]


def runner(binary, timeout=None, errors=None):
    """A run(args, input=None, cwd=None) callable shelling out to
    `binary`, returning the CompletedProcess. A failed or missing binary
    raises CLI_FAILURES — the caller's concern, not this adapter's — as
    does one still running after `timeout` seconds (None: wait forever).
    `errors` is how output that is not UTF-8 decodes (None: it raises).
    `input` is the child's stdin text and `cwd` its working directory;
    the defaults leave every earlier caller byte-for-byte unchanged."""
    def run(args, input=None, cwd=None):
        return subprocess.run([*_command(binary), *args], check=True,
                              capture_output=True, text=True,
                              encoding="utf-8", errors=errors,
                              timeout=timeout, input=input, cwd=cwd)
    return run


def bytes_runner(binary):
    """A run(args) returning the bytes `binary` wrote, for output that holds
    files: runner's text mode rewrites every carriage return byte. It fails
    as runner's does."""
    return lambda args: subprocess.run([*_command(binary), *args], check=True, capture_output=True).stdout


_gh = runner("gh")


def gh_runner(args):
    """The gh port: shell out to gh (runner), return stdout. A missing
    (OSError), unauthenticated, or rate-limited (CalledProcessError) gh
    raises CLI_FAILURES — each caller turns that into its own
    label-prefixed problem string, never a traceback. Tests inject a fake
    runner so they never touch the network."""
    return _gh(args).stdout


# A gh read's named result. Still a tuple, but `truncated` is a fact the
# caller reads rather than infers from "a problem on a usable listing" —
# that inference is correct today and silently wrong the first time this
# seam adds a second advisory problem.
GhResult = namedtuple("GhResult", ("value", "problems", "truncated"))


def gh_read(args, operation, label=None, run=gh_runner, expect=list,
            window=None, full_note=None):
    """The whole windowed gh read as one call: run gh, catch the binary's
    failure vocabulary, parse and shape-check the JSON, own the window,
    and answer with already-prefixed problem strings.

    `args` is the gh argument list WITHOUT --limit: the seam appends
    `--limit <window>` when a window is given, so the limit that was sent
    and the limit the truncation check tests are the same number by
    construction (the drift three copied comments used to warn about).
    `operation` is the caller's name for the call as it appears in a
    problem string ("gh pr list", "gh api timeline for #12") — passed in,
    never derived from args, because the second is not derivable and
    deriving the rest would move strings the exact-string tests pin.
    `label` is the caller's problem-string label, or None for a reader
    whose own callers own the label.

    Answers GhResult(value, problems, truncated). `value` is the parsed
    JSON, or None when the read is unusable — a failed, missing, or
    rate-limited gh (CLI_FAILURES, caught here rather than at fourteen
    call sites), unreadable output, or the wrong top-level shape. A full
    window leaves the value usable and flips `truncated`: the seam states
    the fact and the CALLER decides what it means, and may replace the
    shared sentence through `full_note`."""
    prefix = f"{label}: " if label else ""
    argv = list(args) if window is None else [*args, "--limit", str(window)]
    try:
        out = run(argv)
    except CLI_FAILURES as err:
        return GhResult(None, [f"{prefix}{operation} failed:"
                               f" {detail(err)}"], False)
    try:
        value = json.loads(out)
    except (ValueError, RecursionError) as err:  # ADR-0075's parse guard
        return GhResult(None, [f"{prefix}{operation} returned unparseable"
                               f" JSON: {err}"], False)
    if not isinstance(value, expect):
        return GhResult(None, [f"{prefix}{operation} returned"
                               f" {type(value).__name__} where"
                               f" {expect.__name__} was expected"], False)
    if window is not None and len(value) >= window:
        note = full_note or (
            f"returned a full {window}-entry window — older entries are"
            " invisible; raise the window or narrow the query")
        return GhResult(value, [f"{prefix}{operation} {note}"], True)
    return GhResult(value, [], False)


def json_lines(text):
    """(lineno, value, error) for every non-blank line of a JSON-lines
    text, numbered as the file is. error is json's message, or None when
    the line parsed. A line json.loads refuses any way (ValueError, or
    RecursionError past the nesting it can follow, ADR-0075) is an error,
    never a raise; what an error means — skip, refuse the file, report
    and go on — stays each caller's. Seven readers held copies until the
    2026-10-25 consolidation, and three of them raised on deep nesting."""
    # Split on "\n" alone: str.splitlines also breaks on U+2028, U+2029
    # and U+0085, which JSON allows unescaped inside a string.
    for lineno, line in enumerate(text.split("\n"), 1):
        if line.endswith("\r"):
            line = line[:-1]
        if not line.strip():
            continue
        try:
            yield lineno, json.loads(line), None
        except (ValueError, RecursionError) as err:
            yield lineno, None, str(err)


