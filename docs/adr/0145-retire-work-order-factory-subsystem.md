# Retire the zero-traffic work-order and factory stamping subsystem

- Status: amended by ADR-0151
- Date: 2026-12-19

Supersedes ADR-0032, ADR-0033, ADR-0034, ADR-0035, ADR-0036, ADR-0041,
ADR-0044, ADR-0045, ADR-0047, ADR-0048, ADR-0049, ADR-0050, ADR-0053,
ADR-0055, ADR-0056, ADR-0057, ADR-0059, ADR-0060, ADR-0064, ADR-0065,
ADR-0067, ADR-0069, ADR-0070, ADR-0071, ADR-0072, ADR-0073, ADR-0074,
ADR-0077, ADR-0080, ADR-0084, ADR-0085, ADR-0086, ADR-0089, ADR-0090,
ADR-0091, ADR-0098, ADR-0099, ADR-0103, ADR-0104, ADR-0105, ADR-0106,
ADR-0107, ADR-0108, ADR-0112, ADR-0132, ADR-0133, ADR-0134, ADR-0136,
ADR-0137, ADR-0139, and ADR-0141. Amends ADR-0135 (the work-order
removal pace clause and `goal_metrics.py`'s shipped-prefix list).

## Context

Measured at `192bf07` on 2026-12-19:

- The product (`skills/`) is 97 files / 13,211 lines across 31 skills, of
  which 19 remain `draft`, 12 are `used-once`, and 0 are `battle-tested`
  in `LEDGER.md`.
- Around it sits 34,113 lines of `tools/`, 70,112 lines of `tests/`, and
  29,004 lines of mirrored payload under `factory/`. 48 of 67 Python
  modules in `tools/` are never referenced by any skill; 33 modules
  (50.8% of `tools/`) exist only for the work-order factory and Conductor.
- The work-order path has had zero live traffic since 2026-08 (ADR-0135).
  Of 43 registered processes in `docs/process-register.md`, 31 were
  flagged for sunset in `docs/factory/goal-metrics.jsonl` on 2026-12-15
  for having zero real catches in 60 days.
- Since ADR-0135 (2026-11-25), only 11 of 64 commits (17%) touched
  `skills/`, while `overhead_ratio` stayed at 48.6% (target `<= 30%`) and
  `escape_rate` read 73.5% primarily from mirrored `factory/templates/`
  tool fixes rather than skill defects.

## Decision

Execute ADR-0135's sunset rule decisively and retire the work-order,
factory-stamping, Conductor, and zero-catch detector subsystem from this
repository:

1. **Remove the mirrored payload and stamping machinery:** delete
   `factory/`, `tools/factory_init.py`, `skills/factory-init/`,
   `docs/standards.json`, and the `factory/templates/` prefix from
   `tools/goal_metrics.py` and `tools/release_due.py`.
2. **Remove the dead work-order, gate-detector, and Conductor tooling:**
   delete `tools/gates.py`, `tools/gates_selftest.py`, `tools/validator.py`,
   `tools/assembler.py`, `tools/budget_guard.py`, `tools/cost_ledger.py`,
   `tools/cost_report.py`, `tools/dashboard.py`, `tools/dashboard.html`,
   `tools/factory_config.py`, `tools/factory_roles.py`,
   `tools/gate_digest.py`, `tools/handoff.py`, `tools/human_gates.py`,
   `tools/label_sync.py`, `tools/orientation_pack.py`,
   `tools/plane_drift.py`, `tools/pr_body_preflight.py`,
   `tools/size_band_calibration.py`, `tools/standards_index.py`,
   `tools/sweeps.py`, `tools/work_queue.py`, `tools/charter_recorded.py`,
   `tools/charter_replay.py`, `tools/conductor*.py`, `skills/conduct/`,
   and their unit tests.
3. **Remove the sunset-flagged workflows and hooks:** delete
   `.github/workflows/{assembler,charter-replay,cost-report,design,gate-digest,sweeps}.yml`,
   `.github/PULL_REQUEST_TEMPLATE.md`, the `pr_body_preflight.py` hook in
   `.claude/settings.json`, and the obsolete factory routine protocols and
   KB pages.
4. **Keep the lean plugin core and its active checks:**
   - `skills/` (29 skills: `next`, the 10 stage skills, `capture`, and 17
     utility skills, with `doctor` focused on plugin-side verification)
     and `docs/pipeline-protocol.md`.
   - Active CI in `.github/workflows/validator.yml` (`check` +
     `check-on-head` for `release.yml`), running `make check`
     (`tools/lint.py`, `tools/kb.py drift`, `tools/run_tests.py`).
   - Active publishing workflows: `release.yml`, `npx-branch.yml`,
     `pages.yml`.
   - Active skill and evaluation tools (`protocol.py`, `knowledge_plane.py`,
     `cli.py`, `lint.py`, `kb*.py`, `md_claims.py`, `board.py`,
     `assembly_line.py`, `svg_check.py`, `launch_demo*.py`, `trace.py`,
     `decompose_signals.py`, `decompose_lessons.py`, `decompose_grade.py`,
     `eval_schema.py`, `eval_trends.py`, `trigger_eval.py`, `voice_grade.py`,
     `one_owner.py`, `fast_path.py`, `reviewer_verdict.py`,
     `worker_context.py`, `reap_worktrees.py`, `release_due.py`,
     `npx_bundle.py`, `goal_metrics.py`, `adr_status.py`, `run_tests.py`,
     `factory.py`).

## Consequences

- `overhead_ratio` drops sharply: no mirrored payload, no manifest
  checksum churn, no `gates.py`-triggered KB re-verify loop.
- `goal_metrics.py` measures actual plugin changes (`skills/`, plugin
  manifests, `docs/pipeline-protocol.md`, `output-styles/`, `vendor/`)
  instead of mirrored factory tools.
- `docs/process-register.md` moves every retired process to `## Retired`.
- Consumer repos that previously stamped the factory keep their local
  files unchanged; this repository no longer vends or updates stamped
  work-order scaffolds.
