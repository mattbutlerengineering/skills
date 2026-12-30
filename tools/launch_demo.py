#!/usr/bin/env python3
"""launch_demo: the deterministic half of the launch-demo skill
(feature:launch-demo, PRD-0009) — the config grammar, the tool probe,
narration through the consuming repo's voice command, the generated
recorder driver, the recording, the timeline, the ffmpeg mux and the
verdict, as pure functions over `root` and injected runners plus a
thin main. The agent owns the copy and the storyboard; this tool owns
everything that must be exact and testable (ADR-0062's split, the
second reason a skill earns a shipped tool).

Same shape as board.py: lives at the plugin root, invoked by path from
the skill's directory, not mirrored into stamped repos; the drivers'
text is its sibling launch_demo_drivers.py's. Every external
CLI (ffmpeg, ffprobe, vhs, node, the voice) goes through cli.runner, so
tests inject fake runners and CI runs no real recorder. Stdlib only.
"""
import http.client
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from collections import namedtuple
from pathlib import Path
from urllib.parse import urlsplit

import cli
import launch_demo_drivers as drivers
from launch_demo_drivers import HEIGHT, TYPING_SPEED, WIDTH
from knowledge_plane import fenced
from protocol import HEADING, drop_commented_lines, frontmatter_end

LABEL = "launch-demo"
CONFIG = "docs/launch-demo.json"
USAGE = ("usage: python3 tools/launch_demo.py"
         " config | probe | render <slug> | check <slug>")
_REQUIRED_COPY_HEADINGS = (
    "## What it is",
    "## What it does",
    "## How it helps",
)
_REQUIRED_COPY_FIELDS = ("launch", "date", "video")

# The timeline's constants: the title card's floor, the pause after each
# narration line, the recorder's typing cadence, the band of recorded ÷
# planned duration inside which a terminal recording is proportional
# to its tape (vhs renders a tape uniformly shorter than its Sleeps add
# up to, about 6 % here; a ratio outside the band is not a recording of
# this plan); the typing cadence and the frame are the drivers'.
TITLE_SECONDS = 3
SETTLE = 0.5
DRIFT_BAND = (0.75, 1.25)
# How much shorter than its scenes a browser recording may be, seconds;
# Playwright's own ends about one second after them.
SHORT_BY = 0.5

# Per-child timeouts, seconds: the probes and measurements, one
# narration line, one recording, one mux, and the reachability HEAD.
PROBE_TIMEOUT = 30
VOICE_TIMEOUT = 60
RECORD_TIMEOUT = 600
FFMPEG_TIMEOUT = 600
HEAD_TIMEOUT = 5

WHENS = ("ship", "on-demand")
URL_SCHEMES = ("http", "https")
VOICE_DEFAULTS = {"darwin": "say --data-format=LEI16@22050 -o {out}"}
VOICE_FALLBACK = "espeak-ng -w {out}"

# What a missing tool is for and how to get it, by name: the free parts
# of the `missing` line the probe leg prints. A recorder's own tools are
# its ADAPTERS record's.
TOOLS = {
    "ffmpeg": ("transcodes, pads and muxes the recording",
               "brew install ffmpeg (macOS) or apt install ffmpeg"),
    "ffprobe": ("measures narration and recording durations",
                "ships with ffmpeg"),
}
VOICE_PURPOSE = "renders each narration line to a WAV"
VOICE_HINT = ("install it, or point voice in docs/launch-demo.json at"
              " any command reading one line on stdin and writing {out}")


def _is_text(value):
    return isinstance(value, str) and bool(value)


def _plain_relative(path):
    """A relative path with no `..` step, no leading slash and no
    drive — one that stays inside the repo wherever it is joined."""
    if not _is_text(path):
        return False
    pure = Path(path)
    return (not pure.is_absolute() and not path.startswith("/")
            and ".." not in pure.parts and pure.parts != ())


def _check_when(raw):
    if raw["when"] not in WHENS:
        return 'when must be "ship" or "on-demand"'


def _recorder(name):
    """name's ADAPTERS record, or None for anything not registered."""
    return ADAPTERS.get(name) if isinstance(name, str) else None


def _check_recorder(raw):
    if _recorder(raw["recorder"]) is None:
        return "recorder must be " + " or ".join(f'"{name}"'
                                                 for name in ADAPTERS)


def _check_against(raw):
    if not _is_text(raw["against"]):
        return "against must be a non-empty string"
    recorder = _recorder(raw.get("recorder"))
    return recorder and recorder.check_against(raw["against"])


def _check_voice(raw):
    if not (_is_text(raw["voice"]) and "{out}" in raw["voice"]):
        return "voice must be a non-empty string naming {out}"
    try:
        shlex.split(raw["voice"])
    except ValueError as err:
        return f"voice is not a parseable command: {err}"


def _check_publish(raw):
    if not _plain_relative(raw["publish"]):
        return "publish must be a plain relative path inside the repo"


# One grammar check per field, in field order: unprefixed problem or None.
_FIELD_CHECKS = {"when": _check_when, "recorder": _check_recorder,
                 "against": _check_against, "voice": _check_voice,
                 "publish": _check_publish}


def load(root, platform=sys.platform):
    """(config, []) — docs/launch-demo.json, its voice defaulted by platform
    and shlex-split once into the argv template probe and narrate share —
    or (None, problems): one exact string per field, in field order, each
    prefixed `launch-demo: `. Absence is the missing problem here, where
    probe and render stop on it; the config leg reads it as NONE."""
    config, problems = _read_config(root, platform)
    if config is None and not problems:
        return None, [f"{LABEL}: missing {CONFIG}"]
    return config, problems


def _read_config(root, platform):
    """load's pair, except absence is (None, []) — no config is a fact,
    and only the caller knows whether it is a stop."""
    shown = f"{LABEL}: {CONFIG}"
    raw, problem = cli.read_file(Path(root) / CONFIG, CONFIG, dict)
    if problem:
        return None, [f"{LABEL}: {problem}"]
    if raw is None:
        return None, []
    problems = []
    for field, check in _FIELD_CHECKS.items():
        if field not in raw:
            if field != "voice":  # the one field with a default
                problems.append(f"{shown} has no {field}")
            continue
        problem = check(raw)
        if problem:
            problems.append(f"{shown} {problem}")
    if problems:
        return None, problems
    voice = raw.get("voice", VOICE_DEFAULTS.get(platform, VOICE_FALLBACK))
    return {**raw, "voice": shlex.split(voice)}, []


STORYBOARD_FIELDS = ("title", "tagline", "intro", "steps", "outro")


def _normalised(text):
    return " ".join(text.split())


# What opens a block of its own with no blank line before it: a heading,
# which is a whole block, and a list item or a quote, whose marker nobody
# says aloud.
_HEADING_RE = re.compile(r"^ {0,3}#{1,6}\s.*$", re.M)
_ITEM_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+(?:\[[ xX]\][ \t]+)?", re.M)
_QUOTE_RE = re.compile(r"(?:^ {0,3}>.*(?:\n|\Z))+", re.M)
_QUOTE_MARK_RE = re.compile(r"^ {0,3}(?:> ?)+", re.M)
_SENTENCE_END = r"(?<=[.!?])\s+"
# The same end, but not after an abbreviation; and also one inside a closing
# quote, bracket or emphasis, unless a small letter, a digit or a dash follows:
# there the sentence goes on.
_WIDER_END = (r"(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bvs\.)"
              r"(?:(?<=[.!?])\s+|(?:(?<=[.!?][\"'”’)*_])|(?<=[.!?]\*\*))\s+(?![a-zß-öø-ÿ0-9–—-]))")


def _sentences(copy_text):
    """The normalised sentences of the copy: a heading is its own. The
    copy is read twice, as plain blocks between blank lines split at
    _SENTENCE_END and as the Markdown it is split at _WIDER_END, and a
    sentence of either reading counts."""
    markdown = _QUOTE_RE.sub(lambda m: "\n" + _QUOTE_MARK_RE.sub("", m[0]), copy_text)
    markdown = _HEADING_RE.sub(lambda m: f"\n{m[0]}\n", markdown)
    markdown = _ITEM_RE.sub("\n", markdown)
    return {sentence
            for text, end in ((copy_text, _SENTENCE_END), (markdown, _WIDER_END))
            for block in re.split(r"\n\s*\n", text)
            for sentence in re.split(end, _normalised(block))
            if sentence}


def _in_copy(line, sentences):
    return (isinstance(line, str)
            and _normalised(line) in sentences)


def _check_steps(steps, copy, adapter):
    """The per-step problems: each step's say present and cut from the
    copy, its do absent or held to the recorder's own check_do (none
    for an unregistered recorder)."""
    problems = []
    for number, step in enumerate(steps, 1):
        label = f"{LABEL}: storyboard step {number}"
        if not isinstance(step, dict) or "say" not in step:
            problems.append(f"{label} has no say")
        elif not _in_copy(step["say"], copy):
            problems.append(f"{label} narration is not a sentence of"
                            " launch.md")
        if not isinstance(step, dict) or "do" not in step:
            continue
        problem = adapter and adapter.check_do(step["do"])
        if problem:
            problems.append(f"{label} {problem}")
    return problems


def check_storyboard(storyboard, copy_text, recorder):
    """The storyboard held to its grammar and to the copy: problems, []
    when conformant. Every intro, say and outro must be a verbatim
    sentence of launch.md's body, compared whitespace-normalised on
    both sides, so "every narration line is cut from the copy" is a
    check rather than a hope. Pure: reads no file, runs nothing."""
    label = f"{LABEL}: storyboard"
    if not isinstance(storyboard, dict):
        return [f"{label} is not a JSON object"]
    copy = _sentences(copy_text)
    adapter = _recorder(recorder)
    problems = []
    for field in STORYBOARD_FIELDS:
        if field not in storyboard:
            problems.append(f"{label} has no {field}")
        elif field in ("title", "tagline"):
            if not _is_text(storyboard[field]):
                problems.append(f"{label} {field} must be a non-empty"
                                " string")
        elif field in ("intro", "outro"):
            if not _in_copy(storyboard[field], copy):
                problems.append(f"{label} {field} is not a sentence of"
                                " launch.md")
        elif field == "steps":
            steps = storyboard["steps"]
            if not isinstance(steps, list) or not steps:
                problems.append(f"{label} steps must be a non-empty list")
            else:
                problems.extend(_check_steps(steps, copy, adapter))
    return problems


def plan(storyboard, seconds):
    """The timeline, the one owner of its arithmetic: scenes in order
    (title card, each step, outro), each with its kind, narration line,
    actions, hold and offset — hold is the narration's seconds plus
    SETTLE (the title card at least TITLE_SECONDS); offset is the sum of
    every earlier scene's hold and typing time, where that scene's
    narration starts — and `planned`, the whole recording's expected
    length. `seconds` is one narration duration per scene. A count that
    does not fit is a caller slip, so a ValueError, never a problem
    string. Pure: one plan feeds the driver and the mux alike."""
    steps = storyboard["steps"]
    if len(seconds) != len(steps) + 2:
        raise ValueError(f"plan needs {len(steps) + 2} narration durations"
                         f" for {len(steps)} steps, got {len(seconds)}")
    cuts = ([("title", storyboard["intro"], [])]
            + [("step", step["say"], step.get("do", [])) for step in steps]
            + [("outro", storyboard["outro"], [])])
    scenes, offset = [], 0.0
    for (kind, say, do), narrated in zip(cuts, seconds):
        hold = narrated + SETTLE
        if kind == "title":
            hold = max(float(TITLE_SECONDS), hold)
        scenes.append({"kind": kind, "say": say, "do": do,
                       "hold": round(hold, 3), "offset": round(offset, 3)})
        # Typing a command costs TYPING_SPEED per character; a string do
        # (the browser form, run rather than typed) costs nothing.
        typed = sum(len(c) for c in do) if isinstance(do, list) else 0
        offset += hold + typed * TYPING_SPEED
    return {"title": storyboard["title"], "tagline": storyboard["tagline"],
            "scenes": scenes, "planned": round(offset, 3)}


def _duration(path, runner):
    """(seconds, None) from ffprobe's format=duration of one media file,
    or (None, the last line of ffprobe's stderr) — the one owner of the
    measurement argv, shared by narration and the recorders."""
    argv = ["-v", "error", "-show_entries", "format=duration", "-of",
            "default=noprint_wrappers=1:nokey=1", str(path)]
    try:
        out = runner("ffprobe", PROBE_TIMEOUT)(argv).stdout
        return float(out.strip()), None
    except cli.CLI_FAILURES as err:
        return None, cli.detail(err)
    except ValueError:
        return None, f"ffprobe answered {out.strip()!r}"


def narrate(lines, voice, workdir, runner=cli.runner):
    """(clips, []) — one (wav path, seconds) per line, in order — or
    (None, [one problem]) at the first line the voice cannot render.
    The voice is load's argv template, {out} replaced inside each token
    by workdir/line-N.wav (a spaced path stays one argument), the line on
    stdin; ffprobe measures the WAV. Each run overwrites its own file."""
    clips = []
    for number, line in enumerate(lines, 1):
        wav = Path(workdir) / f"line-{number}.wav"
        argv = [token.replace("{out}", str(wav)) for token in voice]
        try:
            runner(argv[0], VOICE_TIMEOUT)(argv[1:], input=line + "\n")
        except cli.CLI_FAILURES as err:
            return None, [f"{LABEL}: voice failed on line {number}:"
                          f" {cli.detail(err)}"]
        if not wav.is_file():
            return None, [f"{LABEL}: voice wrote no file for line {number}"]
        seconds, problem = _duration(wav, runner)
        if problem:
            return None, [f"{LABEL}: voice failed on line {number}:"
                          f" {problem}"]
        clips.append((wav, seconds))
    return clips, []


def _scaled_offsets(plan, recorded):
    """The plan's offsets scaled to the recording — (offsets, None) —
    or (None, the problem) when recorded ÷ planned falls outside
    DRIFT_BAND. vhs's rendered length is not its tape's wall clock: the
    gap is proportional, so the planned offsets are measured against
    the recording rather than trusted; a ratio outside the band is no
    recording of this plan, and an out-of-sync video is worse than
    none."""
    ratio = recorded / plan["planned"]
    low, high = DRIFT_BAND
    if not low <= ratio <= high:
        return None, (f"{LABEL}: recording ran {recorded:.1f} s where the"
                      f" plan expected {plan['planned']:.1f} s — a ratio"
                      f" of {ratio:.2f}, outside {low}–{high}; narration"
                      " would drift")
    return [round(scene["offset"] * ratio, 3)
            for scene in plan["scenes"]], None


def record_terminal(plan, workdir, against, runner=cli.runner):
    """The terminal adapter: ((raw video path, offsets), []) or (None,
    [one problem]). Writes workdir/demo.tape from the plan, runs vhs on
    it under RECORD_TIMEOUT, then measures the raw recording — offsets
    are the plan's, scaled by the recorded length (_scaled_offsets),
    the way the browser adapter's are measured from its marks. Knows
    no publish path."""
    workdir = Path(workdir)
    raw, tape = workdir / "raw.mp4", workdir / "demo.tape"
    tape.write_text(drivers.tape(plan, raw, against), encoding="utf-8")
    failed = f"{LABEL}: terminal recorder failed"
    try:
        runner("vhs", RECORD_TIMEOUT)([str(tape)])
    except cli.CLI_FAILURES as err:
        return None, [f"{failed}: {cli.detail(err)}"]
    if not raw.is_file():
        return None, [f"{failed}: wrote no {raw.name}"]
    recorded, problem = _duration(raw, runner)
    if problem:
        return None, [f"{failed}: {problem}"]
    offsets, problem = _scaled_offsets(plan, recorded)
    if problem:
        return None, [problem]
    return (raw, offsets), []


FRAME_RATE = 30
SUMMARY_ENTRIES = "stream=codec_type,codec_name:format=duration"


def _filter_graph(count, offsets):
    """One ffmpeg filter graph: the raw video scaled into and padded to
    the frame, each narration clip delayed to its scene's offset (in
    whole milliseconds, both channels), all of them mixed into one
    track at full level."""
    video = (f"[0:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio="
             f"decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2[v]")
    delays = []
    for index, offset in enumerate(offsets[:count], 1):
        ms = round(offset * 1000)
        delays.append(f"[{index}:a]adelay={ms}|{ms}[a{index}]")
    mix = ("".join(f"[a{index}]" for index in range(1, count + 1))
           + f"amix=inputs={count}:normalize=0[a]")
    return ";".join([video, *delays, mix])


def assemble(raw, clips, offsets, out, runner=cli.runner):
    """(summary, []) or (None, [one problem]). The one ffmpeg call: the
    raw recording and every narration WAV in, one H.264 video stream
    and one AAC mix out, written beside the raw recording and probed
    there; only a result ffprobe can read is moved beside `out` and
    os.replace-d into it (its parent created), so `out` is never a
    partial mp4. The summary is ffprobe's stream and duration lines, each
    prefixed, for Verify to paste. ffmpeg draws nothing: every word on
    screen is the recorder's."""
    raw, out = Path(raw), Path(out)
    scratch_out = raw.parent / out.name
    argv = ["-y", "-i", str(raw)]
    for wav, _ in clips:
        argv += ["-i", str(wav)]
    argv += ["-filter_complex", _filter_graph(len(clips), offsets),
             "-map", "[v]", "-map", "[a]",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FRAME_RATE),
             "-c:a", "aac", "-movflags", "+faststart", str(scratch_out)]
    failed = f"{LABEL}: ffmpeg failed"
    try:
        runner("ffmpeg", FFMPEG_TIMEOUT)(argv)
        out_text = runner("ffprobe", PROBE_TIMEOUT)(
            ["-v", "error", "-show_entries", SUMMARY_ENTRIES,
             str(scratch_out)]).stdout
    except cli.CLI_FAILURES as err:
        return None, [f"{failed}: {cli.detail(err)}"]
    out.parent.mkdir(parents=True, exist_ok=True)
    staged = out.with_name(f".{out.name}.partial")  # a rename can't cross
    shutil.move(scratch_out, staged)  # devices (a tmpfs /tmp): copy over
    os.replace(staged, out)
    return [f"{LABEL}: {line}" for line in out_text.splitlines()
            if line.strip()], []


# A stderr line that begins an error message: flush left, a name, an
# optional `[CODE]`, then `: ` — `Error [ERR_…]: `, `TypeError: `, or a
# bare `browserType.launch: ` — never `node:internal/…:123`, the version
# banner, or the indented stack frames and property dump.
NODE_ERROR_LINE = re.compile(r"[A-Za-z_$][\w$.]*(?: \[\w+\])?: \S")

def _node_reason(err):
    """A failed node run's reason: the last stderr line that begins an
    error message (`Error [ERR_MODULE_NOT_FOUND]: …`, `browserType.…: …`),
    because Node ends a crash with its version banner and cli.detail's
    last line would be `Node.js vX`; else cli.detail's line."""
    stderr = getattr(err, "stderr", None) or ""
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", errors="replace")
    errors = [line.strip() for line in stderr.splitlines()
              if NODE_ERROR_LINE.match(line)]
    return errors[-1] if errors else cli.detail(err)


def record_browser(plan, workdir, against, runner=cli.runner):
    """The browser adapter: ((raw video path, offsets), []) or (None,
    [one problem]). Writes the cards and demo.mjs from the plan; runs a
    copy of the driver under node (RECORD_TIMEOUT; the URL and scratch
    directory as argv) from a launch-demo- directory under the working
    directory, removed after — Node resolves an ES module's imports from
    its own file, so only a driver in the repo finds the playwright the
    probe resolved — then measures offsets from the marks it recorded
    (page creation, then each scene start), and refuses a recording that
    is shorter than they say. Knows no publish path."""
    workdir = Path(workdir)
    outro = plan["scenes"][-1]
    (workdir / "title.html").write_text(
        drivers.card(plan["title"], plan["tagline"]), encoding="utf-8")
    (workdir / "outro.html").write_text(drivers.card(outro["say"], ""),
                                        encoding="utf-8")
    driver = workdir / "demo.mjs"
    driver.write_text(drivers.driver(plan), encoding="utf-8")
    failed = f"{LABEL}: browser recorder failed"
    home = Path(tempfile.mkdtemp(prefix="launch-demo-", dir=Path.cwd()))
    try:
        shutil.copyfile(driver, home / driver.name)
        runner("node", RECORD_TIMEOUT)([str(home / driver.name), against,
                                        str(workdir)])
    except cli.CLI_FAILURES as err:
        return None, [f"{failed}: {_node_reason(err)}"]
    finally:
        shutil.rmtree(home, ignore_errors=True)
    raw = workdir / "raw.webm"
    if not raw.is_file():
        return None, [f"{failed}: wrote no {raw.name}"]
    marks, problem = cli.read_file(workdir / "marks.json", "marks.json", list)
    if problem or marks is None:
        return None, [f"{failed}: {problem or 'wrote no marks.json'}"]
    scenes = len(plan["scenes"])
    if len(marks) != scenes + 1:
        return None, [f"{failed}: marks.json has {len(marks)} marks for"
                      f" {scenes} scenes"]
    offsets = [round((mark - marks[0]) / 1000, 3) for mark in marks[1:]]
    recorded, problem = _duration(raw, runner)
    if problem:
        return None, [f"{failed}: {problem}"]
    took = offsets[-1] + outro["hold"]
    if recorded < took - SHORT_BY:
        return None, [f"{failed}: the recording is {recorded:.1f} s long where"
                      f" its scenes took {took:.1f} s, so its start is"
                      " missing; run render again"]
    return (raw, offsets), []


def _head(url, timeout):
    """An HTTP HEAD of url: its status, with an HTTP error status still
    a status (the server answered); anything else raises."""
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as err:
        return err.code


def reachable(against, head=None):
    """(True, None) when a HEAD of against is answered with any HTTP
    status, else (False, reason). The default head goes through
    urllib.request under HEAD_TIMEOUT; tests inject one."""
    try:
        (head or _head)(against, HEAD_TIMEOUT)
    except TimeoutError:
        return False, f"timed out after {HEAD_TIMEOUT} s"
    except urllib.error.URLError as err:
        if isinstance(err.reason, TimeoutError):
            return False, f"timed out after {HEAD_TIMEOUT} s"
        return False, str(err.reason)
    except (OSError, http.client.HTTPException) as err:
        # HTTPException: InvalidURL (a URL urlopen cannot send) or a
        # BadStatusLine/LineTooLong from a server that is not speaking HTTP.
        return False, str(err)
    return True, None


def _terminal_do(do):
    if not isinstance(do, list):
        return "do must be a list of commands"
    if not all(map(drivers.typeable, do)):
        return ("do holds a command vhs cannot type (a line break, or all"
                " of ` \" ')")


def _browser_do(do):
    if not isinstance(do, str):
        return "do must be a string"


def _browser_against(against):
    try:
        scheme = urlsplit(against).scheme
    except ValueError:
        scheme = None
    if scheme not in URL_SCHEMES:
        return "against must be an http(s) URL for the browser recorder"


def _terminal_tools(which, runner):
    return [] if which("vhs") else [(
        "vhs", "records the terminal", "brew install vhs (needs ttyd) or go"
        " install github.com/charmbracelet/vhs@latest")]


def _browser_tools(which, runner):
    """node, then the playwright package resolved through it from the
    working directory; node absent is never run."""
    if not which("node"):
        return [("node", "runs the Playwright browser driver",
                 "brew install node (macOS) or apt install nodejs")]
    try:
        runner("node", PROBE_TIMEOUT)(["-e", "require.resolve('playwright')"])
    except cli.CLI_FAILURES:
        return [("playwright", "records the browser", "npm install playwright"
                 " && npx playwright install chromium, from the repo root")]
    return []


def _browser_reachable(against, head):
    ok, reason = reachable(against, head)
    return None if ok else (f"{LABEL}: against {against} is unreachable:"
                            f" {reason}")


def _nothing(*_):
    return None


# The one place a recorder is defined, by its config name: its adapter
# (plan, workdir, against, runner) -> ((raw, offsets), []) or (None,
# [problem]); the driver it writes to the scratch directory, copied
# beside the mp4 so a reader sees what ran; tools(which, runner) -> its
# missing [(name, purpose, hint)]; check_do(do), check_against(against)
# -> an unprefixed problem or None; precondition(against, head) -> the
# COPY-ONLY reason line render stops on, or None.
Recorder = namedtuple("Recorder", ("record", "driver", "tools", "check_do",
                                   "check_against", "precondition"))
ADAPTERS = {
    "terminal": Recorder(record_terminal, "demo.tape", _terminal_tools,
                         _terminal_do, _nothing, _nothing),
    "browser": Recorder(record_browser, "demo.mjs", _browser_tools,
                        _browser_do, _browser_against, _browser_reachable),
}


def _body(text):
    """launch.md's body: the text after its frontmatter block, whose end
    is protocol.frontmatter_end's answer (ADR-0118)."""
    lines = text.splitlines(keepends=True)
    end = frontmatter_end(lines)
    return text if end is None else "".join(lines[end + 1:])


def _narration_lines(board):
    return ([board["intro"]] + [step["say"] for step in board["steps"]]
            + [board["outro"]])


def _read_sources(root, shown_dir, slug_dir):
    """(copy body, storyboard, problems) from the slug directory."""
    problems = []
    copy, problem = cli.read_file(slug_dir / "launch.md",
                                  f"{shown_dir}/launch.md", str)
    if problem:
        problems.append(f"{LABEL}: {problem}")
    elif copy is None:
        problems.append(f"{LABEL}: missing {shown_dir}/launch.md")
    board, problem = cli.read_file(slug_dir / "storyboard.json",
                                   f"{shown_dir}/storyboard.json", dict)
    if problem:
        problems.append(f"{LABEL}: {problem}")
    elif board is None:
        problems.append(f"{LABEL}: missing {shown_dir}/storyboard.json")
    return copy, board, problems


def render(root, config, slug, which=shutil.which, runner=cli.runner,
           head=None, scratch=None):
    """(verdict, lines, problems) for <publish>/<slug>/. Checks run in
    cost order — the copy and storyboard held to the grammar (problems)
    and the probe (COPY-ONLY), both before any tool runs; then
    narration, the configured recorder and the mux. COPY-ONLY writes
    nothing to the publish path; PRODUCED adds the driver and
    launch.mp4. Intermediates stay in the scratch directory (a
    launch-demo- tempdir unless given), named in the first line so a
    failed run can be inspected. Reads only the config and slug dir."""
    root = Path(root)
    if not (_plain_relative(slug) and len(Path(slug).parts) == 1):
        return None, [], [f"{LABEL}: slug must be a plain directory name"]
    shown_dir = f"{config['publish']}/{slug}"
    slug_dir = root / config["publish"] / slug
    copy, board, problems = _read_sources(root, shown_dir, slug_dir)
    if problems:
        return None, [], problems
    problems = check_storyboard(board, _body(copy), config["recorder"])
    if problems:
        return None, [], problems
    missing, _ = probe(config, which, runner)
    if missing:
        return "COPY-ONLY", [_missing_line(entry) for entry in missing], []
    recorder = ADAPTERS[config["recorder"]]
    reason = recorder.precondition(config["against"], head)
    if reason:
        return "COPY-ONLY", [reason], []
    workdir = Path(scratch or tempfile.mkdtemp(prefix="launch-demo-"))
    lines = [f"{LABEL}: scratch {workdir}"]
    clips, problems = narrate(_narration_lines(board), config["voice"],
                              workdir, runner)
    if problems:
        return None, lines, problems
    timeline = plan(board, [seconds for _, seconds in clips])
    result, problems = recorder.record(timeline, workdir, config["against"],
                                       runner)
    if problems:
        return None, lines, problems
    raw, offsets = result
    summary, problems = assemble(raw, clips, offsets, slug_dir / "launch.mp4",
                                 runner)
    if problems:
        return None, lines, problems
    shutil.copyfile(workdir / recorder.driver, slug_dir / recorder.driver)
    lines += [f"{LABEL}: wrote {shown_dir}/{recorder.driver}",
              f"{LABEL}: wrote {shown_dir}/launch.mp4"]
    return "PRODUCED", lines + summary, []


def probe(config, which=shutil.which, runner=cli.runner):
    """(missing, problems) — missing is [(name, purpose, how to
    install)] over ffmpeg and ffprobe, the configured recorder's own
    tools (its ADAPTERS record's), and the voice command's first token.
    A probe cannot fail, only report, so problems is always []: a
    Playwright browser that was never installed is not probeable and
    surfaces at record time as that adapter's failure."""
    missing = [(name, *TOOLS[name]) for name in ("ffmpeg", "ffprobe")
               if not which(name)]
    missing += ADAPTERS[config["recorder"]].tools(which, runner)
    voice = config["voice"][0]
    if not which(voice):
        missing.append((voice, VOICE_PURPOSE, VOICE_HINT))
    return missing, []


def _missing_line(entry):
    name, purpose, hint = entry
    return f"{LABEL}: missing {name} — {purpose}; install: {hint}"


def _check_sections(body):
    """What is wrong with the required sections of a copy's BODY: a heading
    that is missing, or no text up to the next section."""
    texts, section, written = {}, None, body.splitlines()
    for number, line, fence in fenced(drop_commented_lines(written), 0):
        heading = HEADING.fullmatch(line) if fence is None else None
        # A comment over several lines can have text after its end.
        line = line or written[number].partition("-->")[2]
        if heading and len(heading[1]) <= 2:
            section = f"{heading[1]} {heading[2].strip()}"
            texts.setdefault(section, False)
        elif not heading and section and not re.fullmatch(r"\s*(?:<!--(?:(?!-->).)*(?:-->)?)?\s*", line):
            texts[section] = True
    problems = []
    for wanted in _REQUIRED_COPY_HEADINGS:
        found = [told for name, told in texts.items() if re.match(re.escape(wanted) + r"(?![\w'’-])", name)]
        if not any(found):
            problems.append(f"has no text under {wanted!r}" if found else f"missing heading {wanted!r}")
    return problems


def check_copy(root, slug, platform=sys.platform):
    """Dry-run validate docs/launches/<slug>/launch.md and storyboard.json.
    A copy whose `video:` is `none` needs no storyboard."""
    root = Path(root)
    if not (_plain_relative(slug) and len(Path(slug).parts) == 1):
        return [f"{LABEL}: slug must be a plain directory name"]
    config, problems = _read_config(root, platform)
    if problems:  # the defaults below are for no config, not a broken one
        return problems
    publish = config["publish"] if config else "docs/launches"
    recorder = config["recorder"] if config else "terminal"
    shown_dir = f"{publish}/{slug}"
    slug_dir = root / publish / slug
    copy, board, problems = _read_sources(root, shown_dir, slug_dir)
    if copy is None:
        return problems
    from protocol import parse_frontmatter
    fields = parse_frontmatter(copy)
    if re.match(r"none(?![\w/-]|\.\w)", str((fields or {}).get("video")), re.IGNORECASE) and not os.path.lexists(slug_dir / "storyboard.json"):
        problems = []
    if fields is None:
        problems.append(f"{LABEL}: {shown_dir}/launch.md has no frontmatter block")
    else:
        for key in _REQUIRED_COPY_FIELDS:
            if not fields.get(key):
                problems.append(f"{LABEL}: {shown_dir}/launch.md missing frontmatter {key}:")
    body = _body(copy)
    problems.extend(f"{LABEL}: {shown_dir}/launch.md {problem}" for problem in _check_sections(body))
    if board is not None:
        problems.extend(check_storyboard(board, body, recorder))
    return problems


def main(argv, root=None, which=shutil.which, runner=cli.runner,
         platform=sys.platform):
    """`python3 tools/launch_demo.py config | probe | check <slug> | render <slug>` from the
    repo root: problems then `launch-demo: N problem(s)` (exit 1), or
    the leg's lines, its verdict word alone, and the zero summary
    (exit 0); unrecognised argv is usage (exit 2)."""
    if argv in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    root = Path(root or ".")
    if argv == ["config"]:
        config, problems = _read_config(root, platform)
        if config:  # the verdict Ship acts on: SHIP or ON-DEMAND
            print(config["when"].upper())
        elif not problems:  # no config at all: the usual repo
            print("NONE")
        return cli.report(LABEL, problems)
    if argv == ["probe"]:
        config, problems = load(root, platform)
        if problems:
            return cli.report(LABEL, problems)
        missing, problems = probe(config, which, runner)
        for entry in missing:
            print(_missing_line(entry))
        print("COPY-ONLY" if missing else "READY")
        return cli.report(LABEL, problems)
    if len(argv) == 2 and argv[0] == "check":
        problems = check_copy(root, argv[1], platform)
        if not problems:
            print("OK")
        return cli.report(LABEL, problems)
    if len(argv) == 2 and argv[0] == "render":
        config, problems = load(root, platform)
        if problems:
            return cli.report(LABEL, problems)
        verdict, lines, problems = render(root, config, argv[1], which,
                                          runner)
        for line in lines:
            print(line)
        if verdict:
            print(verdict)
        return cli.report(LABEL, problems)
    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
