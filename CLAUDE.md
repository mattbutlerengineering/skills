# skills — agent notes

Idea-to-prod pipeline skills, vended as a Claude plugin. Artifacts are the
state: each stage skill reads/writes run artifacts (product runs at the
target repo's `docs/` root, feature runs under `docs/features/<slug>/`),
and `skills/next` routes by what exists. Spec: `docs/pipeline-protocol.md`.

## Goal

Deliver product outcomes faster, with higher quality, with more autonomy.
Every piece of work and every process must name the metric it moves; work
that moves none is declined, and process that protects none is removed.
Metrics (lead time, escape rate, unattended share, overhead ratio) and the
prioritization rule: ADR-0135.

## Verify (CI runs all four on every PR and every push to main)

- `python3 tools/run_tests.py` — the full suite, one `python3 -m unittest
  tests.<module>` child per module across `os.cpu_count()` workers
  (`-j N` overrides), longest-first from `tests/timings.json`
  (`--record` rewrites it after a clean run); exit 0 only when every
  module passes. `python3 -m unittest discover tests` is the same suite
  serially, and what a stamped repo runs.
- `python3 tools/lint.py` — exit 0 / output matching `lint: 0 problem(s)`
- `python3 tools/kb.py drift` — instruction-file drift in `CLAUDE.md`,
  `AGENTS.md`, `GEMINI.md`, `.claude/rules` and `.agents/rules`
  (dangling paths, roster tables, slash commands; ADR-0078), output
  matching `drift: 0 problem(s)`; root-only, a stamped repo's Makefile
  drops the line
  <!-- drift-ignore: GEMINI.md -->
- `python3 tools/gates.py && python3 tools/gates.py --selftest` — factory drift
  detectors (roster in `gates.py`'s module docstring; B skips locally
  without a PR event payload, but the selftest exercises it), output
  matching `gates: 0 problem(s)`

On demand only, never CI. Read a tool's entry in
`docs/on-demand-tools.md` before running it: the entry gives the
command, the exit codes and what the output is never evidence for.

- Real model runs, which cost money and need the `claude` CLI:
  `trigger_eval.py`, `charter_replay.py`, `claude plugin eval`.
- Free and offline, a review pre-pass and deliberately **not** a gate:
  `one_owner.py`, `decompose_signals.py`, `eval_trends.py`,
  `size_band_calibration.py`, `decompose_lessons.py`,
  `decompose_grade.py`, `voice_grade.py`, `svg_check.py`.
- `goal_metrics.py` needs `gh` (about a minute); free otherwise, and it
  writes only with `--append`.
- `reap_worktrees.py` needs `git`, `gh` and `lsof`; it is a dry run
  unless `--apply`.

## Hard conventions

- **Stdlib only.** Every script is standalone Python 3 standard library.
  No third-party dependencies.
- **Feature and fix branches never touch plugin manifest versions**
  (`.claude-plugin/plugin.json`, `.antigravity-plugin/plugin.json`,
  `.codex-plugin/plugin.json`; ADR-0095, ADR-0144). A wave's `chore(release)` PR bumps them once in lockstep after
  the wave lands, and a Conductor merge bumps them at merge step 3
  (`conductor_merge.bump_version`). Installed plugin caches refresh only
  when the version moves, so a payload-only wave still gets its release
  PR; the daily `release.yml` cuts and merges it when shipped paths
  changed (ADR-0143, `tools/release_due.py`); `lint.py` checks only that
  the field exists and that the three manifests agree.
- **Seam modules, everything else thin callers**: `protocol.py`
  (ADR-0021 — taxonomy, artifact table, frontmatter, next-stage),
  `eval_schema.py` (ADR-0022, ADR-0024 — all eval knowledge: routing
  eval-set shape/kinds/validation, output-eval record shape, results
  naming grammar), and the four factory seams (ADR-0037, ADR-0039,
  ADR-0040 — `knowledge_plane.py` typed-ID grammar + run walk, `cli.py`
  external-CLI + harness-IO conventions and the guarded local-file read
  (`read_file`, ADR-0075), `factory_config.py` factory.json
  reader/resolvers, `cost_ledger.py` cost-ledger shape), plus
  `human_gates.py` (ADR-0056 — what a gate is: its ledger name, its
  queue and passed labels, its digest heading, the label-event walk, and
  the stay partition into passed, rejected and bypassed (ADR-0137),
  which the digest and the miner read;
  ADR-0090 — the one timeline read, through the injected gh runner, and
  the open queues the digest and the dashboard render) and
  `plane_drift.py` (ADR-0060 — the ADR-0032 cross-plane drift rule the
  reconcile sweep files and the dashboard renders; `absent_is_drift` is
  the caller's claim about its own listing). A new shared module needs
  multiple real callers AND observed divergence between their copies —
  anticipated reuse doesn't qualify. It is mirrored into the payload iff
  a payload tool imports it: `plane_drift.py` is root-only because
  neither of its callers ships (ADR-0060).
- **Three skill kinds**: stage skills (own a run artifact, routed to by
  `next`), the `next` router, and utility skills (ADR-0023 —
  directly-invoked, own no artifact, never routed to; `protocol.py`
  `UTILITY_SKILLS`).
- **Problem-string contracts**: checkers/validators return lists of
  label-prefixed problem strings; callers print and exit nonzero. Tests
  assert the exact strings through public interfaces (see
  `tests/test_lint.py`).
- **Factory templates are checksum-pinned**: after any edit under
  `factory/templates/**` or to any root file in `factory_init.MIRRORS`
  (the authority on what is mirrored into the payload — root tools,
  workflows, and the Makefile, each through its entry's transform per
  ADR-0050; the stamped CODEOWNERS is authored, ADR-0141), run `python3 tools/factory_init.py update-manifest`
  and commit the manifest with the change. Detector E gates
  manifest↔payload; `tests/test_factory_init.py` pins payload↔root.
- **Dispatch mirrors one-way** (ADR-0032): never create a `WO-####` issue
  before its `breakdown.md` row exists.
- **Typed IDs live in run-artifact frontmatter** (`id: PRD-0001`), never a
  parallel `docs/prd/` tree (ADR-0004).
  <!-- drift-ignore: docs/prd/ -->

## Eval honesty (non-negotiable)

- `evals/results/` is append-only: dated snapshots, never rewritten.
- Never edit an eval definition to make a failing case pass.
- LEDGER maturity graduates only via a real run — never fabricate run or
  eval evidence. (ADR-0012, ADR-0019; details in `evals/README.md`.)

## Where things are decided

- `CONTEXT.md` — canonical vocabulary (use these terms in code and docs)
- `docs/adr/` — decisions; supersede with a new ADR, don't rewrite
- `LEDGER.md` — per-skill maturity, linked to eval evidence
- `docs/factory/improvement-routine.md` — the daily cloud routine's
  protocol (ADR-0044); tuned by PR, never edited by the routine itself
- `docs/factory/queue-groomer-routine.md`,
  `docs/factory/doc-gardener-routine.md` — the weekly roster routines'
  protocols (ADR-0044's pattern); queue groomer's trigger was the
  2026-09-29 pilot, and `factory-weekly-doc-gardener` has fired
  repeatedly since 2026-10-02 (journal #586) — each routine's own
  `## Trigger` section still awaits a human PR recording what this one
  confirms. The weekly retro/reflect routine was retired on 2026-11-25
  under ADR-0135's sunset rule (#2359; `docs/process-register.md`)
- `docs/factory/merge-train-routine.md` — the scheduled
  implement-queue pass over open PRs only (Phase 0 verdicts, Phase 3
  train) under `.claude/implement-queue.md` and ADR-0096; its trigger
  `factory-merge-train` exists (created 2026-10-15, every 4 hours)
- `docs/factory/hourly-improvement-routine.md` — the hourly
  self-merging improvement pass: one evidenced, S-sized process fix
  per run, from issue to PR to merge under `.claude/implement-queue.md`
  and ADR-0096; its trigger `factory-hourly-improvement` exists
  (created 2026-10-15, every hour)

## Issue tracking

GitHub issues are the only tracker (ADR-0083); beads is retired and its
notes are frozen in `docs/research/beads-memories-archive.md`.

- Work orders are mirrored one-way from `breakdown.md` rows with `wo:*`
  labels (ADR-0032, ADR-0035) — never hand-made.
- Any other task is a plain issue: `gh issue create` with a `type:*`
  label from the taxonomy (`factory/templates/.github/labels.json`) and
  no `wo:*` label — the reconcile sweep only judges issues that carry
  one (`plane_drift.reconcile_drift`). `gh issue list` is the queue;
  close an issue from the PR that fixes it (`Closes #N`).
- `docs/backlog.md` stays the advisory seed inbox (ADR-0029).
- Durable project knowledge goes to `docs/kb/` through the
  `knowledge-base` skill, not into an issue or a memory store.

<!-- BEGIN KB INDEX: generated by kb.py index; edit page summaries, not this block -->
## Knowledge base

Non-inferable project knowledge, one page per line. Read a page before changing what its line names.

- docs/kb/cross-pr-merge-hazards.md: Two PRs can each pass CI and fail together; per-PR CI cannot see it — test the pair with merge-tree before merging in sequence.
- docs/kb/gates-scan-every-doc.md: Detectors C and I scan every repo markdown, fences included; an example PRD/ADR/WO id or a sample link fails gates.
- docs/kb/main-unprotected.md: main has no branch protection or rulesets — ADR-0036's required checks are convention, and the ADR-0070 merge queue is off.
- docs/kb/manifest-regen.md: update-manifest hashes every file under factory/templates/; delete stray .orig/.rej first or they get checksum-pinned.
- docs/kb/pr-body-contract.md: A PR body needs a WO id or a "No work order:" line plus Closes #N; B skips locally, only the gh pr create hook catches it early.
- docs/kb/skills-repos-survey-2026-12-12.md: Survey of Pocock's skills, superpowers, spec-kit, anthropics/skills (2026-12-12): only lesson kept is a SKILL.md size guard, since implement-queue's Rules section sits past byte 20,000.
- docs/kb/software-factory-repos-survey.md: Five factory repos read 2026-12-12 (ralph, spec-kit, OpenSpec, BMAD, agent-orchestrator): one seeded (BMAD verification-gap review lens), rest declined with reasons; read before re-surveying.
- docs/kb/stamp-outside-payload.md: factory-init stamps CODEOWNERS, the Makefile, factory.json, labels.json, seeded ADRs and design docs outside FACTORY_OWNED; update never refreshes them, and only doctor checks most.
- docs/kb/unused-code-detection.md: knip on a real TS repo flagged 83 items, 8% false and ~6% removable; a name-based Python sweep here found 0 orphans. Declined as tool and gate (#2446).
- docs/kb/verification-survey-2026-12.md: How outside repos prove work done versus our verify stage and gates; ranked gaps (no automated vacuous-test canary, coarse kb staleness, env-vs-patch failures), each with its ADR-0135 metric.
<!-- END KB INDEX -->
