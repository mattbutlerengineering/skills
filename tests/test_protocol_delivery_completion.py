"""Delivery completes at Ship; Operate is post-launch (ADR-0147).

A reached `release.md` (`outcome: released | rolled-back`, or a legacy
`release.md` with no `outcome:`) completes delivery and removes the run
from active orientation, even when an earlier stage has a gap. Prepared
or unknown outcomes remain active at `ship` (ADR-0101), and an
unpopulated `retro.md` remains active at `operate` (ADR-0102).

Pinned across the public interfaces: protocol.next_stage,
protocol.stage_states, protocol.retro_pending,
knowledge_plane.active_runs, board.gather, assembly_line.gather,
doctor.run_check, and pipeline.orient (--awaiting-retro).
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import assembly_line  # noqa: E402
import board  # noqa: E402
import cli_contract  # noqa: E402
import doctor  # noqa: E402
import pipeline  # noqa: E402
from knowledge_plane import active_runs  # noqa: E402
from protocol import next_stage, retro_pending, stage_states  # noqa: E402

PR_URL = "https://github.com/acme/widgets/pull/42"
CLOCK = lambda: datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_feature(run, release_fm="outcome: released\nreleased-at: 2026-12-20\n",
                  retro_fm=None):
    for stage, name, day in (
        ("idea", "idea.md", "2026-12-10"),
        ("prd", "prd.md", "2026-12-11"),
        ("architect", "architecture.md", "2026-12-12"),
        ("verify", "verification.md", "2026-12-14"),
        ("review", "review.md", "2026-12-15"),
    ):
        extra = "ux: not-applicable\nux-reason: CLI\n" if name == "prd.md" else ""
        write(run / name, f"---\nstage: {stage}\nrun: feature:{run.name}\n"
                          f"date: {day}\n{extra}---\n")
    write(run / "breakdown.md",
          f"---\nstage: decompose\nrun: feature:{run.name}\n"
          f"date: 2026-12-13\n---\n\n- [x] **One** — done\n")
    if release_fm is not None:
        write(run / "release.md",
              f"---\nstage: ship\nrun: feature:{run.name}\n"
              f"date: 2026-12-16\n{release_fm}---\n\n# Release\n")
    if retro_fm is not None:
        write(run / "retro.md",
              f"---\nstage: operate\nrun: feature:{run.name}\n"
              f"date: 2026-12-17\n{retro_fm}---\n\n# Retro\n")
    return run


def write_gapped_maintenance(run, release_fm="outcome: released\n"):
    """Maintenance run with legacy stage/missing re-entry and no checkboxes,
    but a reached release.md — the exact shape of the shipped fixes in
    this repo."""
    write(run / "defect.md",
          f"---\nstage: diagnose\nrun: maintenance:{run.name}\n"
          f"date: 2026-09-01\n---\n\n# Defect\n")
    write(run / "verification.md",
          f"---\nstage: verify\nrun: maintenance:{run.name}\n"
          f"date: 2026-09-02\n---\n")
    write(run / "review.md",
          f"---\nstage: review\nrun: maintenance:{run.name}\n"
          f"date: 2026-09-03\n---\n")
    write(run / "release.md",
          f"---\nstage: ship\nrun: maintenance:{run.name}\n"
          f"date: 2026-09-04\n{release_fm}---\n")
    return run


class TestProtocolDeliveryCompletion(unittest.TestCase):
    def test_reached_release_completes_feature_run(self):
        for label, release_fm in (
            ("released", "outcome: released\nreleased-at: 2026-12-20\n"),
            ("rolled-back", "outcome: rolled-back\n"),
            ("legacy", ""),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmp:
                run = write_feature(Path(tmp) / "docs" / "features" / "f", release_fm)
                self.assertEqual(next_stage(run), "complete")
                self.assertTrue(retro_pending(run))
                states = dict(stage_states(run))
                self.assertEqual(states["ship"], "done")
                self.assertEqual(states["operate"], "ahead")
                self.assertNotIn("current", states.values())
                self.assertNotIn("missing", states.values())

    def test_gapped_shipped_maintenance_run_is_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = write_gapped_maintenance(Path(tmp) / "docs" / "fixes" / "old-fix")
            self.assertEqual(next_stage(run), "complete")
            self.assertTrue(retro_pending(run))
            states = dict(stage_states(run))
            self.assertEqual(states["implement"], "missing")
            self.assertEqual(states["ship"], "done")
            self.assertEqual(states["operate"], "ahead")
            self.assertNotIn("current", states.values())

    def test_prepared_and_unknown_remain_at_ship_and_not_retro_pending(self):
        for release_fm in (
            f"outcome: prepared\npending-merge: {PR_URL}\n",
            "outcome: unknown-state\n",
        ):
            with self.subTest(release_fm=release_fm), tempfile.TemporaryDirectory() as tmp:
                run = write_feature(Path(tmp) / "docs" / "features" / "f", release_fm)
                self.assertEqual(next_stage(run), "ship")
                self.assertFalse(retro_pending(run))

    def test_no_release_is_not_retro_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = write_feature(Path(tmp) / "docs" / "features" / "f", release_fm=None)
            self.assertEqual(next_stage(run), "ship")
            self.assertFalse(retro_pending(run))

    def test_retro_precedence_and_pending_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = write_feature(Path(tmp) / "docs" / "features" / "unpop",
                                retro_fm="users-observed: <N>\nsignal-source: <where>\n")
            self.assertEqual(next_stage(run), "operate")
            self.assertTrue(retro_pending(run))
        with tempfile.TemporaryDirectory() as tmp:
            run = write_feature(Path(tmp) / "docs" / "features" / "pop",
                                retro_fm="users-observed: 0\nsignal-source: none\n")
            self.assertEqual(next_stage(run), "complete")
            self.assertFalse(retro_pending(run))
        with tempfile.TemporaryDirectory() as tmp:
            run = write_feature(Path(tmp) / "docs" / "features" / "legacy",
                                retro_fm="")
            self.assertEqual(next_stage(run), "complete")
            self.assertFalse(retro_pending(run))

    def test_compacted_run_is_not_retro_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "docs" / "features" / "compact"
            write(run / "summary.md",
                  "---\nstage: operate\nrun: feature:compact\ndate: 2026-12-20\n---\n")
            write(run / "release.md",
                  "---\nstage: ship\nrun: feature:compact\ndate: 2026-12-19\noutcome: released\n---\n")
            self.assertEqual(next_stage(run), "complete")
            self.assertFalse(retro_pending(run))


class TestCallersFollowDeliveryCompletion(unittest.TestCase):
    def build_tree(self, tmp):
        root = Path(tmp)
        write_feature(root / "docs" / "features" / "shipped")
        write_gapped_maintenance(root / "docs" / "fixes" / "legacy-fix")
        write_feature(root / "docs" / "features" / "waiting",
                      release_fm=f"outcome: prepared\npending-merge: {PR_URL}\n")
        write_feature(root / "docs" / "features" / "unpop",
                      retro_fm="users-observed: <N>\nsignal-source: <where>\n")
        write_feature(root / "docs" / "features" / "retroed",
                      retro_fm="users-observed: 0\nsignal-source: none\n")
        return root

    def test_active_runs_skips_shipped_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.build_tree(tmp)
            found = [(d.relative_to(root).as_posix(), stage)
                     for d, stage, _ in active_runs(root)]
            self.assertEqual(found, [
                ("docs/features/unpop", "operate"),
                ("docs/features/waiting", "ship"),
            ])

    def test_board_excludes_shipped_and_keeps_prepared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.build_tree(tmp)
            model, problems = board.gather(root, clock=CLOCK)
            self.assertEqual(problems, [])
            self.assertEqual(
                sorted(r["slug"] for r in model["runs"]),
                ["unpop", "waiting"],
            )

    def test_assembly_line_places_shipped_in_completed_without_operate_hop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.build_tree(tmp)
            model, problems = assembly_line.gather(root, clock=CLOCK)
            self.assertEqual(problems, [])
            runs = {r["dir"]: r for r in model["runs"]}
            shipped = runs["docs/features/shipped"]
            self.assertEqual(shipped["status"], "completed")
            self.assertEqual(shipped["station"], "completed")
            self.assertEqual(
                [h["station"] for h in shipped["history"]],
                ["idea", "prd", "architect", "decompose", "implement",
                 "verify", "review", "ship", "completed"],
            )
            legacy_fix = runs["docs/fixes/legacy-fix"]
            self.assertEqual(legacy_fix["status"], "completed")
            self.assertEqual(legacy_fix["station"], "completed")

    def test_doctor_skips_shipped_by_default_and_checks_with_all_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_gapped_maintenance(root / "docs" / "fixes" / "legacy-fix")
            _, _, probs = doctor.run_check(root, plugin_root=ROOT, all_runs=False)
            self.assertEqual(probs, [])
            _, _, all_probs = doctor.run_check(root, plugin_root=ROOT, all_runs=True)
            self.assertTrue(any("stage: 'diagnose'" in p for p in all_probs))

    def test_pipeline_orient_reports_and_lists_awaiting_retro(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_feature(root / "docs" / "features" / "shipped")
            write_gapped_maintenance(root / "docs" / "fixes" / "legacy-fix")
            write_feature(root / "docs" / "features" / "retroed",
                          retro_fm="users-observed: 0\nsignal-source: none\n")

            code, out = cli_contract.capture(pipeline.main, ["orient", str(root)])
            self.assertEqual(code, 0, out)
            self.assertIn("no active run(s)", out)
            self.assertIn("2 awaiting retro", out)
            self.assertNotIn("awaiting-retro:", out)

            code, out = cli_contract.capture(
                pipeline.main, ["orient", str(root), "--awaiting-retro"])
            self.assertEqual(code, 0, out)
            self.assertIn("awaiting-retro: feature:shipped", out)
            self.assertIn("awaiting-retro: maintenance:legacy-fix", out)
            self.assertNotIn("retroed", out)

            code, out = cli_contract.capture(
                pipeline.main, ["orient", str(root), "--awaiting-retro", "--json"])
            self.assertEqual(code, 0, out)
            model = json.loads(out)
            self.assertEqual(model["runs"], [])
            self.assertEqual(model["complete_skipped"], 3)
            self.assertEqual(model["awaiting_retro_count"], 2)
            self.assertEqual(
                sorted(r["ref"] for r in model["awaiting_retro"]),
                ["feature:shipped", "maintenance:legacy-fix"],
            )


if __name__ == "__main__":
    unittest.main()
