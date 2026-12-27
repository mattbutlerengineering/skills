# CI refuses a changed eval record, again

- Status: accepted (Owner, 2026-12-27)
- Date: 2026-12-27

Amends [ADR-0145](0145-retire-work-order-factory-subsystem.md): the check
of [ADR-0139](0139-eval-records-are-append-only-in-ci.md) comes back as
its own tool. Everything else ADR-0145 retired stays retired. The Owner
chose this in session ("Restore the check").

## Context

CLAUDE.md calls the append-only eval records non-negotiable. ADR-0139
enforced it after the 2026-11-20 offline audit rewrote one trigger record
to pass and deleted another while every check reported 0 problems. The
check was detector P in `gates.py`, and ADR-0145 deleted that file whole,
so from 2026-12-19 nothing enforced the rule.

## Decision

1. **`tools/eval_append_only.py` runs in `make check`,** so CI runs it on
   every PR. It fails when a file under `evals/results/` or
   `plugin-evals/records/` is rewritten, deleted or renamed. Adding one
   is silent.
2. **It diffs the working tree against the merge base with
   `origin/main`.** Detector P read the base from the PR event payload,
   which needed CI-only code and skipped every local run. The merge base
   gives the same answer in both, and shows an edit before it is pushed.
3. **A base it cannot find is a problem, never a pass.**

## Consequences

- A record that is wrong is superseded by a new dated one. A PR that has
  to touch an old one needs the Owner to merge it over the red check.
- A commit pushed straight to main is its own merge base, so it is not
  seen. Main is unprotected (docs/kb/main-unprotected.md), as under
  ADR-0139.
- `make check` needs `origin/main` in the clone. CI fetches full history.
- **Metric (ADR-0135):** escape rate. The process register carries the
  row, and its sunset rule applies.
