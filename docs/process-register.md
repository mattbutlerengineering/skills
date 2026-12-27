# Process register

Every process this repo runs on itself, the ADR-0135 metric it protects,
and the last evidence that it caught something real. ADR-0135's sunset rule
reads this table: a process with no real catch for 60 days is a sunset
candidate, and the metrics run flags it for removal by one PR (with a
superseding ADR where an ADR exists). **Adding a process requires a row
here**, naming its metric.

| Process | What it is | Metric | Last real catch | Status |
|---|---|---|---|---|
| CI test suite (`tools/run_tests.py`) | The full unittest suite on every PR | quality | 2026-11-09, [#1611](https://github.com/mattbutlerengineering/skills/pull/1611): the npx bundle test failed, fixed by a follow-up commit in the PR | keep |
| `tools/lint.py` | Skill, plugin and protocol structure checks | quality | 2026-11-09, [#1611](https://github.com/mattbutlerengineering/skills/pull/1611): caught intermediate push drift | keep |
| `tools/kb.py drift` | Instruction-file drift in CLAUDE.md, AGENTS.md and rules | quality | 2026-12-19, ADR-0145: pins instruction files to live paths and skills | keep |
| `tools/eval_append_only.py` | Refuses a PR that rewrites or deletes an eval record (ADR-0151) | quality | 2026-11-20 audit rewrote one record and deleted another, before the check existed ([#2272](https://github.com/mattbutlerengineering/skills/issues/2272)) | keep |
| `validator.yml` check job | Runs suite, lint and kb drift on every PR and main push | quality | 2026-11-19, [#2071](https://github.com/mattbutlerengineering/skills/pull/2071) | keep |
| `release.yml` / `tools/release_due.py` | Cuts and merges the plugin version bump when shipped paths changed | speed | 2026-12-13: 27 shipped commits sat 19 days unreleased until a hand-cut PR | keep |
| `npx-branch.yml` | Rebuilds the `npx` install branch on release | speed | publishes (not a check) | keep |
| `pages.yml` | Publishes the assembly line page | speed | publishes (not a check) | keep |
| implement-queue review gate | A distinct reviewer scores each queue PR (`tools/reviewer_verdict.py`) | quality | 2026-11-15, findings on #1829 filed as [#1833](https://github.com/mattbutlerengineering/skills/issues/1833), fixed by [#1847](https://github.com/mattbutlerengineering/skills/pull/1847) | keep |
| Post-wave regression review | An independent agent reviews a wave's merges | quality | 2026-11-21, [#2268](https://github.com/mattbutlerengineering/skills/issues/2268): two regressions, fixed by [#2269](https://github.com/mattbutlerengineering/skills/pull/2269) | keep |

## Retired

- 2026-11-25, Retro/reflect routine (journal #587): no real catch in 60
  days, all 9 runs propose-only (#2359).
- 2026-11-25, `toolsmith-mine.yml` and its queue (#294): no real catch in
  60 days, the queue untouched since 2026-08-21 (#2360).
- 2026-11-25, this repo's `.github/CODEOWNERS`: no real catch, and main
  is unprotected, so it enforced nothing. (ADR-0141, #2361).
- 2026-12-19, work-order and factory stamping subsystem (ADR-0145):
  `gates.py` (detectors A–P and `--selftest`), `validator.yml` review
  and lifecycle jobs, `tools/pr_body_preflight.py`, `assembler.yml`,
  `charter-replay.yml`, `cost-report.yml`, `design.yml`,
  `gate-digest.yml`, `sweeps.yml`, `tools/label_sync.py`,
  `tools/human_gates.py`, `tools/factory_init.py`, `factory/`,
  `tools/conductor*.py`, `skills/factory-init/`, `skills/conduct/`,
  pairwise merge test, and the factory cloud routine protocols (daily
  improvement, hourly improvement, merge train, queue groomer, doc
  gardener) — zero live work-order traffic since 2026-08 and 31
  processes flagged for sunset in `docs/factory/goal-metrics.jsonl`.
