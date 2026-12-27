# skills — agent notes

Idea-to-prod pipeline skills, vended as a multi-harness plugin. Artifacts are
the state: each stage skill reads/writes run artifacts (product runs at the
target repo's `docs/` root, feature runs under `docs/features/<slug>/`,
maintenance runs under `docs/fixes/<slug>/`), and `skills/next` routes by what
exists. Spec: `docs/pipeline-protocol.md`.

## Goal

Deliver product outcomes faster, with higher quality, with more autonomy.
Every piece of work and every process must name the metric it moves; work
that moves none is declined, and process that protects none is removed.
Metrics (lead time, escape rate, unattended share, overhead ratio) and the
prioritization rule: ADR-0135. The zero-traffic work-order and factory
stamping subsystem was retired under ADR-0145.

## Verify (CI runs all four on every PR and every push to main)

- `python3 tools/run_tests.py` — the full suite, one `python3 -m unittest
  tests.<module>` child per module across `os.cpu_count()` workers
  (`-j N` overrides), longest-first from `tests/timings.json`
  (`--record` rewrites it after a clean run); exit 0 only when every
  module passes.
- `python3 tools/lint.py` — exit 0 / output matching `lint: 0 problem(s)`
- `python3 tools/kb.py drift` — instruction-file drift in `CLAUDE.md`,
  `AGENTS.md`, `GEMINI.md`, `.claude/rules` and `.agents/rules`
  (dangling paths, roster tables, slash commands; ADR-0078), output
  matching `drift: 0 problem(s)`
  <!-- drift-ignore: GEMINI.md -->

- `python3 tools/eval_append_only.py` — an eval record this branch
  rewrites or deletes, against its merge base with `origin/main`
  (ADR-0151), output matching `eval-append-only: 0 problem(s)`

On demand only, never CI. Read a tool's entry in
`docs/on-demand-tools.md` before running it: the entry gives the
command, the exit codes and what the output is never evidence for.

- Real model runs, which cost money and need the `claude` CLI:
  `trigger_eval.py`, `claude plugin eval`.
- Free and offline, a review pre-pass and deliberately **not** a gate:
  `one_owner.py`, `test_canary.py`, `decompose_signals.py`,
  `eval_trends.py`, `decompose_lessons.py`, `decompose_grade.py`,
  `voice_grade.py`, `svg_check.py`.
- `permission_canary.py` runs the installed harness binaries in a
  temporary directory; no model call.
- `goal_metrics.py` needs `gh` (about a minute); free otherwise, and it
  writes only with `--append`.
- `reap_worktrees.py` needs `git`, `gh` and `lsof`; it is a dry run
  unless `--apply`.

## Hard conventions

- **Stdlib only.** Every script is standalone Python 3 standard library.
  No third-party dependencies.
- **Feature and fix branches never touch plugin manifest versions**
  (`.claude-plugin/plugin.json`, `.antigravity-plugin/plugin.json`,
  `.codex-plugin/plugin.json`; ADR-0095, ADR-0144). The daily
  `release.yml` workflow bumps them once in lockstep when shipped paths
  changed (ADR-0143, `tools/release_due.py`); `lint.py` checks only that
  the field exists and that the three manifests agree.
- **Seam modules, everything else thin callers**: `protocol.py`
  (ADR-0021 — taxonomy, artifact table, frontmatter, next-stage),
  `eval_schema.py` (ADR-0022, ADR-0024 — all eval knowledge: routing
  eval-set shape/kinds/validation, output-eval record shape, results
  naming grammar), `knowledge_plane.py` (ADR-0037, ADR-0039 — typed-ID
  grammar + run walk), and `cli.py` (ADR-0037, ADR-0040, ADR-0075 —
  external-CLI + harness-IO conventions and guarded local-file read). A
  new shared module needs multiple real callers AND observed divergence
  between their copies — anticipated reuse doesn't qualify.
- **Three skill kinds**: stage skills (own a run artifact, routed to by
  `next`), the `next` router, and utility skills (ADR-0023 —
  directly-invoked, own no artifact, never routed to; `protocol.py`
  `UTILITY_SKILLS`).
- **Problem-string contracts**: checkers/validators return lists of
  label-prefixed problem strings; callers print and exit nonzero. Tests
  assert the exact strings through public interfaces (see
  `tests/test_lint.py`).
- **Typed IDs live in run-artifact frontmatter** (`id: PRD-0001`), never a
  parallel `docs/prd/` tree (ADR-0004).
  <!-- drift-ignore: docs/prd/ -->

## Eval honesty (non-negotiable)

- `evals/results/` is append-only: dated snapshots, never rewritten
  (CI-enforced, ADR-0151).
- Never edit an eval definition to make a failing case pass.
- LEDGER maturity graduates only via a real run — never fabricate run or
  eval evidence. (ADR-0012, ADR-0019; details in `evals/README.md`.)

## Where things are decided

- `CONTEXT.md` — canonical vocabulary (use these terms in code and docs)
- `docs/adr/` — decisions; supersede with a new ADR, don't rewrite
- `LEDGER.md` — per-skill maturity, linked to eval evidence
- `docs/process-register.md` — active and retired repo processes under ADR-0135

## Issue tracking

GitHub issues are the only tracker (ADR-0083); beads is retired and its
notes are frozen in `docs/research/beads-memories-archive.md`.

- `gh issue list` is the queue; close an issue from the PR that fixes it
  (`Closes #N`).
- `docs/backlog.md` stays the advisory seed inbox (ADR-0029).
- Durable project knowledge goes to `docs/kb/` through the
  `knowledge-base` skill, not into an issue or a memory store.

<!-- BEGIN KB INDEX: generated by kb.py index; edit page summaries, not this block -->
## Knowledge base

Non-inferable project knowledge, one page per line. Read a page before changing what its line names.

- docs/kb/cross-pr-merge-hazards.md: Two PRs can each pass CI and fail together; per-PR CI cannot see it — test the pair with merge-tree before merging in sequence.
- docs/kb/firstmate-evaluation.md: Evaluation of kunchenguid/firstmate (ed7ea46): declined runtime/watcher/teardown imports; harness quirks overlap #2532, rest lack ADR-0135 evidence here.
- docs/kb/main-unprotected.md: main has no branch protection or rulesets — ADR-0036's required checks are convention, and the ADR-0070 merge queue is off.
- docs/kb/skills-repos-survey-2026-12-12.md: Survey of Pocock's skills, superpowers, spec-kit, anthropics/skills (2026-12-12): lesson kept — SKILL.md 20 KB guard now enforced (implement-queue trimmed to 15.6 KB in #2571).
- docs/kb/software-factory-repos-survey.md: Five factory repos read 2026-12-12 (ralph, spec-kit, OpenSpec, BMAD, agent-orchestrator): one seeded (BMAD verification-gap review lens), rest declined with reasons; read before re-surveying.
- docs/kb/unused-code-detection.md: knip on a real TS repo flagged 83 items, 8% false and ~6% removable; a name-based Python sweep here found 0 orphans. Declined as tool and gate (#2446).
- docs/kb/verification-survey-2026-12.md: How outside repos prove work done versus our verify stage and gates; ranked gaps (no automated vacuous-test canary, coarse kb staleness, env-vs-patch failures), each with its ADR-0135 metric.
<!-- END KB INDEX -->
