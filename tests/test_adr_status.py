"""adr_status.py (issue #684): the review skill's ADR compliance pass
reads which of a repo's ADRs are live from this tool, never from its own
reading of status lines (ADR-0062). Status and standing come from
knowledge_plane's ADR record (issue #747), whose own tests pin the
standing of every status head.

Pinned against tempfile fixture trees, as board.py is.
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import adr_status  # noqa: E402
import cli_contract  # noqa: E402
import git_repo  # noqa: E402
import locked  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# A latin-1 accent: valid text, invalid UTF-8 — a consumer repo's ADR
# written by an editor that never asked (issue #855).
UNDECODABLE = "# Caf\xe9\n\n- Status: accepted\n".encode("latin-1")


def decode_error(data):
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as err:
        return str(err)
    raise AssertionError("fixture decodes as UTF-8")


def adr(root, name, title, status_line):
    write(Path(root) / "docs" / "adr" / name,
          f"# {title}\n\n{status_line}\n- Date: 2026-01-01\n\n## Decision\n")


class TestGather(unittest.TestCase):
    def test_missing_root_is_the_one_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            model, problems = adr_status.gather(Path(tmp) / "nope")
            self.assertIsNone(model)
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith("adr-status: "))

    def test_no_adr_directory_is_an_empty_list_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(adr_status.gather(tmp), ({"adrs": []}, []))

    def test_entries_carry_id_file_title_status_standing(self):
        with tempfile.TemporaryDirectory() as tmp:
            adr(tmp, "0002-new.md", "New way", "- Status: accepted")
            adr(tmp, "0001-old.md", "Old way",
                "- Status: superseded by ADR-0002")
            write(Path(tmp) / "docs/adr/README.md", "# Index\n")
            write(Path(tmp) / "docs/adr/TEMPLATE.md",
                  "# Title\n\n- Status: accepted\n")
            model, problems = adr_status.gather(tmp)
        self.assertEqual(problems, [])
        self.assertEqual(model["adrs"], [
            {"id": "ADR-0001", "file": "docs/adr/0001-old.md",
             "title": "Old way", "status": "superseded by ADR-0002",
             "standing": "retired", "superseded_by": "ADR-0002"},
            {"id": "ADR-0002", "file": "docs/adr/0002-new.md",
             "title": "New way", "status": "accepted",
             "standing": "active", "superseded_by": None},
        ])

    def test_an_undecodable_adr_is_a_problem_string_not_a_traceback(self):
        # Issue #855: adr_status promises problem strings, and runs
        # against arbitrary target repos.
        with tempfile.TemporaryDirectory() as tmp:
            adr(tmp, "0002-new.md", "New way", "- Status: accepted")
            path = Path(tmp) / "docs/adr/0001-cafe.md"
            path.write_bytes(UNDECODABLE)
            model, problems = adr_status.gather(tmp)
        self.assertIsNone(model)
        self.assertEqual(problems, [
            "adr-status: cannot read docs/adr/0001-cafe.md: "
            + decode_error(UNDECODABLE)])

    def test_frontmatter_status_is_read_when_no_status_line(self):
        """Repos outside this grammar keep status in frontmatter; the raw
        text still reaches the reviewer, flagged unrecognized."""
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/adr/ADR-007-auth.md",
                  "---\nstatus: active\n---\n# Auth middleware\n")
            model, _ = adr_status.gather(tmp)
        [entry] = model["adrs"]
        self.assertEqual(entry["id"], "ADR-0007")
        self.assertEqual(entry["status"], "active")
        self.assertEqual(entry["standing"], "unrecognized")
        self.assertEqual(entry["title"], "Auth middleware")

    def test_no_status_anywhere_is_unrecognized_with_null_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/adr/0003-bare.md", "# Bare\n")
            model, _ = adr_status.gather(tmp)
        [entry] = model["adrs"]
        self.assertIsNone(entry["status"])
        self.assertEqual(entry["standing"], "unrecognized")


class TestMain(unittest.TestCase):
    def test_prints_the_model_as_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            adr(tmp, "0001-a.md", "A", "- Status: provisional")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = adr_status.main([tmp])
        self.assertEqual(code, 0)
        [entry] = json.loads(out.getvalue())["adrs"]
        self.assertEqual(entry["standing"], "provisional")

    def test_help_flag_prints_usage_and_exits_zero(self):
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = adr_status.main([flag])
                self.assertEqual(code, 0)
                self.assertEqual(out.getvalue().strip(), adr_status.USAGE)

    def test_missing_root_exits_nonzero_with_the_problem(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = adr_status.main(["/nonexistent/adr-status-root"])
        self.assertEqual(code, 1)
        self.assertIn("adr-status: 1 problem(s)", out.getvalue())


class TestLockedFolder(unittest.TestCase):
    """No list, no index check and no number from ADRs nobody can see: an
    empty answer would read as a repo with no decisions."""

    def test_a_locked_folder_is_a_problem_for_every_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "docs" / "adr"
            folder.mkdir(parents=True)
            (folder / "0007-x.md").write_text("# X\n\n- Status: accepted\n", encoding="utf-8")
            for rel in ("docs/adr", "docs"):
                for silent in (False, True):
                    for argv in ([], ["--next-number"], ["--check-index"]):
                        with self.subTest(rel, silent=silent, argv=argv):
                            with locked.folder(Path(tmp) / rel, silent):
                                code, out = cli_contract.capture(adr_status.main, [*argv, tmp])
                            self.assertEqual((code, out), (1, (
                                f"adr-status: cannot read docs/adr: [Errno 13] Permission denied: '{folder}'\n"
                                "adr-status: 1 problem(s)\n")))

    def test_a_repo_with_no_adr_folder_still_starts_at_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(adr_status.next_number(tmp), ("0001", []))
            (Path(tmp) / "docs").write_text("a file\n", encoding="utf-8")
            self.assertEqual(adr_status.next_number(tmp), ("0001", []))


class TestThisRepo(unittest.TestCase):
    """The repo's own ADR tree reads with no unrecognized status — gates
    detector D already rejects one, so the two grammars cannot part."""

    def test_every_adr_here_has_a_recognized_standing(self):
        model, problems = adr_status.gather(ROOT)
        self.assertEqual(problems, [])
        self.assertTrue(model["adrs"])
        self.assertEqual(
            [e["id"] for e in model["adrs"]
             if e["standing"] == "unrecognized"], [])


class TestNewFlags(unittest.TestCase):
    def test_next_number_empty_and_populated(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = adr_status.main(["--next-number", tmp])
            self.assertEqual((code, out.getvalue().strip()), (0, "0001"))
            adr(tmp, "0007-seven.md", "Seven", "- Status: accepted")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = adr_status.main(["--next-number", tmp])
            self.assertEqual((code, out.getvalue().strip()), (0, "0008"))

    def test_check_index_reads_a_file_named_in_prose_as_no_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            adr(Path(tmp), "0002-real.md", "Real", "- Status: accepted")
            readme = Path(tmp) / "docs" / "adr" / "README.md"
            for entry in ("| [0002](0002-real.md) |", "- 0002-real.md",
                          "1. [Real](./0002-real.md)", "0002-real.md: Real"):
                with self.subTest(entry=entry):
                    write(readme, f"Files are named like `0001-slug.md`.\n\n{entry}\n")
                    self.assertEqual(adr_status.check_index(tmp), [])
                    write(readme, f"{entry}\n{entry.replace('real', 'gone')}\n")
                    self.assertEqual(adr_status.check_index(tmp), [
                        "adr-status: docs/adr/README.md lists missing file 0002-gone.md"])

    def test_check_index_detects_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            adr(tmp, "0001-a.md", "A", "- Status: accepted")
            write(Path(tmp) / "docs/adr/README.md",
                  "| [0001](0001-a.md) |\n| [0002](0002-gone.md) |\n")
            adr(tmp, "0003-unlisted.md", "C", "- Status: accepted")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = adr_status.main(["--check-index", tmp])
            self.assertEqual(code, 1)
            text = out.getvalue()
            self.assertIn("0003-unlisted.md is not listed", text)
            self.assertIn("missing file 0002-gone.md", text)


class TestSupersededButNotMarked(unittest.TestCase):
    """The protocol: a new ADR supersedes the old one, "and the old one's
    status line says so". Without that the old one still reads as live."""

    def index(self, said, old="accepted", new="accepted", head=None, **more):
        """check_index over ADRs 1 to 3, OLD, and ADR-0009, which opens with
        SAID; MORE maps a file's stem (`f_` first) to its status."""
        with tempfile.TemporaryDirectory() as tmp:
            files = {f"000{n}-x.md": f"# X\n\n- Status: {old}\n" for n in (1, 2, 3)}
            files["0009-new.md"] = f"{head or f'# New{chr(10)}{chr(10)}- Status: {new}{chr(10)}'}\n{said}\n"
            for stem, status in more.items():
                files[f"{stem[2:].replace('_', '-')}.md"] = f"# X\n\n- Status: {status}\n"
            for name, text in files.items():
                write(Path(tmp) / "docs/adr" / name, text)
            write(Path(tmp) / "docs/adr/README.md", "".join(f"- {name}\n" for name in files))
            return adr_status.check_index(tmp)

    def problem(self, name, old="accepted", by="0009"):
        return (f"adr-status: docs/adr/{name}.md has status {old!r}, but ADR-{by} supersedes it:"
                f" make that `superseded by ADR-{by}`")

    def test_each_adr_a_later_one_supersedes_is_named(self):
        for said in ("Supersedes ADR-0001, ADR-0002,\nand ADR-0003. Amends ADR-0004 (a clause).",
                     "Supersedes [ADR-0001](0001-x.md), [ADR-0002](./0002-x.md) & [adr-0003](0003-x.md#top)",
                     "This ADR supersedes ADR-1 and ADR-2 and ADR-3.",
                     "This decision supersedes ADR-1, ADR-2, ADR-3",
                     "It supersedes ADR-1, ADR-2, ADR-3",
                     "- Supersedes: ADR-0001, ADR-0002, ADR-0003\n- Deciders: us",
                     "**Supersedes:** ADR-0001, ADR-0002, ADR-0003\n**Deciders:** us",
                     "Supersedes: ADR-0001, ADR-0002, ADR-0003\nDeciders: us",
                     "Supersedes: ADR-0001, ADR-0002, ADR-0003\n| a | b |",
                     "Supersedes ADR-0001, ADR-0002, ADR-0003\n## Context\n\nX.",
                     "- Supersedes ADR-0001, ADR-0002, ADR-0003.\n\nSupersedes ADR-0001."):
            with self.subTest(said):
                self.assertEqual(self.index(said), [self.problem(f"000{n}-x") for n in (1, 2, 3)])
        fields = "Status: accepted\nSupersedes: ADR-0001\nDeciders: us"
        bullets = "- Status: accepted\n- Supersedes: ADR-0001"
        for head in (f"---\n{fields.lower()}\n---\n\n# New\n", f"---\ndecision-makers: a\n{fields.lower()}\n---\n# New\n",
                     "---\nstatus: accepted\nsupersedes: ADR-0001\n---\n\n# New\n",
                     "---\nstatus: accepted\nsupersedes: ADR-0001\ndate: 2026-01-01\n---\n# New\n",
                     f"# New\n\nDecided-by: a\n{fields}\n", f"# New\n{bullets}\n", f"New\n===\n{bullets}\n",
                     "# New\n\n**Decision makers:** a\n**Status:** accepted\n**Supersedes:** ADR-0001\n",
                     *(f"# New\n\n{above}\n{bullets}\n" for above in ("[< Index](README.md)", "> quote", "<!-- x -->")),
                     f"\ufeff# New\n{bullets}\n", f"# New\n\n- Deciders:\n  - a\n{bullets}\n"):
            with self.subTest(head):
                self.assertEqual(self.index("", head=head), [self.problem("0001-x")])

    def test_what_does_not_say_that_all_of_it_is_superseded_is_left_alone(self):
        for said in ("Supersedes ADR-0001 in part: the clause.", "Supersedes in part ADR-0001.",
                     "Supersedes ADR-0001 (its caching clause).", "Supersedes ADR-0001's choice of metric.",
                     "Supersedes ADR-0001: only the first rule.", "Supersedes nothing. ADR-0001 stands.",
                     "Supersedes ADR-0001, but only for builds.", "Amends ADR-0001.",
                     "Supersedes ADR-0001; the rest of it stands.", "Supersedes ADR-0001. Only its cache changes.",
                     "Supersedes ADR-0001. Amends ADR-0002. The rest of ADR-0001 stands.",
                     "Supersedes ADR-0001.\nNote: its storage rule stands.", "Supersedes ADR-0001\n- only the cache",
                     "- Supersedes: ADR-0001\n\n  Only the caching clause.", "Supersedes: ADR-0001\n- only the cache",
                     "- Supersedes: ADR-0001\n\n\t- only the cache", "Supersedes ADR-0001\n#45 only",
                     "- Options considered:\n\n  - Supersedes ADR-0001", "- Options considered:\n  - Supersedes ADR-0001",
                     "Supersedes ADR-0001. Amends nothing else; the rest stands.",
                     "Supersedes: ADR-0001\nfor builds only.", "- Supersedes: ADR-0001\n  - only the caching clause",
                     "ADR-0002, which supersedes ADR-0001.", "If accepted, supersedes ADR-0001.",
                     "If accepted; supersedes ADR-0001.", "ADR-0002 stays. It supersedes ADR-0001.",
                     "Such as, e.g. supersedes ADR-0001.", "> Old. Supersedes ADR-0001.", "> Supersedes ADR-0001.",
                     "```\nSupersedes ADR-0001.\n```", "    Supersedes ADR-0001.", "\tSupersedes ADR-0001.",
                     "<!--\nSupersedes ADR-0001.\n-->", "<!-- x. Supersedes ADR-0001. -->",
                     "## Context\n\nSupersedes ADR-0001.", "### Rejected option\n\nSupersedes ADR-0001.",
                     "Rejected option\n---\n\nSupersedes ADR-0001.", "# Second\n\nSupersedes ADR-0001.",
                     "Supersedes ADR-0009.", "Supersedes ADR-0008.", "Supersedes [ADR-0001](0002-x.md).",
                     "Supersedes [ADR-0001](../other/0001-x.md)."):
            with self.subTest(said):
                self.assertEqual(self.index(said), [])

    def test_only_a_live_status_under_an_adr_in_force_is_wrong(self):
        said = "Supersedes ADR-0001."
        for old in ("superseded by ADR-0009", "superseded by ADR-0002", "deprecated", "rejected"):
            self.assertEqual(self.index(said, old=old), [], old)
        for old in ("provisional", "amended by ADR-0002", "superseded in part by ADR-0009"):
            self.assertEqual(self.index(said, old=old), [self.problem("0001-x", old)], old)
        for new in ("proposed", "rejected"):
            self.assertEqual(self.index(said, new=new), [], new)
        self.assertEqual(self.index(said, new="superseded by ADR-0010"), [self.problem("0001-x")])

    def test_two_files_with_one_number_are_told_apart_by_the_link(self):
        self.assertEqual(self.index("Supersedes ADR-0001.", f_0001_y="accepted"), [])
        linked = "Supersedes [ADR-0001](0001-x.md)."
        self.assertEqual(self.index(linked, f_0001_y="accepted"), [self.problem("0001-x")])
        self.assertEqual(self.index(linked, old="superseded by ADR-0009", f_0001_y="accepted"), [])

    def test_of_two_successors_the_latest_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("9-b.md", "10-c.md"):
                write(Path(tmp) / "docs/adr" / name, "# X\n\n- Status: accepted\n\nSupersedes ADR-1.\n")
            write(Path(tmp) / "docs/adr/1-a.md", "# X\n\n- Status: accepted\n")
            write(Path(tmp) / "docs/adr/README.md", "- 1-a.md\n- 9-b.md\n- 10-c.md\n")
            self.assertEqual(adr_status.check_index(tmp), [self.problem("1-a", by="0010")])

    def test_an_earlier_adr_supersedes_nothing_later(self):
        self.assertEqual(self.index("Supersedes ADR-0012.", f_0012_y="accepted"), [])


class TestCheckCollisions(unittest.TestCase):
    """Ship's pre-flight: every ADR number the branch adds is free. main
    and feat split after ADR-0001; main then took 0003."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        git_repo.init(self.root, "-b", "main")
        self.adr("0001-base.md")
        self.adr("0002-old.md")
        self.commit()
        self.git("checkout", "-q", "-b", "feat")
        self.git("checkout", "-q", "main")
        self.adr("0003-main.md")
        self.commit()
        self.git("checkout", "-q", "feat")

    def adr(self, name):
        adr(self.root, name, "T", "- Status: accepted")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True,
                       capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.email=t@t", "-c", "user.name=t", "-c",
                 "commit.gpgsign=false", "commit", "-q", "-m", "c")

    def check(self, root=None):
        return adr_status.check_collisions(root or self.root, "main")

    def test_a_number_the_base_took_is_a_collision(self):
        self.adr("0003-feat.md")
        self.commit()
        self.assertEqual(self.check(), ([
            "adr-status: collision on ADR-0003: docs/adr/0003-feat.md"
            " conflicts with docs/adr/0003-main.md on main"], 1))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(adr_status.main(
                ["--check-collisions", "main", str(self.root)]), 1)

    def test_a_free_number_is_no_collision(self):
        self.adr("0004-feat.md")
        self.commit()
        self.assertEqual(self.check(), ([], 0))

    def test_two_new_adrs_sharing_a_number_collide(self):
        self.adr("0005-x.md")
        self.adr("0005-y.md")
        self.commit()
        self.assertEqual(self.check(), ([
            "adr-status: collision on ADR-0005: docs/adr/0005-y.md conflicts"
            " with docs/adr/0005-x.md on this branch"], 1))

    def test_an_uncommitted_adr_is_checked(self):
        self.adr("0003-feat.md")
        self.assertEqual(self.check()[1], 1)
        self.git("add", "-A")
        self.assertEqual(self.check()[1], 1)

    def test_an_adr_renumbered_onto_a_taken_number_collides(self):
        self.git("mv", "docs/adr/0002-old.md", "docs/adr/0003-old.md")
        self.commit()
        self.assertEqual(self.check(), ([
            "adr-status: collision on ADR-0003: docs/adr/0003-old.md"
            " conflicts with docs/adr/0003-main.md on main"], 1))

    def test_an_adr_whose_slug_changed_keeps_its_number(self):
        self.git("mv", "docs/adr/0002-old.md", "docs/adr/0002-new.md")
        self.commit()
        self.assertEqual(self.check(), ([], 0))

    def test_every_kind_of_file_citing_the_number_is_named(self):
        self.adr("0003-feat.md")
        write(self.root / "docs" / "prd.md", "Per ADR-0003.\n")
        write(self.root / "src" / "a.py", "# ADR-0003\n")
        write(self.root / "src" / "b.py", "# ADR-00031\n")
        self.commit()
        self.assertIn(" (cited in: docs/prd.md, src/a.py)",
                      self.check()[0][0])

    def test_citations_past_ten_are_counted(self):
        self.adr("0003-feat.md")
        for n in range(12):
            write(self.root / "src" / f"f{n:02}.py", "# ADR-0003\n")
        self.assertIn("src/f09.py and 2 more)", self.check()[0][0])

    def test_a_project_below_the_repo_root_is_checked(self):
        project = self.root / "app"
        self.git("checkout", "-q", "main")
        adr(project, "0001-main.md", "T", "- Status: accepted")
        self.commit()
        self.git("checkout", "-q", "feat")
        adr(project, "0001-feat.md", "T", "- Status: accepted")
        self.commit()
        self.assertEqual(self.check(project), ([
            "adr-status: collision on ADR-0001: docs/adr/0001-feat.md"
            " conflicts with docs/adr/0001-main.md on main"], 1))

    def test_only_the_adr_files_themselves_are_compared(self):
        self.adr("0004-feat.md")
        for name in ("0004-feat.png", "assets/0004-flow.svg",
                     "drafts/0004-old.md", "0004-feat.md.orig"):
            write(self.root / "docs" / "adr" / name, "x")
        self.assertEqual(self.check(), ([], 0))
        self.commit()
        self.assertEqual(self.check(), ([], 0))

    def test_an_adr_the_base_also_holds_is_not_its_own_collision(self):
        self.adr("0004-feat.md")
        self.commit()
        self.git("checkout", "-q", "main")
        self.adr("0004-feat.md")  # as a squash merge leaves it
        self.commit()
        self.git("checkout", "-q", "feat")
        self.assertEqual(self.check(), ([], 0))
        self.git("checkout", "main", "--", "docs/adr/0003-main.md")
        self.assertEqual(self.check(), ([], 0))

    def test_a_collision_deleted_only_in_the_working_tree_still_counts(self):
        self.adr("0003-feat.md")
        self.commit()
        (self.root / "docs" / "adr" / "0003-feat.md").unlink()
        self.assertEqual(self.check()[1], 1)

    def test_a_slug_renamed_but_not_committed_is_one_adr(self):
        self.adr("0004-a.md")
        self.commit()
        self.git("mv", "docs/adr/0004-a.md", "docs/adr/0004-b.md")
        self.assertEqual(self.check(), ([], 0))

    def test_the_users_git_config_changes_nothing(self):
        project = self.root / "app"
        self.git("checkout", "-q", "main")
        adr(project, "0001-main.md", "T", "- Status: accepted")
        self.commit()
        self.git("checkout", "-q", "feat")
        adr(project, "0001-feat.md", "T", "- Status: accepted")
        write(project / "c.md", "ADR-0001\n")
        for key, value in (("color.ui", "always"), ("color.grep", "always"),
                           ("grep.fullName", "true"),
                           ("submodule.recurse", "true")):
            self.git("config", key, value)
        self.assertEqual(self.check(project), ([
            "adr-status: collision on ADR-0001: docs/adr/0001-feat.md"
            " conflicts with docs/adr/0001-main.md on main"
            " (cited in: c.md)"], 1))

    def test_a_citation_is_found_at_any_digit_width(self):
        self.adr("003-feat.md")
        write(self.root / "a.py", "# ADR-003\n")
        write(self.root / "b.py", "# ADR-0003\n")
        write(self.root / "c.py", "# ADR-0030\n")
        self.assertIn("(cited in: a.py, b.py)", self.check()[0][0])

    def test_no_shared_history_is_named(self):
        self.git("checkout", "-q", "--orphan", "alone")
        self.adr("0009-alone.md")
        self.commit()
        self.assertEqual(self.check(), ([
            "adr-status: git check failed: main and HEAD have no merge base"
            " here (a shallow clone needs git fetch --unshallow)"], 2))

    def test_an_unknown_base_is_a_problem_not_a_pass(self):
        problems, code = adr_status.check_collisions(self.root, "nope")
        self.assertEqual(code, 2)
        self.assertTrue(problems[0].startswith(
            "adr-status: git check failed: "))


if __name__ == "__main__":
    unittest.main()
