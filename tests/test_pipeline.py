"""Unit tests for tools/pipeline.py."""
import json
import random
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linear_time  # noqa: E402
import cli_contract  # noqa: E402
import git_repo  # noqa: E402
import knowledge_plane  # noqa: E402
import locked  # noqa: E402
import pipeline  # noqa: E402
import protocol  # noqa: E402

PROTOCOL_DOC = Path(__file__).resolve().parent.parent / "docs/pipeline-protocol.md"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def init_git(root):
    git_repo.init(root, "-b", "main")
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@t"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True, capture_output=True)


class TestOrientAndGate(unittest.TestCase):
    def test_orient_empty_and_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            write(root / "docs" / "backlog.md", "- Add export (from: session:2026-12-01)\n")
            code, out = cli_contract.capture(pipeline.main, ["orient", str(root), "--json"])
            self.assertEqual(code, 0)
            model = json.loads(out)
            self.assertEqual(model["runs"], [])
            self.assertEqual(len(model["unclaimed_seeds"]), 1)

            rdir = root / "docs" / "features" / "demo"
            write(rdir / "idea.md", "---\nstage: idea\nrun: feature:demo\ndate: 2026-12-20\n---\n\n# Idea\n")
            code, out = cli_contract.capture(pipeline.main, ["orient", str(root), "--json"])
            self.assertEqual(code, 0)
            model = json.loads(out)
            self.assertEqual(len(model["runs"]), 1)
            self.assertEqual(model["runs"][0]["next_stage"], "prd")

    def test_assumptions_says_when_the_decisions_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            init_git(root)
            write(root / "docs/adr/0001-a.md", "# A\n\n- Status: provisional\n")
            write(root / "docs/features/x/idea.md", "---\nassumptions: [a]\n---\n")
            argv = ["assumptions", str(root / "docs/features/x")]
            _, before = cli_contract.capture(pipeline.main, argv)
            self.assertIn("  provisional ADR-0001: A (docs/adr/0001-a.md)\n", before)
            self.assertNotIn("unread_adrs", cli_contract.capture(pipeline.main, [*argv, "--json"])[1])
            problem = f"cannot read docs/adr: [Errno 13] Permission denied: '{root}/docs/adr'"
            for silent, lock in locked.both(root / "docs/adr"):
                with self.subTest(silent=silent), lock:
                    self.assertEqual(cli_contract.capture(pipeline.main, argv), (
                        0, f"  idea.md: a\n  note: {problem}, so provisional ADRs may be missing here\n"))
                    code, out = cli_contract.capture(pipeline.main, [*argv, "--json"])
                    self.assertEqual((code, json.loads(out)["unread_adrs"]), (0, [problem]))

    def test_orient_says_when_its_list_of_seeds_is_cut(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for count, tail in ((10, ""), (11, "  and 1 more: `backlog list` shows them all\n")):
                write(root / "docs" / "backlog.md", "".join(f"- Seed {n} (from: session:2026-12-01)\n" for n in range(count)))
                code, out = cli_contract.capture(pipeline.main, ["orient", str(root)])
                self.assertEqual(code, 0, out)
                self.assertTrue(out.endswith(f"  L10: Seed 9 (from: session:2026-12-01)\n{tail}"), out)

    def test_this_repo_offers_no_note_that_a_seed_is_resolved(self):
        """A line that says a seed is done is offered as one more seed, and
        the seed stays on offer. Close the seed itself: `backlog claim --line N
        --by <the run or session that found it done>`."""
        text = (Path(__file__).resolve().parent.parent / "docs" / "backlog.md").read_text(encoding="utf-8")
        self.assertEqual([seed["line"] for seed in protocol.parse_backlog(text) if seed["claimed"] is None
                          and seed["text"].startswith("Resolved in the world — the seed")], [],
                         "claim the seed on its own line instead of adding a line that says it is resolved")

    def test_gate_detects_missing_and_ux_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "docs" / "features" / "f"
            write(rdir / "idea.md", "---\nstage: idea\nrun: feature:f\ndate: 2026-12-20\n---\n")
            code, out = cli_contract.capture(pipeline.main, ["gate", str(rdir), "prd"])
            self.assertEqual(code, 0, out)
            code, out = cli_contract.capture(pipeline.main, ["gate", str(rdir), "architect"])
            self.assertEqual(code, 1, out)
            self.assertIn("missing predecessor prd", out)
            write(rdir / "prd.md", "---\nstage: prd\nrun: feature:f\ndate: 2026-12-20\nux: not-applicable\nux-reason: CLI\n---\n")
            code, out = cli_contract.capture(pipeline.main, ["gate", str(rdir), "ux-design"])
            self.assertEqual(code, 1)
            self.assertIn("ux-design is skipped", out)
            code, out = cli_contract.capture(pipeline.main, ["gate", str(rdir), "architect"])
            self.assertEqual(code, 0, out)


    def test_a_comment_after_a_value_does_not_reroute_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            fix = Path(tmp) / "docs/fixes/y"
            write(fix / "defect.md", "---\nstage: capture\nre-entry: architect  # needs a design\n---\n")
            feature = Path(tmp) / "docs/features/x"
            write(feature / "idea.md", "---\nstage: idea\n---\n")
            write(feature / "prd.md", "---\nstage: prd\nux: not-applicable # CLI only\n---\n")
            _code, out = cli_contract.capture(pipeline.main, ["orient", tmp, "--json"])
            self.assertEqual({run["ref"]: run["next_stage"] for run in json.loads(out)["runs"]},
                             {"maintenance:y": "architect", "feature:x": "architect"})

    def test_an_unreadable_artifact_is_named_never_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            feature, fix = Path(tmp) / "docs/features/f", Path(tmp) / "docs/fixes/y"
            write(feature / "idea.md", "---\nstage: idea\n---\n")
            (feature / "prd.md").write_bytes(b"---\nux: required\n---\ncaf\xe9\n")
            fix.mkdir(parents=True)
            (fix / "defect.md").write_bytes(b"---\nre-entry: implement\n---\n- [ ] caf\xe9\n")
            for run, name in ((feature, "prd.md"), (fix, "defect.md")):
                commands = [["orient", tmp, "--run", str(run)], ["orient", tmp],
                            ["gate", str(run), "implement"], ["boundary", str(run), "review"],
                            ["criteria", str(run)], ["assumptions", str(run)]]
                if run == fix:
                    commands += [["next-item", str(run)], ["boundary", str(run), "capture"]]
                for command in commands:
                    for flags in ([], ["--json"]):
                        with self.subTest(run=run.name, command=command[0], flags=flags):
                            code, out = cli_contract.capture(pipeline.main, command + flags)
                            self.assertEqual(code, 1, out)
                            self.assertRegex(out, rf"cannot read \S*{name}")
            _code, out = cli_contract.capture(pipeline.main, ["orient", tmp])
            self.assertNotIn("next stage is idea", out)
            _code, out = cli_contract.capture(pipeline.main, ["orient", tmp, "--json"])
            self.assertEqual(len(json.loads(out)["problems"]), 2)

    def test_orient_names_a_folder_that_cannot_be_opened_and_shows_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "docs/features/f/idea.md", "---\nstage: idea\n---\n")
            write(root / "docs/fixes/y/defect.md", "---\nre-entry: implement\n---\n")
            write(root / "docs/backlog.md", "# Backlog\n")
            for rel, runs in (("docs", []), ("docs/fixes", ["feature:f"]), ("docs/fixes/y", ["feature:f"])):
                for silent, lock in locked.both(root / rel):
                    with self.subTest(rel, silent=silent), lock:
                        code, out = cli_contract.capture(pipeline.main, ["orient", tmp, "--json"])
                        model = json.loads(out)
                        self.assertEqual(code, 1, out)
                        self.assertEqual([run["ref"] for run in model["runs"]], runs)
                        self.assertEqual(model["problems"], [
                            f"pipeline: cannot open {rel}: [Errno 13] Permission denied: '{root / rel}'"])
                        self.assertNotIn("next stage is idea", cli_contract.capture(pipeline.main, ["orient", tmp])[1])

    def test_a_document_of_the_project_itself_is_no_product_run(self):
        import assembly_line
        import doctor
        own, run = "# Architecture\n\nThree services.\n", "---\nstage: {}\nrun: {}\ndate: 2026-12-01\n---\n# X\n"
        note = "docs/architecture.md has no frontmatter at its top with a stage: or a run: — taken for the project's own document, not for a run"
        for files, refs, named in (
                ({"docs/architecture.md": own}, [], True),
                ({"docs/architecture.md": "---\ntitle: Architecture\n---\n" + own}, [], True),
                ({"docs/architecture.md": own, "docs/features/dark/idea.md": run.format("idea", "feature:dark")}, ["feature:dark"], True),
                # One that says it is of a run makes the others its artifacts.
                ({"docs/architecture.md": own, "docs/idea.md": run.format("idea", "product")}, ["product"], False),
                ({"docs/idea.md": "---\nrun: product\n---\n# X\n"}, ["product"], False),
                ({"docs/idea.md": "---\nstage: idea\n"}, ["product"], False),  # its block has no end
                ({"docs/idea.md": "\ufeff---\nstage: idea\n"}, ["product"], False),
                # The folders of features and fixes hold nothing else.
                ({"docs/features/dark/idea.md": own}, ["feature:dark"], False),
                ({"docs/fixes/docs/defect.md": own}, ["maintenance:docs"], False),
                ({"docs/features/docs/idea.md": own}, ["feature:docs"], False)):
            with self.subTest(list(files)), tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve() / "features"  # a checkout may be called so
                for name, text in files.items():
                    write(root / name, text)
                model, problems = pipeline.orient(root)
                self.assertEqual(([entry["ref"] for entry in model["runs"]], problems), (refs, []))
                self.assertEqual(model["own_documents"], ["docs/architecture.md"] if named else [])
                self.assertEqual([protocol.run_ref(root, path) for path, _, _ in knowledge_plane.active_runs(root)], refs)
                out = cli_contract.capture(pipeline.main, ["orient", str(root)])[1]
                self.assertEqual(f"pipeline: {note}\n" in out, named, out)
                out = cli_contract.capture(doctor.main, [str(root)])[1]
                self.assertEqual(f"orient: {note}\n" in out, named, out)
                self.assertEqual("orient: docs ->" in out, "product" in refs, out)
                self.assertFalse(named and "add protocol frontmatter" in out, out)
                self.assertEqual([entry["ref"] for entry in assembly_line.gather(root)[0]["runs"]], refs)

    def test_a_file_that_does_not_say_it_is_of_the_product_run_is_named(self):
        import doctor
        own, of_run = "# Architecture\n\nThree services.\n", "---\nstage: {}\nrun: {}\nux: not-applicable\n---\n# X\n"
        idea, prd = ("docs/idea.md", of_run.format("idea", "product")), ("docs/prd.md", of_run.format("prd", "product"))
        said = ("docs/architecture.md has no frontmatter at its top with a stage: or a run:, and is counted for this run: "
                "if it is the project's own document, the run has no artifact for its stage yet")
        for files, named in (
                ((idea, prd, ("docs/architecture.md", own)), True),
                ((idea, prd, ("docs/architecture.md", "\ufeff---\ntitle: Architecture\n---\n" + own)), True),
                ((idea, prd, ("docs/architecture.md", of_run.format("architect", "product"))), False),
                ((idea, prd, ("docs/architecture.md", "---\nstage: architect\n")), False),  # its block has no end
                ((idea, prd), False),
                ((idea, prd, ("docs/architecture.md", "---\nstage: architect\n---\n" + own)), False),
                ((idea, prd, ("docs/defect.md", own)), False),  # no stage of a product run
                ((("docs/features/x/idea.md", of_run.format("idea", "feature:x")), ("docs/features/x/architecture.md", own)), False)):
            with self.subTest(named=named, files=files[-1]), tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve()
                for name, text in files:
                    write(root / name, text)
                for flags in ([], ["--run", "docs"] if (root / "docs/idea.md").exists() else []):
                    out = cli_contract.capture(pipeline.main, ["orient", str(root), *flags])[1]
                    self.assertEqual(f"\n  {said}\n" in out, named, out)
                self.assertEqual(pipeline.orient(root)[0]["runs"][0]["unmarked"], ["architecture.md"] if named else [])
                out = cli_contract.capture(doctor.main, [str(root)])[1]
                self.assertEqual(f"orient: {said}\n" in out, named, out)
                self.assertEqual("docs/architecture.md does not say that it is of a run \u2014 add protocol frontmatter if it is "
                                 "this run's artifact, else move it" in out, named, out)
                self.assertFalse(named and "docs/architecture.md has no frontmatter block" in out, out)
        with tempfile.TemporaryDirectory() as td:
            write(Path(td) / "docs/architecture.md", own)
            self.assertNotIn("counted for this run", cli_contract.capture(pipeline.main, ["orient", td, "--run", "docs"])[1])

    def test_a_document_that_seems_to_complete_the_product_run_is_named(self):
        import doctor
        idea = "---\nstage: idea\nrun: product\n---\n# X\n"
        for name in ("release.md", "retro.md"):
            for text, named in (("# Releases\n\nWe tag on Fridays.\n", True), ("---\nstage: ship\nrun: product\n---\n# X\n", False)):
                with self.subTest(name, named=named), tempfile.TemporaryDirectory() as td:
                    root = Path(td).resolve()
                    write(root / "docs/idea.md", idea)
                    write(root / "docs/architecture.md", "# Architecture\n")
                    write(root / "docs" / name, text)
                    said = f"docs/{name} {protocol.UNMARKED}\n"
                    model = pipeline.orient(root)[0]
                    self.assertEqual((model["runs"], model["complete_skipped"]), ([], 1))
                    self.assertEqual(model["completed_by_unmarked"], [f"docs/{name}"] if named else [])
                    out = cli_contract.capture(pipeline.main, ["orient", str(root)])[1]
                    self.assertEqual(f"pipeline: {said}" in out, named, out)
                    out = cli_contract.capture(doctor.main, [str(root)])[1]
                    self.assertEqual(f"orient: {said}" in out, named, out)

    def test_the_protocol_says_when_docs_holds_no_run(self):
        said = " ".join(PROTOCOL_DOC.read_text(encoding="utf-8").split())
        self.assertIn("when no file named like an artifact in `docs/` itself has a `stage:` or a `run:` field in its "
                      "frontmatter, those files are the project's own and there is no product run", said)

    def test_a_document_that_cannot_be_read_may_be_of_a_run(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            write(root / "docs/idea.md", "")
            (root / "docs/idea.md").write_bytes(b"---\nstage: idea\n---\n\xff\n")
            model = pipeline.orient(root)[0]
            self.assertEqual((model["own_documents"], [entry["ref"] for entry in model["runs"]]), ([], ["product"]))
            with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "Permission denied")):
                self.assertEqual(protocol.own_documents(root / "docs"), [])

    def test_orient_needs_no_listing_of_docs_or_a_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs/features/f"
            write(run / "idea.md", "---\nstage: idea\n---\n")
            for folder in (Path(tmp) / "docs", run):
                with self.subTest(folder.name), locked.listing(folder):
                    code, out = cli_contract.capture(pipeline.main, ["orient", tmp])
                    self.assertEqual((code, "feature:f (docs/features/f)" in out), (0, True), out)

    def test_an_unreadable_file_is_named_from_another_folder_and_as_a_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs/features/f"
            write(run / "architecture.md", "---\nstage: architect\n---\n")
            (run / "prd.md").write_bytes(b"---\nux: required\n---\ncaf\xe9\n")
            for command in (["orient", tmp, "--run", "docs/features/f"],
                            ["check-artifact", str(run / "architecture.md")]):
                with self.subTest(command=command[0]):
                    code, out = cli_contract.capture(pipeline.main, command)
                    self.assertEqual(code, 1, out)
                    self.assertEqual(len(re.findall(r"cannot read \S*prd\.md", out)), 1, out)

    def test_an_unknown_re_entry_never_passes_the_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git(root)
            fix = root / "docs/fixes/y"
            for value in ("Architect", "implement | architect", "architect - needs design"):
                write(fix / "defect.md", f"---\nstage: capture\nre-entry: {value}\n---\n- [ ] a\n")
                subprocess.run(["git", "-C", tmp, "add", "."], check=True, capture_output=True)
                subprocess.run(["git", "-C", tmp, "commit", "-m", "x"], check=True, capture_output=True)
                problem = (f"pipeline: defect.md re-entry: {value!r} is neither"
                           " 'implement' nor 'architect'")
                for command in (["gate", str(fix), "implement"], ["boundary", str(fix), "capture"]):
                    with self.subTest(value=value, command=command[0]):
                        code, out = cli_contract.capture(pipeline.main, command)
                        self.assertEqual(code, 1, out)
                        self.assertIn(problem, out)
            for text in ("---\nstage: capture\n---\n", "---\nre-entry: implement\n---\n"):
                write(fix / "defect.md", text)
                code, out = cli_contract.capture(pipeline.main, ["gate", str(fix), "implement"])
                self.assertEqual(code, 0, out)


class TestHtmlComments(unittest.TestCase):
    def test_a_quoted_marker_hides_no_criterion(self):
        lines = ["**AC-1** WHEN a file has `<!--` THEN it is dropped",
                 "**AC-2** WHEN it has none THEN nothing changes",
                 "**AC-3** WHEN `-->` is alone THEN it stays"]
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "prd.md", "---\nstage: prd\n---\nKeeps `<!--`.\n## Success criteria\n"
                  "<!-- One trigger, one `result`.\n- [ ] **AC-9** WHEN x THEN y -->\n"
                  + "".join(f"- [ ] {line}\n" for line in lines))
            code, out = cli_contract.capture(pipeline.main, ["criteria", tmp, "--json"])
            self.assertEqual((code, json.loads(out)["success_criteria"]), (0, lines))

    def test_only_a_real_comment_goes(self):
        for text, kept in (("a <!-- b --> c", "a  c"), ("a <!-- b\nc --> d", "a  d"),
                           ("<!-- `x` ``` --> y", " y"), ("<!--\n```\n--> y\n<!-- z -->", " y\n"),
                           ("a <!-- b", "a <!-- b"), ("`<!-- b -->`", "`<!-- b -->`"),
                           ("~~~\n<!-- b -->\n~~~\n<!-- c -->d", "~~~\n<!-- b -->\n~~~\nd"),
                           ("```\n<!-- b -->", "```\n<!-- b -->")):
            with self.subTest(text=text):
                self.assertEqual(pipeline._uncomment(text), kept)

    def test_many_unclosed_comments_are_read_at_once(self):
        with linear_time.quick(5):
            pipeline._uncomment("<!-- a\n" * 40_000)


class TestCriteriaNotRead(unittest.TestCase):
    def test_what_is_not_read_as_a_criterion_is_said(self):
        for section, items, rest in (
                ("## Success criteria\n\nDone when:\n\n- [ ] A\n- B\n  goes on\n", ["A", "B goes on"], ["Done when:"]),
                ("## Success criteria\n\n1) A\n2) B\n", [], ["1) A", "2) B"]),
                ("## Success criteria\n\n- A (exit code\n2) and on\n- B of\n  1) x\n", ["A (exit code 2) and on", "B of 1) x"], []),
                ("## Success criteria\n\n**AC-1** A\nand on\n\n- **AC-2** B\n\n**AC-2** is by hand.\n", ["**AC-2** B"], ["**AC-1** A", "and on", "**AC-2** is by hand."]),
                ("## Success criteria\n\n| # | What |\n|---|:--:|\n| 1 | A |\n", [], ["| # | What |", "| 1 | A |"]),
                ("## Success criteria\n\n- A\n  - A is fast\n\nB works.\n\n- C\n### Later\nD\n", ["A", "C"], ["- A is fast", "B works.", "D"]),
                ("## Success criteria\n\n````gherkin\nGiven B\n\n```\nThen A\n````\n<!-- - B -->\n", [], ["Given B", "Then A"]),
                ("## Success criteria\n\n- A\n\n```\nThen B\n", ["A"], ["Then B"]),  # a fence without an end
                ("## Success criteria\n\n***\n#12 must be in.\n#### More\n#\n", [], ["#12 must be in."]),
                ("## Success criteria\n", [], []),
                ("## Goal\n\n- A\n", [], [])):
            with self.subTest(section), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / "prd.md", "---\nstage: prd\n---\n" + section + "\n## Out of scope\n\nNothing.\n")
                model = json.loads(cli_contract.capture(pipeline.main, ["criteria", tmp, "--json"])[1])
                self.assertEqual((model["success_criteria"], model["not_read"]), (items, rest))
                code, out = cli_contract.capture(pipeline.main, ["criteria", tmp])
                self.assertEqual((code, re.findall("  not read as a criterion: (.*)\n", out)), (0, rest))
                self.assertEqual("no success criterion found under `## Success criteria` in prd.md" in out, not items and not rest, out)

    def test_only_a_prd_is_asked_for_success_criteria(self):
        for text, found in (("- Open it.\n\nIt fails.\n", "  success: Open it.\n"), ("It fails.\n", "")):
            with self.subTest(text), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / "defect.md", "---\nstage: capture\n---\n## Reproduction\n\n" + text)
                self.assertEqual(cli_contract.capture(pipeline.main, ["criteria", tmp])[1], "pipeline: ux_required=False\n" + found)


class TestReleaseRecord(unittest.TestCase):
    """What check-artifact finds in a release.md."""

    CALL = "Door: two-way.\nBlast radius: the page.\n"

    def _problems(self, body, outcome="released", verification=None):
        with tempfile.TemporaryDirectory() as tmp:
            rel = Path(tmp) / "release.md"
            if verification:
                write(rel.with_name("verification.md"), "---\nstage: verify\n---\n# V\n\n" + verification)
            write(rel, "---\nstage: ship\nrun: feature:x\ndate: 2026-12-01\n"
                       + (f"outcome: {outcome}\npending-merge: x\n" if outcome else "") + f"---\n# R\n\n{body}")
            return [p.split(": ", 2)[2] for p in pipeline.check_artifact(rel)[0]]

    def test_a_release_with_an_unticked_pre_flight_item(self):
        said = "released with a pre-flight item not ticked (tick it, or write `accepted by <who>` or `n/a` in it): "
        text = "## Pre-flight\n\n- [x] A\n- [ ] Rollback plan\n  is concrete\n* [ ] C\n\n## Test plan\n\n- [ ] D\n\n"
        self.assertEqual(self._problems(text + self.CALL), [said + "Rollback plan is concrete", said + "C"])
        for outcome in ("prepared", "rolled-back", ""):
            with self.subTest(outcome):
                self.assertEqual(self._problems(text + self.CALL, outcome), [])
        for item in ("- [x] A", "- [ ] Migrations: n/a", "- [ ] Verification green: 1 FAIL,\n  accepted by Ada", "- [ ] N/A: no data",
                     "- [ ] A, accepted by @ada", "- [ ] A, accepted by **Ada**", "- [ ] A, **accepted by** `ada`",
                     "- [ ] A, accepted by [Ada](x)", "- [ ] A, accepted by: Ada", "- [ ] A _n/a_",
                     "- [ ] A, _accepted by Ada_", "- [ ] A, _accepted by_ Ada", "- [ ] A, **_accepted_ by** @ada", "- [ ] A, accepted  by \u201cAda\u201d",
                     "- A", "```\n- [ ] A\n```", "<!--\n- [ ] A\n-->"):
            with self.subTest(item):
                self.assertEqual(self._problems(f"## Pre-flight\n\n{item}\n\n{self.CALL}"), [])
        for items in ("- [ ] A\n- [x] B\n  accepted by Ada", "- [ ] A\n1. n/a", "- [ ] A\n### n/a", "- [ ] A\n\nn/a"):
            with self.subTest(items):
                self.assertEqual(self._problems(f"## Pre-flight\n\n{items}\n\n{self.CALL}"), [said + "A"])
        self.assertIn(said + "A, accepted by <who>", self._problems(f"## Pre-flight\n\n- [ ] A, accepted by <who>\n\n{self.CALL}"))
        self.assertEqual(len(self._problems(f"## Pre-flight\n\n- [ ] A, not accepted\n\n- [ ] Accepted risk list\n\n{self.CALL}")), 2)

    def test_a_release_on_a_red_verification(self):
        red = "### AC-1: opens\n\n- Result: FAIL\n\n### AC-2: closes\n\n- Result: PASS\n"
        said = "released though verification.md records FAIL for: AC-1: opens (nobody accepts a red verification: back to implement)"
        for item in ("- [x] Verification green", "- [ ] Verification green: 1 FAIL, accepted by Ada", "- [x] Rollback plan"):
            with self.subTest(item):
                body = f"## Pre-flight\n\n{item}\n\n{self.CALL}"
                self.assertEqual(self._problems(body, verification=red), [said])
                for outcome in ("prepared", "rolled-back", ""):
                    self.assertEqual(self._problems(body, outcome, red), [])
                self.assertEqual(self._problems(body, verification=red + "\n### AC-1: again\n\n- Result: PASS\n"), [])

    def test_the_door_and_the_blast_radius(self):
        for text in ("**Door:** two-way\n**Blast radius:** x", "- **Door**: one-way\n- **Blast radius**: x",
                     "Door: **two-way** - a revert\nBlast radius: x", "_Door_: two-way\n_Blast radius_: x",
                     "Door: two-way | revert\nBlast radius: x", "| Door: two-way | Blast radius: x |", "Door: one-way/irreversible\nBlast radius: x",
                     "Door: one-way or close to it\nBlast radius: x", "Blast radius: x\nDoor: two-way\n\n| Step | Result |\n|---|---|"):
            with self.subTest(text):
                self.assertEqual(self._problems(text + "\n"), [])
        for door in ("Door: one-way | two-way", "Door: one-way or two-way", "Door: one-way/two-way", "Door: **one-way** | **two-way**", "Door: one-way \\| two-way", "Door: `one-way | two-way`", "Door: open", "Outdoor: two-way"):
            with self.subTest(door):
                self.assertEqual(self._problems(f"{door}\nBlast radius: x\n"), ["missing 'Door: one-way | two-way'"])
        self.assertEqual(self._problems("Door: two-way\n\nThe blast radius is x.\n"), ["missing 'Blast radius:'"])

    def test_a_long_item_is_read_quickly(self):
        with linear_time.quick(3):
            for text in ("- [ ] a\n" + "b\n" * 100000, "- [ ] " + " " * 100000, "accepted" + "*" * 100000, "accepted by" + "*" * 100000,
                         "Door: one-way" + "*" * 100000, "Door" + "*" * 100000):
                for item in pipeline._open_items(text) + [text]:
                    pipeline._settled(item)
                pipeline._DOOR_LINE.search(text)


class TestSeedsNotRead(unittest.TestCase):
    """A seed that breaks the backlog's grammar is not offered: that is said."""

    FROM = " (from: session:2026-12-01)"

    def _say(self, tmp, *args):
        return cli_contract.capture(pipeline.main, [*args, tmp])

    def test_orient_and_list_name_the_seeds_they_leave_out(self):
        text = f"Seeds.\n\n- A{self.FROM}\n- B\n* C{self.FROM}\n- D (from: me)\n"
        said = ("pipeline: docs/backlog.md is not read as seeds here:\n"
                "  line 4: entry does not match '- <seed text> (from: <run-ref>)'\n"
                "  line 5: a seed must begin with '- '\n"
                "  line 6: invalid run-ref 'me'\n")
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs" / "backlog.md", text)
            for args in (["orient"], ["backlog", "list"]):
                with self.subTest(args):
                    code, out = self._say(tmp, *args)[:2]
                    self.assertEqual((code, out[out.index("pipeline: docs/backlog.md is"):]), (0, said))
            self.assertEqual(len(pipeline.orient(tmp)[0]["seeds_not_read"]), 3)

    def test_nothing_is_said_of_a_sound_backlog(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs" / "backlog.md", f"* not a seed\n\n- A{self.FROM}\n<!--\n- B\n* C{self.FROM}\n-->\n")
            self.assertNotIn("not read as seeds", self._say(tmp, "orient")[1])
            self.assertEqual(pipeline.orient(tmp)[0]["seeds_not_read"], [])

    def test_an_active_run_keeps_the_backlog_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs" / "backlog.md", "- B\n")
            write(Path(tmp) / "docs" / "features" / "x" / "idea.md", "---\nstage: idea\nrun: feature:x\ndate: 2026-12-01\n---\n# X\n")
            self.assertNotIn("backlog", self._say(tmp, "orient")[1])

    def test_a_complete_run_shows_them_too(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(protocol, "next_stage", return_value="complete"):
            write(Path(tmp) / "docs" / "backlog.md", "- B\n")
            run = Path(tmp) / "docs" / "features" / "x"
            write(run / "idea.md", "---\nstage: idea\nrun: feature:x\ndate: 2026-12-01\n---\n# X\n")
            self.assertEqual(len(pipeline.orient(tmp, str(run))[0]["seeds_not_read"]), 1)

    def test_a_backlog_that_cannot_be_read_is_said(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs" / "backlog.md", "")
            (Path(tmp) / "docs" / "backlog.md").write_bytes(b"- A\xff\n")
            self.assertIn("docs/backlog.md", "".join(pipeline.orient(tmp)[0]["seeds_not_read"]))

    def test_only_ten_lines_are_shown(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs" / "backlog.md", "- B\n" * 12)
            out = self._say(tmp, "orient")[1]
            write(Path(tmp) / "docs" / "backlog.md", "- B\n" * 10)
            self.assertNotIn("more:", self._say(tmp, "orient")[1])
        self.assertEqual((out.count("entry does not match"), out.count("  and 2 more: `backlog check` shows them all\n")), (10, 1))


class TestOtherWaysToWriteAVerdict(unittest.TestCase):
    """A failed check or a critical finding is read however it is set."""

    def _problems(self, name, text):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / name, text)
            return [p.split(": ", 2)[2] for p in pipeline.check_artifact(Path(tmp) / name)[0]]

    def _verification(self, results, summary="All criteria pass."):
        return self._problems("verification.md", (
            "---\nstage: verify\nrun: feature:x\ndate: 2026-12-01\n---\n# V\n\n## Summary\n\n"
            f"{summary}\n\n## Criteria & evidence\n\n### A\n\n{results}\n"))

    def test_a_failed_check_the_summary_hides(self):
        for line in ("- Result: FAIL", "- **Result:** FAIL", "- **Result**: FAIL", "- Result: **FAIL**", "- Result: `FAIL`",
                     "- Result: \u274c FAIL", "- Result: FAILED", "- _Result:_ FAIL - it broke", "- Result: `exit 1` FAIL", "**Result:** \u274c **FAIL**", "- Result:\n  FAIL",
                     "| AC-1 | FAIL |", "| **AC-1** x | **Fail** | log |", "| AC-1 | \u274c FAILED |", "| AC-1 | PASS | FAIL |"):
            with self.subTest(line):
                self.assertEqual(self._verification(line), ["## Summary does not disclose 1 Result: FAIL item(s)"])
                self.assertEqual(self._verification(line, "1 PASS, 1 FAIL."), [])

    def test_a_check_not_run_the_summary_hides(self):
        for line in ("- Result: NOT RUN", "- **Result:** NOT RUN (no key)", "- Result: **NOT RUN**", "- Result: Not-run", "| AC-1 | NOT RUN |"):
            with self.subTest(line):
                self.assertEqual(self._verification(line), [
                    "## Summary must disclose NOT RUN / unverified items (1 NOT RUN, 0 Not verified)"])

    def test_other_text_is_no_result(self):
        for text in ("- **Result:** PASS", "| AC-1 | PASS |", "| AC-1 | it must FAIL on x |", "| Pass | Fail |\n|---|---|\n| 3 | 0 |", "| test without the guard | FAIL |",
                     "```\nResult: **FAIL**\n| AC-1 | FAIL |\n```", "- Result: failure text is shown, PASS",
                     "- Check: `grep '| FAIL |'` finds none", "- Results: FAIL is printed",
                     "- Evidence: a file with `Result: FAIL` is named\n- **Result:** PASS",
                     "- Check: broke it: `test result: FAILED. 3 passed; 1 failed`\n- Result: PASS",
                     "test result: FAILED. 3 passed; 1 failed\n- Result: PASS", "- Result: ~~FAIL~~ PASS", "- **Result:** ~~FAIL~~ PASS",
                     "| AC-1 | FAIL | PASS |", "| AC-1 | NOT RUN | PASS | log |", "- Expected result: fails with a 403\n- Result: PASS"):
            with self.subTest(text):
                self.assertEqual(self._verification(text), [])

    def _review(self, findings):
        return self._problems("review.md", (
            "---\nstage: review\nrun: feature:x\ndate: 2026-12-01\nlenses-ran: " + ", ".join(pipeline._REVIEW_LENSES)
            + f"\n---\n# R\n\n## Findings\n\n{findings}\n\n## Verdict\n\nReady.\n"))

    def test_an_open_critical_finding(self):
        for heading in ("### Critical: x", "### **Critical**: x", "### [Critical] x", "### 1. Critical: x", "### C1: Critical - x",
                        "### F1 \u2014 Critical: x", "### Finding 2: critical: x", "### Severity: Critical: x", "#### Critical: x",
                        "### (Critical) x", "### 1. [CRITICAL] x"):
            with self.subTest(heading):
                said = [f"unresolved critical finding heading: {heading}"]
                self.assertEqual(self._review(heading + "\n\n- Scenario: y"), said)
                self.assertEqual(self._review(heading + "\n\n- Decision: deferred"), said)
                self.assertEqual(self._review(heading + "\n\n#### Detail\n\n- Decision: fixed" if heading.startswith("### ")
                                              else heading + "\n\n- Decision: fixed"), [])
                self.assertEqual(self._review(heading + "\n\n**Decision:** fixed in abc123"), [])
                self.assertEqual(self._review(heading + " (fixed)"), [])

    def test_a_severity_line_makes_a_finding_critical(self):
        for line in ("- Severity: Critical", "- **Severity:** critical", "Severity: **Critical**"):
            with self.subTest(line):
                self.assertEqual(self._review(f"### x\n\n{line}\n"), ["unresolved critical finding heading: ### x"])
                self.assertEqual(self._review(f"### x\n\n{line}\n- Decision: fixed\n"), [])
        for text in ("- Severity: Critical (fixed)", "- Severity: Critical \u2014 fixed in abc123", "Severity: critical / major / minor",
                     "- Severity: Critical \u2192 Minor (not reachable)", "**Severity:** Critical\n**Decision:** fixed"):
            with self.subTest(text):
                self.assertEqual(self._review(f"### x\n\n{text}\n"), [])
        self.assertEqual(self._review("### x (fixed)\n\n- Severity: Critical\n"), [])
        self.assertEqual(self._review("- Severity: Critical\n"), [])
        self.assertEqual(self._review("### Critical: a\n### b\n- Severity: Critical\n#### Critical: c\n"), [
            f"unresolved critical finding heading: {heading}" for heading in ("### Critical: a", "### b", "#### Critical: c")])
        self.assertEqual(self._review("### x\n\n- Severity: Major\n- y\n\n### z\n\n- Severity: not critical\n"), [])

    def test_a_group_of_no_critical_findings(self):
        for text in ("### Critical\n\nNone.", "### Critical findings\n\n- none", "### Critical issues\nNo critical findings.",
                     "### No critical findings", "### Minor: critical path is slow", "### 2 critical paths are slow", "### Critical\n\nN/A", "### 1. Critical hunks", "### 1. Critical logic: tokens",
                     "#### Critical paths checked", "### 2. Critical-path coverage"):
            with self.subTest(text):
                self.assertEqual(self._review(text), [])
        self.assertEqual(len(self._review("### Critical\n\nNone of the input is checked.")), 1)
        for text in ("### Critical: a\n\nNone.", "### Critical", "### Critical\n\nNone.\n\n#### C1: a leak\n- Decision: deferred",
                     "### Critical\n\nNone.\nLater: a leak.", "### Critical\n\nNone.\n- Decision: deferred"):
            with self.subTest(text):
                self.assertEqual(self._review(text), ["unresolved critical finding heading: " + text.splitlines()[0]])

    TABLE = "| # | Severity | Finding | Decision |\n|---|---|---|---|\n"

    def test_a_critical_finding_said_to_be_open_in_a_table(self):
        for row in ("| 1 | Critical | a leak | deferred |", "| 1 | **Critical** | a leak | **Open** |", "| 1 | \U0001f534 critical | a leak | open \u2014 owner decides |",
                    "| 1 | Critical (new) | a leak | not fixed |", "| 1 | CRITICAL | a leak | to be fixed |", "| 1 | \u26a0\ufe0f **Critical** | a leak | won't fix |", "| 1 | Critical | a \\| b | must be fixed |",
                    "| 1 | Critical | a leak | not yet resolved |", "| 1 | Critical | a leak | deferred to v2 |", "| 1 | Critical | a leak | Unfixed |"):
            with self.subTest(row):
                self.assertEqual(self._review(self.TABLE + "| 0 | Major | b | deferred |\n" + row), [f"open critical finding: {row}"])
        for head in ("Rank | Issue | Status", "Priority | Issue | State", "Level | Issue | Resolution", "Severity | Issue | Fix | Outcome", "Severity | Disposition"):
            row = "| Critical |" + " x |" * (head.count("|") - 1) + " open |"
            with self.subTest(head):
                self.assertEqual(self._review(f"| {head} |\n|---|---|\n{row}"), [f"open critical finding: {row}"])
        for text in (self.TABLE + "| 1 | Critical | a leak | **Fixed** in abc123 |", self.TABLE + "| 1 | Critical | a leak | done |",
                     self.TABLE + "| 1 | Critical | a leak | |", self.TABLE + "| 1 | Critical |", self.TABLE + "| 1 | Major | critical path | deferred |",
                     "| Severity | Finding | Status | Decision |\n|---|---|---|---|\n| Critical | a leak | open at review | Fixed |",
                     "| Severity | Finding | Status | Decision |\n|---|---|---|---|\n| Critical | a leak | open | done in abc |",
                     self.TABLE + "| 1 | Critical | a leak, fixed in abc | open at first |", self.TABLE + "| 1 | Critical | a leak | open; closed in abc |",
                     "| Severity | Finding | Decision by |\n|---|---|---|\n| Critical | a leak | open |", "| Kind | Finding | Decision |\n|---|---|---|\n| Critical | a leak | open |",
                     "| Severity | Finding | Fixed? |\n|---|---|---|\n| Critical | a leak | yes |", "| Severity | Meaning |\n|---|---|\n| Critical | open to all |",
                     "| Severity | Open | Status |\n|---|---|---|\n| Critical | 0 | none |", "| Severity | Finding |\n|---|---|\n| Critical | open |",
                     self.TABLE + "\n| Critical | Finding | Area | Notes |\n|---|---|---|---|\n| 1 | Critical | x | open |",
                     "```\n" + self.TABLE + "| 1 | Critical | a leak | open |\n```"):
            with self.subTest(text):
                self.assertEqual(self._review(text), [])

    def test_a_critical_finding_in_another_form_with_an_open_decision(self):
        for line in ("- Critical: a leak", "- **Critical**: open to all", "1. [Critical] a leak", "- **Critical (auth)** \u2014 a leak", "- \U0001f534 **Critical** - a leak",
                     "- C1 (Critical): a leak", "- [ ] Critical: no auth", "## Critical: a leak", "## Critical", "## Critical findings", "### \U0001f534 Critical: a leak",
                     "## \U0001f6a8 **Critical** \u2014 a leak", "## [Critical] 3 routes leak", "## C1. Critical: a leak"):
            said = [f"open critical finding: {line}"]
            for more in ("\n- Scenario: x\n- Decision: deferred \u2014 no time", "\n- **Decision:** not fixed", "\n- Decision: open\n- Decision: must be fixed"):
                with self.subTest(line=line, more=more):
                    self.assertEqual(self._review("none\n\n" + line + more), said)
            if not line.startswith("#"):
                self.assertEqual(self._review(line + "\n\n  - Scenario: x\n    goes on\n  - Decision: deferred"), said)
            for more in ("", "\n- Scenario: x", "\n- Decision: fixed", "\n- Decision: open\n- Decision: fixed", "\n- Decision: deferred, then fixed in abc", "\n- Decision: done",
                         " (fixed)\n- Decision: deferred until abc", "\n\nNone.", "\n- Note: deferred", "\n\n### Major: b\n\n- Decision: deferred"):
                with self.subTest(line=line, more=more):
                    self.assertEqual(self._review("none\n\n" + line + more), [])
        for text in ("- Critical path: checked\n  - Decision: deferred", "- Major: a critical path\n  - Decision: deferred", "- [x] Critical: a leak\n  - Decision: deferred",
                     "- Critical: a leak\n- Major: b\n  - Decision: deferred", "- Critical: 1 closed, Major: 2 (deferred)", "- Critical: pending, unresolved promises leak (open)",
                     "## Critical files read\n\n- Decision: deferred", "- Critical: data loss, must be fixed", "```\n- Critical: a\n  - Decision: deferred\n```"):
            with self.subTest(text):
                self.assertEqual(self._review(text), [])

    def test_no_critical_findings_in_more_words(self):
        for text in ("None found.", "- None identified.", "None remaining", "0", "No critical findings found."):
            with self.subTest(text):
                self.assertEqual(self._review("### Critical\n\n" + text), [])

    def test_a_long_line_is_read_quickly(self):
        with linear_time.quick(3):
            for text in ("## Findings\n" + "- Critical: x\n" * 20000, "## Findings\n- Critical" + "(" * 50000, "## Findings\n- " + "*" * 100000,
                         self.TABLE + "| 1 | Critical | x | open |\n" * 10000, self.TABLE + "| " * 50000, "- " + " " * 100000,
                         "## Findings\n- Critical: x\n" + "  y\n" * 50000, "- Critical: x\n### a\n" * 20000, "- Critical: " + "(" * 100000, "- Critical: x" + " - " * 40000, "### " + "[" * 50000, "### " + "1" * 100000, "|" * 50000, "| " + " " * 100000, "Result" + "*" * 100000,
                         "Result:" + " " * 100000, "Result:* " * 20000, "### x\n" * 20000, "- Severity" + "*" * 100000):
                pipeline._results(text)
                pipeline._unresolved_criticals(text)
                pipeline._open_criticals(text.splitlines())


class TestHeadingsInAnotherForm(unittest.TestCase):
    """A section is found when its heading has a number, emphasis or "What
    was" before the name; one that is not found is a check that never runs."""

    HEADINGS = ("## {}", "## **{}**", "## 5. {}", "## 5) {}", "## 2.1 {}", "## __{}__ (today)", "##  {}", "## *3. {}*", "##\t{}")

    def _check(self, name, body):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "docs" / "features" / "f" / f"{name}.md"
            write(path, body)
            return "\n".join(pipeline.check_artifact(path)[0])

    def test_what_was_not_verified_has_to_be_disclosed(self):
        for heading in [form.format(name) for form in self.HEADINGS for name in ("Not verified", "NOT verified")] + [
                "## What was NOT verified", "## What is NOT verified", "## What's not verified", "## What\u2019s not verified", "## 7. What was **not** verified"]:
            with self.subTest(heading):
                text = "---\nstage: verify\n---\n# V\n\n## Summary\n\nAll {}.\n\n" + heading + "\n\n- the macOS path\n\n## Next\n\n- x\n"
                self.assertIn("## Summary must disclose NOT RUN / unverified items (0 NOT RUN, 1 Not verified)", self._check("verification", text.format("pass")))
                self.assertNotIn("Summary", self._check("verification", text.format("pass, 1 not verified")))
        for heading in ("## What was verified", "## Notes: not verified", "### Not verified", "## What we did not verify"):
            with self.subTest(heading):
                self.assertNotIn("Summary", self._check("verification", "---\nstage: verify\n---\n# V\n\n## Summary\n\nAll pass.\n\n" + heading + "\n\n- x\n"))

    def test_other_sections(self):
        for form in self.HEADINGS:
            with self.subTest(form):
                self.assertEqual(pipeline._criteria_items("# P\n\n" + form.format("Success criteria") + "\n\n- **AC-1** WHEN a THEN b\n"),
                                 pipeline._criteria_items("# P\n\n## Success criteria\n\n- **AC-1** WHEN a THEN b\n"))
                self.assertNotIn("missing '## Verdict'", self._check("review", "---\nstage: review\n---\n# R\n\n" + form.format("Verdict") + "\n\nReady.\n"))
                self.assertIn("released with a pre-flight item not ticked", self._check(
                    "release", "---\nstage: ship\noutcome: released\n---\n# R\n\n" + form.format("Pre-flight") + "\n\n- [ ] Tests\n"))

    def test_a_long_heading_is_read_quickly(self):
        with linear_time.quick(3):
            for text in ("## " + "*" * 100000, "## " + "1" * 100000, "## " + "1." * 50000, "## " + " " * 100000 + "x", "## what " * 50000, "## x\n" * 100000):
                pipeline._section_text(text, "Not verified")


class TestCriterionWithoutAResult(unittest.TestCase):
    """A criterion with a check and evidence but no result is not verified."""

    PRD = "---\nstage: prd\n---\n# P\n\n## Success criteria\n\n- **AC-1** WHEN a THEN b\n- **AC-2** WHEN c THEN d\n"
    FIRST = "### AC-1: a\n\n- Result: PASS\n\n"

    def _said(self, body, prd=PRD):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "features" / "f"
            if prd:
                write(run / "prd.md", prd)
            write(run / "verification.md", "---\nstage: verify\n---\n# V\n\n## Summary\n\nAll good.\n\n" + body)
            return [p.split("verification.md: ")[1] for p in pipeline.check_artifact(run / "verification.md")[0] if "AC-" in p]

    def test_a_criterion_with_no_result_is_named(self):
        said = ["AC-2 has no result (PASS, FAIL or NOT RUN)"]
        for body in ("### AC-2: b\n\n- Check: ran it\n- Evidence:\n  ```\n  ok, 3 passed\n  Result: PASS\n  ```\n",
                     "### AC-2: b\n\n- Check: ran it\n- Evidence: 200 OK\n\n### Extra\n\n- Result: PASS\n",
                     "### AC-2: b\n\n- Result:\n\n## Not verified\n\nnone\n",
                     "### AC-2: b\n\n<!-- PASS | FAIL -->\n- Check: x\n", "### AC-2: b\n\n- Check: a compass and a bypass\n", "### AC-2: b\n\n- Check: a metric\n"):
            with self.subTest(body):
                self.assertEqual(self._said(self.FIRST + body), said)
        self.assertEqual(self._said("### AC-1\n\n- Check: x\n\n### AC-2\n\n- Check: x\n"), [said[0].replace("-2", "-1"), said[0]])

    def test_an_outcome_in_any_words_is_a_result(self):
        table = "## Table\n\n"
        for body in ("### AC-2: b\n\n#### Outcome\n\nIt **fails** on 3.11.\n", table + "| Criterion | Outcome |\n|---|---|\n| AC-2 | not run |\n",
                     table + "- AC-2: NOT-RUN, no network\n", "### AC-2: b\n\n- Skipped: no network\n",
                     "### AC-2: b\n\n- Check: x\n\n## Not verified\n\n- AC-2: needs a phone\n", "### AC-2: b\n\n- Check: x\n\n## Failures\n\n- AC-2: a 500\n",
                     "### AC-2: b\n\n- Evidence: seen\n\n## Results\n\n| 1 | AC-2 | PASS |\n", "### AC-2: b\n\n- Check: x\n\n## Again\n\n| `AC-2` | \u2714 |\n",
                     "## Both\n\nFor AC-2 and AC-1:\n\n### Run\n\n- Result: PASS\n", "### AC-2 \u2014 __PASS__\n", "### AC-2: b\n\n- [x] seen\n",
                     "### AC-2 OK\n", "### AC-2: okay\n", table + "| AC-2 | 12/12 OK |\n", "### AC-2: b\n\n- Result: `fine`\n", "### AC-2: b\n\n- Result: \"fine\"\n",
                     *(f"### AC-2: b\n\n- {label} as expected\n" for label in ("Result:", "**Verdict**:", "Outcome:", "_Status_:", "**Result:**")),
                     *(f"{table}| AC-2 | curl | {said} |\n" for said in (
                         "passed", "passes", "passing", "failed", "failing", "failure", "succeeded", "works", "OK", "yes", "done", "confirmed", "satisfied", "verified", "unverified",
                         "not verified", "met", "not met", "unmet", "not tested", "not executed", "not checked", "untested", "blocked", "deferred", "partial", "partially", "unknown",
                         "n/a", "green", "red", "\u2705", "\u274c", "\u2713", "\u2717", "\u2716", "\u2718", "\u2611", "\U0001f7e2", "\U0001f534", "\U0001f7e1"))):
            with self.subTest(body):
                self.assertEqual(self._said(self.FIRST + body), [])
        self.assertEqual(self._said(self.FIRST), ["AC-2 has no evidence"])
        self.assertEqual(self._said("### AC-2: b\n\n- Check: x\n", prd=None), [])

    def test_a_long_file_is_read_quickly(self):
        ids = [f"AC-{n}" for n in range(300)]
        with linear_time.quick(3):
            for text in ("".join(f"### {cid}\n- x\n" for cid in ids * 60), "# AC-1\n" * 20000, "AC-1 " * 50000, "#" * 100000, "not " * 50000):
                pipeline._without_result(text, ids)


class TestFailedVerificationAtTheGate(unittest.TestCase):
    """`gate` names a criterion that failed before Review or Ship goes on."""

    def _failed(self, body, stage="ship"):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "fixes" / "f"
            write(run / "defect.md", "---\nstage: capture\nre-entry: implement\n---\n# D\n\n- [x] One\n")
            write(run / "verification.md", "---\nstage: verify\n---\n# V\n\n## Summary\n\n1 PASS, 1 FAIL.\n\n" + body)
            write(run / "review.md", "---\nstage: review\n---\n# R\n")
            write(run / "release.md", "---\nstage: ship\noutcome: released\n---\n# R\n")
            model, problems = pipeline.gate(run, stage)
            self.assertEqual(model["ok"], not problems)
            self.assertEqual(model["missing"], [])
            return problems

    def test_a_failed_criterion_is_named_at_review_and_ship(self):
        for body, name in (("### AC-2: it works\n\n- Check: AC-1's test\n- Result: FAIL (why)\n", "AC-2: it works"),
                           ("### AC-1: a\n\n- Result: PASS\n\n### AC-2: b\n\n- Result: **FAIL**\n", "AC-2: b"),
                           ("### Accept: it works\n\n- Result: FAIL\n", "Accept: it works"),
                           ("- AC-2: b\n  - Result: FAIL\n- AC-3: c\n  - Result: PASS\n", "AC-2: b"),
                           ("| Criterion | Result |\n|---|---|\n| AC-1 | PASS |\n| AC-2 | FAIL |\n", "AC-2"),
                           ("1. AC-2: b\n   - Result: FAIL\n", "1. AC-2: b"),
                           ("### AC-2: b\n\n- Result: FAIL, accepted by Matt\n", "AC-2: b"),
                           ("### AC-2: b\n\n- Result: FAIL\n- Result: PASS\n", "AC-2: b"),
                           ("### AC-2: b\n\n- Result: FAIL\n\n### AC-3: c, as AC-2 does\n\n- Result: PASS\n", "AC-2: b"),
                           ("| AC-2 | b | FAIL |\n| AC-3 | builds on AC-2 | PASS |\n", "AC-2"),
                           ("| 1 | AC-1 | PASS |\n| 2 | AC-2 | FAIL |\n", "AC-2"),
                           ("### AC-1\n\n#### Result\n\nResult: PASS\n\n### AC-2\n\n#### Result\n\nResult: FAIL\n", "AC-2, Result"),
                           ("### AC-1\n\n- Result: PASS\n\n### Accept: b\n\n- Result: FAIL\n", "Accept: b"),
                           ("### **AC-1.2**: b\n\n- Result: FAIL\n\n### AC-1.3\n\n- Result: PASS\n", "AC-1.2**: b"),
                           ("- **AC-2** b\n  - Result: FAIL\n", "AC-2** b"),
                           ("Result: FAIL\n", "Summary")):
            for stage in ("review", "ship"):
                with self.subTest(body=body, stage=stage):
                    self.assertEqual(self._failed(body, stage), [
                        f"pipeline: predecessor verify (verification.md) records FAIL for: {name} "
                        "— back to implement"])
            self.assertEqual(self._failed(body, "operate"), [])
            self.assertEqual(self._failed(body, "verify"), [])

    def test_a_failed_row_of_a_criterion_table_is_named(self):
        for head, row, name, fail in (
                ("| # | Criterion | Result | Reason |", "| 2 | {} | {} | why |", "It works", "FAIL"),
                ("| Criterion | Result on the real batches | Evidence |", "| {} | {} | PASS |", "SC 1: it works", "**FAIL**"),
                ("Success criterion | Status", "{} | {}", "It `a\\|b` works", "\u274c Failed"),
                ("| Criterion | Result before | Result after |", "| {} | PASS | {} |", "It works", "FAIL"),
                ("Criterion | Status | Outcome", "{} | done | {}", "It works", "FAIL"),
                ("| **Acceptance criteria** | Verdict |", "| **{}** | {} |", "It works", "fail")):
            table = "\n".join([head, re.sub(r"[^|]+", "---", head), row.format("Other", "PASS")]) + "\n"
            with self.subTest(head):
                self.assertEqual(self._failed("## Criteria\n\n" + table + row.format(name, fail) + "\n"), [
                    f"pipeline: predecessor verify (verification.md) records FAIL for: {name} \u2014 back to implement"])
                self.assertEqual(self._failed(f"{table}{row.format(name, fail)}\n\n## Again\n\n{table}{row.format(name, 'PASS')}\n"), [])
        for head, row in (("| # | Mutant | Result |", "| 1 | no guard | FAIL |"), ("| Criterion | Before the fix |", "| It works | FAIL |"),
                          ("| Result | Criteria |", "| FAIL | 0 |"), ("| Criterion | Result before | Result after |", "| It works | FAIL | PASS |"),
                          ("| Criterion | Mutant | Result |", "| It works | no guard | FAIL |"), ("| Criterion | Evidence | Result |", "| It works |"),
                          ("| Criterion | Planted mutant | Result |", "| It works | no guard | FAIL |"),
                          ("| Criterion | Mutation | Result |", "| It works | no guard | FAIL |"),
                          ("| Criterion | Result |", "| It works | FAIL before the fix, PASS now |"), ("| Criterion | Result |", "| It works | NOT RUN |")):
            for text in (f"{head}\n{re.sub('[^|]+', '---', head)}\n{row}\n", f"{head}\n\n{row}\n"):
                with self.subTest(text):
                    self.assertEqual(self._failed(text), [])
        table = "| Criterion | Result |\n|---|---|\n| It works | FAIL |\n"
        self.assertEqual(self._failed("| Criterion | Result |\n|---|---|\n\n| Mutant | FAIL |\n"), [])
        self.assertEqual(self._failed("### AC-1\n\n- Result: PASS\n\n| Criterion | Result |\n|---|---|\n| AC-1: a | FAIL |\n"), [])
        self.assertEqual(self._failed("```\n" + table + "```\n"), [])
        self.assertEqual(self._failed("<!--\n" + table + "-->\n"), [])

    def test_the_summary_discloses_a_row_of_a_criterion_table(self):
        for verdict, said in (("FAIL", "## Summary does not disclose 1 Result: FAIL item(s)"), ("PASS", None),
                              ("NOT RUN", "## Summary must disclose NOT RUN / unverified items (1 NOT RUN, 0 Not verified)")):
            with self.subTest(verdict), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "verification.md"
                write(path, "---\nstage: verify\nrun: feature:f\ndate: 2026-12-20\n---\n## Summary\n\nAll good.\n\n"
                            f"## Criteria\n\n| Criterion | Result |\n|---|---|\n| It works | {verdict} |\n")
                self.assertEqual([p.split("verification.md: ")[1] for p in pipeline.check_artifact(path)[0]], [said] if said else [])

    def test_a_predecessor_that_cannot_be_read_does_not_pass(self):
        head = "---\nstage: {}\nrun: feature:f\ndate: 2026-12-20\n---\n"
        stages = {"idea": "idea.md", "prd": "prd.md", "architect": "architecture.md", "decompose": "breakdown.md",
                  "verify": "verification.md", "review": "review.md", "ship": "release.md"}
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "f"
            for stage, name in stages.items():
                write(run / name, head.format(stage + "\nux: not-applicable") + ("- [x] One\n" if stage == "decompose" else ""))
            self.assertEqual(pipeline.gate(run, "operate")[1], [])
            for name in ("architecture.md", "verification.md", "review.md"):
                with self.subTest(name):
                    whole = (run / name).read_bytes()
                    (run / name).write_bytes(whole + b"\n### AC-1\n\n- Result: FAIL \xff\n")
                    for stage in ("ship", "operate"):
                        found = pipeline.gate(run, stage)[1]
                        self.assertEqual([p.split(": '")[0] for p in found], [f"pipeline: cannot read {name}"])
                    self.assertEqual(pipeline.gate(run, "prd")[1], [])
                    (run / name).write_bytes(whole)
            write(run / "release.md", head.format("ship\noutcome: released") + "Door: two-way\nBlast radius: x\n")
            self.assertEqual(pipeline.check_artifact(run / "release.md")[0], [])
            (run / "verification.md").write_bytes(b"\xff")
            [problem] = pipeline.check_artifact(run / "release.md")[0]
            self.assertIn(f"cannot read {(run / 'verification.md').as_posix()}: ", problem)

    def test_every_failed_criterion_is_named_once(self):
        [problem] = self._failed("### AC-1: a\n\n- Result: FAIL\n- Result: FAIL\n\n### AC-2: b\n\n- Result: FAIL\n")
        self.assertIn("records FAIL for: AC-1: a; AC-2: b — back", problem)

    def test_a_failure_that_no_longer_stands_is_not_named(self):
        for body in ("### AC-1: a\n\n- Result: PASS\n", "### AC-1: a\n\n- Result: NOT RUN\n",
                     "### AC-1: a\n\n- Result: FAIL\n\n## Re-verification\n\n### AC-1 again\n\n- Result: PASS\n",
                     "## Re-verification\n\n### AC-1 again\n\n- Result: PASS\n\n## Prior\n\n### AC-1: a\n\n- Result: FAIL\n",
                     "### AC-1: a\n\n- Result: FAIL\n\n## Again\n\n| AC-1 | PASS |\n",
                     "### Accept: a\n\n- Result: FAIL\n\n### Accept: a\n\n- Result: PASS\n",
                     "### AC-1: a\n\n- Result: FAIL\n\n| 1 | AC-1 | PASS |\n",
                     "### AC-1: a\n\n- Result: FAIL\n\n## Again\n\n### AC-3, AC-1 and AC-2\n\n- Result: PASS\n",
                     "### AC-1: a\n\n```\n### AC-9\nResult: FAIL\n```\n- Result: PASS\n", "<!--\n### AC-1\n- Result: FAIL\n-->\n"):
            with self.subTest(body):
                self.assertEqual(self._failed(body), [])
        self.assertNotEqual(self._failed("### AC-1: a\n\n- Result: FAIL\n\n### AC-10: b\n\n- Result: PASS\n"), [])
        self.assertNotEqual(self._failed("### AC-1, AC-2: a\n\n- Result: FAIL\n\n### AC-1\n\n- Result: PASS\n"), [])

    def test_a_long_file_is_read_quickly(self):
        for text in ("### AC-1: a\n- Result: FAIL\n" * 20000, "- AC-1\n" * 40000, "# " + " " * 100000 + "x", "- " + "*" * 100000,
                         "| Criterion | Result |\n|---|---|\n" + "| a | FAIL |\n" * 20000, "| Criterion | Result |\n" * 20000, "|" * 100000,
                         "| Criterion | Result |\n|" + "-" * 100000 + "x",
                         "| Criterion | Result |\n|" + "-|" * 50000 + "\n| a |" + " " * 100000, "".join(f"### AC-{n}\n- Result: FAIL\n" for n in range(20000)), "| AC-1 | FAIL |\n" * 20000):
            with self.subTest(text[:40]), linear_time.quick(3):
                pipeline._failed_criteria(text)


class TestUnreadBoxes(unittest.TestCase):
    """A work item whose checkbox is mistyped is not counted: the tools say so."""

    HEAD = "---\nstage: decompose\n---\n# B\n\n- [x] One\n  Accept: x\n"

    def _run(self, tmp, body):
        write(Path(tmp) / "breakdown.md", self.HEAD + body)
        said = cli_contract.capture(pipeline.main, ["next-item", tmp])[1]
        gate = [p for p in pipeline.gate(tmp, "verify")[1] if "work item" in p]
        checked = [p for p in pipeline.check_artifact(Path(tmp) / "breakdown.md")[0] if "work item" in p]
        return said, gate, checked

    def test_an_open_item_with_a_mistyped_box_is_said(self):
        for line in ("- [] Two", "- [ ]Two", "- [  ] Two", "1. [ ] Two", "2) [ ] Two", "### [ ] Two",
                     "### 2. [ ] Two", "[ ] Two", "- **[ ] Two**", "  - [] Two", "- [\u00a0] Two", "-[ ] Two", "1.[] Two", "+  [] Two", "* []"):
            with self.subTest(line), tempfile.TemporaryDirectory() as tmp:
                said, gate, checked = self._run(tmp, line + "\n")
                self.assertEqual(said, "pipeline: breakdown.md: 1/1 checked\n"
                                       f"  not read as a work item L8: {line.strip()}\n")
                self.assertEqual(gate, ["pipeline: breakdown.md:8: an open checkbox not read as a work item "
                                        f"(write `- [ ] …`): {line.strip()}"])
                self.assertEqual(checked, [f"pipeline: {Path(tmp) / 'breakdown.md'}:8: a checkbox not read as a "
                                           f"work item (write `- [ ] …`): {line.strip()}"])

    def test_a_checked_one_does_not_hold_up_verify(self):
        for line in ("1. [x] Two", "- [X]Two", "- [x ] Two"):
            with self.subTest(line), tempfile.TemporaryDirectory() as tmp:
                said, gate, checked = self._run(tmp, line + "\n")
                self.assertEqual(said, "pipeline: breakdown.md: 1/1 checked (complete)\n"
                                       f"  not read as a work item L8: {line}\n")
                self.assertEqual((gate, len(checked)), ([], 1))
                self.assertIn("(write `- [x] …`)", checked[0])
                self.assertEqual(pipeline.next_item(tmp)[0]["not_read"], [{"line": 8, "text": line, "done": True}])

    def test_other_brackets_are_no_box(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._run(tmp, (
                "- [x](a.md) is a link\n- [x][1] too\n[x]: a.md\n- [-] Dropped\n- a [ ] b\n- `[ ]` is a box\n"
                "- [y] z\n  [] is the answer\n\n    []\n\n- []string holds it\n[ ] = open, [x] = done\n- [ ]: open\n\n```\n1. [ ] Two\n```\n<!--\n1. [ ] Two\n-->\n<!-- 1. [ ] Two -->\n- [ ](a.md)\n")),
                ("pipeline: breakdown.md: 1/1 checked (complete)\n", [], []))

    def test_the_items_of_a_defect_are_read_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "fixes" / "d"
            write(run / "defect.md", "---\nstage: capture\nre-entry: implement\n---\n## Work items\n\n- [x] One\n- [] Two\n")
            self.assertIn("  not read as a work item L8: - [] Two\n", cli_contract.capture(pipeline.main, ["next-item", str(run)])[1])
            self.assertTrue([p for p in pipeline.gate(run, "verify")[1] if "defect.md:8:" in p])
            self.assertTrue([p for p in pipeline.check_artifact(run / "defect.md")[0] if "defect.md:8:" in p])
            write(run / "defect.md", "---\nstage: capture\nre-entry: architect\n---\n## Reproduction\n\n- [] Two\n")
            self.assertFalse([p for p in pipeline.check_artifact(run / "defect.md")[0] if "defect.md:7:" in p])

    def test_a_long_line_is_read_quickly(self):
        with linear_time.quick(2):
            for text in ("- " * 50000, "-" + " " * 100000, "[ " * 50000, "[" + " " * 100000, "* " * 50000 + "[", "*" * 100000):
                pipeline._unread_boxes(text)


class TestNextItemBlockers(unittest.TestCase):
    def ready(self, under, row="- [ ] **C**", rows="- [x] **A one**\n- [ ] **B two**\n"):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "breakdown.md", f"# Breakdown\n\n{rows}{row}\n{under}")
            model, problems = pipeline.next_item(tmp)
            self.assertEqual(problems, [])
            last = model["open"][-1]
            return last["unmet_blockers"], last in model["ready"]

    def test_an_open_blocker_holds_the_item_however_it_is_written(self):
        for under in ("  - Blocked by: B two\n", "  - **Blocked by:** B two\n", "  - **Blocked by**: B two\n",
                      "  - _Blocked by:_ B two\n", "  Blocked by: B two\n", "  **Blocked by**: B two\n",
                      "  - Blocked-by: B two\n", "  - Blocked by B two\n", "  - Blocked by **B two**\n",
                      "  - Depends on: B two\n", "  - Blocked by: [B two](#b-two)\n", '  - Blocked by: "B two"\n',
                      "  - Blocked by:\n    - A one\n    - B two\n", "  - Blocked by: A one\n  - Blocked by: B two\n",
                      "  - Blocked by: A one,\n    B two\n", "  - Blocked by: A one (the API), B two\n",
                      "  - Blocked by: [A one](#a), [B two](#b)\n", "  - Blocked by: A one and B two\n",
                      "  - Blocked by: A one & B two\n", "  - Blocked by:\n\n    - A one\n    - B two\n",
                      "  - Blocked by:\n    1. A one\n    2. B two\n",
                      "  - Blocked by: [A one, B two]\n"):
            with self.subTest(under=under):
                self.assertEqual(self.ready(under)[1], False)
        self.assertEqual(self.ready("  - Blocked by:\n    - A one\n    - B two\n")[0], ["B two"])

    def test_an_open_blocker_on_the_row_holds_the_item(self):
        for tail in (" — blocked by: B two", " (blocked by: B two)", " (blocked by B two)", " — blocked by B two",
                     " — size:S, **blocked by**: B two"):
            with self.subTest(tail=tail):
                self.assertEqual(self.ready("", "- [ ] **C**" + tail), (["B two"], False))
        self.assertEqual(self.ready("  - Blocked by: B two\n", "- [ ] **C** — blocked by: A one"), (["B two"], False))

    def test_a_done_or_absent_blocker_does_not(self):
        for under in ("", "  - Blocked by: —\n", "  - Blocked by: –\n", "  - Blocked by: nothing.\n", "  - Blocked by: N/A\n",
                      "  - Blocked by:\n", "  - Blocked by:\n  - Accept: B two still works\n",
                      "  - Blocked by: None — can start now\n", "  - Blocked by: None. Start any time.\n",
                      "  - Blocked by: none\n    needs nothing\n", "  - Blocked by: A one\n    for its API\n",
                      "  - Blocked by: A one\n    - B two is not needed\n", "  - Blocked by: A one and its tests\n",
                      "  - Not blocked by: B two\n", "  - Blocked by: —\n\n    B two is separate\n",
                      "  - Accept: users blocked by B two see why\n", "  - Accept: `blocked by: B two` is read\n"):
            with self.subTest(under=under):
                self.assertEqual(self.ready(under), ([], True))

    def test_loose_words_count_only_when_they_name_an_item(self):
        for under in ("  - Blocked by: A one\n    for its table, which it reads\n", "  - Blocked by default until opted in\n",
                      "  - Depends on: the config format, mostly\n", "  - Accept: the total depends on: B two\n",
                      "  - Blocked by: A one\n    ```\n    x, y\n    ```\n", "  ```\n  - Blocked by: B two\n  ```\n"):
            with self.subTest(under=under):
                self.assertEqual(self.ready(under), ([], True))
        self.assertEqual(self.ready("", "- [ ] **C** (blocked by default)"), ([], True))
        for under in ("  - Blocked by: A one, B\n    two\n", "  - Blocked by: A one\n    for its API, B two\n",
                      "  - Blocked by: None — B two\n", "  - Blocked by: A one / B two\n"):
            with self.subTest(under=under):
                self.assertEqual(self.ready(under)[1], False)
        for tail in (" [blocked by B two]", " (S, blocked by B two)", " *(blocked by B two)*", " — size:S, blocked by B two"):
            with self.subTest(tail=tail):
                self.assertEqual(self.ready("", "- [ ] **C**" + tail), (["B two"], False))
        self.assertEqual(self.ready("  - Blocked by: Zed\n"), (["Zed"], False))

    def test_ids_at_the_start_of_a_title_can_be_joined(self):
        for two in ("x", " "):
            rows = f"- [x] **I1 — read, parse** *(S)*\n- [{two}] **I2 — write** *(blocked by I1)*\n"
            for tail in (" *(blocked by I1 and I2)*", " — **Blocked by**: I1 and I2", " — blocked by: I1 (first) and I2"):
                with self.subTest(two=two, tail=tail):
                    self.assertEqual(self.ready("", "- [ ] **I3 — x**" + tail, rows)[1], two == "x")

    def test_an_id_or_title_is_found_in_every_list_and_before_a_reason(self):
        lists = ("I1, I2, and I3", "I1, I2 and I3", "I1; I2; and I3", "I1 — read, I2 — write, and I3 — send",
                 "I1–I3", "I1-I3", "I1..I3", "I1 to I3", "I1 through I3", "I1-3", "I1 – I3 (all)", "**I1**–**I3**", "I1, I2–I3",
                 "both I1 and I3", "I1 I3", "I1 then I3", "I1 plus I3", "items I1 and I3", "all of I1–I3",
                 "I1 for its loader and I3 for its writer", "I1's tests and I3's parser", "I1 and also I3", "I1 as well as I3",
                 "read, send", "read and send", "I1 and send", "I1 — read, send",
                 "I1 thru I3", "I1 up to I3", "I1 until I3", "I1 → I3", "I1 (the reader) plus I3", "I1 — read as well as I3", "I3's reader, after I1",
                 "I1 — read as well as I3 — send", "I1's own tests; also I3",
                 "I1/I2/I3", "I1 and I2, and I3 for its loader", "I1, I2, I3 because it, too, loads", "I1 & I2 & I3")
        places = ("\n  - Blocked by: {}", "\n  - **Blocked by**: {}", "\n  - Blocked by {}", "\n  - Depends on: {}",
                  " *(blocked by {})*", " (blocked by: {})", " — **blocked by** {}")
        for third in ("x", " "):
            rows = f"- [x] **I1 — read** *(S)*\n- [x] **I2 — write**\n- [{third}] **I3 — send**\n"
            for names in lists:
                if "too" in names and third == "x":
                    continue  # `too` could name an item, so it waits
                for place in places:
                    with self.subTest(names=names, place=place, third=third):
                        self.assertEqual(self.ready("", "- [ ] **I4 — x**" + place.format(names), rows)[1], third == "x")
        self.assertEqual(self.ready("  - Blocked by: A one (tracker: #4), size:S\n"), ([], True))
        self.assertEqual(self.ready("  - Blocked by: A one" + " and A one" * 3000 + "\n"), ([], True))

    def test_id_ranges_and_unknown_ids(self):
        rows = "".join(f"- [{'x' if n != 11 else ' '}] **WO-{n:04}** Do {n}\n" for n in range(8, 13))
        for clause, unmet in (("WO-0008–WO-0010", False), ("WO-0008–WO-0012", True), ("WO-0008-0012", True), ("WO-0012–WO-0008", True),
                              ("WO-0008 and WO-0099", True), ("WO-0008 so WO-0011 can use it", False)):
            with self.subTest(clause=clause):
                self.assertEqual(self.ready(f"  - Blocked by: {clause}\n", rows=rows)[1], not unmet)
        self.assertEqual(self.ready("  - Blocked by: I1, so I4 can use it\n  - Blocked by: I1 before I4\n", "- [ ] **I4 — x**",
                                    "- [x] **I1 — read**\n"), ([], True))
        for bold in ("**WO-0008**, **WO-0011**", "**WO-0008**, **WO-0010**"):
            with self.subTest(bold=bold):
                self.assertEqual(self.ready("", f"- [ ] C — blocked by: {bold}", rows)[1], "11" not in bold)
        self.assertEqual(self.ready("  - Blocked by: A1-3\n", rows="- [x] **A1-3**\n- [ ] **A2**\n"), ([], True))

    def test_an_item_named_as_what_comes_next_is_no_blocker(self):
        later = "- [x] **A1** parse\n- [ ] **A3** docs — size:S, blocked by: A2\n"
        for note in ("A1 — unblocks A3", "A1 — blocks A3", "A1 so A3 can start", "A1, so that A3 can start", "A1 before A3",
                     "A1 (needed by A3)", "A1 — needed by A3", "A1, not A3", "A1; enables A3"):
            for place in (" — size:S, blocked by: {}", " *(blocked by {})*", "\n  - Blocked by: {}", "\n  - **Blocked by**: {}"):
                with self.subTest(note=note, place=place):
                    self.assertEqual(self.ready("", "- [ ] **A2** write" + place.format(note), later), ([], True))
        self.assertEqual(self.ready("  - Blocked by: A1 before lunch, A3\n", rows=later)[1], False)
        self.assertEqual(self.ready("  - Blocked by: A1 and (A3)\n", rows=later)[1], False)

    def test_a_title_may_speak_of_being_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "breakdown.md", "- [ ] Show why a task is blocked by another\n- [ ] Plain — size:S, blocked by: Zed\n")
            self.assertEqual([i["title"] for i in pipeline.next_item(tmp)[0]["open"]],
                             ["Show why a task is blocked by another", "Plain — size:S"])

    def test_two_blockers_in_any_words(self):
        pick = random.Random(3).choice
        titles = ("parse input", "write rows", "send mail")
        styles = {"**{0} — {1}**": ("{0}", "{1}", "{0} — {1}"), "**{0}** {1}": ("{0}",), "**{0}: {1}**": ("{0}", "{0}: {1}"),
                  "**{1}**": ("{1}",), "{1}": ("{1}",), "**{0} {1}**": ("{0}", "{1}", "{0} {1}")}
        glues = (", ", " and ", ", and ", "; ", " (why) and ", " (why), ", " plus ", " / ", " & ", " as well as ", " or ")
        after_id = (" ", " for its loader and ", " because of x, then ", ": x, ")
        places = ("\n  - Blocked by: {}", "\n  - **Blocked by**: {}", " — size:S, blocked by: {}", " *(blocked by {})*", "\n  - Blocked by {}")
        for _ in range(1500):
            style, prefix = pick(sorted(styles)), pick(("S", "WO-000", "A-"))
            done = [pick(" x") for _ in titles]
            one, two = pick(((0, 1), (0, 2), (1, 0), (1, 2), (2, 0), (2, 1)))
            refs = [pick(styles[style]) for _ in "12"]
            named = [ref.format(f"{prefix}{n + 1}", titles[n]) for ref, n in zip(refs, (one, two))]
            glue = pick(glues + after_id if all("{0}" in ref for ref in refs) else glues)
            rows = "".join(f"- [{done[n]}] {style.format(f'{prefix}{n + 1}', title)}\n" for n, title in enumerate(titles))
            row = "- [ ] **Last**" + pick(places).format(glue.join(named))
            with self.subTest(rows=rows, row=row):
                self.assertEqual(self.ready("", row, rows)[1], done[one] == done[two] == "x")

    def test_awkward_titles_in_every_form(self):
        titles = ("Retry (3x) and back off", "Parser (v2), lexer", "Export (CSV)", "I1 — read", "A10 write", "Add `x`, y and z",
                  "_x reads", 'Say "hi" twice', "Use [a] lists", "Save & load", "Export/import", "WO-0007 Go", "No-op path",
                  "None left", "Up to 3; more", "Read / write", "A1 and A2 swap", '"Quoted" name', "[wip] thing", "Add x.",
                  "Read or write", "And then some")
        forms = ("Blocked by: {}", "Blocked by: {}, Zoo", "Blocked by: {}; Zoo", "Blocked by: Zoo, {}", "Blocked by: Zoo and {}",
                 "Blocked by: Zoo, Zoo, and {}", "Blocked by: {} and Zoo", "Blocked by: `{}`", "Blocked by: {} (why, and how)",
                 "Blocked by: {}\n    because it does, too", "Blocked by: **{}**", "**Blocked by**: {}",
                 "Blocked by:\n    - {}\n    - Zoo", "Blocked by {}")
        for title in titles:
            for form in forms:
                for name in ("**{}**", "{}"):
                    for done in ("x", " "):
                        with self.subTest(title=title, form=form, name=name, done=done):
                            rows = f"- [{done}] {name.format(title)}\n- [x] {name.format('Zoo')}\n"
                            self.assertEqual(self.ready(f"  - {form.format(title)}\n", rows=rows)[1], done == "x")

    def test_a_title_with_a_comma_is_one_name(self):
        for done, unmet in (("x", []), (" ", ["Pin it, red first"])):
            rows = f"- [{done}] **WO-0001** Pin it, red first — size:S\n"
            with self.subTest(done=done):
                self.assertEqual(self.ready("  - Blocked by: Pin it, red first\n", rows=rows)[0], unmet)
                self.assertEqual(self.ready("  - Blocked by: WO-0001\n", "- [ ] **C** — blocked by: WO-0001", rows)[0],
                                 ["WO-0001"] if unmet else [])

    def test_a_name_may_start_with_an_underscore(self):
        rows = "- [x] **`_unquoted` reads `fence_open`**\n"
        self.assertEqual(self.ready("  - Blocked by: `_unquoted` reads `fence_open`\n", rows=rows), ([], True))
        rows = "- [ ] **`api` export**\n- [x] **B**\n"
        self.assertEqual(self.ready("  - Blocked by: `api` export\n", rows=rows), (["api` export"], False))

    def test_items_without_bold_titles_can_be_named(self):
        rows = "- [x] A one\n- [ ] B two — size:S\n"
        self.assertEqual(self.ready("  - Blocked by: A one\n", "- [ ] C", rows), ([], True))
        self.assertEqual(self.ready("  - Blocked by: B two\n", "- [ ] C", rows), (["B two"], False))
        self.assertEqual(self.ready("  - Blocked by: B two\n", "- [ ] C", rows.replace("[ ]", "[x]")), ([], True))


class TestAssumptions(unittest.TestCase):
    def test_every_way_to_write_the_list_is_read(self):
        for written, items in (
                ('assumptions:\n  - "Autorun-driven: no live\n    interview."\n  - plain # note\n', ["Autorun-driven: no live interview.", "plain"]),
                ("assumptions:\n- at the margin\n\n# a comment\n- 'it''s #2'\n", ["at the margin", "it's #2"]),
                ('assumptions: ["a, b", c, \'d\']\n', ["a, b", "c", "d"]),
                ("assumptions: ['it''s a, b', c]\n", ["it's a, b", "c"]),
                ('assumptions: [\n  "a: b",\n  c [x, y],\n]\n', ["a: b", "c [x, y]"]),
                ("assumptions: |\n  one\n  two\n", ["one", "two"]),
                ("assumptions: >-\n  one\n  two\n", ["one two"]),
                ("assumptions: users have\n  accounts\n", ["users have accounts"]),
                ('assumptions:\n  - "say \\"hi\\" \\\\w"\n  - text: a\n    why: b\n', ['say "hi" \\w', "text: a why: b"]),
                ("assumptions:\n  prd: a\n  ux: b\n", ["prd: a", "ux: b"]),
                ("assumptions: []\n", []), ("assumptions:\n", []), ("assumptions: none\n", []),
                ("assumptions: # none yet\n", []), ("run: x\n", [])):
            for eol in ("\n", "\r\n"):
                with self.subTest(written=written, eol=eol):
                    text = f"---\nstage: prd\n{written}date: 2026-12-20\n---\n- not: this\n".replace("\n", eol)
                    self.assertEqual(protocol.frontmatter_list(text, "assumptions"), items)
        self.assertEqual(protocol.frontmatter_list("no block\nassumptions: x\n", "assumptions"), [])

    def test_nothing_written_is_dropped(self):
        for written, items in (
                # Valid YAML.
                ("assumptions:\n  # from the brief\n    - a\n    - b\n", ["a", "b"]),
                ("assumptions:\n  # one\n  - \"a\"\n", ["a"]),
                ('assumptions: [\n  "a, x", # note\n  "b"\n]\n', ["a, x", "b"]),
                ('assumptions: [\n  # note, too\n  a #4,\n  b]\n', ["a #4", "b"]),
                ("assumptions:\n  [a, b]\n", ["a", "b"]),
                ("assumptions: |\n  # one\n  use C # not D\n", ["# one", "use C # not D"]),
                ("assumptions: >\n  use C # not D\n  \"x\"\n", ['use C # not D "x"']),
                ('assumptions:\n  - "a\n    # b"\n  - c\n', ["a # b", "c"]),
                ("assumptions:\n  - 'a' and 'b'\n", ["'a' and 'b'"]),
                ("assumptions : a\n", ["a"]),
                ("assumptions:\n  - 'it''s a\n    # b'\n", ["it's a # b"]),
                ("assumptions:\n  - >\n    a\n    b\n  - |\n    c\n", ["a b", "c"]),
                ("assumptions:\n  - a # why\n    more\n  - b\n", ["a more", "b"]),
                ("assumptions:\n  #todo\n  - a\n  - b\n", ["#todo", "a", "b"]),
                ("assumptions: see\n  below\n  - a\n", ["see below", "a"]),
                ("assumptions:\n  # note\n  [a, b]\n", ["a", "b"]),
                ("assumptions:\n  - >\n    a\n    # b\n", ["a # b"]),
                # Not valid YAML, but plain what was meant.
                ("assumptions: [a,\n  b]\n  - c\n  - d\n", ["a", "b", "c", "d"]),
                ("assumptions: []\nassumptions: [a]\n", ["a"]),
                ("assumptions: [a]\nrun: x\nassumptions:\n  - b\n", ["a", "b"]),
                ("assumptions: [P1] users have accounts\n", ["[P1] users have accounts"]),
                ("assumptions: []\n- a\n", ["a"]),
                ("assumptions: see below\n  - a\n  - b\n", ["see below", "a", "b"]),
                ("assumptions:\n  -a\n  -\tb\n", ["a", "b"]),
                ("assumptions:\n* a\n* b\n", ["a", "b"]),
                ("assumptions:\n1. a\n2. b\n", ["a", "b"]),
                ("assumptions:\n  - a long\nwrapped line\n  - b\n", ["a long wrapped line", "b"]),
                ("assumptions:\n\t- a\n    - b\n", ["a", "b"]),
                ('assumptions:\n  - "a\n  - b\n', ['"a - b']),
                ("assumptions: [a, b\n", ["a", "b"]),
                ("assumptions: >90% of users are on mobile\n", [">90% of users are on mobile"]),
                ("assumptions: > 5 users\n", ["> 5 users"]),
                ("assumptions: | a\n", ["| a"]),
                ("assumptions:\n  - >5 users\n  - > 5 users\n", [">5 users", "> 5 users"]),
                ('assumptions:["a", "b"]\n', ["a", "b"]),
                ("assumptions:a\n", ["a"]),
                ("assumptions:- a\n- b\n", ["a", "b"]),
                (" assumptions: a\n", ["a"]),
                ("  assumptions:\n    - a\n  other:\n    - b\n", ["a"]),
                ('assumptions:\n  - "a" # note\n    more\n    - sub\n  - b\n', ["a more - sub", "b"]),
                ("assumptions:\n  prd:\n    - a\n  ux:\n    - b\n", ["prd:", "a", "ux:", "b"]),
                ('assumptions: ["C:\\\\", "b"]\n', ["C:\\", "b"]),
                ("assumptions: ['C:\\', 'b']\n", ["C:\\", "b"]),
                ("assumptions: -5 degrees\n", ["-5 degrees"]),
                ("assumptions:\n  - a\nNote: b\n  - c\n", ["a Note: b", "c"]),
                ("assumptions: null\n", []), ("assumptions: None.\n", []), ("assumptions:\n  - n/a\n", [])):
            with self.subTest(written=written):
                text = f"---\nstage: prd\n{written}date: 2026-12-20\n---\n"
                self.assertEqual(protocol.frontmatter_list(text, "assumptions"), items)

    def test_a_nested_or_quoted_key_is_another_field(self):
        for written in ("autorun:\n  assumptions: a\n", "note: |\n  assumptions: a\n", "assumptions-left: a\n"):
            with self.subTest(written=written):
                self.assertEqual(protocol.frontmatter_list(f"---\n{written}---\n", "assumptions"), [])

    def test_a_long_open_quote_is_read_at_once(self):
        with linear_time.quick(5):
            for value in ('\n  - "a\n' + "    b\n" * 50_000, ' "' + "\\" * 50_001 + "\n"):
                text = f"---\nassumptions:{value}---\n"
                self.assertEqual(len(protocol.frontmatter_list(text, "assumptions")), 1)

    def test_the_command_lists_each_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/features/f/prd.md", "---\nassumptions:\n  - a\n  - b\n---\n")
            write(Path(tmp) / "docs/features/f/review.md", "---\nassumptions: []\n---\n")
            code, out = cli_contract.capture(pipeline.main, ["assumptions", tmp + "/docs/features/f"])
            self.assertEqual((code, out), (0, "  prd.md: a\n  prd.md: b\n"))
            code, out = cli_contract.capture(pipeline.main, ["assumptions", tmp + "/docs/features/f", "--json"])
            self.assertEqual(json.loads(out)["assumptions"], [{"artifact": "prd.md", "assumptions": ["a", "b"]}])
            write(Path(tmp) / "docs/features/g/idea.md", "---\nstage: idea\n---\n")
            code, out = cli_contract.capture(pipeline.main, ["assumptions", tmp + "/docs/features/g"])
            self.assertEqual((code, out), (0, "pipeline: no assumptions logged\n"))


class TestStopAfter(unittest.TestCase):
    FORMS = ("stop-after: {}", "- stop-after: {}", "**stop-after:** {}", "* **stop-after**: {}",
             "1. stop-after: `{}`", "`stop-after: {}`", "- `stop-after:` {}", "`stop-after:` `{}` then stop", "`stop-after:` {} (gate)", "Stop after: {}.",
             "stop-after: {} (do not ship)", "stop-after: {} # why", "> stop-after: {}",
             "stop_after: **{}**", "stop-after : {}", "- [ ] stop-after: {}", "### stop-after: {}",
             "\u2022 stop-after: {}", "`stop-after:` {} then stop", "- **`stop-after:`** {} then stop for review",
             "`stop-after:` {} as the human gate", "stop-after: {}\u2014gate", "Release: no; stop-after: {}",
             "stop-after:\t{}", "Release: no (stop-after: {})", "- **Gate:** stop-after: {}", "Gate \u2014 `stop-after: {}`",
             "Skip Operate, `stop-after: {}`", "| stop-after | {} |", "| `stop-after:` | **{}** | why |")

    def problems(self, text, kind="features"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "docs" / kind / "x/autorun-brief.md"
            write(path, text)
            return [p.split("autorun-brief.md: ", 1)[1] for p in pipeline.check_artifact(path)[0]]

    def test_a_stage_off_the_ladder_is_refused_however_it_is_written(self):
        for form in self.FORMS:
            with self.subTest(form=form):
                self.assertEqual(self.problems(f"# Brief\n\n{form.format('verify')}\n"), [])
                self.assertEqual(self.problems(f"# Brief\n\n{form.format('Verify')}\n"), [])
                found = self.problems(f"# Brief\n\n{form.format('verfy')}\n")
                self.assertEqual(len(found), 1)
                self.assertIn("stop-after: 'verfy' is not on this run's ladder (idea, prd,", found[0])
                self.assertEqual(len(self.problems(form.format("prd"), "fixes")), 1)

    def test_an_unfilled_line_and_a_long_line(self):
        self.assertEqual(len(self.problems("stop-after: <stage>\n")), 1)
        with linear_time.quick(10):
            for text in ("; stop-after:" * 20_000, "(" + "*" * 200_000, "," + " " * 200_000, ": " * 100_000):
                self.problems(text)

    def test_frontmatter_is_read_the_same_way(self):
        self.assertEqual(self.problems("---\nstop-after: Verify\n---\n"), [])
        self.assertEqual(len(self.problems("---\nstop-after: verfy\n---\n")), 1)

    def test_an_empty_or_second_different_stop_is_refused(self):
        for text in ("stop-after:\n", "- **stop-after:**\n\nMore.\n", "stop-after: # todo\n",
                     "| stop-after | |\n", "---\nstop-after:\n---\n"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), ["stop-after: names no stage"])
        self.assertEqual(self.problems("stop-after: verify\n\nstop-after: ship\n"),
                         ["stop-after: names more than one stage (ship, verify)"])
        self.assertEqual(self.problems("stop-after: ship\n\n`stop-after:` verify then stop\n"),
                         ["stop-after: names more than one stage (ship, verify)"])
        self.assertEqual(self.problems("---\nstop-after: ship\n---\n- stop-after: ship\n"), [])

    def test_prose_and_quoted_examples_are_not_a_stop(self):
        for text in ("`stop-after:` is unset.", "The `stop-after: x` line is not used.",
                     "```\nstop-after: x\n```", "<!--\nstop-after: x\n-->", "We stop after lunch: x",
                     "Its `stop-after:` line is absent.", "- `stop-after:` was not given.",
                     "`stop-after:` lines are not used", "| setting | stop-after |",
                     "It reads `operate:`, `stop-after:`, and the rest.", "- Out: `operate:`, `stop-after:`.",
                     "`stop-after:`, so a docs-only", "Settings (`operate:`, `stop-after:`) stay.",
                     "`stop-after: <stage>` line in the brief", "`stop-after:` (row 0159), and more",
                     "`stop-after:` \u2014 size:S, blocked by: \u2014",
                     "It reads `operate:`, `stop-after:`\nand the rest.", "- `stop-after:` handling is unchanged"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text + "\n"), [])


class TestOrientNamesAnOpenItemItDidNotCount(unittest.TestCase):
    ITEMS = "---\nstage: decompose\n---\n# Work\n\n- [x] One\n1. [ ] Two\n- [x]Three\n"

    def orient(self, files, *flags):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                write(Path(tmp) / "docs" / name, text)
            code, out = cli_contract.capture(pipeline.main, ["orient", tmp, *flags])
            self.assertEqual(code, 0, out)
            return out

    def feature(self, items, *more):
        return {f"features/x/{name}": text for name, text in (
            ("idea.md", "---\nstage: idea\n---\n"), ("prd.md", "---\nstage: prd\nux: not-applicable\n---\n"),
            ("architecture.md", "---\nstage: architect\n---\n"), ("breakdown.md", items), *more)}

    def test_a_run_past_implement_names_it(self):
        note = ("  breakdown.md:7: an open checkbox not read as a work item, so Implement is not finished"
                " (write `- [ ] \u2026`): 1. [ ] Two\n")
        verified, reviewed = (("verification.md", "---\nstage: verify\n---\n"),
                              ("review.md", "---\nstage: review\n---\n"))
        for more, stage in ((), "verify"), ((verified,), "review"), ((verified, reviewed), "ship"):
            with self.subTest(stage):
                files = self.feature(self.ITEMS, *more)
                self.assertEqual(self.orient(files), "pipeline: feature:x (docs/features/x) -> "
                                 f"{stage} [1/1 in breakdown.md]\n{note}")
                self.assertEqual(json.loads(self.orient(files, "--json"))["runs"][0]["open_not_read"],
                                 [{"file": "breakdown.md", "line": 7, "text": "1. [ ] Two"}])

    def test_a_maintenance_run_reads_its_own_list(self):
        out = self.orient({"fixes/y/defect.md": "---\nstage: capture\nre-entry: implement\n---\n- [x] One\n1. [ ] Two\n"})
        self.assertIn("-> verify [1/1 in defect.md]\n  defect.md:6: an open checkbox", out)

    def test_nothing_is_said_where_nothing_is_missed(self):
        released = [(name, f"---\nstage: {stage}\n{more}---\n") for name, stage, more in (
            ("verification.md", "verify", ""), ("review.md", "review", ""), ("release.md", "ship", "outcome: released\n"))]
        for name, files in (("every item counted", self.feature("- [x] One\n- [x]Two\n```\n1. [ ] Three\n```\n")),
                            ("still at implement", self.feature(self.ITEMS.replace("[x] One", "[ ] One"))),
                            ("released", self.feature(self.ITEMS, *released))):
            with self.subTest(name):
                self.assertNotIn("not read", self.orient(files))
                self.assertNotIn("not read", self.orient(files, "--run", "docs/features/x"))


class TestAResultIsOneOfThree(unittest.TestCase):
    def problems(self, line, summary="All criteria pass."):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "docs/features/x/verification.md"
            write(path, "---\nstage: verify\nrun: feature:x\ndate: 2026-12-20\n---\n## Summary\n\n"
                        f"{summary}\n\n## Criteria & evidence\n\n{line}\n\n## Failures\n\nnone.\n")
            return [p.split("verification.md")[1] for p in pipeline.check_artifact(path)[0]]

    def test_the_protocol_says_what_is_checked(self):
        said = " ".join(PROTOCOL_DOC.read_text(encoding="utf-8").split())
        rule = said[said.index("## Fail-closed roll-up"):said.index("## When to write an ADR")]
        self.assertNotIn("Nothing checks this mechanically", rule)
        self.assertIn("`pipeline.py check-artifact` checks a part of this for `verification.md`", rule)
        for result in ("FAIL", "NOT RUN", "UNKNOWN", "BLOCKED"):
            with self.subTest(result):
                self.assertEqual(len(self.problems(f"- Result: {result}")), 1)

    def test_any_other_state_is_named(self):
        for line in ("- Result: BLOCKED", "- Result: PARTIAL (2 of 3)", "- **Result:** Skipped.", "- Result: `TODO`",
                     "Result: pending \u2014 no staging", "- **Result**: \u26a0\ufe0f Partially: the mail is missing",
                     "- Result: N/A", "* Result: not tested", "- Result: Inconclusive; ran out of time",
                     "- Result: skipped - no browser", "- Result: PARTIAL PASS", "- Result: partial pass (2 of 3)",
                     "- Result: TBD", "- Result: DEFERRED.", "- Result: untested", "- Result: not applicable, no UI",
                     "- Result: not verified", "- Result: not checked", "- Result: not done", "- Result: **PASS** | FAIL", "- Result: PASS | FAIL | NOT RUN (give the reason)", "- Result:",
                     "- Result:\n- Check: x", "- Result:\n\n## NOT RUN things"):
            with self.subTest(line=line):
                self.assertEqual(self.problems(line),
                                 [f":12: a result is PASS, FAIL or NOT RUN: {line.splitlines()[0]}"])

    def test_an_empty_result_at_the_end_is_named(self):
        self.assertEqual(pipeline._other_results("x\n- Result:\n\n"), ([(2, "- Result:")], 0))

    def test_a_verdict_in_the_item_below_is_counted(self):
        for mark in ("-", "  -", "*"):
            for verdict, said in (("FAIL", ": ## Summary does not disclose 1 Result: FAIL item(s)"),
                                  ("**NOT RUN**: no browser", ": ## Summary must disclose NOT RUN / unverified items"
                                                              " (1 NOT RUN, 0 Not verified)")):
                with self.subTest(mark=mark, verdict=verdict):
                    for line in (f"- Result:\n{mark} {verdict}", f"**Result:**\n\n{mark} {verdict}"):
                        self.assertEqual(self.problems(line), [said])
        self.assertEqual(self.problems("- Result: PASS\n- FAIL was wanted here"), [])
        self.assertEqual(self.problems("- Result:\n\n\n- Case 1\n- FAIL")[0][:4], ":12:")
        for line in ("- Result:\n- `FAIL`: no mail", "- Result:\n- failed", "- Result:  \n+ FAIL the mail is missing"):
            with self.subTest(line=line):
                self.assertEqual(self.problems(line), [": ## Summary does not disclose 1 Result: FAIL item(s)"])

    def test_the_item_after_a_result_is_no_second_verdict(self):
        for line in ("- Result: `PASS`\n- Fail-first run: red, then green", "- Result: `PASS`\n- Not run in Safari: out of scope",
                     "- Result: `PASS`\n- FAIL was wanted here", "- Result:\n  ```\n  PASS\n  ```\n- FAIL-first run: red",
                     "- Result:\n  - Failed logins are refused: PASS", "- Result:\n  - FAIL-closed path: PASS",
                     "- Result:\n\n\n  - FAIL: too far below", "<!--\n- Result:\n- FAIL\n-->\n- Result: PASS",
                     "<!--\n- **Result:** FAIL\n-->\n- Result: PASS"):
            with self.subTest(line=line):
                self.assertEqual(self.problems(line), [])

    def test_no_not_run_does_not_disclose_an_unknown(self):
        self.assertEqual(self.problems("- Result: UNKNOWN", "3 PASS, 0 FAIL, 0 NOT RUN."), [
            ": ## Summary must disclose NOT RUN / unverified items (0 NOT RUN, 0 Not verified, 1 UNKNOWN)"])
        self.assertEqual(self.problems("- Result: UNKNOWN\n- Result: NOT RUN", "0 FAIL, 1 NOT RUN."), [])
        for summary in ("3 PASS, 0 unverified.", "3 PASS. Nothing is left unverified."):
            for result in ("UNKNOWN", "NOT RUN"):
                with self.subTest(summary=summary, result=result):
                    self.assertIn("must disclose", self.problems(f"- Result: {result}", summary)[0])
        self.assertEqual(len(self.problems("- Result: NOT RUN", "3 PASS, 0 NOT RUN.")), 1)

    def test_an_unknown_result_is_disclosed_like_one_not_run(self):
        for line in ("- Result: UNKNOWN", "- **Result:** unknown (no log)"):
            with self.subTest(line=line):
                self.assertEqual(self.problems(line), [
                    ": ## Summary must disclose NOT RUN / unverified items (0 NOT RUN, 0 Not verified, 1 UNKNOWN)"])
                self.assertEqual(self.problems(line, "3 PASS, 0 FAIL, 0 NOT RUN, 1 unknown."), [])

    def test_a_verdict_or_other_text_is_left_alone(self):
        for line in ("- Result: PASS", "- Result: PASS; one step was skipped", "- **Result:** \u2705 passed", "- Result:\n  PASS", "- Result:\n- pass", "- Result: PASS | fail-first run was red", "**Result:**\n\n- **PASS**, 12 of 12",
                     "- Result:\n\n  ```\n  PASS\n  ```", "Result: partial output below", "Result: 3 rows, 1 skipped",
                     "- Result: the pending order is shown", "- Result: ~~BLOCKED~~ PASS", "```\nResult: BLOCKED\n```",
                     "<!--\n- Result: BLOCKED\n-->", "- Evidence: `Result: SKIPPED`", "- Results: skipped", "| Result: TODO | x |",
                     "- Result: unknown users are refused"):
            with self.subTest(line=line):
                self.assertEqual(self.problems(line), [])


class TestBriefOperate(unittest.TestCase):
    def problems(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "docs/features/x/autorun-brief.md"
            write(path, text)
            return [p.split("autorun-brief.md: ")[1] for p in pipeline.check_artifact(path)[0]]

    def test_every_way_of_writing_a_setting_is_accepted(self):
        for text in ("operate: skip", "operate:\n  skip", "Operate: Skip.", "operate: skip (no users yet)",
                     "operate: skip \u2014 no retro", "operate: `skip`\n\nNo retro this run.", "operate: **skip**",
                     "operate:\n  wait: 5 days\n  minimum-signal: a report", "operate:\n- wait: 5 days",
                     "operate:\n\n- **wait:** 5 days\n- **minimum-signal:** a report", "operate: wait 7 days",
                     "operate: `wait: 7 days`", "operate: minimum-signal: `uses.json` exists", "operate: wait: a week",
                     "operate:\n  wait:\n  minimum-signal: a report", "operate: minimum signal: one report",
                     "operate:\n  minimum-signal:\n    one report", "operate: skip\nNo users, so there is no minimum signal.",
                     "operate: skip, no wait", "operate: skip\n- **Release:** no wait:", "operate: minimum-signal:\n\n- one report",
                     "operate:\n  wait:\n\n    5 days", "operate: minimum-signal: <https://example.com/issues/5>",
                     "operate:\n  wait: <N days>\n  minimum-signal: a report", "- **operate:** skip",
                     "operate:\n  minimum-signal:\n    #2805 is merged", "operate: wait 5 days\n  minimum-signal: <what>",
                     "operate: wait: <N days> before a retro",
                     "- Ship: prepare\n- Operate: the retro, later", "---\noperate: skip\n---\n",
                     "---\noperate: Skip.\n---\n", "No such line."):
            with self.subTest(text=text):
                self.assertEqual(self.problems("# Brief\n\n" * (text[0] != "-" or text[1] != "-") + text + "\n"), [])

    def test_a_line_that_settles_nothing_is_refused(self):
        for text, got in (("operate: maybe", "maybe"), ("operate: skipping", "skipping"), ("operate: skip-ish", "skip-ish"),
                          ("operate:\n\nLater.\nOr not.", "Later."), ("operate: wait: <N days>", "wait: <N days>"),
                          ("operate:\n  wait: <N days>\n  minimum-signal: <what>", "wait: <N days>"),
                          ("operate: wait:", "wait:"), ("operate: wait: -", "wait: -"), ("  operate: maybe", "maybe"), ("operate: wait\nUntil then, no retro.", "wait"), ("operate: wait:\n- **stop-after:** ship", "wait:"),
                          ("operate:\n  wait:\n## Next", "wait:"), ("operate:\n- minimum signal:\n\n## More", "- minimum signal:"),
                          ("operate: wait: `<N days>`\n\nMore.", "wait: `<N days>`")):
            with self.subTest(text=text):
                self.assertEqual(self.problems(f"# Brief\n\n{text}\n"), [
                    "operate: must be 'skip', 'wait: <N days>', or 'minimum-signal: <what>'" f" (got {got!r})"])

    def test_a_quoted_or_commented_line_is_no_setting(self):
        for text in ("```\noperate: maybe\n```\n", "<!--\noperate: maybe\n-->\n", "`operate:` maybe\n"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [])


class TestBacklogWrites(unittest.TestCase):
    def run_backlog(self, before, *args):
        """(exit code, output, the file's bytes after) of one command."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "docs/backlog.md"
            path.parent.mkdir()
            path.write_bytes(before)
            code, out = cli_contract.capture(pipeline.main, ["backlog", args[0], tmp, *args[1:]])
            return code, out, path.read_bytes()

    def test_a_stray_line_blocks_no_other_seed(self):
        before = b"# Seeds\n\n- a note I typed\n- Dark mode (from: product)\n"
        code, out, after = self.run_backlog(before, "append", "--from", "product", "New idea")
        self.assertEqual((code, after), (0, before + b"- New idea (from: product)\n"), out)
        code, out, after = self.run_backlog(before, "claim", "--line", "4", "--by", "feature:dark")
        self.assertEqual((code, after), (0, before[:-1] + b" (claimed: feature:dark)\n"), out)
        code, out, after = self.run_backlog(before, "claim", "--line", "3", "--by", "feature:dark")
        self.assertEqual((code, after), (1, before), out)
        code, out, _after = self.run_backlog(before, "check")
        self.assertEqual(code, 1, out)

    def test_other_lines_keep_their_bytes(self):
        before = b"# Seeds\r\n\r\n- A (from: product)\r\n- B (from: product)"
        code, out, after = self.run_backlog(before, "append", "--from", "product", "C")
        self.assertEqual((code, after), (0, before + b"\r\n- C (from: product)\r\n"), out)
        code, out, after = self.run_backlog(before, "claim", "--line", "3", "--by", "feature:a")
        self.assertEqual((code, after), (0, before.replace(b"- A (from: product)",
                                                           b"- A (from: product) (claimed: feature:a)")), out)
        code, out, after = self.run_backlog(before, "claim", "--line", "4", "--by", "feature:b")
        self.assertEqual((code, after), (0, before + b" (claimed: feature:b)"), out)
        mixed = b"- A (from: product)\r\n- B (from: product)\n"
        code, out, after = self.run_backlog(mixed, "append", "--from", "product", "C")
        self.assertEqual((code, after), (0, mixed + b"- C (from: product)\n"), out)

    def test_a_commented_out_seed_is_not_proposed(self):
        before = b"- A (from: product)\n<!--\n- Old (from: product)\nany note\n- loose\n-->\n- B (from: product)\n"
        code, out, _after = self.run_backlog(before, "list")
        self.assertEqual((code, out), (0, "L1: A (from: product)\nL7: B (from: product)\n"))
        self.assertEqual(self.run_backlog(before, "check")[0], 0)
        self.assertEqual(self.run_backlog(before, "claim", "--line", "3", "--by", "product")[0], 1)

    def test_an_append_that_would_hide_a_seed_is_refused(self):
        before = b"- A (from: product)\n<!-- ideas\n- B (from: product)\n"
        code, out, after = self.run_backlog(before, "append", "--from", "product", "Support --> arrows")
        self.assertEqual((code, after), (1, before), out)
        self.assertIn("pipeline: docs/backlog.md has a comment that is never closed, and '-->' in"
                      " the seed would close it", out)
        code, out, after = self.run_backlog(before, "append", "--from", "product", "Support arrows")
        self.assertEqual((code, after), (0, before + b"- Support arrows (from: product)\n"), out)
        code, out, _after = self.run_backlog(before[:20], "append", "--from", "product", "Support --> arrows")
        self.assertEqual(code, 0, out)

    def test_a_byte_order_mark_hides_no_seed_and_stays_in_the_file(self):
        mark, seed = b"\xef\xbb\xbf", b"- A (from: product)\n"
        self.assertIn("A", self.run_backlog(mark + seed, "list")[1])
        for argv, want in ((("claim", "--line", "1", "--by", "feature:a"), b"- A (from: product) (claimed: feature:a)\n"),
                           (("append", "--from", "product", "--dedupe", "A"), seed),
                           (("append", "--from", "product", "B"), seed + b"- B (from: product)\n")):
            with self.subTest(argv=argv):
                code, out, after = self.run_backlog(mark + seed, *argv)
                self.assertEqual((code, after), (0, mark + want), out)

    def test_dedupe_brings_back_no_dropped_or_claimed_seed(self):
        for before in (b"<!--\n- A (from: product)\n-->\n", b"- A (from: product) (claimed: feature:a)\r\n",
                       b"- A (from: product)\n"):
            with self.subTest(before=before):
                code, out, after = self.run_backlog(before, "append", "--from", "product", "--dedupe", "A")
                self.assertEqual((code, after), (0, before), out)


class TestCommentedOutItems(unittest.TestCase):
    ITEMS = """- [x] **Export CSV**
  - Accept: AC-1 file downloads
  <!--
  - Blocked by: Export XLSX
  -->
<!-- dropped after review:
- [ ] **Export XLSX**
  - Accept: AC-2 file downloads
-->
"""

    def run_dir(self, root, items):
        run = Path(root) / "docs/fixes/y"
        write(run / "defect.md", "---\nstage: capture\nrun: maintenance:y\nre-entry: implement\n---\n"
              "## Breakdown\n" + items)
        return run

    def test_a_commented_out_item_is_not_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = self.run_dir(tmp, self.ITEMS)
            _code, out = cli_contract.capture(pipeline.main, ["next-item", str(run), "--json"])
            model = json.loads(out)
            self.assertEqual((model["done"], model["total"], model["complete"], model["ready"], model["open"]),
                             (1, 1, True, [], []))
            _code, out = cli_contract.capture(pipeline.main, ["orient", tmp, "--json"])
            self.assertEqual(json.loads(out)["runs"][0]["next_stage"], "verify")
            _code, out = cli_contract.capture(pipeline.main, ["criteria", str(run)])
            self.assertNotIn("AC-2", out)

    def test_rows_and_progress_agree_and_keep_line_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            for items, rows in ((self.ITEMS + "- [ ] **Later**\n", [1, 10]),
                                ("<!--\n- [ ] a\n--> \n- [ ] b\n", [4]),
                                # Not comments: never closed, quoted, or a note on a real item.
                                ("<!--\n- [ ] a\n", [2]),
                                ("Uses `<!--`.\n- [ ] a\n- [ ] b `-->`\n", [2, 3]),
                                ("```\n<!--\n```\n- [ ] a\n<!-- x -->\n", [4]),
                                ("- [x] a <!-- ask Sam\n- [ ] b\n\n<!-- note -->\n", [1, 2]),
                                ("- [x] a\n  <!-- ask Sam\n- [ ] b\ntext -->\n", [1, 3]),
                                ("- [x] a\n\t<!-- ask Sam\n - [ ] b\n\t-->\n", [1, 3]),
                                ("\u00a0<!--\n\u00a0- [ ] a\n-->\n", [2]),
                                ("<!-- ask Sam\n- [ ] a\n<!-- note -->\n", [2]),
                                ("<!-->\n- [ ] a\n<!-- note -->\n", [2]),
                                ("<!--->\n- [ ] a\n-->\n", [2]),
                                ("\\<!-- \n- [ ] a\n-->\n", [2]),
                                ("    <!--\n- [ ] a\n-->\n", [2]),
                                ("Dropped: <!--\n- [ ] a\n-->\n", [2]),
                                ("  <!--\n  - [ ] a\n\n    - [ ] b\n  -->\n- [ ] c\n", [6]),
                                ("- [ ] a <!-- note -->\n- [ ] b\n", [1, 2])):
                with self.subTest(items=items):
                    found = knowledge_plane.breakdown_rows(items.splitlines())
                    self.assertEqual([row["lineno"] for row in found], rows)
                    run = self.run_dir(tmp, items)
                    self.assertEqual(protocol.checkbox_progress(run / "defect.md")[1], len(rows))

    def test_a_commented_blocker_blocks_nothing(self):
        row = knowledge_plane.breakdown_rows(self.ITEMS.splitlines())[0]
        self.assertNotIn("Blocked by", row["block"])
        self.assertIn("Accept: AC-1", row["block"])

    def test_a_defect_with_only_commented_items_has_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = self.run_dir(tmp, "<!--\n- [ ] a\n  - Accept: x\n-->\n")
            shown = self.run_dir(tmp + "/b", "")
            messages = [[p.split("defect.md: ")[1] for p in pipeline.check_artifact(d / "defect.md")[0]]
                        for d in (run, shown)]
            self.assertEqual(*messages)


class TestTemplatePlaceholders(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    def slots(self, name, body):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            write(path, f"---\nstage: x\n---\n{body}\n")
            found = [p for p in pipeline.check_artifact(path)[0] if "placeholder" in p]
        return int(re.search(r": (\d+) unfilled", found[0])[1]) if found else 0

    def test_every_slot_of_every_template_is_reported_when_left_in(self):
        seen = 0
        for name, stage in pipeline._FILE_STAGE.items():
            template = self.ROOT / "skills" / stage / "TEMPLATE.md"
            if not template.is_file():
                continue
            text = pipeline._strip_code(pipeline._uncomment(template.read_text(encoding="utf-8")))
            for slot in re.findall(r"<[^<>]+>", text.split("\n---\n", 1)[1]):
                seen += 1
                with self.subTest(name=name, slot=slot):
                    self.assertEqual(self.slots(name, f"- {slot}"), 1)
        self.assertGreater(seen, 100)

    def test_a_rewrapped_slot_is_still_a_slot(self):
        self.assertEqual(self.slots(
            "prd.md", "<The problem from the user's\nperspective. Inherit and sharpen\nidea.md.>"), 1)

    def test_html_types_links_and_comparisons_are_not_slots(self):
        for body in ("one<br>two<br/>three<hr>", "press <kbd>Enter</kbd>",
                     "<details open><summary>More</summary>x</details>",
                     "a `x` List<User> and Map<String, List<User>>",
                     "see <https://example.com/a11y>, <ops@example.com>",
                     "rows < 10 and cost > 5",
                     "<!-- hint kept from the template: <capability> -->"):
            with self.subTest(body=body):
                self.assertEqual(self.slots("prd.md", body), 0)

    def test_a_slot_shows_past_quoted_markers_and_a_closed_tag(self):
        for body in ("a `<!--` b <TBD> c `-->` d", "a `<!--` b <TBD> <!-- c --> d",
                     "```\n<!--\n```\n<TBD>\n<!-- c -->", "# PRD: <title>\n<title>Hi</title>"):
            with self.subTest(body=body):
                self.assertGreater(self.slots("prd.md", body), 0)
        self.assertEqual(self.slots("prd.md", "<title>Hi</title>"), 0)

    def test_an_invented_slot_is_still_reported(self):
        for body in ("Owner: <name>", "docs/<slug>/x", "<summary>", "<TBD>"):
            with self.subTest(body=body):
                self.assertEqual(self.slots("prd.md", body), 1)

    def test_a_commented_frontmatter_line_is_not_a_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prd.md"
            write(path, "---\nstage: prd\n# ux-reason: <one-line rationale>\n---\nx\n")
            self.assertNotIn("placeholder", "".join(pipeline.check_artifact(path)[0]))
            write(path, "---\nstage: prd\nux-reason: <one-line rationale>\n---\nx\n")
            self.assertIn("placeholder", "".join(pipeline.check_artifact(path)[0]))

    def test_the_templates_are_found_in_an_npx_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "prd/TEMPLATE.md", "---\nstage: prd\n---\n<It's new.>\n")
            root = Path(tmp) / "idea-to-prod-runtime"
            self.assertEqual(pipeline._template_slots("prd", root), {"<It's new.>"})


class TestBoundaryAndBacklog(unittest.TestCase):
    def test_boundary_requires_committed_artifact_and_handles_prepared_ship(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git(root)
            rdir = root / "docs" / "features" / "f"
            write(rdir / "idea.md", "---\nstage: idea\nrun: feature:f\ndate: 2026-12-20\n---\n")
            code, out = cli_contract.capture(pipeline.main, ["boundary", str(rdir), "idea"])
            self.assertEqual(code, 1)
            self.assertIn("not tracked in git", out)
            subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(root), "commit", "-m", "idea"], check=True, capture_output=True)
            code, out = cli_contract.capture(pipeline.main, ["boundary", str(rdir), "idea"])
            self.assertEqual(code, 0, out)
            write(rdir / "release.md",
                  "---\nstage: ship\nrun: feature:f\ndate: 2026-12-20\noutcome: prepared\npending-merge: https://example.com/pr/1\n---\n"
                  "Door: two-way\n\nBlast radius: the page\n")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(root), "commit", "-m", "ship"], check=True, capture_output=True)
            code, out = cli_contract.capture(pipeline.main, ["boundary", str(rdir), "ship", "--json"])
            self.assertEqual(code, 0, out)
            self.assertEqual(json.loads(out)["status"], "prepared")

    def test_boundary_holds_back_an_artifact_that_its_own_check_refuses(self):
        head = "---\nstage: {}\nrun: feature:f\ndate: 2026-12-20\n{}---\n"
        verified = head.format("verify", "") + "## Summary\n\nAll criteria pass.\n\n## Criteria & evidence\n\n- Result: {}\n"
        lenses = "lenses-ran: " + ", ".join(pipeline._REVIEW_LENSES) + "\n"
        release = head.format("ship", "outcome: {}") + "## Pre-flight\n\n- [ ] Rollback plan\n\nDoor: two-way\nBlast radius: x\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            init_git(root)
            rdir = root / "docs" / "features" / "f"
            for stage, name, text, said in (
                    ("verify", "verification.md", verified.format("FAIL"), "## Summary does not disclose 1 Result: FAIL item(s)"),
                    ("ship", "release.md", release.format("released\n").replace("[ ]", "[x]"),
                     "released though verification.md records FAIL for: Criteria & evidence (nobody accepts a red verification: back to implement)"),
                    ("verify", "verification.md", verified.format("PASS"), None),
                    ("review", "review.md", head.format("review", lenses) + "### Critical: a leak\n\n- Decision: open\n\n## Verdict\n\nReady.\n",
                     "unresolved critical finding heading: ### Critical: a leak"),
                    ("ship", "release.md", release.format("released\n"),
                     "released with a pre-flight item not ticked (tick it, or write `accepted by <who>` or `n/a` in it): Rollback plan"),
                    ("ship", "release.md", release.format("prepared\npending-merge: x\n"), None),
                    ("ship", "release.md", release.format("prepared\n"), "outcome: prepared requires pending-merge:"),
                    ("ship", "release.md", release.format("prepared\npending-merge: x\n").replace("Door: two-way\n", ""),
                     "missing 'Door: one-way | two-way'"),
                    ("decompose", "breakdown.md", head.format("decompose", "") + "- [x] One\n1. [x] Two\n",
                     "7: a checkbox not read as a work item (write `- [x] …`): 1. [x] Two"),
                    # What a finished item list says was Decompose's to check.
                    ("implement", "breakdown.md", head.format("decompose", "") + "- [x] One\n1. [x] Two\n", None),
                    ("implement", "breakdown.md", head.format("decompose", "") + "- [x] One\n1. [ ] Two\n",
                     "7: an open checkbox not read as a work item (write `- [ ] …`): 1. [ ] Two")):
                with self.subTest(stage, said=said):
                    write(rdir / name, text)
                    subprocess.run(["git", "-C", tmp, "add", "."], check=True, capture_output=True)
                    subprocess.run(["git", "-C", tmp, "commit", "--allow-empty", "-m", "x"], check=True, capture_output=True)
                    model, problems = pipeline.boundary(str(rdir), stage)
                    sep = ":" if said and said.startswith("7") else ": "
                    self.assertEqual(problems, [f"pipeline: docs/features/f/{name}{sep}{said}"] if said else [])
                    self.assertEqual(model["ok"], not said)

    def test_boundary_names_every_problem_of_a_captured_defect(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp).resolve() / "docs" / "fixes" / "y"
            init_git(Path(tmp))
            write(run / "defect.md", "---\nstage: capture\nrun: maintenance:y\nre-entry: implement\n---\n# Y\n")
            subprocess.run(["git", "-C", tmp, "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", tmp, "commit", "-m", "x"], check=True, capture_output=True)
            self.assertEqual(pipeline.boundary(str(run), "capture")[1], [
                "pipeline: docs/fixes/y/defect.md: frontmatter missing date:",
                "pipeline: docs/fixes/y/defect.md: re-entry: implement requires at least one unfenced checkbox"])

    def test_backlog_append_dedupe_claim_and_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code, _ = cli_contract.capture(pipeline.main, [
                "backlog", "append", str(root), "--from", "session:2026-12-20", "Improve cache hit rate"])
            self.assertEqual(code, 0)
            code, _ = cli_contract.capture(pipeline.main, [
                "backlog", "append", str(root), "--from", "session:2026-12-20", "--dedupe", "Improve cache hit rate"])
            self.assertEqual(code, 0)
            code, out = cli_contract.capture(pipeline.main, ["backlog", "list", str(root), "--json"])
            self.assertEqual(code, 0)
            seeds = json.loads(out)["seeds"]
            self.assertEqual(len(seeds), 1)
            # Reject typed ID in seed text
            code, out = cli_contract.capture(pipeline.main, [
                "backlog", "append", str(root), "--from", "session:2026-12-20", "Fix PRD-0001"])
            self.assertEqual(code, 1)
            self.assertIn("typed IDs", out)
            # Claim the seed
            code, _ = cli_contract.capture(pipeline.main, [
                "backlog", "claim", str(root), "--line", str(seeds[0]["line"]), "--by", "feature:cache"])
            self.assertEqual(code, 0)
            code, out = cli_contract.capture(pipeline.main, ["backlog", "list", str(root), "--json"])
            self.assertEqual(json.loads(out)["seeds"], [])
            code, out = cli_contract.capture(pipeline.main, ["backlog", "check", str(root)])
            self.assertEqual(code, 0, out)


class TestCheckArtifactAndHelpers(unittest.TestCase):
    def test_verification_fail_closed_rollup(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "verification.md"
            write(p, (
                "---\nstage: verify\nrun: feature:x\ndate: 2026-12-20\n---\n\n"
                "## Summary\n\nAll green, 0 NOT RUN.\n\n"
                "## Criteria & evidence\n\nResult: NOT RUN\n"
            ))
            code, out = cli_contract.capture(pipeline.main, ["check-artifact", str(p)])
            self.assertEqual(code, 1)
            self.assertIn("0 NOT RUN", out)

    def test_prd_and_release_and_retro_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            prd = Path(tmp) / "prd.md"
            write(prd, "---\nstage: prd\nrun: feature:x\ndate: 2026-12-20\nux: not-applicable\n---\n\n[NEEDS CLARIFICATION: auth?]\n")
            code, out = cli_contract.capture(pipeline.main, ["check-artifact", str(prd)])
            self.assertEqual(code, 1)
            self.assertIn("ux-reason:", out)
            self.assertIn("NEEDS CLARIFICATION", out)

            rel = Path(tmp) / "release.md"
            write(rel, "---\nstage: ship\nrun: feature:x\ndate: 2026-12-20\noutcome: released\n---\n\nDoor: two-way\nBlast radius: local\n")
            code, out = cli_contract.capture(pipeline.main, ["check-artifact", str(rel)])
            self.assertEqual(code, 0, out)

            retro = Path(tmp) / "retro.md"
            write(retro, "---\nstage: operate\nrun: feature:x\ndate: 2026-12-20\nusers-observed: 0\nsignal-source: none yet\n---\n\nSignal strength: strong\n")
            code, out = cli_contract.capture(pipeline.main, ["check-artifact", str(retro)])
            self.assertEqual(code, 1)
            self.assertIn("unobserved", out)

    def test_next_item_criteria_assumptions_and_compact_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git(root)
            rdir = root / "docs" / "features" / "demo"
            write(rdir / "prd.md", (
                "---\nstage: prd\nrun: feature:demo\ndate: 2026-12-20\nid: PRD-0001\nux: required\nassumptions: [default A]\n---\n\n"
                "## Success criteria\n\n- Works fast\n"
            ))
            write(rdir / "breakdown.md", (
                "---\nstage: decompose\nrun: feature:demo\ndate: 2026-12-20\n---\n\n"
                "- [x] **First** — setup\n  - Accept: exits 0\n"
                "- [ ] **Second** — build (Blocked by: First)\n  - Accept: prints ok\n"
                "- [ ] **Third** — ship (Blocked by: Second)\n  - Accept: deployed\n"
            ))
            write(rdir / "retro.md", "---\nstage: operate\nrun: feature:demo\ndate: 2026-12-20\nusers-observed: 0\nsignal-source: day-0\n---\n")
            write(root / "docs" / "note.md", "See [breakdown](features/demo/breakdown.md).\n")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(root), "commit", "-m", "init"], check=True, capture_output=True)

            code, out = cli_contract.capture(pipeline.main, ["next-item", str(rdir), "--json"])
            self.assertEqual(code, 0)
            ni = json.loads(out)
            self.assertEqual([i["label"] for i in ni["ready"]], ["Second"])

            code, out = cli_contract.capture(pipeline.main, ["criteria", str(rdir), "--json"])
            self.assertEqual(code, 0)
            crit = json.loads(out)
            self.assertTrue(crit["ux_required"])
            self.assertEqual(len(crit["accept_criteria"]), 3)

            code, out = cli_contract.capture(pipeline.main, ["assumptions", str(rdir), "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(len(json.loads(out)["assumptions"]), 1)

            code, out = cli_contract.capture(pipeline.main, ["compact-plan", str(rdir), "--json"])
            self.assertEqual(code, 0, out)
            plan = json.loads(out)
            self.assertIn("prd.md", plan["keep"])
            self.assertIn("breakdown.md", plan["remove"])
            self.assertEqual(len(plan["inbound_links"]), 1)

    _RETRO = ("---\nstage: operate\nrun: feature:demo\ndate: 2026-12-20\n"
              "users-observed: {}\nsignal-source: day-0\n---\n")

    def test_compact_plan_refuses_to_delete_what_git_cannot_restore(self):
        root = self._repo_with_a_merged_run()
        rdir = root / "docs/features/demo"
        write(rdir / "retro.md", self._RETRO.format(0))
        write(rdir / "review.md", "a\n")
        self._commit(root)
        self.assertEqual(pipeline.compact_plan(rdir)[0]["remove"], ["retro.md", "review.md"])
        write(rdir / "review.md", "edited\n")
        write(rdir / "verification.md", "new\n")
        self.assertEqual(pipeline.compact_plan(rdir), (None, [
            "pipeline: docs/features/demo/review.md has uncommitted changes"
            " (M docs/features/demo/review.md)",
            "pipeline: docs/features/demo/verification.md is not tracked in git"
            " (commit at the stage boundary)"]))

    def test_compact_plan_lists_every_file_and_every_inline_link_to_one(self):
        root = self._repo_with_a_merged_run()
        rdir = root / "docs/features/demo"
        write(rdir / "retro.md", self._RETRO.format(0))
        write(rdir / "prd.md", "---\nstage: prd\nrun: feature:demo\nid: PRD-0001\n---\n")
        write(rdir / "shots/a b.png", "x")
        write(rdir / "shots/prd.md", "x")
        links = ["../features/demo/retro.md", '../features/demo/retro.md "T"', "/docs/notes/../features/demo/retro.md#x",
                 "../features/demo/shots/a%20b.png", "../features/demo/shots", "../features/demo/shots/prd.md"]
        others = ["../features/demo/prd.md", "../features/demo/", "../features/demo/gone.md", "../features/demo-2/retro.md",
                  "../features/demo/sho",
                  "../../../retro.md"]
        write(root / "docs/notes/n.md", "\n".join(f"[x]({link})" for link in links + others))
        write(root / "docs/features/other/prd.md", "[a](../demo/retro.md)\n")
        self._commit(root)
        plan = pipeline.compact_plan(rdir)[0]
        self.assertEqual(plan["keep"], ["prd.md", "summary.md"])
        self.assertEqual(plan["remove"], ["retro.md", "shots/a b.png", "shots/prd.md"])
        note = "docs/notes/n.md"
        self.assertEqual([(link["from"], link["file"]) for link in plan["inbound_links"]], [
            ("docs/features/other/prd.md", "retro.md"), *[(note, "retro.md")] * 3,
            (note, "shots/a b.png"), (note, "shots"), (note, "shots/prd.md")])

    def test_compact_plan_names_a_link_from_a_file_the_run_keeps(self):
        root = self._repo_with_a_merged_run()
        rdir = root / "docs/features/demo"
        link = "[r](review.md) and [p](prd.md)\n"
        write(rdir / "prd.md", f"---\nstage: prd\nrun: feature:demo\nid: PRD-0001\n---\n{link}")
        write(rdir / "retro.md", self._RETRO.format(0) + link)
        write(rdir / "review.md", link)
        self._commit(root)
        self.assertEqual(pipeline.compact_plan(rdir)[0]["inbound_links"], [
            {"from": "docs/features/demo/prd.md", "target": "review.md", "file": "review.md"}])

    def test_compact_plan_leaves_a_file_git_ignores(self):
        root = self._repo_with_a_merged_run()
        rdir = root / "docs/features/demo"
        write(root / ".gitignore", "*.tmp\nkept.log\n")
        write(rdir / "retro.md", self._RETRO.format(0))
        write(rdir / "kept.log", "tracked although a rule matches it\n")
        self._git(root, "add", "-f", "docs/features/demo/kept.log")
        self._commit(root)
        write(rdir / "shots/a.png", "x")
        self._commit(root)
        for name in ("a.tmp", "shots/é b.tmp"):
            write(rdir / name, "x")
        plan, problems = pipeline.compact_plan(rdir)
        self.assertEqual(problems, [])
        self.assertEqual((plan["remove"], plan["ignored"]), (["kept.log", "retro.md", "shots/a.png"], ["a.tmp", "shots/é b.tmp"]))
        code, out = cli_contract.capture(pipeline.main, ["compact-plan", str(rdir)])
        self.assertEqual(code, 0)
        self.assertIn("  left, git ignores it: a.tmp, shots/é b.tmp\n", out)
        for name in ("a.tmp", "shots/é b.tmp"):
            (rdir / name).unlink()
        self.assertNotIn("left", cli_contract.capture(pipeline.main, ["compact-plan", str(rdir)])[1])

    def test_compact_plan_names_an_ignored_folder_once(self):
        root = self._repo_with_a_merged_run()
        rdir = root / "docs/features/demo"
        write(root / ".gitignore", "vendored/\n*.tmp\n")
        write(rdir / "retro.md", self._RETRO.format(0))
        self._commit(root)
        write(rdir / "vendored/a/x.md", "x")
        write(rdir / "vendored/y.md", "x")
        write(rdir / "only/b.tmp", "x")
        write(rdir / "only/deep/c.tmp", "x")
        init_git(rdir / "vendored/a")
        plan, problems = pipeline.compact_plan(rdir)
        self.assertEqual(problems, [])
        self.assertEqual((plan["remove"], plan["ignored"]), (["retro.md"], ["only/", "vendored/"]))
        write(rdir / "mixed/a.tmp", "x")
        write(rdir / "mixed/new.md", "x")
        self.assertEqual(pipeline.compact_plan(rdir), (None, [
            "pipeline: docs/features/demo/mixed/new.md is not tracked in git (commit at the stage boundary)"]))

    def test_compact_plan_refuses_an_unfinished_run(self):
        root = self._repo_with_a_merged_run()
        rdir = root / "docs/features/demo"
        write(rdir / "retro.md", self._RETRO.format("<n>"))
        self._commit(root)
        self.assertEqual(pipeline.compact_plan(rdir), (None, [
            "pipeline: docs/features/demo is not complete (next stage: operate)"
            " — finish it before compacting"]))

    def test_criteria_reports_an_unreadable_artifact(self):
        for name in ("prd.md", "breakdown.md"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                rdir = Path(tmp) / "docs/features/x"
                rdir.mkdir(parents=True)
                (rdir / name).write_bytes(b"\xff")
                model, problems = pipeline.criteria(rdir)
                self.assertIsNone(model)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(name, problems[0])

    def _ready(self, *rows):
        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "docs/features/x"
            write(rdir / "breakdown.md", "---\nstage: decompose\nrun: feature:x\n"
                  "date: 2026-12-01\n---\n\n## Items\n\n" + "\n".join(rows) + "\n")
            return [i["label"] for i in pipeline.next_item(rdir)[0]["ready"]]

    def test_next_item_never_unblocks_on_a_similar_name(self):
        for done, undone in (("Item 1", "Item 10"), ("API", "API routes")):
            with self.subTest(undone=undone):
                self.assertEqual(self._ready(
                    f"- [x] **{done}** — a", f"- [ ] **{undone}** — b",
                    f"- [ ] **Last** — c\n  - Blocked by: {undone}"), [undone])

    def test_next_item_unblocks_on_the_named_item(self):
        for label, blocker in (("Parse, then load", "Parse, then load"),
                               ("Add `cache` layer", "Add `cache` layer (merged)"),
                               ("Item 1: schema", "Item 1")):
            with self.subTest(blocker=blocker):
                self.assertEqual(self._ready(
                    f"- [x] **{label}** — a", f"- [ ] **Last** — c\n  - Blocked by: {blocker}"),
                    ["Last"])

    def _artifact_problems(self, name, stage, body, extra=""):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "docs/features/x" / name
            write(path, f"---\nstage: {stage}\nrun: feature:x\ndate: 2026-12-01\n{extra}---\n\n# T\n\n{body}")
            return [p.split(f"{name}: ", 1)[1] for p in pipeline.check_artifact(path)[0]]

    def test_verification_summary_cannot_deny_a_failure(self):
        body = "## Summary\n\n{}\n\n## Criteria & evidence\n\n- Result: {}\n"
        for summary in ("5 PASS, 0 FAIL.", "All pass, no failures.", "Passed without any failure."):
            with self.subTest(summary=summary):
                self.assertEqual(
                    self._artifact_problems("verification.md", "verify", body.format(summary, "FAIL")),
                    ["## Summary does not disclose 1 Result: FAIL item(s)"])
        for summary, result in (("4 PASS, 1 FAIL.", "FAIL"), ("4 PASS, 10 FAIL.", "FAIL"),
                                ("AC-2 failed; no failures elsewhere.", "FAIL"),
                                ("5 PASS, 0 FAIL.", "PASS"), ("1 PASS, 10 NOT RUN.", "NOT RUN")):
            with self.subTest(summary=summary):
                self.assertEqual(self._artifact_problems(
                    "verification.md", "verify", body.format(summary, result)), [])

    def test_review_critical_needs_a_recorded_fix(self):
        lenses = f"lenses-ran: {', '.join(pipeline._REVIEW_LENSES)}\n"
        body = "## Findings\n\n{}\n\n## Verdict\n\nReady.\n"
        for finding in ("### Critical: X (not fixed)", "### Critical: X must be fixed before ship",
                        "### Critical: fixed-width column overflows",
                        "### Critical: X\n\n- Decision: deferred — not fixed yet",
                        "### Critical: X\n\n### Minor: Y\n\n- Decision: fixed"):
            with self.subTest(finding=finding):
                self.assertEqual(
                    self._artifact_problems("review.md", "review", body.format(finding), lenses),
                    [f"unresolved critical finding heading: {finding.splitlines()[0]}"])
        for finding in ("### Critical: X (fixed)", "### Critical (FIXED in `9670deb`): X",
                        "### Critical: X — resolved in abc123",
                        "### Critical: X\n\n- Scenario: y\n- **Decision:** fixed in abc123"):
            with self.subTest(finding=finding):
                self.assertEqual(self._artifact_problems(
                    "review.md", "review", body.format(finding), lenses), [])

    def test_in_flight_reports_status_honestly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git(root)
            write(root / "README.md", "hi\n")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(root), "commit", "-m", "init"], check=True, capture_output=True)
            res = pipeline.in_flight(root, gh=lambda args: (_ for _ in ()).throw(OSError("no gh")))
            self.assertEqual(res["status"], "check-incomplete")
            self.assertTrue(res["prs_status"].startswith("unavailable:"))

    def _repo_with_a_merged_run(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve() / "repo"
        root.mkdir()
        init_git(root)
        write(root / "docs/features/merged/idea.md", "one\n")
        self._commit(root)
        return root

    def _git(self, root, *args):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    def _commit(self, root):
        self._git(root, "add", ".")
        self._git(root, "commit", "-m", "change")

    def _in_flight(self, root, **kwargs):
        return pipeline.in_flight(
            root, gh=lambda args: subprocess.CompletedProcess(args, 0, "[]", ""), **kwargs)

    def test_in_flight_sees_unmerged_runs_in_worktrees_only(self):
        root = self._repo_with_a_merged_run()
        wt = root.parent / "wt"
        self._git(root, "worktree", "add", "--detach", str(wt))
        res = self._in_flight(root)
        self.assertEqual((res["status"], res["worktrees"]), ("nothing-matched", []))
        write(wt / "docs/features/committed/idea.md", "x\n")
        self._commit(wt)
        write(wt / "docs/fixes/caf\u00e9 bug/defect.md", "x\n")
        res = self._in_flight(root)
        self.assertEqual(res["status"], "matches-found")
        self.assertEqual(res["worktrees"], [{
            "path": str(wt), "branch": None,
            "runs": ["docs/features/committed", "docs/fixes/caf\u00e9 bug"]}])

    def test_in_flight_sees_the_runs_of_a_package_in_other_worktrees(self):
        root = self._repo_with_a_merged_run()
        app = root / "packages/app"
        (app / "docs/features/old").mkdir(parents=True)
        (app / "docs/features/old/idea.md").write_text("x", encoding="utf-8")
        self._git(root, "add", ".")
        self._git(root, "commit", "-m", "app")
        for name in ("one", "two", "three"):
            self._git(root, "worktree", "add", "-b", name, str(root.parent / name))
        for tree, run in (("one", "packages/app/docs/features/search"), ("one", "packages/app/docs/fixes/slow"),
                          ("two", "packages/app/docs/features/pay"), ("three", "docs/features/top"), ("three", "packages/web/docs/features/web")):
            (root.parent / tree / run).mkdir(parents=True)
            (root.parent / tree / run / "idea.md").write_text("x", encoding="utf-8")
        self._git(root.parent / "two", "add", ".")
        self._git(root.parent / "two", "commit", "-m", "pay")
        # What this checkout itself holds is not in another worktree.
        (app / "docs/features/mine").mkdir()
        (app / "docs/features/mine/idea.md").write_text("x", encoding="utf-8")
        def runs(at):
            return {Path(w["path"]).name: w["runs"] for w in self._in_flight(at)["worktrees"]}
        self.assertEqual(runs(app), {"one": ["docs/features/search", "docs/fixes/slow"], "two": ["docs/features/pay"]})
        self.assertEqual(runs(root), {"three": ["docs/features/top"]})
        # A worktree from before the package has none of its runs.
        self._git(root.parent / "one", "clean", "-fdq")
        self._git(root.parent / "one", "checkout", "-q", "--detach", "HEAD~1")
        self.assertEqual(self._in_flight(app)["worktrees_status"], "ok")
        self.assertEqual(runs(app), {"two": ["docs/features/pay"]})

    def test_in_flight_finds_a_run_like_one_that_only_the_base_has(self):
        root = self._repo_with_a_merged_run()
        self._git(root, "checkout", "-q", "-b", "feat")
        write(root / "docs/features/new/idea.md", "the same first lines\n" * 9 + "new\n")
        self._commit(root)
        self._git(root, "checkout", "-q", "main")
        write(root / "docs/features/other/idea.md", "the same first lines\n" * 9 + "other\n")
        self._commit(root)
        shallow = root.parent / "shallow"
        git_repo.clone(root.as_uri(), shallow, "--depth", "1", "--no-single-branch")
        for renames in ("true", "copies", "false"):
            self._git(shallow, "config", "diff.renames", renames)
            with self.subTest(renames=renames):
                self.assertEqual(self._in_flight(shallow)["branches"], [
                    {"branch": "origin/feat", "paths": ["docs/features/new/idea.md"]}])

    def test_in_flight_names_a_run_from_its_project_where_the_folder_is_a_link(self):
        root = self._repo_with_a_merged_run()
        write(root / "packages/app/docs/backlog.md", "x\n")
        self._commit(root)
        moved = root.parent / "moved"
        self._git(root, "worktree", "add", "-b", "moved", str(moved))
        (moved / "apps").mkdir()
        (moved / "packages/app").rename(moved / "apps/app")
        (moved / "packages/app").symlink_to("../apps/app")
        write(moved / "apps/app/docs/features/search/idea.md", "x\n")
        self.assertEqual([w["runs"] for w in self._in_flight(root / "packages/app")["worktrees"]], [["docs/features/search"]])

    def test_in_flight_ignores_a_deleted_worktree(self):
        root = self._repo_with_a_merged_run()
        wt = root.parent / "wt"
        self._git(root, "worktree", "add", "--detach", str(wt))
        wt.rename(root.parent / "gone")
        res = self._in_flight(root)
        self.assertEqual((res["status"], res["worktrees_status"]), ("nothing-matched", "ok"))

    def test_in_flight_finds_a_branch_run_without_a_merge_base(self):
        root = self._repo_with_a_merged_run()
        self._git(root, "checkout", "-b", "feat")
        write(root / "docs/features/pay/idea.md", "x\n")
        self._commit(root)
        self._git(root, "checkout", "main")
        write(root / "docs/features/merged/idea.md", "two\n")
        self._commit(root)
        shallow = git_repo.clone(root.as_uri(), root.parent / "shallow",
                                 "--depth", "1", "--no-single-branch")
        res = self._in_flight(shallow)
        self.assertEqual(res["branches_status"], "ok")
        self.assertEqual([b["branch"] for b in res["branches"]], ["origin/feat"])
        self.assertIn("docs/features/pay/idea.md", res["branches"][0]["paths"])

    def test_in_flight_reports_a_check_that_could_not_run(self):
        root = self._repo_with_a_merged_run()
        self._git(root, "worktree", "add", "--detach", str(root.parent / "wt"))
        self._git(root, "commit", "--allow-empty", "-m", "ahead")
        real = pipeline.cli.runner("git")

        def failing(verb):
            def git(args):
                if verb in args:
                    raise subprocess.CalledProcessError(1, "git", stderr="boom")
                return real(args)
            return git

        for verb, key, reason in (("diff", "branches_status", "unavailable: main: boom"),
                                  ("status", "worktrees_status",
                                   f"unavailable: {root.parent / 'wt'}: boom"),
                                  ("list", "worktrees_status", "unavailable: boom")):
            with self.subTest(verb=verb):
                res = self._in_flight(root, base="HEAD~1", git=failing(verb))
                self.assertEqual((res["status"], res[key]), ("check-incomplete", reason))

    def test_in_flight_reads_every_page_of_open_prs(self):
        root = self._repo_with_a_merged_run()
        pulls = [{"number": n, "title": f"t{n}", "head": {"ref": f"b{n}"},
                  "html_url": f"https://x/{n}", "body": "unused"} for n in range(101)]
        paths = []

        def gh(args):
            paths.append(args)
            page = len(paths)
            return subprocess.CompletedProcess(
                args, 0, json.dumps(pulls[(page - 1) * 100:page * 100]), "")

        res = pipeline.in_flight(root, gh=gh)
        self.assertEqual(paths, [
            ["api", f"repos/{{owner}}/{{repo}}/pulls?state=open&per_page=100&page={n}"]
            for n in (1, 2)])
        self.assertEqual((res["status"], res["prs_status"], len(res["prs"])),
                         ("matches-found", "ok", 101))
        self.assertEqual(res["prs"][100], {"number": 100, "title": "t100",
                                           "headRefName": "b100", "url": "https://x/100"})

    def test_in_flight_unreadable_pr_list_is_not_a_clean_result(self):
        root = self._repo_with_a_merged_run()
        for out in ('{"message": "Not Found"}', "", "not json"):
            with self.subTest(out=out):
                res = pipeline.in_flight(
                    root, gh=lambda args: subprocess.CompletedProcess(args, 0, out, ""))
                self.assertEqual(res["status"], "check-incomplete")
                self.assertTrue(res["prs_status"].startswith("unavailable: "))

    def test_usage_and_bad_args(self):
        code, out = cli_contract.capture(pipeline.main, [])
        self.assertEqual(code, 2)
        self.assertIn("pipeline: usage:", out)


if __name__ == "__main__":
    unittest.main()
