"""launch_demo.py — the launch-demo skill's shipped tool (PRD-0009):
the config grammar, the tool probe, and the CLI legs, asserted through
the public functions over a tempfile root and injected fakes.

The fake runner factory below takes cli.runner's port — `(binary,
timeout=None)` returning `run(args, input=None)` — so every external
CLI (say, ffprobe, vhs, ffmpeg, node) is scripted here and CI runs no
real recorder. Neither `__call__` is `(self, args)`, so
tests/test_fake_gh.py's one-gh-fake rule does not read them as gh fakes.
"""
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
from frontmatter_shapes import SHAPES  # noqa: E402

import launch_demo  # noqa: E402

LABEL = "launch-demo: docs/launch-demo.json"
VALID = {"when": "ship", "recorder": "terminal", "against": "bash",
         "publish": "docs/launches"}
SAY = ["say", "-o", "{out}"]  # load's parsed voice argv template
ALL_TOOLS = {"ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe",
             "vhs": "/usr/bin/vhs", "node": "/usr/bin/node",
             "say": "/usr/bin/say", "espeak-ng": "/usr/bin/espeak-ng"}


class FakeRun:
    """One binary's scripted run(args, input=None): each call pops the
    next answer — a str (stdout), an exception (raised), or a callable
    `(args, input) -> stdout` that may write files or raise."""

    def __init__(self, factory, binary, timeout):
        self.factory, self.binary, self.timeout = factory, binary, timeout

    def __call__(self, args, input=None):
        self.factory.calls.append((self.binary, self.timeout, list(args),
                                   input))
        answers = self.factory.script.get(self.binary, [])
        answer = answers.pop(0) if answers else ""
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):
            answer = answer(list(args), input)
        return subprocess.CompletedProcess([self.binary, *args], 0,
                                           stdout=answer, stderr="")


class FakeRunners:
    """cli.runner's port: `(binary, timeout=None)` -> FakeRun, recording
    every call as (binary, timeout, args, input) in `calls`."""

    def __init__(self, script=None):
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.calls = []

    def __call__(self, binary, timeout=None):
        return FakeRun(self, binary, timeout)

    def binaries(self):
        return [call[0] for call in self.calls]


class FakeWhich:
    """shutil.which's port over a name -> path-or-None table, recording
    what it was asked."""

    def __init__(self, table):
        self.table, self.asked = dict(table), []

    def __call__(self, name):
        self.asked.append(name)
        return self.table.get(name)


def write_config(root, payload):
    (root / "docs").mkdir(parents=True, exist_ok=True)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    (root / "docs" / "launch-demo.json").write_text(text, encoding="utf-8")


class TestLoad(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def load(self, payload, platform="darwin"):
        write_config(self.root, payload)
        return launch_demo.load(self.root, platform=platform)

    def test_no_file_is_the_missing_problem(self):
        self.assertEqual(launch_demo.load(self.root, platform="darwin"),
                         (None, ["launch-demo: missing docs/launch-demo.json"]))

    def test_bytes_that_are_not_json(self):
        config, problems = self.load("{not json")
        self.assertIsNone(config)
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith(
            f"{LABEL} is not valid JSON:"), problems)

    def test_a_top_level_array(self):
        self.assertEqual(self.load([]),
                         (None, [f"{LABEL} is not a JSON object"]))

    def test_an_empty_object_names_every_required_field_in_order(self):
        self.assertEqual(self.load({}), (None, [
            f"{LABEL} has no when",
            f"{LABEL} has no recorder",
            f"{LABEL} has no against",
            f"{LABEL} has no publish"]))

    def test_when_grammar(self):
        self.assertEqual(self.load({**VALID, "when": "always"}),
                         (None, [f'{LABEL} when must be "ship" or "on-demand"']))

    def test_recorder_grammar(self):
        self.assertEqual(
            self.load({**VALID, "recorder": "gif"}),
            (None, [f'{LABEL} recorder must be "terminal" or "browser"']))

    def test_against_must_be_a_non_empty_string(self):
        for bad in ("", 7):
            with self.subTest(against=bad):
                self.assertEqual(
                    self.load({**VALID, "against": bad}),
                    (None, [f"{LABEL} against must be a non-empty string"]))

    def test_the_browser_recorder_needs_a_url(self):
        self.assertEqual(
            self.load({**VALID, "recorder": "browser", "against": "bash"}),
            (None, [f"{LABEL} against must be an http(s) URL for the"
                    " browser recorder"]))

    def test_a_malformed_browser_url_is_the_url_problem_not_a_crash(self):
        self.assertEqual(
            self.load({**VALID, "recorder": "browser",
                       "against": "http://[::1"}),
            (None, [f"{LABEL} against must be an http(s) URL for the"
                    " browser recorder"]))

    def test_voice_must_name_out_when_present(self):
        for bad in ("say -o out.wav", ""):
            with self.subTest(voice=bad):
                self.assertEqual(
                    self.load({**VALID, "voice": bad}),
                    (None, [f"{LABEL} voice must be a non-empty string"
                            " naming {out}"]))

    def test_an_unparseable_voice_is_a_config_problem(self):
        self.assertEqual(
            self.load({**VALID, "voice": "say -o '{out}"}),
            (None, [f"{LABEL} voice is not a parseable command: No closing"
                    " quotation"]))

    def test_publish_must_be_a_plain_relative_path(self):
        for bad in ("/tmp/x", "../x", ""):
            with self.subTest(publish=bad):
                self.assertEqual(
                    self.load({**VALID, "publish": bad}),
                    (None, [f"{LABEL} publish must be a plain relative path"
                            " inside the repo"]))

    def test_a_valid_file_gets_the_macos_voice_default(self):
        config, problems = self.load(VALID, platform="darwin")
        self.assertEqual(problems, [])
        self.assertEqual(config, {**VALID,
                                  "voice": ["say",
                                            "--data-format=LEI16@22050",
                                            "-o", "{out}"]})

    def test_a_valid_file_gets_the_espeak_default_elsewhere(self):
        config, problems = self.load(VALID, platform="linux")
        self.assertEqual(problems, [])
        self.assertEqual(config["voice"], ["espeak-ng", "-w", "{out}"])

    def test_a_set_voice_is_kept_as_its_argv(self):
        config, problems = self.load({**VALID, "voice": "piper -o '{out}'"})
        self.assertEqual(problems, [])
        self.assertEqual(config["voice"], ["piper", "-o", "{out}"])


TERMINAL = {**VALID, "voice": SAY}
BROWSER = {**VALID, "recorder": "browser", "against": "http://127.0.0.1:8765",
           "voice": SAY}
NODE_PROBE = ["-e", "require.resolve('playwright')"]


class TestProbe(unittest.TestCase):
    def test_everything_present_is_nothing_missing(self):
        runners = FakeRunners()
        self.assertEqual(launch_demo.probe(TERMINAL, FakeWhich(ALL_TOOLS),
                                           runners), ([], []))

    def test_ffmpeg_and_ffprobe_absent_are_two_entries(self):
        which = FakeWhich({**ALL_TOOLS, "ffmpeg": None, "ffprobe": None})
        missing, problems = launch_demo.probe(TERMINAL, which, FakeRunners())
        self.assertEqual(problems, [])
        self.assertEqual([entry[0] for entry in missing], ["ffmpeg", "ffprobe"])
        for entry in missing:
            self.assertEqual(len(entry), 3)
            self.assertTrue(all(isinstance(part, str) and part
                                for part in entry), entry)

    def test_a_terminal_config_probes_vhs_and_never_node(self):
        which = FakeWhich({**ALL_TOOLS, "vhs": None})
        runners = FakeRunners()
        missing, _ = launch_demo.probe(TERMINAL, which, runners)
        self.assertEqual([entry[0] for entry in missing], ["vhs"])
        self.assertIn("vhs", which.asked)
        self.assertNotIn("node", which.asked)
        self.assertEqual(runners.calls, [])

    def test_a_browser_config_resolves_playwright_through_node(self):
        runners = FakeRunners({"node": [""]})
        missing, _ = launch_demo.probe(BROWSER, FakeWhich(ALL_TOOLS), runners)
        self.assertEqual(missing, [])
        self.assertEqual(runners.calls,
                         [("node", launch_demo.PROBE_TIMEOUT, NODE_PROBE,
                           None)])

    def test_an_unresolvable_playwright_is_missing(self):
        err = subprocess.CalledProcessError(1, ["node"],
                                            stderr="Cannot find module\n")
        runners = FakeRunners({"node": [err]})
        missing, problems = launch_demo.probe(BROWSER, FakeWhich(ALL_TOOLS),
                                              runners)
        self.assertEqual(problems, [])
        self.assertEqual([entry[0] for entry in missing], ["playwright"])

    def test_node_absent_is_missing_and_never_run(self):
        runners = FakeRunners()
        which = FakeWhich({**ALL_TOOLS, "node": None})
        missing, _ = launch_demo.probe(BROWSER, which, runners)
        self.assertEqual([entry[0] for entry in missing], ["node"])
        self.assertEqual(runners.calls, [])

    def test_the_voice_commands_first_token_is_probed(self):
        which = FakeWhich({**ALL_TOOLS, "say": None})
        missing, _ = launch_demo.probe(TERMINAL, which, FakeRunners())
        self.assertEqual([entry[0] for entry in missing], ["say"])
        which = FakeWhich({**ALL_TOOLS, "piper": None})
        config = {**TERMINAL, "voice": ["piper", "--model", "x", "-o",
                                        "{out}"]}
        missing, _ = launch_demo.probe(config, which, FakeRunners())
        self.assertEqual([entry[0] for entry in missing], ["piper"])


def gif_recorder(**changes):
    """A recorder registered in ADAPTERS and nowhere else."""
    fields = {
        "record": lambda plan, workdir, against, runner: (None, ["gif"]),
        "driver": "demo.gif",
        "tools": lambda which, runner: (
            [] if which("gifski")
            else [("gifski", "draws the gif", "brew install gifski")]),
        "check_do": lambda do: (None if isinstance(do, dict)
                                else "do must be an object"),
        "check_against": lambda against: (
            None if against.endswith(".gif") else "against must name a .gif"),
        "precondition": lambda against, head: None,
    }
    return launch_demo.Recorder(**{**fields, **changes})


class TestRecorderRegistry(unittest.TestCase):
    """A recorder is defined in one place, its ADAPTERS record (#863):
    one registered there and nowhere else is accepted by the config
    grammar, holds against and each step's do to its own checks, is
    probed for its own tools, and gates render on its own
    precondition."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def registered(self, **changes):
        return mock.patch.dict(launch_demo.ADAPTERS,
                               {"gif": gif_recorder(**changes)})

    def load(self, payload):
        write_config(self.root, payload)
        return launch_demo.load(self.root, platform="darwin")

    def test_the_shipped_recorders(self):
        self.assertEqual(
            {name: record.driver
             for name, record in launch_demo.ADAPTERS.items()},
            {"terminal": "demo.tape", "browser": "demo.mjs"})

    def test_the_config_grammar_accepts_a_registered_recorder(self):
        with self.registered():
            config, problems = self.load({**VALID, "recorder": "gif",
                                          "against": "out.gif"})
        self.assertEqual(problems, [])
        self.assertEqual(config["recorder"], "gif")

    def test_the_recorder_owns_its_against_check(self):
        with self.registered():
            self.assertEqual(
                self.load({**VALID, "recorder": "gif"}),
                (None, [f"{LABEL} against must name a .gif"]))

    def test_an_unknown_recorder_names_every_registered_one(self):
        with self.registered():
            self.assertEqual(
                self.load({**VALID, "recorder": "png"}),
                (None, [f'{LABEL} recorder must be "terminal" or "browser"'
                        ' or "gif"']))

    def test_probe_asks_the_recorder_for_its_tools(self):
        which = FakeWhich(ALL_TOOLS)
        config = {**TERMINAL, "recorder": "gif"}
        with self.registered():
            missing, problems = launch_demo.probe(config, which,
                                                  FakeRunners())
        self.assertEqual((missing, problems),
                         ([("gifski", "draws the gif",
                            "brew install gifski")], []))
        self.assertNotIn("vhs", which.asked)
        self.assertNotIn("node", which.asked)

    def test_steps_are_held_to_the_recorders_do_shape(self):
        with self.registered():
            problems = launch_demo.check_storyboard(STORYBOARD, COPY, "gif")
        self.assertEqual(problems, [f"{SB} step 1 do must be an object",
                                    f"{SB} step 2 do must be an object"])

    def test_a_failed_precondition_is_copy_only_before_any_tool_runs(self):
        write_config(self.root, {**VALID, "publish": "out"})
        config, _ = launch_demo.load(self.root, platform="darwin")
        slug_dir = self.root / "out" / "demo"
        slug_dir.mkdir(parents=True)
        (slug_dir / "launch.md").write_text(LAUNCH_MD, encoding="utf-8")
        board = storyboard()
        for step in board["steps"]:
            step["do"] = {}
        (slug_dir / "storyboard.json").write_text(json.dumps(board),
                                                  encoding="utf-8")
        runners = FakeRunners()
        with self.registered(precondition=lambda against, head:
                             f"launch-demo: no canvas at {against}"):
            result = launch_demo.render(
                self.root, {**config, "recorder": "gif",
                            "against": "x.gif"},
                "demo", FakeWhich({**ALL_TOOLS, "gifski": "/bin/gifski"}),
                runners)
        self.assertEqual(result, ("COPY-ONLY",
                                  ["launch-demo: no canvas at x.gif"], []))
        self.assertEqual(runners.calls, [])


class CliMixin:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.which = FakeWhich(ALL_TOOLS)
        self.runners = FakeRunners()

    def run_cli(self, argv):
        return cli_contract.capture(launch_demo.main, argv, root=self.root,
                                    which=self.which, runner=self.runners,
                                    platform="darwin")


class TestConfigLeg(CliMixin, cli_contract.CliContract,
                    cli_contract.ReportContract, unittest.TestCase):
    usage_fragment = "python3 tools/launch_demo.py config | probe | render"
    summary_line = "launch-demo: 0 problem(s)"

    def clean_cli(self):
        write_config(self.root, VALID)
        return self.run_cli(["config"])

    def test_a_ship_config_prints_the_ship_verdict(self):
        code, out = self.clean_cli()
        self.assertEqual((code, out),
                         (0, "SHIP\nlaunch-demo: 0 problem(s)\n"))

    def test_an_on_demand_config_prints_the_on_demand_verdict(self):
        write_config(self.root, {**VALID, "when": "on-demand"})
        self.assertEqual(self.run_cli(["config"]),
                         (0, "ON-DEMAND\nlaunch-demo: 0 problem(s)\n"))

    def test_no_config_prints_the_none_verdict(self):
        """Most repos have no config; Ship branches on verdict words
        alone, so absence is a verdict here, never a problem (#888)."""
        self.assertEqual(self.run_cli(["config"]),
                         (0, "NONE\nlaunch-demo: 0 problem(s)\n"))

    def test_a_config_ship_cannot_read_is_problems_and_no_verdict(self):
        """Ship acts on the verdict alone, so a misspelt when or bytes
        that are not JSON must reach it as problems, never as a quiet
        nothing (#863)."""
        for payload in ({**VALID, "when": "Ship"}, "{not json"):
            with self.subTest(payload=payload):
                write_config(self.root, payload)
                code, out = self.run_cli(["config"])
                self.assertEqual(code, 1)
                self.assertNotIn("SHIP", out.splitlines())
                self.assertEqual(out.splitlines()[-1],
                                 "launch-demo: 1 problem(s)")

    def test_an_invalid_config_prints_each_problem_and_the_count(self):
        write_config(self.root, {"when": "always", "recorder": "gif"})
        code, out = self.run_cli(["config"])
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), [
            f'{LABEL} when must be "ship" or "on-demand"',
            f'{LABEL} recorder must be "terminal" or "browser"',
            f"{LABEL} has no against",
            f"{LABEL} has no publish",
            "launch-demo: 4 problem(s)"])


class TestProbeLeg(CliMixin, unittest.TestCase):
    def test_ready_when_nothing_is_missing(self):
        write_config(self.root, VALID)
        code, out = self.run_cli(["probe"])
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["READY",
                                            "launch-demo: 0 problem(s)"])

    def test_copy_only_names_each_missing_tool(self):
        write_config(self.root, VALID)
        self.which = FakeWhich({**ALL_TOOLS, "ffmpeg": None})
        missing, _ = launch_demo.probe(
            {**VALID, "voice": SAY}, self.which, self.runners)
        (_, purpose, hint), = missing
        code, out = self.run_cli(["probe"])
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), [
            f"launch-demo: missing ffmpeg — {purpose}; install: {hint}",
            "COPY-ONLY",
            "launch-demo: 0 problem(s)"])

    def test_a_missing_config_is_a_problem_exit(self):
        code, out = self.run_cli(["probe"])
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), [
            "launch-demo: missing docs/launch-demo.json",
            "launch-demo: 1 problem(s)"])


COPY = """## What it is

The board is one picture of every run. It needs no commands
to read.

## What it does

It places each run on its stage. It counts the boxes that are
checked. It marks the runs that cannot be oriented.

## How it helps

You see where everything is at a glance. Nothing is guessed.
"""
STORYBOARD = {
    "title": "Pipeline board",
    "tagline": "Every run, one picture",
    "intro": "The board is one picture of every run.",
    "steps": [{"say": "It places each run on its stage.",
               "do": ["python3 board.py"]},
              {"say": "It counts the boxes that are checked.",
               "do": []}],
    "outro": "You see where everything is at a glance.",
}
SB = "launch-demo: storyboard"


def storyboard(**changes):
    board = {k: v for k, v in STORYBOARD.items()}
    board["steps"] = [dict(step) for step in STORYBOARD["steps"]]
    board.update(changes)
    return board


class TestBody(unittest.TestCase):
    """launch.md's body starts after the line protocol.frontmatter_end
    names (ADR-0118), with the body's bytes kept exactly."""

    def test_every_shape(self):
        for name, text, end in SHAPES:
            with self.subTest(shape=name):
                expected = (text if end is None else "".join(
                    text.splitlines(keepends=True)[end + 1:]))
                self.assertEqual(launch_demo._body(text), expected)


class TestCheckStoryboard(unittest.TestCase):
    def check(self, board, recorder="terminal"):
        return launch_demo.check_storyboard(board, COPY, recorder)

    def test_a_conformant_terminal_storyboard(self):
        self.assertEqual(self.check(STORYBOARD), [])

    def test_a_conformant_browser_storyboard_takes_string_dos(self):
        board = storyboard()
        board["steps"][0]["do"] = "await page.click('#count');"
        board["steps"][1]["do"] = ""
        self.assertEqual(self.check(board, "browser"), [])

    COPY = """# Launch: X

## What it is
X finds broken
links. It is fast.
## What it does
- It reads every page.
* It lists what
  is broken. It says where.
1. It asks first.
2) It fixes them.

## How it helps
You ship "working links." Nothing breaks (or almost.) It speaks many languages, e.g. French. **It is free.** Try it.

> It just works.
> People like it.
It took from 2019 to
2024. Then it shipped.
"""

    def test_a_sentence_is_one_whatever_markdown_stands_around_it(self):
        for line in ("X finds broken links.", "It is fast.", "It reads every page.", "It lists what is broken.",
                     "It says where.", "It asks first.", "It fixes them.", 'You ship "working links."',
                     "Nothing breaks (or almost.)", "It speaks many languages, e.g. French.", "Try it.",
                     "It just works.", "People like it.", "It took from 2019 to 2024.", "Then it shipped."):
            with self.subTest(line):
                self.assertEqual(launch_demo.check_storyboard(
                    storyboard(intro=line, outro=line, steps=[{"say": line}]), self.COPY, "terminal"), [])

    def test_a_line_that_keeps_its_list_marker_still_passes(self):
        line = "- It reads every page."
        self.assertEqual(launch_demo.check_storyboard(
            storyboard(intro=line, outro=line, steps=[{"say": line}]), f"## What it does\n\n{line}\n", "terminal"), [])

    def accepts(self, line, copy):
        return not launch_demo.check_storyboard(
            storyboard(intro=line, outro=line, steps=[{"say": line}]), copy, "terminal")

    def test_a_quote_or_bracket_inside_a_sentence_does_not_end_it(self):
        for whole, piece in (('She said "It works!" and left.', "and left."),
                             ('It answers "is it broken?" for every page.', 'It answers "is it broken?"'),
                             ("It reads files (docs, notes, etc.) and lists links.", "and lists links."),
                             ("It answers *why?* before you ask.", "before you ask."),
                             ('It answers "is it up?" 24 hours a day.', "24 hours a day."),
                             ('It answers "is it up?" — on every page.', "— on every page."),
                             ("It speaks to all (oui!) à tous.", "à tous.")):
            with self.subTest(whole):
                self.assertTrue(self.accepts(whole, f"## What it is\n{whole} Try it.\n"))
                self.assertFalse(self.accepts(piece, f"## What it is\n{whole} Try it.\n"))

    def test_a_small_letter_may_start_the_next_sentence(self):
        for first, second in (("You keep your tools.", "npm installs it in one line."), ("It is fast!", "iPhone users love it."),
                              ("It takes approx.", "five minutes.")):
            for copy in (f"# A\n{first} {second}\n", f"# A\n\n{first} {second}\n"):
                with self.subTest(copy):
                    self.assertTrue(self.accepts(first, copy) and self.accepts(second, copy))
                    self.assertFalse(self.accepts(f"{first} {second}", copy))

    def test_each_marker_opens_a_block_and_each_closer_ends_a_sentence(self):
        for opener in ("- ", "+ ", "* ", "  - ", "12. ", "3) ", "- [ ] ", "- [X] ", "> ", ">", "> > ", "   > "):
            with self.subTest(opener):
                copy = f"People tell us:\n{opener}It just works.\n"
                self.assertTrue(self.accepts("It just works.", copy))
                self.assertFalse(self.accepts("People tell us: It just works.", copy))
        for heading in ("# A", "### A", "  ###### A"):
            self.assertTrue(self.accepts("It works.", f"{heading}\nIt works.\n"), heading)
        self.assertFalse(self.accepts("It works.", "#A\nIt works.\n"))
        for closer in ("\"", "'", "”", "’", ")", "*", "_", "**"):
            self.assertTrue(self.accepts("Try it.", f"It works.{closer} Try it.\n"), closer)
        for short in ("e.g.", "i.e.", "vs."):
            self.assertTrue(self.accepts(f"One {short} Two.", f"# A\nOne {short} Two.\n"), short)
        self.assertTrue(self.accepts("Now.", "# A\nIt has the revs. Now.\n"))
        self.assertTrue(self.accepts("It works for all.", "So:\n> It works\n> for all.\n"))
        self.assertTrue(self.accepts("A 3.5 b.", "# A\nA\n3.5 b.\n"))

    def test_a_piece_or_a_join_is_still_no_sentence(self):
        for line in ("X finds broken", "links.", "is broken.", "It reads every page. It lists what is broken.",
                     "What it is X finds broken links.", "X finds broken links. It is fast.", "French. It is free.",
                     "It fixes them. How it helps", "-", ">", "2)"):
            with self.subTest(line):
                self.assertEqual(launch_demo.check_storyboard(
                    storyboard(intro=line, outro="Try it.", steps=[{"say": "Try it."}]), self.COPY, "terminal"),
                    [f"{SB} intro is not a sentence of launch.md"])

    def test_empty_and_fragment_narration_is_not_a_sentence(self):
        for bad in ("", "   ", "unch"):
            with self.subTest(line=bad):
                self.assertEqual(
                    self.check(storyboard(intro=bad)),
                    [f"{SB} intro is not a sentence of launch.md"])
                board = storyboard()
                board["steps"][0]["say"] = bad
                self.assertEqual(
                    self.check(board),
                    [f"{SB} step 1 narration is not a sentence of"
                     " launch.md"])

    def test_each_missing_field_is_named(self):
        for field in ("title", "tagline", "intro", "steps", "outro"):
            with self.subTest(field=field):
                board = storyboard()
                del board[field]
                self.assertEqual(self.check(board),
                                 [f"{SB} has no {field}"])

    def test_title_and_tagline_must_be_non_empty_strings(self):
        # #1949
        self.assertEqual(
            self.check(storyboard(title=5, tagline=None)),
            [f"{SB} title must be a non-empty string",
             f"{SB} tagline must be a non-empty string"])

    def test_several_missing_fields_come_in_field_order(self):
        board = storyboard()
        del board["outro"], board["title"], board["steps"]
        self.assertEqual(self.check(board), [f"{SB} has no title",
                                             f"{SB} has no steps",
                                             f"{SB} has no outro"])

    def test_steps_must_be_a_non_empty_list(self):
        for bad in ([], "x"):
            with self.subTest(steps=bad):
                self.assertEqual(self.check(storyboard(steps=bad)),
                                 [f"{SB} steps must be a non-empty list"])

    def test_a_step_without_say(self):
        board = storyboard()
        del board["steps"][0]["say"]
        self.assertEqual(self.check(board), [f"{SB} step 1 has no say"])

    def test_a_terminal_do_must_be_a_list(self):
        board = storyboard()
        board["steps"][0]["do"] = "python3 board.py"
        self.assertEqual(self.check(board),
                         [f"{SB} step 1 do must be a list of commands"])

    def test_a_terminal_command_vhs_cannot_type_is_a_problem(self):
        # A vhs string literal has no escapes: a command holding a line
        # break, or all three of its delimiters, cannot be typed as
        # written, and rewriting it would type a different command.
        for command in ("echo a\necho b", "echo `a` \"b\" 'c'", 7):
            with self.subTest(command=command):
                board = storyboard()
                board["steps"][0]["do"] = ["python3 board.py", command]
                self.assertEqual(self.check(board), [
                    f"{SB} step 1 do holds a command vhs cannot type (a"
                    " line break, or all of ` \" ')"])

    def test_a_browser_do_must_be_a_string(self):
        board = storyboard()
        del board["steps"][1]["do"]
        self.assertEqual(self.check(board, "browser"),
                         [f"{SB} step 1 do must be a string"])

    def test_a_step_without_do_is_conformant_for_both(self):
        board = storyboard()
        for step in board["steps"]:
            del step["do"]
        self.assertEqual(self.check(board, "terminal"), [])
        self.assertEqual(self.check(board, "browser"), [])

    def test_an_intro_not_in_the_copy(self):
        board = storyboard(intro="The board is one picture of every repo.")
        self.assertEqual(self.check(board),
                         [f"{SB} intro is not a sentence of launch.md"])

    def test_a_narration_line_not_in_the_copy(self):
        board = storyboard()
        board["steps"][1]["say"] = "It counts the boxes that are ticked."
        self.assertEqual(
            self.check(board),
            [f"{SB} step 2 narration is not a sentence of launch.md"])

    def test_an_outro_not_in_the_copy(self):
        board = storyboard(outro="Something is guessed.")
        self.assertEqual(self.check(board),
                         [f"{SB} outro is not a sentence of launch.md"])

    def test_the_comparison_is_whitespace_normalised(self):
        # "It needs no commands\nto read." wraps in the copy.
        board = storyboard(intro="It needs no commands to read.")
        self.assertEqual(self.check(board), [])
        board = storyboard(intro="It  needs no\ncommands to read.")
        self.assertEqual(self.check(board), [])

    def test_a_non_object_storyboard(self):
        for bad in ([], "x", None):
            with self.subTest(storyboard=bad):
                self.assertEqual(self.check(bad),
                                 [f"{SB} is not a JSON object"])


PLAN_BOARD = {"title": "T", "tagline": "G", "intro": "A.",
              "steps": [{"say": "B.", "do": ["python3 board.py"]}],
              "outro": "C."}


class TestPlan(unittest.TestCase):
    def test_the_timeline_of_a_one_step_storyboard(self):
        plan = launch_demo.plan(PLAN_BOARD, [2.0, 3.0, 1.0])
        self.assertEqual(plan["title"], "T")
        self.assertEqual(plan["tagline"], "G")
        self.assertEqual(plan["scenes"], [
            {"kind": "title", "say": "A.", "do": [], "hold": 3.0,
             "offset": 0.0},
            {"kind": "step", "say": "B.", "do": ["python3 board.py"],
             "hold": 3.5, "offset": 3.0},
            {"kind": "outro", "say": "C.", "do": [], "hold": 1.5,
             "offset": 7.3}])
        self.assertEqual(plan["planned"], 8.8)

    def test_a_long_intro_holds_the_title_card_past_its_floor(self):
        plan = launch_demo.plan(PLAN_BOARD, [4.0, 3.0, 1.0])
        self.assertEqual(plan["scenes"][0]["hold"], 4.5)

    def test_a_string_or_empty_do_adds_no_typing_time(self):
        for do in ("await page.click('#count');", []):
            with self.subTest(do=do):
                board = {**PLAN_BOARD, "steps": [{"say": "B.", "do": do}]}
                plan = launch_demo.plan(board, [2.0, 3.0, 1.0])
                self.assertEqual(plan["scenes"][2]["offset"], 6.5)
                self.assertEqual(plan["scenes"][1]["do"], do)

    def test_a_step_without_do_plans_an_empty_one(self):
        board = {**PLAN_BOARD, "steps": [{"say": "B."}]}
        plan = launch_demo.plan(board, [2.0, 3.0, 1.0])
        self.assertEqual(plan["scenes"][1]["do"], [])

    def test_a_seconds_count_that_does_not_fit_is_a_caller_slip(self):
        with self.assertRaises(ValueError):
            launch_demo.plan(PLAN_BOARD, [2.0, 3.0])


def duration_argv(path):
    return ["-v", "error", "-show_entries", "format=duration", "-of",
            "default=noprint_wrappers=1:nokey=1", str(path)]


def writes(path_index=-1, text="x"):
    """A fake answer that writes the file named by one of its args."""
    def answer(args, input):
        Path(args[path_index]).write_text(text, encoding="utf-8")
        return ""
    return answer


class WorkdirMixin:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name) / "work"
        self.work.mkdir()


class TestNarrate(WorkdirMixin, unittest.TestCase):
    LINES = ["A.", "B."]
    VOICE = SAY

    def test_each_line_is_spoken_to_its_own_wav_and_measured(self):
        runners = FakeRunners({"say": [writes(), writes()],
                               "ffprobe": ["2.0\n", "3.0\n"]})
        clips, problems = launch_demo.narrate(self.LINES, self.VOICE,
                                              self.work, runners)
        one, two = self.work / "line-1.wav", self.work / "line-2.wav"
        self.assertEqual(problems, [])
        self.assertEqual(clips, [(one, 2.0), (two, 3.0)])
        self.assertEqual(runners.calls, [
            ("say", launch_demo.VOICE_TIMEOUT, ["-o", str(one)], "A.\n"),
            ("ffprobe", launch_demo.PROBE_TIMEOUT, duration_argv(one), None),
            ("say", launch_demo.VOICE_TIMEOUT, ["-o", str(two)], "B.\n"),
            ("ffprobe", launch_demo.PROBE_TIMEOUT, duration_argv(two), None),
        ])

    def test_a_failing_voice_stops_at_its_line(self):
        err = subprocess.CalledProcessError(1, ["say"],
                                            stderr="Voice not found\n")
        runners = FakeRunners({"say": [err, writes()]})
        self.assertEqual(
            launch_demo.narrate(self.LINES, self.VOICE, self.work, runners),
            (None, ["launch-demo: voice failed on line 1: Voice not found"]))
        self.assertEqual(runners.binaries(), ["say"])

    def test_a_hung_voice_is_the_same_shape(self):
        err = subprocess.TimeoutExpired(["say"], 60)
        runners = FakeRunners({"say": [err]})
        import cli
        self.assertEqual(
            launch_demo.narrate(self.LINES, self.VOICE, self.work, runners),
            (None, [f"launch-demo: voice failed on line 1: {cli.detail(err)}"]))

    def test_a_voice_that_writes_nothing(self):
        runners = FakeRunners({"say": [""]})
        self.assertEqual(
            launch_demo.narrate(self.LINES, self.VOICE, self.work, runners),
            (None, ["launch-demo: voice wrote no file for line 1"]))

    def test_an_unmeasurable_wav_is_a_voice_failure(self):
        err = subprocess.CalledProcessError(
            1, ["ffprobe"], stderr="header\nInvalid data found\n")
        runners = FakeRunners({"say": [writes(), writes()],
                               "ffprobe": ["2.0\n", err]})
        self.assertEqual(
            launch_demo.narrate(self.LINES, self.VOICE, self.work, runners),
            (None, ["launch-demo: voice failed on line 2: Invalid data"
                    " found"]))

    def test_the_voice_template_names_the_binary(self):
        runners = FakeRunners({"espeak-ng": [writes()], "ffprobe": ["1.0\n"]})
        clips, problems = launch_demo.narrate(
            ["A."], ["espeak-ng", "-w", "{out}"], self.work, runners)
        self.assertEqual(problems, [])
        self.assertEqual(runners.calls[0][:3],
                         ("espeak-ng", launch_demo.VOICE_TIMEOUT,
                          ["-w", str(self.work / "line-1.wav")]))


class TestVoiceTemplate(WorkdirMixin, unittest.TestCase):
    """The loaded voice reaches probe and narrate already parsed: a
    workdir with a space stays one {out} argv element, and both legs
    name the same binary (issue #749)."""

    def loaded(self, voice):
        root = Path(self.tmp.name)
        write_config(root, {**VALID, "voice": voice})
        config, problems = launch_demo.load(root, platform="darwin")
        self.assertEqual(problems, [])
        return config

    def test_a_workdir_with_a_space_is_one_out_token(self):
        work = Path(self.tmp.name) / "my work"
        work.mkdir()
        runners = FakeRunners({"say": [writes()], "ffprobe": ["1.0\n"]})
        clips, problems = launch_demo.narrate(
            ["A."], self.loaded("say -o {out}")["voice"], work, runners)
        self.assertEqual(problems, [])
        self.assertEqual(runners.calls[0][2], ["-o", str(work / "line-1.wav")])

    def test_probe_and_narrate_agree_on_the_binary(self):
        config = self.loaded("'/opt/my voice/piper' -o {out}")
        which = FakeWhich({**ALL_TOOLS, "/opt/my voice/piper": None})
        missing, _ = launch_demo.probe(config, which, FakeRunners())
        runners = FakeRunners({"/opt/my voice/piper": [writes()],
                               "ffprobe": ["1.0\n"]})
        _, problems = launch_demo.narrate(["A."], config["voice"], self.work,
                                          runners)
        self.assertEqual(problems, [])
        self.assertEqual([entry[0] for entry in missing],
                         [runners.calls[0][0]])
        self.assertEqual(runners.calls[0][0], "/opt/my voice/piper")


class TestRecordTerminal(WorkdirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.plan = launch_demo.plan(PLAN_BOARD, [2.0, 3.0, 1.0])
        self.raw = self.work / "raw.mp4"
        self.tape = self.work / "demo.tape"

    def record(self, runners):
        return launch_demo.record_terminal(self.plan, self.work, "bash",
                                           runners)

    def test_the_tape_the_vhs_run_and_the_offsets_at_the_planned_length(self):
        runners = FakeRunners({"vhs": [lambda args, input:
                                       self.raw.write_text("v") and ""],
                               "ffprobe": ["8.8\n"]})
        result, problems = self.record(runners)
        self.assertEqual(problems, [])
        self.assertEqual(result, (self.raw, [0.0, 3.0, 7.3]))
        self.assertEqual(runners.calls, [
            ("vhs", launch_demo.RECORD_TIMEOUT, [str(self.tape)], None),
            ("ffprobe", launch_demo.PROBE_TIMEOUT, duration_argv(self.raw),
             None)])
        lines = self.tape.read_text(encoding="utf-8").splitlines()
        # vhs 0.11.0 parses only a quoted Output path (an unquoted
        # absolute one is `Expected file path after output`).
        self.assertEqual(lines[:6], [
            f'Output "{self.raw.resolve()}"', "Set Shell bash",
            "Set Width 1280", "Set Height 720", "Set FontSize 18",
            "Set TypingSpeed 50ms"])
        body = lines[6:]
        blocks = []
        for line in body:
            if line == "Hide":
                blocks.append([])
            blocks[-1].append(line)
        self.assertEqual(len(blocks), 3)
        for block, text, commands, sleep in (
                (blocks[0], ("T", "G"), [], "Sleep 3.0s"),
                (blocks[1], ("B.",), ["python3 board.py"], "Sleep 3.5s"),
                (blocks[2], ("C.",), [], "Sleep 1.5s")):
            self.assertEqual(block[0], "Hide")
            self.assertTrue(block[1].startswith("Type "), block[1])
            self.assertIn("clear; printf", block[1])
            for part in text:
                self.assertIn(part, block[1])
            self.assertEqual(block[2:4], ["Enter", "Show"])
            typed = block[4:-1]
            self.assertEqual(len(typed), 2 * len(commands))
            for index, command in enumerate(commands):
                self.assertTrue(typed[2 * index].startswith("Type "))
                self.assertIn(command, typed[2 * index])
                self.assertEqual(typed[2 * index + 1], "Enter")
            self.assertEqual(block[-1], sleep)

    def test_offsets_scale_by_the_recorded_over_planned_ratio(self):
        # vhs renders about 6 % shorter than its tape's Sleeps add up
        # to, uniformly, so the planned offsets are scaled by what was
        # recorded: 8.272 s is 94 % of the planned 8.8 s.
        runners = FakeRunners({"vhs": [lambda args, input:
                                       self.raw.write_text("v") and ""],
                               "ffprobe": ["8.272\n"]})
        result, problems = self.record(runners)
        self.assertEqual(problems, [])
        self.assertEqual(result, (self.raw, [0.0, 2.82, 6.862]))

    def test_a_ratio_outside_the_band_is_a_problem_and_no_result(self):
        for recorded, ratio in (("6.0", "0.68"), ("12.0", "1.36")):
            with self.subTest(recorded=recorded):
                runners = FakeRunners({"vhs": [lambda args, input:
                                               self.raw.write_text("v")
                                               and ""],
                                       "ffprobe": [f"{recorded}\n"]})
                self.assertEqual(self.record(runners), (None, [
                    f"launch-demo: recording ran {recorded} s where the plan"
                    f" expected 8.8 s — a ratio of {ratio}, outside"
                    " 0.75–1.25; narration would drift"]))
        self.assertEqual(launch_demo.DRIFT_BAND, (0.75, 1.25))

    @unittest.skipUnless(shutil.which("bash"), "needs bash")
    def test_narration_is_printed_verbatim_and_never_run(self):
        # Narration is prose, often markdown: a backtick, an apostrophe
        # and a double quote together, with shell syntax between them.
        # The screen line must type as one vhs string and print the
        # sentence exactly in the recorder's shell, running none of it.
        say = ("Run `make; touch ran-1` and it's \"$(touch ran-2)\""
               " at 100% \\ done.")
        board = {**PLAN_BOARD, "steps": [{"say": say, "do": []}]}
        self.plan = launch_demo.plan(board, [2.0, 3.0, 1.0])
        runners = FakeRunners({"vhs": [lambda args, input:
                                       self.raw.write_text("v") and ""],
                               "ffprobe": ["7.3\n"]})
        self.assertEqual(self.record(runners)[1], [])
        typed = [line for line in self.tape.read_text(
            encoding="utf-8").splitlines() if "clear; printf" in line][1]
        quote, literal = typed[5], typed[6:-1]
        self.assertEqual((typed[:5], typed[-1]), ("Type ", quote))
        self.assertNotIn(quote, literal)
        shell = Path(self.tmp.name) / "shell"
        shell.mkdir()
        printed = subprocess.run(
            ["bash", "-c", literal.removeprefix("clear; ")], cwd=shell,
            capture_output=True, text=True, check=True).stdout
        self.assertEqual(re.sub(r"\x1b\[[0-9;]*m", "", printed),
                         say + "\n\n")
        self.assertEqual(list(shell.iterdir()), [])

    def test_a_failing_vhs(self):
        err = subprocess.CalledProcessError(
            1, ["vhs"], stderr="File: demo.tape\nttyd: command not found\n")
        self.assertEqual(self.record(FakeRunners({"vhs": [err]})), (None, [
            "launch-demo: terminal recorder failed: ttyd: command not"
            " found"]))

    def test_a_hung_vhs(self):
        import cli
        err = subprocess.TimeoutExpired(["vhs"], 600)
        self.assertEqual(self.record(FakeRunners({"vhs": [err]})), (None, [
            f"launch-demo: terminal recorder failed: {cli.detail(err)}"]))


SUMMARY_ARGV = ["-v", "error", "-show_entries",
                "stream=codec_type,codec_name:format=duration"]
PROBE_LINES = "codec_name=h264\ncodec_type=video\ncodec_name=aac\n" \
              "codec_type=audio\n"
ENCODE_TAIL = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
               "-c:a", "aac", "-movflags", "+faststart"]


class TestAssemble(WorkdirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.raw = self.work / "raw.mp4"
        self.clips = [(self.work / "line-1.wav", 2.0),
                      (self.work / "line-2.wav", 3.0)]
        self.out = Path(self.tmp.name) / "publish" / "demo" / "launch.mp4"
        self.scratch_out = self.work / "launch.mp4"

    def assemble(self, runners):
        return launch_demo.assemble(self.raw, self.clips, [0.0, 3.0],
                                    self.out, runners)

    def test_one_ffmpeg_call_then_the_move_then_the_summary(self):
        runners = FakeRunners({"ffmpeg": [writes()],
                               "ffprobe": [PROBE_LINES]})
        summary, problems = self.assemble(runners)
        self.assertEqual(problems, [])
        self.assertEqual(summary, ["launch-demo: codec_name=h264",
                                   "launch-demo: codec_type=video",
                                   "launch-demo: codec_name=aac",
                                   "launch-demo: codec_type=audio"])
        self.assertTrue(self.out.is_file())
        self.assertFalse(self.scratch_out.exists())
        self.assertEqual(runners.binaries(), ["ffmpeg", "ffprobe"])
        binary, timeout, args, _ = runners.calls[0]
        self.assertEqual(timeout, launch_demo.FFMPEG_TIMEOUT)
        self.assertEqual(args[:7], ["-y", "-i", str(self.raw),
                                    "-i", str(self.clips[0][0]),
                                    "-i", str(self.clips[1][0])])
        self.assertEqual(args[7], "-filter_complex")
        graph = args[8]
        self.assertIn("adelay=0|0", graph)
        self.assertIn("adelay=3000|3000", graph)
        self.assertEqual(graph.count("amix=inputs=2"), 1)
        self.assertIn("scale=1280:720", graph)
        self.assertIn("pad=1280:720", graph)
        self.assertEqual(args[-11:], ENCODE_TAIL + [str(self.scratch_out)])
        self.assertNotIn(str(self.out), args)
        self.assertEqual(runners.calls[1],
                         ("ffprobe", launch_demo.PROBE_TIMEOUT,
                          SUMMARY_ARGV + [str(self.scratch_out)], None))

    def test_a_scratch_on_another_filesystem_still_publishes(self):
        # A tmpfs /tmp (Fedora, Arch) puts the scratch mp4 on another
        # device than the repo: a rename across them is EXDEV, so the
        # result is moved beside `out` first and renamed there.
        real_rename, real_replace = os.rename, os.replace

        def same_device_only(real):
            def rename(src, dst, *args, **kwargs):
                if Path(src).parent != Path(dst).parent:
                    raise OSError(errno.EXDEV, "Invalid cross-device link")
                return real(src, dst, *args, **kwargs)
            return rename
        runners = FakeRunners({"ffmpeg": [writes()],
                               "ffprobe": [PROBE_LINES]})
        with mock.patch("os.rename", same_device_only(real_rename)), \
                mock.patch("os.replace", same_device_only(real_replace)):
            summary, problems = self.assemble(runners)
        self.assertEqual(problems, [])
        self.assertEqual(self.out.read_text(encoding="utf-8"), "x")
        self.assertEqual(sorted(p.name for p in self.out.parent.iterdir()),
                         ["launch.mp4"])
        self.assertFalse(self.scratch_out.exists())

    def test_a_failing_ffmpeg_leaves_nothing_at_out(self):
        err = subprocess.CalledProcessError(
            1, ["ffmpeg"], stderr="ffmpeg version 8.1\nUnrecognized option"
                                  " 'nope'\n")
        self.assertEqual(self.assemble(FakeRunners({"ffmpeg": [err]})),
                         (None, ["launch-demo: ffmpeg failed: Unrecognized"
                                 " option 'nope'"]))
        self.assertFalse(self.out.exists())

    def test_a_hung_ffmpeg(self):
        import cli
        err = subprocess.TimeoutExpired(["ffmpeg"], 600)
        self.assertEqual(self.assemble(FakeRunners({"ffmpeg": [err]})),
                         (None, [f"launch-demo: ffmpeg failed:"
                                 f" {cli.detail(err)}"]))

    def test_an_unreadable_result_is_the_same_problem_and_no_file(self):
        err = subprocess.CalledProcessError(
            1, ["ffprobe"], stderr="moov atom not found\n")
        runners = FakeRunners({"ffmpeg": [writes()], "ffprobe": [err]})
        self.assertEqual(self.assemble(runners),
                         (None, ["launch-demo: ffmpeg failed: moov atom not"
                                 " found"]))
        self.assertFalse(self.out.exists())


LAUNCH_MD = """---
launch: demo
date: 2026-10-08
sources: [docs/features/demo/prd.md]
video: launch.mp4
---

# Launch: demo

""" + COPY


def vhs_writes_raw(args, input):
    (Path(args[0]).parent / "raw.mp4").write_text("v", encoding="utf-8")
    return ""


def produced_script():
    """Fakes for one PRODUCED terminal run of STORYBOARD: four narration
    lines, the recording, the mux, the summary."""
    return {"say": [writes()] * 4,
            "ffprobe": ["2.0\n", "3.0\n", "1.0\n", "1.0\n", "10.5\n",
                        PROBE_LINES],
            "vhs": [vhs_writes_raw],
            "ffmpeg": [writes()]}


class RenderMixin:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        write_config(self.root, {**VALID, "publish": "out",
                                 "voice": "say -o {out}"})
        self.config, _ = launch_demo.load(self.root, platform="darwin")
        self.slug_dir = self.root / "out" / "demo"
        self.slug_dir.mkdir(parents=True)
        (self.slug_dir / "launch.md").write_text(LAUNCH_MD, encoding="utf-8")
        (self.slug_dir / "storyboard.json").write_text(
            json.dumps(STORYBOARD), encoding="utf-8")
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.which = FakeWhich(ALL_TOOLS)
        self.runners = FakeRunners(produced_script())

    def render(self):
        return launch_demo.render(self.root, self.config, "demo", self.which,
                                  self.runners, scratch=self.scratch)

    def published(self):
        return sorted(path.name for path in self.slug_dir.iterdir())


class TestRender(RenderMixin, unittest.TestCase):
    def test_no_copy_is_the_missing_problem(self):
        (self.slug_dir / "launch.md").unlink()
        self.assertEqual(self.render(),
                         (None, [], ["launch-demo: missing out/demo/launch.md"]))

    def test_no_storyboard_is_the_missing_problem(self):
        (self.slug_dir / "storyboard.json").unlink()
        self.assertEqual(self.render(), (None, [], [
            "launch-demo: missing out/demo/storyboard.json"]))

    def test_a_bad_storyboard_is_problems_before_any_tool_runs(self):
        board = storyboard(outro="Something is guessed.")
        (self.slug_dir / "storyboard.json").write_text(json.dumps(board),
                                                       encoding="utf-8")
        self.assertEqual(self.render(), (None, [], [
            f"{SB} outro is not a sentence of launch.md"]))
        self.assertEqual(self.runners.calls, [])

    def test_a_slug_that_is_not_a_plain_name_is_refused(self):
        for bad in ("../..", "../../outside", "a/b", "/abs", ""):
            with self.subTest(slug=bad):
                self.assertEqual(
                    launch_demo.render(self.root, self.config, bad,
                                       self.which, self.runners,
                                       scratch=self.scratch),
                    (None, [], ["launch-demo: slug must be a plain"
                                " directory name"]))
        self.assertEqual(self.runners.calls, [])

    def test_a_missing_tool_is_copy_only_before_any_tool_runs(self):
        self.which = FakeWhich({**ALL_TOOLS, "vhs": None})
        verdict, lines, problems = self.render()
        self.assertEqual((verdict, problems), ("COPY-ONLY", []))
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("launch-demo: missing vhs — "),
                        lines)
        self.assertEqual(self.runners.calls, [])
        self.assertEqual(self.published(), ["launch.md", "storyboard.json"])

    def test_a_produced_run_in_order(self):
        verdict, lines, problems = self.render()
        self.assertEqual((verdict, problems), ("PRODUCED", []))
        self.assertEqual(lines[:3], [
            f"launch-demo: scratch {self.scratch}",
            "launch-demo: wrote out/demo/demo.tape",
            "launch-demo: wrote out/demo/launch.mp4"])
        self.assertEqual(lines[3:], ["launch-demo: codec_name=h264",
                                     "launch-demo: codec_type=video",
                                     "launch-demo: codec_name=aac",
                                     "launch-demo: codec_type=audio"])
        self.assertEqual(self.runners.binaries(), [
            "say", "ffprobe", "say", "ffprobe", "say", "ffprobe", "say",
            "ffprobe", "vhs", "ffprobe", "ffmpeg", "ffprobe"])
        self.assertEqual(self.published(), ["demo.tape", "launch.md",
                                            "launch.mp4", "storyboard.json"])
        self.assertEqual((self.slug_dir / "demo.tape").read_text(),
                         (self.scratch / "demo.tape").read_text())
        for name in ("line-1.wav", "raw.mp4", "demo.tape"):
            self.assertTrue((self.scratch / name).is_file(), name)

    def test_the_narration_is_every_line_in_scene_order(self):
        self.render()
        spoken = [call[3] for call in self.runners.calls if call[0] == "say"]
        self.assertEqual(spoken, [STORYBOARD["intro"] + "\n",
                                  STORYBOARD["steps"][0]["say"] + "\n",
                                  STORYBOARD["steps"][1]["say"] + "\n",
                                  STORYBOARD["outro"] + "\n"])

    def test_a_default_scratch_is_a_named_launch_demo_tempdir(self):
        import shutil
        verdict, lines, _ = launch_demo.render(self.root, self.config, "demo",
                                               self.which, self.runners)
        scratch = Path(lines[0].removeprefix("launch-demo: scratch "))
        self.addCleanup(shutil.rmtree, scratch, True)
        self.assertEqual(verdict, "PRODUCED")
        self.assertTrue(scratch.name.startswith("launch-demo-"))
        self.assertTrue((scratch / "raw.mp4").is_file())

    def test_a_voice_failure_writes_nothing(self):
        err = subprocess.CalledProcessError(1, ["say"],
                                            stderr="Voice not found\n")
        self.runners = FakeRunners({**produced_script(), "say": [err]})
        verdict, lines, problems = self.render()
        self.assertEqual((verdict, problems), (None, [
            "launch-demo: voice failed on line 1: Voice not found"]))
        self.assertEqual(lines, [f"launch-demo: scratch {self.scratch}"])
        self.assertEqual(self.published(), ["launch.md", "storyboard.json"])

    def test_a_drift_failure_writes_nothing(self):
        script = produced_script()
        script["ffprobe"][4] = "20.0\n"
        self.runners = FakeRunners(script)
        verdict, _, problems = self.render()
        self.assertEqual((verdict, problems), (None, [
            "launch-demo: recording ran 20.0 s where the plan expected"
            " 10.3 s — a ratio of 1.94, outside 0.75–1.25; narration would"
            " drift"]))
        self.assertEqual(self.published(), ["launch.md", "storyboard.json"])

    def test_an_ffmpeg_failure_writes_nothing(self):
        err = subprocess.CalledProcessError(
            1, ["ffmpeg"], stderr="Unrecognized option 'nope'\n")
        self.runners = FakeRunners({**produced_script(), "ffmpeg": [err]})
        verdict, _, problems = self.render()
        self.assertEqual((verdict, problems), (None, [
            "launch-demo: ffmpeg failed: Unrecognized option 'nope'"]))
        self.assertEqual(self.published(), ["launch.md", "storyboard.json"])


class TestRenderLeg(RenderMixin, cli_contract.CliContract,
                    unittest.TestCase):
    usage_fragment = "python3 tools/launch_demo.py config | probe | render"
    bad_argv = ("render",)

    def run_cli(self, argv):
        return cli_contract.capture(launch_demo.main, argv, root=self.root,
                                    which=self.which, runner=self.runners,
                                    platform="darwin")

    def test_a_produced_run_prints_lines_verdict_and_summary(self):
        code, out = self.run_cli(["render", "demo"])
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("launch-demo: scratch "))
        self.assertEqual(lines[1:3], ["launch-demo: wrote out/demo/demo.tape",
                                      "launch-demo: wrote out/demo/launch.mp4"])
        self.assertEqual(lines[-2:], ["PRODUCED", "launch-demo: 0 problem(s)"])
        import shutil
        shutil.rmtree(lines[0].removeprefix("launch-demo: scratch "), True)

    def test_problems_print_with_the_count_and_no_verdict(self):
        (self.slug_dir / "storyboard.json").unlink()
        code, out = self.run_cli(["render", "demo"])
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), [
            "launch-demo: missing out/demo/storyboard.json",
            "launch-demo: 1 problem(s)"])


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "launch-demo"


class TestSceneCode(unittest.TestCase):
    def test_a_line_comment_in_do_cannot_swallow_the_wrapper_close(self):
        import launch_demo_drivers
        scene = {"kind": "step", "say": "Open it", "hold": 2,
                 "do": "await page.click('#go') // open the menu"}
        self.assertEqual(
            launch_demo_drivers._scene_code(scene, False),
            "marks.push(Date.now());\n"
            'await caption("Open it");\n'
            "await (async (page) => {\n"
            "await page.click('#go') // open the menu\n"
            "})(page);\n"
            "await sleep(2);")


class TestBrowserFixture(unittest.TestCase):
    def test_the_fixture_storyboard_is_cut_from_its_copy(self):
        board = json.loads((FIXTURE / "storyboard.json").read_text("utf-8"))
        copy = (FIXTURE / "launch.md").read_text("utf-8")
        body = copy.split("\n---\n", 1)[1]
        self.assertEqual(launch_demo.check_storyboard(board, body, "browser"),
                         [])


class TestReachable(unittest.TestCase):
    def test_any_http_status_counts(self):
        for code in (200, 404):
            with self.subTest(status=code):
                self.assertEqual(
                    launch_demo.reachable("http://h", lambda url, t: code),
                    (True, None))

    def test_a_connection_failure_is_its_reason(self):
        import urllib.error

        def head(url, timeout):
            raise urllib.error.URLError("Connection refused")
        self.assertEqual(launch_demo.reachable("http://h", head),
                         (False, "Connection refused"))

    def test_a_timeout_names_the_budget(self):
        def head(url, timeout):
            raise TimeoutError()
        self.assertEqual(launch_demo.reachable("http://h", head),
                         (False, "timed out after 5 s"))

    def test_an_unsendable_url_is_unreachable_not_a_crash(self):
        import http.client

        def head(url, timeout):
            raise http.client.InvalidURL("URL can't contain control chars")
        self.assertEqual(
            launch_demo.reachable("http://h/my page", head),
            (False, "URL can't contain control chars"))

    def test_a_non_http_reply_is_unreachable_not_a_crash(self):
        import http.client

        def head(url, timeout):
            raise http.client.BadStatusLine("SSH-2.0-OpenSSH_9.6")
        self.assertEqual(
            launch_demo.reachable("http://h", head),
            (False, "SSH-2.0-OpenSSH_9.6"))

    def test_the_head_is_asked_with_the_timeout(self):
        seen = []
        launch_demo.reachable("http://h", lambda url, t: seen.append((url, t)))
        self.assertEqual(seen, [("http://h", launch_demo.HEAD_TIMEOUT)])


BROWSER_BOARD = {
    "title": "Counter and greeter", "tagline": "Proved on a fixture",
    "intro": "A single page.",
    "steps": [{"say": "Pressing the button counts.",
               "do": "await page.click('#count'); await page.click('#count');"},
              {"say": "Typing a name greets it.",
               "do": "await page.fill('#name', 'Ada'); await page.click('#greet');"}],
    "outro": "Every recording is comparable."}
MARKS = [1000, 1000, 4100, 8300, 12000]


# What ffprobe measures of a recording of MARKS: a second past the outro.
LENGTH = "13.4\n"


def node_writes(marks=MARKS):
    def answer(args, input):
        work = Path(args[2])
        (work / "raw.webm").write_text("v", encoding="utf-8")
        (work / "marks.json").write_text(json.dumps(marks), encoding="utf-8")
        return ""
    return answer


class CwdMixin:
    """Run the test from a throwaway working directory: the browser
    adapter makes its driver's directory under the current one (the
    repo root by the CLI contract), and a test must not make it in the
    checkout it runs from."""

    def setUp(self):
        super().setUp()
        cwd = tempfile.TemporaryDirectory()
        self.addCleanup(cwd.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(cwd.name)
        self.cwd = Path.cwd()


def node_records(seen, then):
    """A fake node run that notes the driver it was handed — its path,
    its text at run time — then answers as `then` does."""
    def answer(args, input):
        driver = Path(args[0])
        seen.append((driver, driver.read_text(encoding="utf-8")))
        if isinstance(then, BaseException):
            raise then
        return then(args, input)
    return answer


NODE_ESM_FAILURE = (
    "node:internal/modules/package_json_reader:314\n"
    "  throw new ERR_MODULE_NOT_FOUND(packageName, fileURLToPath(base),"
    " null);\n"
    "        ^\n"
    "\n"
    "Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'playwright'"
    " imported from /x/demo.mjs\n"
    "    at Object.getPackageJSONURL (node:internal/modules/"
    "package_json_reader:314:9)\n"
    "    at packageResolve (node:internal/modules/esm/resolve:767:81)"
    " {\n"
    "  code: 'ERR_MODULE_NOT_FOUND'\n"
    "}\n"
    "\n"
    "Node.js v22.22.3\n")


# Playwright 1.64.0's real stderr under node v22.22.3 when its browser is
# missing (absolute paths trimmed to /x): Node prints the uncaught error
# as its bare message, with no `Error:` prefix (verification Failure 5).
NODE_BROWSER_MISSING = (
    "node:internal/modules/run_main:123\n"
    "    triggerUncaughtException(\n"
    "    ^\n"
    "\n"
    "browserType.launch: Executable doesn't exist at /x/browsers/"
    "chromium_headless_shell-1248/chrome-headless-shell-mac-arm64/"
    "chrome-headless-shell\n"
    "\u2554" + "\u2550" * 60 + "\u2557\n"
    "\u2551 Looks like Playwright was just installed or updated.       \u2551\n"
    "\u2551 Please run the following command to download new browsers: \u2551\n"
    "\u2551                                                            \u2551\n"
    "\u2551     npx playwright install                                 \u2551\n"
    "\u2551                                                            \u2551\n"
    "\u2551 <3 Playwright Team                                         \u2551\n"
    "\u255a" + "\u2550" * 60 + "\u255d\n"
    "    at /x/launch-demo-x/demo.mjs:29:32 {\n"
    "  log: [],\n"
    "  name: 'Error'\n"
    "}\n"
    "\n"
    "Node.js v22.22.3\n")

class TestRecordBrowser(CwdMixin, WorkdirMixin, unittest.TestCase):
    AGAINST = "http://127.0.0.1:8765"

    def setUp(self):
        super().setUp()
        self.plan = launch_demo.plan(BROWSER_BOARD, [2.0, 3.0, 3.5, 1.0])

    def assert_driver_ran_from_a_cleaned_cwd_scratch(self, seen):
        [(driver, text)] = seen
        self.assertEqual(driver.name, "demo.mjs")
        self.assertEqual(driver.parent.parent, self.cwd)
        self.assertTrue(driver.parent.name.startswith("launch-demo-"),
                        driver)
        self.assertFalse(driver.is_relative_to(self.work.resolve()))
        self.assertNotEqual(driver.parent.parent,
                            Path(tempfile.gettempdir()).resolve())
        self.assertEqual(text, (self.work / "demo.mjs").read_text(
            encoding="utf-8"))
        self.assertFalse(driver.parent.exists())
        self.assertEqual(list(self.cwd.iterdir()), [])
        for kept in ("demo.mjs", "title.html", "outro.html"):
            self.assertTrue((self.work / kept).is_file(), kept)

    def test_the_driver_runs_from_a_scratch_dir_under_the_cwd(self):
        seen = []
        runners = FakeRunners({"node": [node_records(seen, node_writes())], "ffprobe": [LENGTH]})
        result, problems = self.record(runners)
        self.assertEqual(problems, [])
        self.assertEqual(runners.calls[0][2][1:],
                         [self.AGAINST, str(self.work)])
        self.assertEqual(runners.calls[0][2][0], str(seen[0][0]))
        self.assert_driver_ran_from_a_cleaned_cwd_scratch(seen)

    def test_the_driver_scratch_dir_is_gone_after_a_failure_too(self):
        seen = []
        err = subprocess.CalledProcessError(1, ["node"], stderr="boom\n")
        runners = FakeRunners({"node": [node_records(seen, err)]})
        result, _ = self.record(runners)
        self.assertIsNone(result)
        self.assert_driver_ran_from_a_cleaned_cwd_scratch(seen)

    def test_a_node_failure_names_the_error_line_not_the_banner(self):
        err = subprocess.CalledProcessError(1, ["node"],
                                            stderr=NODE_ESM_FAILURE)
        problems = self.record(FakeRunners({"node": [err]}))
        self.assertEqual(problems, (None, [
            "launch-demo: browser recorder failed: Error"
            " [ERR_MODULE_NOT_FOUND]: Cannot find package 'playwright'"
            " imported from /x/demo.mjs"]))
        self.assertIn("ERR_MODULE_NOT_FOUND", problems[1][0])
        self.assertNotIn("Node.js v", problems[1][0])

    def test_a_node_failure_with_no_error_line_keeps_the_last_line(self):
        err = subprocess.CalledProcessError(
            9, ["node"], stderr="node: bad option: --nope\n")
        self.assertEqual(self.record(FakeRunners({"node": [err]})), (None, [
            "launch-demo: browser recorder failed: node: bad option:"
            " --nope"]))

    def test_no_error_message_line_falls_back_to_cli_detail(self):
        # Neither a frame, the banner nor a hung run's empty stderr is
        # an error-message line, so the reason is cli.detail's: the
        # last stderr line, else the exception itself.
        import cli
        banner_only = subprocess.CalledProcessError(
            1, ["node"], stderr="    at main (/x/demo.mjs:3:1)\n\n"
                                "Node.js v22.22.3\n")
        hung = subprocess.TimeoutExpired(["node"], 600)
        for err, reason in ((banner_only, "Node.js v22.22.3"),
                            (hung, cli.detail(hung))):
            with self.subTest(reason=reason):
                self.assertEqual(
                    self.record(FakeRunners({"node": [err]})),
                    (None, [f"launch-demo: browser recorder failed:"
                            f" {reason}"]))

    def record(self, runners):
        return launch_demo.record_browser(self.plan, self.work, self.AGAINST,
                                          runners)

    def test_the_driver_the_node_run_and_the_measured_offsets(self):
        runners = FakeRunners({"node": [node_writes()], "ffprobe": [LENGTH]})
        result, problems = self.record(runners)
        self.assertEqual(problems, [])
        self.assertEqual(result, (self.work / "raw.webm",
                                  [0.0, 3.1, 7.3, 11.0]))
        [(binary, timeout, args, stdin), measured] = runners.calls
        self.assertEqual((measured[0], measured[2][-1]), ("ffprobe", str(self.work / "raw.webm")))
        self.assertEqual((binary, timeout, args[1:], stdin),
                         ("node", launch_demo.RECORD_TIMEOUT,
                          [self.AGAINST, str(self.work)], None))
        self.assertEqual(Path(args[0]).name, "demo.mjs")
        for card, text in (("title.html", ("Counter and greeter",
                                           "Proved on a fixture")),
                           ("outro.html", ("Every recording is comparable.",))):
            page = (self.work / card).read_text(encoding="utf-8")
            self.assertIn("1280", page)
            self.assertIn("720", page)
            for part in text:
                self.assertIn(part, page)
        script = (self.work / "demo.mjs").read_text(encoding="utf-8")
        for needle in ('{ chromium } = createRequire(import.meta.url)("playwright")', "recordVideo",
                       "width: 1280", "height: 720", "process.argv[2]",
                       "process.argv[3]", "title.html", "outro.html",
                       "Date.now()", "marks.json", "addInitScript",
                       "async (page) =>",
                       BROWSER_BOARD["steps"][0]["do"],
                       BROWSER_BOARD["steps"][1]["do"],
                       json.dumps(BROWSER_BOARD["steps"][0]["say"]),
                       json.dumps(BROWSER_BOARD["steps"][1]["say"])):
            self.assertIn(needle, script, needle)
        self.assertNotIn("process.env", script)

    def test_a_failing_node(self):
        err = subprocess.CalledProcessError(1, ["node"],
                                            stderr=NODE_BROWSER_MISSING)
        self.assertEqual(self.record(FakeRunners({"node": [err]})), (None, [
            "launch-demo: browser recorder failed: browserType.launch:"
            " Executable doesn't exist at /x/browsers/"
            "chromium_headless_shell-1248/chrome-headless-shell-mac-arm64/"
            "chrome-headless-shell"]))

    def test_too_few_marks(self):
        runners = FakeRunners({"node": [node_writes([1000, 1000, 4100])]})
        self.assertEqual(self.record(runners), (None, [
            "launch-demo: browser recorder failed: marks.json has 3 marks"
            " for 4 scenes"]))

    def test_a_recording_without_its_start_is_a_problem(self):
        # Playwright can miss the first card: all after it is seen too early.
        for seconds, lost in (("9.6\n", "9.6"), ("11.9\n", "11.9"), ("12.1\n", None), ("12.5\n", None)):
            with self.subTest(seconds=seconds):
                result, problems = self.record(FakeRunners({"node": [node_writes()], "ffprobe": [seconds]}))
                self.assertEqual(problems, [f"launch-demo: browser recorder failed: the recording is {lost} s long"
                                            " where its scenes took 12.5 s, so its start is missing; run render again"] if lost else [])
                self.assertEqual(result is None, bool(lost))

    def test_a_recording_that_cannot_be_measured_is_a_problem(self):
        self.assertEqual(self.record(FakeRunners({"node": [node_writes()], "ffprobe": ["N/A\n"]})), (None, [
            "launch-demo: browser recorder failed: ffprobe answered 'N/A'"]))

    def test_a_card_never_stands_still(self):
        # Playwright records a page when it is drawn, and a still one is drawn once.
        self.assertRegex(launch_demo.drivers.card("a", "b"), r"animation: pulse [^;]* infinite;[^<]*@keyframes pulse \{")


class TestRenderBrowser(CwdMixin, RenderMixin, unittest.TestCase):
    AGAINST = "http://127.0.0.1:8765"

    def setUp(self):
        super().setUp()
        self.config = {**self.config, "recorder": "browser",
                       "against": self.AGAINST}
        write_config(self.root, {**self.config, "voice": "say -o {out}"})
        board = storyboard()
        board["steps"][0]["do"] = "await page.click('#count');"
        board["steps"][1]["do"] = ""
        (self.slug_dir / "storyboard.json").write_text(json.dumps(board),
                                                       encoding="utf-8")
        script = produced_script()
        script["ffprobe"] = ["2.0\n", "3.0\n", "1.0\n", "1.0\n",
                             LENGTH, PROBE_LINES]
        # The probe resolves playwright through node first; the
        # recorder's run is the second node answer.
        self.runners = FakeRunners({**script, "node": ["", node_writes()]})

    def render(self, head):
        return launch_demo.render(self.root, self.config, "demo", self.which,
                                  self.runners, head=head,
                                  scratch=self.scratch)

    def test_an_unreachable_url_is_copy_only_before_narration(self):
        import urllib.error

        def head(url, timeout):
            raise urllib.error.URLError("Connection refused")
        self.assertEqual(self.render(head), ("COPY-ONLY", [
            f"launch-demo: against {self.AGAINST} is unreachable:"
            " Connection refused"], []))
        self.assertEqual(self.runners.binaries(), ["node"])  # the probe
        self.assertEqual(self.published(), ["launch.md", "storyboard.json"])

    def test_a_reachable_url_records_with_measured_offsets(self):
        verdict, lines, problems = self.render(lambda url, t: 200)
        self.assertEqual((verdict, problems), ("PRODUCED", []))
        self.assertEqual(lines[1], "launch-demo: wrote out/demo/demo.mjs")
        self.assertEqual(self.published(), ["demo.mjs", "launch.md",
                                            "launch.mp4", "storyboard.json"])
        self.assertEqual(self.runners.binaries(), [
            "node", "say", "ffprobe", "say", "ffprobe", "say", "ffprobe",
            "say", "ffprobe", "node", "ffprobe", "ffmpeg", "ffprobe"])
        ffmpeg = [call for call in self.runners.calls
                  if call[0] == "ffmpeg"][0]
        self.assertIn(str(self.scratch / "raw.webm"), ffmpeg[2])
        graph = ffmpeg[2][ffmpeg[2].index("-filter_complex") + 1]
        self.assertIn("adelay=3100|3100", graph)
        self.assertIn("adelay=11000|11000", graph)


class TestCheckLeg(unittest.TestCase):
    def test_check_validates_frontmatter_headings_and_storyboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug_dir = root / "docs" / "launches" / "demo"
            slug_dir.mkdir(parents=True)
            (slug_dir / "launch.md").write_text(
                "---\nlaunch: demo\ndate: 2026-12-20\nvideo: launch.mp4\n---\n\n"
                "## What it is\n\nA tool that prints ok.\n\n"
                "## What it does\n\nIt prints ok fast.\n\n"
                "## How it helps\n\nLess guesswork.\n",
                encoding="utf-8")
            (slug_dir / "storyboard.json").write_text(json.dumps({
                "title": "Demo",
                "tagline": "Fast ok.",
                "intro": "A tool that prints ok.",
                "outro": "Less guesswork.",
                "steps": [{"say": "It prints ok fast.", "do": ["echo ok"]}],
            }), encoding="utf-8")
            code, out = cli_contract.capture(launch_demo.main, ["check", "demo"], root=root)
            self.assertEqual(code, 0, out)
            self.assertIn("OK", out)
            config = root / launch_demo.CONFIG
            config.write_text("{bad", encoding="utf-8")
            code, out = cli_contract.capture(launch_demo.main, ["check", "demo"], root=root)
            self.assertEqual(code, 1, out)
            self.assertIn(launch_demo.CONFIG, out)
            self.assertNotIn("OK", out)
            config.unlink()
            (slug_dir / "launch.md").write_text("# Missing everything\n", encoding="utf-8")
            code, out = cli_contract.capture(launch_demo.main, ["check", "demo"], root=root)
            self.assertEqual(code, 1, out)
            self.assertIn("no frontmatter block", out)
            self.assertIn("missing heading '## What it is'", out)

    PARTS = {"What it is": "A tool that prints ok.", "What it does": "It prints ok fast.", "How it helps": "Less guesswork."}
    BOARD = {"title": "Demo", "tagline": "Fast ok.", "intro": "A tool that prints ok.",
             "outro": "Less guesswork.", "steps": [{"say": "It prints ok fast.", "do": ["echo ok"]}]}

    def check(self, body, video="launch.mp4", board=BOARD):
        """The problems `check` prints on a launch.md with BODY."""
        with tempfile.TemporaryDirectory() as tmp:
            slug_dir = Path(tmp) / "docs" / "launches" / "demo"
            slug_dir.mkdir(parents=True)
            (slug_dir / "launch.md").write_text(f"---\nlaunch: demo\ndate: 2026-12-20\nvideo: {video}\n---\n\n{body}", encoding="utf-8")
            if board is not None:
                (slug_dir / "storyboard.json").write_text(json.dumps(board), encoding="utf-8")
            code, out = cli_contract.capture(launch_demo.main, ["check", "demo"], root=Path(tmp))
            *lines, last = out.splitlines()
            self.assertEqual((code, last), (int(lines != ["OK"]), f"launch-demo: {len(lines) if code else 0} problem(s)"), out)
            return [line.removeprefix("launch-demo: docs/launches/demo/launch.md ") for line in lines if line != "OK"]

    def copy(self, **changed):
        return "\n\n".join(changed.get(name.split()[-1], f"## {name}\n\n{text}") for name, text in self.PARTS.items()) + "\n"

    def test_a_required_heading_is_a_heading_of_its_own(self):
        missing = ["missing heading '## What it does'"]
        text = "It prints ok fast."
        for does, expected in (
                (f"### What it does\n\n{text}", missing), (f"{text}\n\nSee ## What it does", missing),
                (f"{text}\n\n```\n## What it does\nx\n```", missing), (f"{text}\n\n<!--\n## What it does\nx\n-->", missing),
                (f"## What it doesn't do\n\n{text}", missing), (f"## What it does-not\n\n{text}", missing),
                (f"##  What it does ##\n{text}", []), (f"## What it does: ok\n\n{text}", []), (f"## What it does \n\n{text}", [])):
            with self.subTest(does):
                self.assertEqual(self.check(self.copy(does=does)), expected)

    def test_a_section_without_text_is_a_problem(self):
        text = "It prints ok fast."
        for before, does, expected in (
                (text, "## What it does", True), (text, "## What it does\n\n<!-- to do -->", True), (text, "## What it does\n\n### Fast\n", True),
                (text, "## What it does\n\n<!--\nto do\n-->", True), (text, "## What it does\n\n# Big\n\nMore.", True),
                ("", f"## What it does\n\n<!-- to\ndo --> Fast. {text}", False), ("", f"## What it does\n\n{text}\n\n## What it does\n", False),
                ("", f"## What it does\n\n### Fast\n\n{text}", False), ("", f"## What it does\n\n## What it does\n\n{text}", False),
                (text, "## What it does\n\n```\n# ok\n```", False), (text, "## What it does\n\n![ok](ok.png)", False)):
            with self.subTest(does):
                self.assertEqual(self.check(f"{before}\n\n" + self.copy(does=does)), ["has no text under '## What it does'"] if expected else [])
        self.assertEqual(self.check(self.copy(helps="## How it helps\n"), video="none — no tool", board=None), ["has no text under '## How it helps'"])
        self.assertEqual(self.check(self.copy(does=f"## What it does\n\n<!-- a --> {text}"), video="none", board=None), [])

    def test_a_copy_without_a_video_needs_no_storyboard(self):
        none = "none — no happy-path source (looked at: ux.md)"
        self.assertEqual(self.check(self.copy(), video=none, board=None), [])
        for video in ("none", "None", "none.", "none. No tool.", "none, no tool"):
            self.assertEqual(self.check(self.copy(), video=video, board=None), [], video)
        self.assertEqual(self.check(self.copy(does=""), video=none, board=None), ["missing heading '## What it does'"])
        self.assertEqual(self.check(self.copy(), video=none, board={**self.BOARD, "intro": "Made up."}), ["launch-demo: storyboard intro is not a sentence of launch.md"])

    def test_a_missing_storyboard_does_not_hide_problems_of_the_copy(self):
        gone = "launch-demo: missing docs/launches/demo/storyboard.json"
        for video in ("launch.mp4", "nonesuch.mp4", "none.mp4", "none-2.mp4", "none/a.mp4"):
            self.assertEqual(self.check(self.copy(), video=video, board=None), [gone])
        self.assertEqual(self.check(self.copy(does=""), board=None), [gone, "missing heading '## What it does'"])

    def test_a_file_that_is_there_but_cannot_be_read_is_a_problem_without_a_video_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            slug_dir = Path(tmp) / "docs" / "launches" / "demo"
            slug_dir.mkdir(parents=True)
            board, copy = slug_dir / "storyboard.json", slug_dir / "launch.md"
            self.assertEqual(launch_demo.check_copy(tmp, "demo"), [f"launch-demo: missing docs/launches/demo/{name}" for name in ("launch.md", "storyboard.json")])
            copy.write_text(f"---\nlaunch: demo\ndate: 2026-12-20\nvideo: none\n---\n\n{self.copy()}", encoding="utf-8")
            self.assertEqual(launch_demo.check_copy(tmp, "demo"), [])
            board.symlink_to("gone.json")
            self.assertEqual(len(launch_demo.check_copy(tmp, "demo")), 1)
            board.unlink()
            board.write_text("{", encoding="utf-8")
            problems = launch_demo.check_copy(tmp, "demo")
            self.assertEqual(len(problems), 1)
            self.assertIn("storyboard.json", problems[0])


if __name__ == "__main__":
    unittest.main()
