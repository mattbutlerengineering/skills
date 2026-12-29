"""assembly_line.py (feature:assembly-line): the factory model and page
writer — every run in a repo exactly once (active, completed or
attention), its dated station history, its work orders, and the
self-contained page that draws them.

Pinned against tempfile fixture trees, the board.py seam discipline:
functions take root and read real files under it.
"""
import ast
import base64
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import assembly_line  # noqa: E402
import board  # noqa: E402
from protocol import breakdown_path, checkbox_progress  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def frontmatter(**fields):
    lines = "\n".join(f"{key}: {value}" for key, value in fields.items())
    return f"---\n{lines}\n---\n"


def artifact(stage, day, extra="", **fields):
    return frontmatter(stage=stage, date=day, **fields) + extra


def build_snapshot_tree(tmp):
    """One run of every shape the floor must place."""
    root = Path(tmp)
    features = root / "docs" / "features"
    fixes = root / "docs" / "fixes"
    # Feature at Implement, one of two rows done.
    building = features / "building"
    write(building / "idea.md", artifact("idea", "2026-10-01"))
    write(building / "prd.md", artifact("prd", "2026-10-02",
                                        ux="required"))
    write(building / "ux.md", artifact("ux-design", "2026-10-03"))
    write(building / "architecture.md", artifact("architect", "2026-10-04"))
    write(building / "breakdown.md", artifact(
        "decompose", "2026-10-05",
        "- [x] **WO-0001** First part — size:S\n"
        "- [ ] **WO-0002** Second part — size:S\n"))
    # Feature whose PRD skipped UX, at Architect.
    lean = features / "lean"
    write(lean / "idea.md", artifact("idea", "2026-10-01"))
    write(lean / "prd.md", artifact("prd", "2026-10-01",
                                    ux="not-applicable",
                                    **{"ux-reason": "no surface"}))
    # Maintenance, re-entry implement: boxes inline in defect.md.
    inline = fixes / "inline"
    write(inline / "defect.md", artifact(
        "capture", "2026-10-06", "- [ ] fix the thing\n- [x] add a test\n",
        **{"re-entry": "implement"}))
    # Maintenance, re-entry architect, at Architect.
    deep = fixes / "deep"
    write(deep / "defect.md", artifact("capture", "2026-10-07",
                                       **{"re-entry": "architect"}))
    # Completed with the population line.
    done = features / "done"
    for stage, name, day in [
            ("idea", "idea.md", "2026-09-01"), ("prd", "prd.md", "2026-09-01"),
            ("architect", "architecture.md", "2026-09-02"),
            ("verify", "verification.md", "2026-09-04"),
            ("review", "review.md", "2026-09-04"),
            ("ship", "release.md", "2026-09-05")]:
        write(done / name, artifact(stage, day))
    write(done / "prd.md", artifact("prd", "2026-09-01",
                                    ux="not-applicable",
                                    **{"ux-reason": "none"}))
    write(done / "breakdown.md", artifact("decompose", "2026-09-03",
                                          "- [x] **WO-0003** Only part\n"))
    write(done / "retro.md", artifact("operate", "2026-09-06",
                                      **{"users-observed": "0",
                                         "signal-source": "none yet"}))
    # Completed before ADR-0102: retro with neither population field.
    old = features / "old"
    write(old / "idea.md", artifact("idea", "2026-08-01"))
    write(old / "retro.md", artifact("operate", "2026-08-09"))
    # Unreadable: implement must decode bytes that do not decode.
    bad = fixes / "bad"
    write(bad / "defect.md", artifact("capture", "2026-10-08",
                                      **{"re-entry": "implement"}))
    (bad / "defect.md").write_bytes(
        (bad / "defect.md").read_bytes() + b"- [ ] broken \xff\xfe\n")
    # Gapped ladder: at PRD, but an architecture already written.
    gap = features / "gap"
    write(gap / "idea.md", artifact("idea", "2026-10-09"))
    write(gap / "architecture.md", artifact("architect", "2026-10-10"))
    # The docs/ root holding only architecture.md: the product run.
    write(root / "docs" / "architecture.md", frontmatter(stage="architect") + "# Architecture\n")
    # A directory holding no run artifact is not a run.
    write(features / "notes" / "scratch.md", "nothing\n")
    return root


class TestSnapshot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = build_snapshot_tree(self.tmp.name)
        self.model, self.problems = assembly_line.gather(self.root)
        self.runs = {run["dir"]: run for run in self.model["runs"]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_run_directory_appears_exactly_once(self):
        self.assertEqual(self.problems, [])
        dirs = [run["dir"] for run in self.model["runs"]]
        self.assertEqual(len(dirs), len(set(dirs)))
        self.assertEqual(sorted(dirs), sorted([
            "docs", "docs/features/building", "docs/features/done",
            "docs/features/gap", "docs/features/lean", "docs/features/old",
            "docs/fixes/bad", "docs/fixes/deep", "docs/fixes/inline"]))

    def test_active_runs_are_placed_exactly_as_board_places_them(self):
        placed, _ = board.gather(self.root)
        self.assertTrue(placed["runs"])
        for entry in placed["runs"]:
            run = self.runs[entry["dir"]]
            current = next(row["stage"] for row in entry["ladder"]
                           if row["state"] == "current")
            self.assertEqual(run["status"], "active")
            self.assertEqual(run["station"], current)
            self.assertEqual(run["ladder"], entry["ladder"])
            self.assertEqual((run["ref"], run["kind"], run["slug"]),
                             (entry["ref"], entry["kind"], entry["slug"]))

    def test_stations_cover_both_ladders_and_completed(self):
        self.assertEqual(self.model["stations"], [
            "capture", "idea", "prd", "ux-design", "architect", "decompose",
            "implement", "verify", "review", "ship", "operate", "completed"])

    def test_completed_runs_sit_only_in_completed(self):
        for rel in ("docs/features/done", "docs/features/old"):
            run = self.runs[rel]
            self.assertEqual(run["status"], "completed")
            self.assertEqual(run["station"], "completed")
            # Complete is orientation's word: a populated retro closes
            # the run whatever lies before it, so no row is current.
            self.assertNotIn("current",
                             [row["state"] for row in run["ladder"]])

    def test_unreadable_run_is_attention_with_boards_reason(self):
        placed, _ = board.gather(self.root)
        reason = next(entry["reason"] for entry in placed["attention"]
                      if entry["dir"] == "docs/fixes/bad")
        run = self.runs["docs/fixes/bad"]
        self.assertEqual(run["status"], "attention")
        self.assertIsNone(run["station"])
        self.assertEqual(run["reason"], reason)
        self.assertEqual(run["history"], [])
        self.assertEqual(run["ref"], "maintenance:bad")

    def test_gapped_ladder_keeps_its_done_ahead_stage(self):
        run = self.runs["docs/features/gap"]
        self.assertEqual(run["station"], "prd")
        states = {row["stage"]: row["state"] for row in run["ladder"]}
        self.assertEqual(states["architect"], "done")

    def test_product_run_is_placed_as_board_places_it(self):
        run = self.runs["docs"]
        self.assertEqual((run["ref"], run["kind"]), ("product", "product"))
        self.assertEqual(run["station"], "idea")

    def test_work_orders_list_each_row_for_runs_at_or_past_implement(self):
        expected = {
            "docs/features/building": [
                {"title": "First part", "done": True},
                {"title": "Second part", "done": False}],
            "docs/fixes/inline": [
                {"title": "fix the thing", "done": False},
                {"title": "add a test", "done": True}],
            "docs/features/done": [{"title": "Only part", "done": True}],
        }
        for rel, rows in expected.items():
            run = self.runs[rel]
            self.assertEqual(run["work_orders"], rows, rel)
            _, total = checkbox_progress(breakdown_path(self.root / rel))
            self.assertEqual(len(run["work_orders"]), total, rel)
        for rel in ("docs/features/lean", "docs/fixes/deep",
                    "docs/features/gap", "docs/fixes/bad"):
            self.assertEqual(self.runs[rel]["work_orders"], [], rel)

    def test_no_docs_tree_is_boards_problem_and_no_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            model, problems = assembly_line.gather(tmp)
            placed, board_problems = board.gather(tmp)
            self.assertIsNone(model)
            self.assertEqual(problems, board_problems)

    def test_empty_docs_tree_is_an_empty_floor(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "docs").mkdir()
            model, problems = assembly_line.gather(tmp)
            self.assertEqual(problems, [])
            self.assertEqual(model["runs"], [])
            self.assertTrue(model["repo"])
            self.assertTrue(model["generated"])


def arrivals(run):
    return [(hop["station"], hop["day"], hop["inferred"])
            for hop in run["history"]]


class TestNestedDate(unittest.TestCase):
    def test_a_nested_date_value_is_undated_not_a_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prd.md"
            write(path, "---\nstage: prd\ndate:\n  year: 2026\n---\n")
            self.assertIsNone(assembly_line._artifact_day(path))

    def test_a_file_not_in_utf8_is_undated_not_a_crash(self):
        # The board places such a run normally; raising here sent it to
        # the attention list instead.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "idea.md"
            path.write_bytes(b"---\ndate: 2026-03-01\n---\nCaf\xe9 menu\n")
            self.assertIsNone(assembly_line._artifact_day(path))


class TestFloorEdges(unittest.TestCase):
    """Found by the 2026-11-20 assembly-line audit."""

    TODAY = "2026-11-20"

    def gather(self, root):
        clock = lambda: __import__("datetime").datetime(2026, 11, 20, 12)
        return assembly_line.gather(root, clock)

    def test_a_future_date_cannot_push_last_day_past_today(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "features" / "a"
            write(run / "idea.md", artifact("idea", "2026-10-01"))
            write(run / "prd.md", artifact("prd", "2027-03-01"))
            model, _ = self.gather(tmp)
            self.assertEqual(model["timeline"]["last_day"], self.TODAY)
            (only,) = model["runs"]
            self.assertTrue(all(hop["day"] <= self.TODAY
                                for hop in only["history"]))

    def test_a_run_enters_on_its_earliest_artifact(self):
        # A fix run holding an idea.md visits capture first, though
        # idea.md came a month before defect.md.
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "fixes" / "fd"
            write(run / "idea.md", artifact("idea", "2026-08-01"))
            write(run / "defect.md", artifact(
                "capture", "2026-09-01", "- [ ] a\n",
                **{"re-entry": "implement"}))
            model, _ = self.gather(tmp)
            (only,) = model["runs"]
            self.assertEqual(only["history"][0],
                             {"station": "capture", "day": "2026-08-01",
                              "inferred": True})

    def test_a_feature_run_holding_defect_md_starts_at_idea(self):
        # Folder wins (#2180): the crate's kind and its history agree.
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "features" / "weird"
            write(run / "idea.md", artifact("idea", "2026-08-01"))
            write(run / "defect.md", artifact(
                "capture", "2026-09-01", "- [ ] a\n",
                **{"re-entry": "implement"}))
            model, _ = self.gather(tmp)
            (only,) = model["runs"]
            self.assertEqual((only["ref"], only["kind"], only["station"]),
                             ("feature:weird", "feature", "prd"))
            self.assertEqual([hop["station"] for hop in only["history"]],
                             ["idea", "prd"])

    def test_an_unreadable_features_directory_keeps_the_readable_runs(self):
        # #2180: the unlistable parent is one attention entry with no run
        # kind; the product run and the fix run are still on the floor.
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root reads a chmod-000 directory anyway")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            features = root / "docs" / "features"
            write(features / "f" / "idea.md", "x")
            write(root / "docs" / "idea.md", artifact("idea", "2026-10-01"))
            write(root / "docs" / "fixes" / "bug" / "defect.md", artifact(
                "capture", "2026-10-02", "- [ ] a\n",
                **{"re-entry": "implement"}))
            features.chmod(0)
            try:
                model, problems = self.gather(tmp)
            finally:
                features.chmod(0o755)
            self.assertEqual(problems, [])
            placed = {run["dir"]: (run["ref"], run["status"])
                      for run in model["runs"]}
            self.assertEqual(placed, {
                "docs": ("product", "active"),
                "docs/fixes/bug": ("maintenance:bug", "active"),
                "docs/features": ("docs/features", "attention")})
            parent = next(run for run in model["runs"]
                          if run["dir"] == "docs/features")
            self.assertEqual(parent, {
                "ref": "docs/features", "kind": None, "slug": None,
                "dir": "docs/features", "status": "attention",
                "station": None, "ladder": [],
                "reason": board.reason(
                    f"[Errno 13] Permission denied: '{features}'"),
                "history": [], "work_orders": []})


class TestHistory(unittest.TestCase):
    """Station arrivals, per architecture.md's Data model: a run enters
    its first station on its first artifact's date and reaches each
    later station on the date of the artifact that completed the stage
    before it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = build_snapshot_tree(self.tmp.name)
        self.model, _ = assembly_line.gather(self.root)
        self.runs = {run["dir"]: run for run in self.model["runs"]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_feature_run_arrives_on_each_predecessor_artifacts_date(self):
        self.assertEqual(arrivals(self.runs["docs/features/building"]), [
            ("idea", "2026-10-01", True), ("prd", "2026-10-01", True),
            ("ux-design", "2026-10-02", False),
            ("architect", "2026-10-03", False),
            ("decompose", "2026-10-04", False),
            ("implement", "2026-10-05", False)])

    def test_skipped_ux_produces_no_arrival(self):
        self.assertEqual(arrivals(self.runs["docs/features/lean"]), [
            ("idea", "2026-10-01", True), ("prd", "2026-10-01", True),
            ("architect", "2026-10-01", True)])

    def test_inline_maintenance_starts_implement_on_defects_date(self):
        self.assertEqual(arrivals(self.runs["docs/fixes/inline"]), [
            ("capture", "2026-10-06", True),
            ("implement", "2026-10-06", True)])

    def test_completed_run_leaves_implement_on_verifications_date(self):
        self.assertEqual(arrivals(self.runs["docs/features/done"]), [
            ("idea", "2026-09-01", True), ("prd", "2026-09-01", True),
            ("architect", "2026-09-01", True),
            ("decompose", "2026-09-02", False),
            ("implement", "2026-09-03", False),
            ("verify", "2026-09-04", True), ("review", "2026-09-04", True),
            ("ship", "2026-09-04", True), ("operate", "2026-09-05", False),
            ("completed", "2026-09-06", False)])

    def test_gapped_run_stops_at_its_current_station(self):
        self.assertEqual(arrivals(self.runs["docs/features/gap"]), [
            ("idea", "2026-10-09", True), ("prd", "2026-10-09", True)])

    def test_undated_artifact_takes_the_nearest_earlier_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "features" / "patchy"
            write(run / "idea.md", artifact("idea", "2026-10-01"))
            write(run / "prd.md", frontmatter(stage="prd", ux="required"))
            write(run / "ux.md", artifact("ux-design", "2026-10-05"))
            model, _ = assembly_line.gather(tmp)
            self.assertEqual(arrivals(model["runs"][0]), [
                ("idea", "2026-10-01", True), ("prd", "2026-10-01", True),
                ("ux-design", "2026-10-01", True),
                ("architect", "2026-10-05", False)])

    def test_run_with_no_dates_enters_on_the_last_day(self):
        last = self.model["timeline"]["last_day"]
        self.assertEqual(arrivals(self.runs["docs"]),
                         [("idea", last, True)])

    def test_last_arrival_is_the_station_for_every_placed_run(self):
        for run in self.model["runs"]:
            if run["status"] == "attention":
                continue
            self.assertEqual(run["history"][-1]["station"], run["station"],
                             run["dir"])

    def test_timeline_bounds_every_arrival(self):
        timeline = self.model["timeline"]
        days = [hop["day"] for run in self.model["runs"]
                for hop in run["history"]]
        self.assertEqual(timeline["first_day"], min(days))
        self.assertGreaterEqual(timeline["last_day"], max(days))
        self.assertGreaterEqual(timeline["last_day"],
                                self.model["generated"][:10])


TEMPLATE = ("<html><script id=\"model\" type=\"application/json\">"
            "__MODEL__</script><script id=\"three-core\" type=\"text/plain\">"
            "__THREE_CORE__</script><script id=\"three-module\" "
            "type=\"text/plain\">__THREE_MODULE__</script></html>")


def model_from_page(text):
    start = text.index('type="application/json">') + len(
        'type="application/json">')
    return json.loads(text[start:text.index("</script>", start)])


class TestPageWriter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = build_snapshot_tree(base / "repo")
        self.template = base / "page.html"
        self.template.write_text(TEMPLATE, encoding="utf-8")
        self.core = base / "three.core.min.js"
        self.module = base / "three.module.min.js"
        self.core.write_text("export const core = 1;", encoding="utf-8")
        self.module.write_text('import "./three.core.min.js";',
                               encoding="utf-8")
        self.patches = [
            mock.patch.object(assembly_line, "TEMPLATE", self.template),
            mock.patch.object(assembly_line, "VENDOR",
                              {"three-core": self.core,
                               "three-module": self.module})]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.tmp.cleanup()

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = assembly_line.main([str(arg) for arg in argv])
        return code, out.getvalue()

    def test_default_writes_a_new_temp_file_and_prints_its_path(self):
        code, out = self.run_main(self.root)
        page = Path(out.strip())
        self.assertEqual(code, 0)
        self.assertTrue(page.is_absolute())
        self.assertTrue(page.is_file())
        self.assertTrue(page.resolve().is_relative_to(
            Path(tempfile.gettempdir()).resolve()))
        self.assertFalse(page.resolve().is_relative_to(self.root.resolve()))
        page.unlink()

    def test_out_writes_exactly_that_path(self):
        target = Path(self.tmp.name) / "chosen.html"
        code, out = self.run_main(self.root, "--out", target)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), str(target.resolve()))
        self.assertTrue(target.is_file())

    def test_publish_writes_index_html_in_the_directory(self):
        target = Path(self.tmp.name) / "site"
        code, out = self.run_main(self.root, "--publish", target)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), str((target / "index.html").resolve()))
        self.assertTrue((target / "index.html").is_file())

    def test_no_docs_tree_exits_1_with_boards_problem_and_writes_nothing(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        target = Path(self.tmp.name) / "never.html"
        code, out = self.run_main(empty, "--out", target)
        self.assertEqual((code, out.splitlines()), (1, [
            f"assembly_line: {empty} has no docs/ tree",
            "assembly_line: 1 problem(s)"]))
        self.assertFalse(target.exists())

    def test_unreadable_template_or_vendor_file_exits_1_naming_it(self):
        for missing in (self.template, self.core):
            with self.subTest(missing=missing.name):
                text = missing.read_bytes()
                missing.unlink()
                target = Path(self.tmp.name) / "never.html"
                code, out = self.run_main(self.root, "--out", target)
                self.assertEqual(code, 1)
                self.assertTrue(out.splitlines()[0].startswith(
                    f"assembly_line: cannot read {missing}: "), out)
                self.assertFalse(target.exists())
                missing.write_bytes(text)

    def test_a_slug_holding_a_closing_script_tag_cannot_close_the_model(self):
        evil = self.root / "docs" / "features" / "a</script><b>"
        write(evil / "idea.md", artifact("idea", "2026-10-01"))
        target = Path(self.tmp.name) / "page.out.html"
        code, _ = self.run_main(self.root, "--out", target)
        self.assertEqual(code, 0)
        written = model_from_page(target.read_text(encoding="utf-8"))
        expected, _ = assembly_line.gather(self.root)
        written.pop("generated"), expected.pop("generated")
        self.assertEqual(written, expected)

    def test_an_unwritable_target_exits_1_with_a_problem_not_a_traceback(self):
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("x", encoding="utf-8")
        for flag in ("--out", "--publish"):
            with self.subTest(flag=flag):
                target = blocker / "below" / "page.html"
                code, out = self.run_main(self.root, flag, target)
                self.assertEqual(code, 1)
                self.assertTrue(out.splitlines()[0].startswith(
                    "assembly_line: cannot write the page: "), out)

    def test_slot_names_inside_the_model_are_data_not_slots(self):
        model = {"slug": "__THREE_CORE__ and __MODEL__"}
        page = assembly_line.render(
            model, "<m>__MODEL__</m><c>__THREE_CORE__</c>",
            {"three-core": b"AAAA"})
        self.assertEqual(page, '<m>' + json.dumps(model) + '</m><c>QUFBQQ==</c>')

    def test_no_model_string_can_open_or_close_script_escape_states(self):
        # An HTML comment opener then a script open tag inside script data
        # enters the double-escaped state, where the template's own close
        # tag does not end the element. Every `<` in the model is escaped.
        model = {"title": "Strip `" + "<" + "!--" + "<script>` </script>"}
        page = assembly_line.render(model, "<m>__MODEL__</m>", {})
        body = page[len("<m>"):-len("</m>")]
        self.assertNotIn("<", body)
        self.assertEqual(json.loads(body), model)

    def test_the_vendored_files_are_inlined_as_base64(self):
        target = Path(self.tmp.name) / "page.out.html"
        self.run_main(self.root, "--out", target)
        text = target.read_text(encoding="utf-8")
        for path in (self.core, self.module):
            self.assertIn(base64.b64encode(path.read_bytes()).decode(), text)
        self.assertNotIn("__THREE_", text)


def _repo_imports(module, seen=None):
    """Every tools/ module `module` imports, transitively, itself
    included: the Python files a change to which can change the page."""
    seen = set() if seen is None else seen
    if module in seen or not (ROOT / "tools" / f"{module}.py").is_file():
        return seen
    seen.add(module)
    tree = ast.parse(
        (ROOT / "tools" / f"{module}.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _repo_imports(alias.name.split(".")[0], seen)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            _repo_imports(node.module.split(".")[0], seen)
    return seen


class TestPagesWorkflowPaths(unittest.TestCase):
    """pages.yml rebuilds the page only when a listed path changes, so a
    page input missing from the list leaves a stale page live."""

    def setUp(self):
        text = (ROOT / ".github" / "workflows" / "pages.yml").read_text(
            encoding="utf-8")
        self.paths = set(re.findall(r'^      - "([^"]+)"$', text, re.MULTILINE))

    def test_every_module_the_tool_imports_triggers_a_rebuild(self):
        imported = _repo_imports("assembly_line")
        # Not vacuous: the closure holds the tool itself and a seam it uses.
        self.assertGreaterEqual(imported, {"assembly_line", "cli"})
        modules = {f"tools/{name}.py" for name in imported}
        self.assertEqual(modules - self.paths, set())

    def test_the_template_and_the_vendored_library_trigger_a_rebuild(self):
        self.assertIn(assembly_line.TEMPLATE.relative_to(ROOT).as_posix(),
                      self.paths)
        for path in assembly_line.VENDOR.values():
            self.assertIn(
                f"{path.relative_to(ROOT).parts[0]}/**", self.paths)


class TestSummaryFlag(unittest.TestCase):
    def test_summary_flag_prints_json_counts_after_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_snapshot_tree(tmp)
            out_path = Path(tmp) / "line.html"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = assembly_line.main([str(root), "--out", str(out_path), "--summary"])
            self.assertEqual(code, 0)
            lines = buf.getvalue().splitlines()
            self.assertEqual(lines[0], str(out_path.resolve()))
            summary = json.loads(lines[1])
            self.assertEqual(summary["active"], 6)
            self.assertEqual(summary["completed"], 2)
            self.assertEqual(summary["attention"], 1)
            self.assertTrue(summary["as_of"])


if __name__ == "__main__":
    unittest.main()
