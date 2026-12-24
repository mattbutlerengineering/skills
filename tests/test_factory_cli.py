"""factory.py — the one front door over the root tools' CLI legs
(issue #237). A router, not a seam: these tests pin that every verb
reaches the module main() that already exists (with that main's own
calling convention), that the verb table is DERIVED from the CLI-bearing
root modules rather than restated beside them, and that the index the
tools never had (`factory.py help`) names every verb.
"""
import importlib
import inspect
import io
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import factory


# A count of the things the verb table owns, written into prose beside
# it: "Fourteen root modules", "17 verbs". Number words up to twenty and
# bare digits, hyphen or space, singular noun included so "one module"
# does not slip through as the exception. The table is the owner; the
# sentence next to it is a second one, and the second one drifted three
# modules behind before this pin existed.
_NUMBER = (r"\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven"
           r"|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen"
           r"|nineteen|twenty")
COUNT_CLAIM = re.compile(
    rf"\b(?:{_NUMBER})[ -](?:root[ -])?(?:module|tool|verb)s?\b", re.I)


def count_claims(text):
    """Every hand-typed count of the router's own tools in TEXT."""
    return COUNT_CLAIM.findall(text or "")


class TestIndexSummaries(unittest.TestCase):
    """The index printed each docstring's first physical line, so a dozen
    summaries stopped mid-phrase ("(PRD-0001;", "every run exactly once")
    and most repeated their own verb."""

    def lines(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            factory.main(["help"])
        width = max(len(verb) for verb in factory.VERBS)
        return {line.split()[0]: line[2 + width + 2:]
                for line in buffer.getvalue().splitlines()
                if line.startswith("  ") and line.strip()}

    def test_every_summary_is_a_whole_sentence_within_the_limit(self):
        lines = self.lines()
        self.assertEqual(sorted(lines), sorted(factory.VERBS))
        for verb, line in lines.items():
            with self.subTest(verb=verb):
                self.assertLessEqual(len(line), factory.SUMMARY_LIMIT + 1)
                self.assertTrue(line.endswith((".", "?", "…")), line)
                self.assertFalse(line.lower().startswith(verb + ":"), line)

    def test_summary_joins_the_wrapped_first_sentence_and_drops_citations(self):
        doc = ("tool: does a thing across the whole\n"
               "repo (PRD-0001; ADR-0032), quickly. More text.\n\nBody.")
        self.assertEqual(factory.summary(doc, ("tool",)),
                         "Does a thing across the whole repo, quickly.")

    def test_a_long_summary_is_cut_at_its_dash_clause_then_a_word(self):
        long = "x " * 80
        self.assertEqual(factory.summary(f"Short head — {long}.", ()),
                         "Short head.")
        cut = factory.summary(f"{long}.", ())
        self.assertTrue(cut.endswith("…"))
        self.assertLessEqual(len(cut), factory.SUMMARY_LIMIT + 1)


class TestTheRouterCountsNothingByHand(unittest.TestCase):
    """The file's whole discipline is that it restates nothing the table
    owns — the verb from the module name, the index line from the
    module's docstring at print time, the table from a filesystem scan,
    the calling convention from each main's signature (ADR-0054). The one
    hand-typed fact was the number of CLI-bearing modules in the opening
    sentence, and it was the one that drifted: it said fourteen against a
    table of seventeen, and nothing here read the prose."""

    # The sentence as it stood, kept verbatim so the pin below cannot
    # pass by failing to look.
    DRIFTED = ("Fourteen root modules carry a CLI and every one is"
               " invoked by filename")

    def test_the_router_states_no_count_its_table_owns(self):
        self.assertEqual(count_claims(factory.__doc__), [])

    def test_the_pin_catches_the_sentence_that_drifted(self):
        """Non-vacuity: a checker that matches nothing would pass the
        test above over any docstring at all."""
        self.assertTrue(count_claims(self.DRIFTED), self.DRIFTED)

    def test_the_pin_catches_a_digit_form_too(self):
        self.assertTrue(count_claims("routes 17 verbs"))

    def test_the_pin_leaves_ordinary_prose_alone(self):
        """It must not fire on the file's real sentences — otherwise the
        cheapest way to pass it is to stop explaining the router."""
        for line in ("every verb delegates to a module's main()",
                     "one vocabulary, not two",
                     "args pass through verbatim"):
            with self.subTest(line=line):
                self.assertEqual(count_claims(line), [])

    def test_the_number_is_still_one_help_away(self):
        """Removing the count costs the reader nothing: the index prints
        one line per verb, so the number is derivable on demand."""
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            factory.main(["help"])
        listed = [line for line in buffer.getvalue().splitlines()
                  if line.startswith("  ") and line.strip()]
        self.assertEqual(len(listed), len(factory.VERBS))


class TestVerbTableIsDerived(unittest.TestCase):
    """Issue #237's hard constraint: a hand-maintained list of subcommands
    beside the real tools drifts the first time a tool is added or
    retired. The table is pinned to a mechanical scan of the root — a new
    `if __name__ == "__main__":` guard breaks this test until the tool
    gets its verb."""

    ROOT = Path(factory.__file__).resolve().parent
    GUARD = 'if __name__ == "__main__":'

    def cli_bearing_modules(self):
        return {path.stem for path in self.ROOT.glob("*.py")
                if path.stem != "factory"
                and self.GUARD in path.read_text(encoding="utf-8")}

    def test_every_cli_bearing_root_module_has_exactly_one_verb(self):
        routed = [module for module, _ in factory.VERBS.values()]
        self.assertEqual(sorted(routed), sorted(set(routed)),
                         "a module is routed to by two verbs")
        self.assertEqual(set(routed), self.cli_bearing_modules())

    def test_the_verb_is_the_module_name_hyphenated(self):
        """One vocabulary, not two: the verb IS the module's name."""
        for verb, (module_name, _) in factory.VERBS.items():
            self.assertEqual(verb, module_name.replace("_", "-"))

    def test_each_row_declares_the_convention_its_main_accepts(self):
        """ADR-0054: the convention column was the table's last hand-kept
        fact, so it is derived here too — a main that grows or loses its
        argv parameter fails this test until its row follows. The
        derivation lives in the test, not in the router: factory.py runs
        on every push and must import the one module the verb names, not
        every module that has a verb.

        `bare` means the main has NO argv slot, not merely that it can be
        called with no arguments. A main whose argv slot carries a
        default (`main(argv=None)`) binds `main()` happily and then reads
        the *process's* argv — under the front door that is
        `["charter-replay"]`, and argparse rejects it. So the discriminator
        is the slot's existence, and the row must say `argv` wherever one
        exists.
        """
        for verb, (module_name, style) in sorted(factory.VERBS.items()):
            with self.subTest(verb=verb):
                positional = [
                    p for p in inspect.signature(
                        importlib.import_module(module_name)
                        .main).parameters.values()
                    if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
                if positional:
                    # what makes the slot's existence readable as "argv":
                    # every root main spells its first positional that way
                    self.assertEqual(positional[0].name, "argv")
                self.assertEqual(style, "argv" if positional else "bare")

    def test_a_bare_verb_reads_nothing_from_the_process_argv(self):
        """The failure the rule above prevents, driven end to end: a
        `bare` row means factory calls `main()`, so any argv the main
        then resolves for itself comes from `sys.argv` — which under the
        front door holds the verb, not the tool's arguments."""
        for verb, (module_name, style) in sorted(factory.VERBS.items()):
            if style != "bare":
                continue
            with self.subTest(verb=verb):
                params = inspect.signature(
                    importlib.import_module(module_name).main).parameters
                self.assertEqual(
                    list(params), [],
                    f"{verb} is routed bare but its main takes parameters;"
                    " factory.main() would leave them to sys.argv")


class TestDispatch(unittest.TestCase):
    def test_every_verb_reaches_its_module_main(self):
        for verb, (module_name, style) in factory.VERBS.items():
            with self.subTest(verb=verb):
                with mock.patch(f"{module_name}.main",
                                return_value=0) as fake:
                    self.assertEqual(factory.main([verb]), 0)
                if style == "bare":
                    fake.assert_called_once_with()
                else:
                    fake.assert_called_once_with([])

    def test_arguments_pass_through_verbatim(self):
        with mock.patch("kb.main", return_value=3) as fake:
            self.assertEqual(factory.main(["kb", "drift"]), 3)
        fake.assert_called_once_with(["drift"])

    def test_a_bare_main_refuses_extra_arguments(self):
        """the lint main takes nothing; dropping the caller's
        arguments silently would look like they applied."""
        with mock.patch("lint.main") as fake:
            out = io.StringIO()
            with redirect_stdout(out):
                code = factory.main(["lint", "--fast"])
        self.assertEqual(code, 2)
        fake.assert_not_called()
        self.assertIn("factory: lint takes no arguments", out.getvalue())

    def test_a_bare_verb_answers_help_with_usage_and_exit_zero(self):
        """`factory.py lint --help` is a question, not a refused argument."""
        for flag in ("-h", "--help"):
            with mock.patch("lint.main") as fake:
                out = io.StringIO()
                with redirect_stdout(out):
                    code = factory.main(["lint", flag])
            self.assertEqual(code, 0)
            fake.assert_not_called()
            self.assertIn("usage: python3 tools/factory.py lint", out.getvalue())

    def test_trigger_eval_gets_its_arguments_not_the_process_argv(self):
        """#1894: routed bare, its main read sys.argv (holding the verb)
        and argparse rejected `trigger-eval`; extras were refused too."""
        self.assertEqual(factory.VERBS["trigger-eval"],
                         ("trigger_eval", "argv"))
        with mock.patch.object(sys, "argv", ["factory.py", "trigger-eval"]):
            with mock.patch("trigger_eval.print_metrics",
                            return_value=0) as fake:
                self.assertEqual(
                    factory.main(["trigger-eval", "--metrics", "r.json"]), 0)
        fake.assert_called_once_with(Path("r.json"), None)

    def test_the_delegates_exit_code_comes_back_unchanged(self):
        with mock.patch("board.main", return_value=1) as fake:
            self.assertEqual(factory.main(["board", "status"]), 1)
        fake.assert_called_once_with(["status"])


class TestIndex(unittest.TestCase):
    def test_help_lists_every_verb(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = factory.main(["help"])
        self.assertEqual(code, 0)
        for verb in factory.VERBS:
            self.assertIn(verb, out.getvalue())

    def test_no_arguments_prints_usage_and_exits_2(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(factory.main([]), 2)
        self.assertIn("factory", out.getvalue())

    def test_an_unknown_verb_is_a_problem_not_a_traceback(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = factory.main(["deploy"])
        self.assertEqual(code, 2)
        self.assertIn("factory: unknown verb 'deploy'", out.getvalue())


class TestSchema(unittest.TestCase):
    def test_schema_emits_draft_2020_12_for_every_verb(self):
        import json

        for verb in sorted(factory.VERBS):
            with self.subTest(verb=verb):
                out = io.StringIO()
                with redirect_stdout(out):
                    code = factory.main(["schema", verb])
                self.assertEqual(code, 0)
                doc = json.loads(out.getvalue())
                self.assertEqual(
                    doc["$schema"],
                    "https://json-schema.org/draft/2020-12/schema",
                )
                self.assertEqual(doc["type"], "object")
                self.assertEqual(doc["x-verb"], verb)
                self.assertEqual(set(doc["x-exit-codes"]), {"0", "1", "2"})
                self.assertIn("subcommand", doc["properties"])
                self.assertIn("args", doc["properties"])
                self.assertIn("flags", doc["properties"])

    def test_schema_extracts_flags_subcommands_and_bare_style(self):
        import json

        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(factory.main(["schema", "automate-scan"]), 0)
        scan_doc = json.loads(out.getvalue())
        self.assertTrue(scan_doc["x-json-output"])
        self.assertIn("--json", scan_doc["properties"]["flags"]["items"]["enum"])

        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(factory.main(["schema", "kb"]), 0)
        kb_doc = json.loads(out.getvalue())
        self.assertIn("drift", kb_doc["properties"]["subcommand"].get("enum", []))

        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(factory.main(["schema", "lint"]), 0)
        lint_doc = json.loads(out.getvalue())
        self.assertEqual(lint_doc["x-style"], "bare")
        self.assertNotIn("enum", lint_doc["properties"]["flags"]["items"])
        self.assertNotIn("enum", lint_doc["properties"]["subcommand"])

    def test_schema_missing_or_unknown_verb_exits_2(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(factory.main(["schema"]), 2)
        self.assertIn("usage: python3 tools/factory.py schema <verb>", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(factory.main(["schema", "deploy"]), 2)
        self.assertIn("factory: unknown verb 'deploy'", out.getvalue())


if __name__ == "__main__":
    unittest.main()
