# Delivery completes at Ship; Operate is post-launch

- Status: accepted
- Date: 2026-12-23

Amends ADR-0016, ADR-0021, ADR-0101, and ADR-0102. Orientation still
reads only the working tree (ADR-0100); `next_stage()` now also
short-circuits on a reached `release.md`, and `retro_pending()` tracks
which shipped runs still owe a post-launch retrospective.

## Context

Measured on `main` (`ad1505e` / `286ee8b`) on 2026-12-23:

- 78 of 109 run directories under `docs/features/` and `docs/fixes/`
  are reported as active even though **all 78 have already shipped**
  (`release.md` present, 0 `prepared`, 0 genuinely in flight):
  - 63 sit permanently at `operate`.
  - 15 sit permanently at `implement` (because `next_stage()`
    short-circuited on `retro.md` and `summary.md`, never on a reached
    `release.md`, so legacy runs with missing checkbox state resurfaced
    as unimplemented).
- That breaks every orientation surface once a repo ships more than a
  handful of runs:
  - `tools/pipeline.py orient` dumps 78 active runs.
  - `tools/assembly_line.py . --summary` reports
    `{"active": 78, "completed": 31, "attention": 0}` on the live
    factory floor.
  - `tools/board.py .` emits 3,322 lines of JSON for 78 shipped runs.
  - `tools/doctor.py .` reports 12 Tier-0 problems across 6 runs that
    all shipped in September 2026.
- Meanwhile `skills/operate/SKILL.md` tells users to "Let it breathe —
  return once there's real usage to reflect on", and `autorun` stops at
  Ship. Of the 19 post-ADR-0102 retros that were written, 13 (68%)
  recorded `users-observed: 0` just to close the run.

## Decision

1. **Delivery completes on a reached `release.md`.** In
   `tools/protocol.py`, `next_stage(run_dir)` returns `"complete"` when
   `_ship_reached(run_dir)` is true (`outcome: released`,
   `outcome: rolled-back`, or a legacy `release.md` with no `outcome:`),
   right after the `retro.md` and compacted `summary.md` checks.
   - `outcome: prepared` and unknown `outcome:` values still leave the
     run active at `ship` (ADR-0101 preserved).
   - A present `retro.md` still takes precedence: populated (or legacy)
     is `"complete"`, unpopulated is `"operate"` (ADR-0102 preserved).
2. **`stage_states()` keeps Operate `ahead` on delivery-complete runs.**
   When a run is complete via a reached `release.md` with no `retro.md`,
   `ship` is `"done"`, `operate` is `"ahead"` (available post-launch),
   no row is `"current"`, and any incomplete stage before `ship` stays
   `"missing"`.
3. **`retro_pending(run_dir)` exposes awaiting-retro runs without
   keeping them active.** `tools/pipeline.py orient` skips shipped runs
   from active discovery, reports `awaiting_retro_count`, and lists
   them when passed `--awaiting-retro`.
4. **Callers delegate to orientation.** `knowledge_plane.active_runs`,
   `board.py`, `assembly_line.py`, and `doctor.py` all keep delegating
   to `protocol.next_stage()` and `protocol.stage_states()`. Shipped
   runs move off the active board and factory floor into Completed
   (with no fabricated `operate` hop in `assembly_line.py` history).
5. **Operate remains available post-launch.** Run `operate` directly
   (or via `pipeline.py orient --awaiting-retro`) once real usage
   exists; it still owns `retro.md`, population counting, and
   compaction.

## Alternatives that lost

- **Require zero-signal retros at Ship time.** Codifies the exact
  ceremony that produced 68% `users-observed: 0` retros and adds
  overhead to every unattended run (against ADR-0135).
- **Backfill `retro.md` files onto the 78 shipped runs.** Treats the
  symptom in this repo while leaving the contradiction live for every
  new run and every adopter repo.
- **Hide `operate` runs only in `board.py` / `assembly_line.py`.**
  Splits "active" across multiple owners and leaves `/next`,
  `pipeline.py orient`, and `doctor.py` broken.

## Consequences

- On this repo, active runs drop from **78 to 0**, `assembly_line.py`
  moves from `active: 78, completed: 31` to `active: 0, completed: 109`,
  and `doctor.py` Tier-0 noise on shipped runs drops from **12 to 0**.
- `autorun` runs that stop after a reached `release.md` leave no
  permanent active litter; only a `prepared` release remains active.
- `tests/fixtures/orientation/release-done/expected` and
  `tests/fixtures/maintenance-orientation/release-done/expected` move
  from `operate` to `complete`, while `retro-unpopulated` continues to
  pin `operate`.
