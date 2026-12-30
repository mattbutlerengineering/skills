"""board.py (WO-0047, feature:pipeline-board): the board-model CLI —
every active run placed on its own ladder, as one JSON document. Facts
only, per ADR-0062: the pipeline-board skill renders this verbatim.

Pinned against tempfile fixture trees (the orientation_pack/assembler
seam discipline: functions take root and read real files under it).
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import assembly_line  # noqa: E402
import board  # noqa: E402
import cli_contract  # noqa: E402
import locked  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def frontmatter(**fields):
    lines = "\n".join(f"{key}: {value}" for key, value in fields.items())
    return f"---\n{lines}\n---\n"


class TestGather(unittest.TestCase):
    def test_no_docs_tree_is_the_one_repo_level_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            model, problems = board.gather(tmp)
            self.assertIsNone(model)
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith("board: "))

    def test_empty_board_is_a_model_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "docs").mkdir()
            model, problems = board.gather(tmp)
            self.assertEqual(problems, [])
            self.assertEqual(model["runs"], [])
            self.assertEqual(model["attention"], [])
            self.assertTrue(model["generated"])
            self.assertTrue(model["repo"])

    def build_mixed_tree(self, tmp):
        root = Path(tmp)
        # A feature run at prd (idea.md only).
        write(root / "docs" / "features" / "young" / "idea.md",
              frontmatter(stage="idea", run="feature:young"))
        # A maintenance run at implement, boxes inline in defect.md
        # (re-entry: implement), one of two checked.
        write(root / "docs" / "fixes" / "deep" / "defect.md",
              frontmatter(stage="capture", **{"re-entry": "implement"})
              + "- [x] first\n- [ ] second\n")
        # A completed run — never on the board.
        write(root / "docs" / "features" / "shipped" / "idea.md", "x")
        write(root / "docs" / "features" / "shipped" / "retro.md", "x")
        # An unorientable run: implement must read bytes that do not
        # decode, so orientation fails for this run and this run only.
        bad = root / "docs" / "fixes" / "bad"
        write(bad / "defect.md",
              frontmatter(stage="capture", **{"re-entry": "implement"}))
        (bad / "defect.md").write_bytes(
            (bad / "defect.md").read_bytes() + b"- [ ] broken \xff\xfe\n")
        return root

    def test_mixed_tree_partitions_and_sorts(self):
        with tempfile.TemporaryDirectory() as tmp:
            model, problems = board.gather(self.build_mixed_tree(tmp))
            self.assertEqual(problems, [])
            # Partition: active runs in runs, the undecodable one in
            # attention, the completed one nowhere.
            self.assertEqual([run["slug"] for run in model["runs"]],
                             ["deep", "young"])  # furthest-along first
            self.assertEqual([entry["dir"] for entry in model["attention"]],
                             ["docs/fixes/bad"])
            self.assertTrue(model["attention"][0]["reason"])
            self.assertNotIn("\n", model["attention"][0]["reason"])

    def test_run_entries_carry_the_contract_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            model, _ = board.gather(self.build_mixed_tree(tmp))
            deep, young = model["runs"]
            self.assertEqual(deep["ref"], "maintenance:deep")
            self.assertEqual(deep["kind"], "maintenance")
            self.assertEqual(deep["dir"], "docs/fixes/deep")
            self.assertEqual(deep["progress"], {"done": 1, "total": 2})
            self.assertEqual(young["ref"], "feature:young")
            self.assertEqual(young["kind"], "feature")
            self.assertIsNone(young["progress"])
            ladder = dict((row["stage"], row["state"])
                          for row in deep["ladder"])
            self.assertEqual(ladder["implement"], "current")
            self.assertEqual(ladder["architect"], "skipped")
            young_states = [row["state"] for row in young["ladder"]]
            self.assertEqual(young_states.count("current"), 1)


class TestBoardEdges(unittest.TestCase):
    """Found by the 2026-11-20 board audit."""

    def test_a_feature_run_holding_defect_md_stays_a_feature_run(self):
        # Folder wins (#2180): kind and ladder both come from the folder,
        # so idea and prd stay visible and a renderer keyed on kind maps
        # the ladder onto the right columns.
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "docs" / "features" / "f"
            write(run_dir / "idea.md", frontmatter(stage="idea"))
            write(run_dir / "defect.md",
                  frontmatter(stage="capture", **{"re-entry": "implement"})
                  + "- [ ] a\n")
            model, _ = board.gather(tmp)
            (run,) = model["runs"]
            self.assertEqual((run["ref"], run["kind"], run["ladder"][:2]),
                             ("feature:f", "feature",
                              [{"stage": "idea", "state": "done"},
                               {"stage": "prd", "state": "current"}]))

    def gather_unreadable(self, tmp, path):
        """board.gather with PATH unlistable. chmod(0) does it for a
        normal user; root (the cloud sessions the routines run in, #2389)
        lists a chmod-000 directory anyway, so there the listing of PATH
        raises the PermissionError a normal user's would, at the same
        os.scandir / os.listdir call, and the test runs under any uid."""
        path.chmod(0)
        try:
            if not os.access(path, os.R_OK | os.X_OK):
                return board.gather(tmp)
            denied = PermissionError(13, "Permission denied", str(path))

            def guard(real):
                def listing(target="."):
                    if os.fspath(target) == str(path):
                        raise denied
                    return real(target)
                return listing

            with mock.patch("os.scandir", guard(os.scandir)), \
                    mock.patch("os.listdir", guard(os.listdir)):
                return board.gather(tmp)
        finally:
            path.chmod(0o755)

    def test_an_unreadable_run_directory_is_in_attention(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "features" / "locked"
            write(run / "idea.md", "x")
            model, problems = self.gather_unreadable(tmp, run)
            self.assertEqual(problems, [])
            self.assertEqual([a["dir"] for a in model["attention"]],
                             ["docs/features/locked"])

    def test_an_unreadable_features_directory_keeps_the_readable_runs(self):
        # #2180: the parent that cannot be listed is one attention entry
        # of its own; the product run and the fix run still render.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            features = root / "docs" / "features"
            write(features / "f" / "idea.md", "x")
            write(root / "docs" / "idea.md", frontmatter(stage="idea"))
            write(root / "docs" / "fixes" / "bug" / "defect.md",
                  frontmatter(stage="capture", **{"re-entry": "implement"})
                  + "- [ ] a\n")
            model, problems = self.gather_unreadable(tmp, features)
            self.assertEqual(problems, [])
            self.assertEqual(sorted(run["ref"] for run in model["runs"]),
                             ["maintenance:bug", "product"])
            self.assertEqual(model["attention"], [{
                "dir": "docs/features",
                "reason": board.reason(
                    f"[Errno 13] Permission denied: '{features}'")}])

    def test_a_long_reason_is_cut_to_one_row(self):
        text = board.reason(OSError("x" * 500))
        self.assertEqual(len(text), board.REASON_MAX)
        self.assertTrue(text.endswith("…"))


class TestMain(unittest.TestCase):
    def test_success_prints_the_model_as_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "docs").mkdir()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = board.main([tmp])
            self.assertEqual(code, 0)
            model = json.loads(out.getvalue())
            self.assertEqual(model["runs"], [])

    def test_help_flag_prints_usage_and_exits_zero(self):
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = board.main([flag])
                self.assertEqual(code, 0)
                self.assertEqual(out.getvalue().strip(), board.USAGE)

    def test_failure_prints_problems_and_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = board.main([tmp])
            self.assertEqual(code, 1)
            self.assertIn("board: 1 problem(s)", out.getvalue())

    def test_svg_flag_writes_valid_svg_with_xml_escaping(self):
        import svg_check
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            write(root / "docs" / "features" / "a&b" / "idea.md",
                  frontmatter(stage="idea", run="feature:a&b"))
            write(root / "docs" / "fixes" / "m" / "defect.md",
                  frontmatter(stage="capture", **{"re-entry": "implement"})
                  + "- [x] one\n- [ ] two\n")
            bad = root / "docs" / "fixes" / "bad"
            write(bad / "defect.md",
                  frontmatter(stage="capture", **{"re-entry": "implement"}))
            (bad / "defect.md").write_bytes(
                (bad / "defect.md").read_bytes() + b"- [ ] \xff\xfe\n")
            svg_path = Path(tmp) / "board.svg"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = board.main([str(root), "--svg", "--out", str(svg_path)])
            self.assertEqual(code, 0)
            self.assertEqual(out.getvalue().strip(), str(svg_path.resolve()))
            data = svg_path.read_bytes()
            report = svg_check.check(data)
            self.assertIsNone(report.refusal)
            self.assertEqual(report.problems, [])
            self.assertIsNotNone(report.smallest_px)
            text = data.decode("utf-8")
            self.assertIn("a&amp;b", text)
            self.assertIn("1/2", text)
            self.assertIn("Needs attention", text)

    def test_empty_board_svg_renders_empty_state(self):
        import svg_check
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / "docs").mkdir(parents=True)
            model, _ = board.gather(root)
            svg = board.render_svg(model)
            self.assertIn("No active runs", svg)
            report = svg_check.check(svg.encode("utf-8"))
            self.assertIsNone(report.refusal)
            self.assertEqual(report.problems, [])


class TestOddNames(unittest.TestCase):
    def test_a_folder_name_that_xml_cannot_hold_is_drawn(self):
        # A name that is not UTF-8 holds surrogates. No disk of a Mac takes one, so the model does.
        for name, shown in (("caf\udce9", "caf\ufffd"), ("red\x1b[31m", "red\ufffd[31m"), ("\ufffez", "\ufffdz"),
                            ("a&<b>", "a&<b>"), ("caf\u00e9 \U0001f600", "caf\u00e9 \U0001f600")):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / "docs" / "features" / "x" / "idea.md", "# Idea\n")
                model, _ = board.gather(tmp)
                model["runs"][0].update(slug=name, ref=f"feature:{name}")
                target = Path(tmp) / "board.svg"
                target.write_text("the last board", encoding="utf-8")
                with mock.patch.object(board, "gather", return_value=(model, [])):
                    code, _ = cli_contract.capture(board.main, [tmp, "--out", str(target)])
                self.assertEqual(code, 0)
                texts = [e.text for e in ElementTree.parse(target).iter() if e.get("class") == "slug"]
                self.assertEqual(texts, [shown])

    def test_what_a_broken_run_says_is_drawn(self):
        model = {"repo": "r\x00", "generated": "g", "runs": [], "attention": [{"dir": "d\udce9", "reason": "bad \x0c mark"}]}
        self.assertIn("d\ufffd \u2014 bad \ufffd mark", "".join(ElementTree.fromstring(board.render_svg(model)).itertext()))


class TestLongNames(unittest.TestCase):
    """A name stays in its place, whatever it is written in: Chinese,
    Japanese and Korean characters are wider than Latin ones."""

    def drawn(self, **changes):
        model = {"generated": "2026-10-01T00:00:00+00:00", "repo": "r", "attention": [],
                 "runs": [{"ref": "feature:x", "kind": "feature", "slug": "x", "dir": "d", "progress": None,
                           "ladder": [{"stage": "idea", "state": "current"}]}], **changes}
        svg = ElementTree.fromstring(board.render_svg(model))
        space = "{http://www.w3.org/2000/svg}"
        return {text.get("class"): text.text for text in svg.iter(space + "text")}, svg.find(space + "title").text

    def test_a_slug_fits_its_column(self):
        for slug, shown in (("a" * 24, "a" * 24), ("a" * 25, "a" * 23 + "\u2026"),
                            ("\u65e5" * 14, "\u65e5" * 14), ("\u65e5" * 15, "\u65e5" * 13 + "\u2026"),
                            ("ab" + "\ud55c" * 13, "ab" + "\ud55c" * 12 + "\u2026"), ("\uff21" * 15, "\uff21" * 13 + "\u2026"),
                            # Marks that sit on the letter before them, half-width kana, Cyrillic.
                            ("\u304b\u3099" * 14, "\u304b\u3099" * 14), ("e\u0301" * 24, "e\u0301" * 24),
                            ("\u304b\u3099" * 15, "\u304b\u3099" * 13 + "\u2026"),
                            ("\uff76" * 24, "\uff76" * 24), ("\u0416" * 24, "\u0416" * 24), ("", None),
                            # Decomposed Korean, joined letters, and a name that XML writes longer.
                            ("\u1112\u1161\u11ab" * 14, "\u1112\u1161\u11ab" * 14), ("a\u200d" * 24, "a\u200d" * 24),
                            ("&" * 24, "&" * 24)):
            with self.subTest(slug=slug):
                run = {"ref": "feature:" + slug, "kind": "feature", "slug": slug, "dir": "d", "progress": None, "ladder": []}
                self.assertEqual(self.drawn(runs=[run])[0]["slug"], shown)

    def test_the_repo_name_fits_the_page_and_the_title_has_all_of_it(self):
        for repo, shown in (("r" * 80, "r" * 80), ("&" * 80, "&" * 80), ("r" * 81, "r" * 79 + "\u2026"), ("\u65e5" * 41, "\u65e5" * 41), ("\u65e5" * 42, "\u65e5" * 40 + "\u2026"), ("", None)):
            with self.subTest(repo=repo):
                drawn, title = self.drawn(repo=repo)
                self.assertEqual((drawn["title"], repo in title), (shown, True))

    def test_an_attention_row_fits_the_page(self):
        row = self.drawn(attention=[{"dir": "\u65e5" * 100, "reason": "bad"}])[0]["warnrow"]
        self.assertEqual(row, "\u65e5" * 75 + "\u2026")


class TestALockedDocsFolder(unittest.TestCase):
    def test_it_is_the_one_entry_in_attention(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "docs/features/a/idea.md", "x")
            for silent, lock in locked.both(root / "docs"):
                with self.subTest(silent=silent), lock:
                    for tool in (board, assembly_line):
                        model, problems = tool.gather(root)
                        self.assertEqual(problems, [])
                        found = model["attention"] if tool is board else model["runs"]
                        self.assertEqual([entry["dir"] for entry in found], ["docs"])
                        self.assertIn("Permission denied", found[0]["reason"])

if __name__ == "__main__":
    unittest.main()
