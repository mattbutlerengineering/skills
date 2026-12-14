# A daily workflow cuts the plugin release

- Status: accepted (Owner, 2026-12-13)
- Date: 2026-12-13

Amends ADR-0095's Consequences: the release PR is no longer cut by the
Owner at the end of a wave. Its decisions 1 (branches never bump) and 3
(a Conductor merge bumps at step 3) stand.

## Context

Installed plugin caches refresh only when `.claude-plugin/plugin.json`'s
version moves (ADR-0095). Between 0.29.0 (2026-11-24) and 2026-12-13, 57
commits landed, 27 of them touching shipped paths, and no install saw
any of it until the Owner noticed and a release PR was cut by hand. The
rule "the Owner cuts a release at the end of a wave" depends on someone
remembering; the metric it hurts is lead time (ADR-0135).

## Decision

1. `tools/release_due.py` decides whether a release is owed from git
   alone. The baseline is the newest commit that changed the version
   line, whoever made it. A release is owed when a commit since then
   touched `skills/`, `tools/`, `factory/`, `output-styles/`, `vendor/`
   or `.claude-plugin/`. The bump is minor when any such commit is a
   `feat`, else patch. A major bump stays a human decision.
2. `.github/workflows/release.yml` runs daily. When a release is owed it
   force-pushes one commit to `release/auto`, opens (or reuses) the PR
   with its own `Closes` issue, dispatches the validator for it, waits
   for `check` on the head, and squash-merges with
   `--match-head-commit`. A red check leaves the PR open and fails the
   job.
3. A hand-cut `chore(release)` PR stays allowed; the next run then finds
   nothing owed.

## Consequences

- An install is at most about a day behind main's shipped changes.
- The merge is the one automatic merge to main outside the Conductor and
  the queue, bounded to a two-line version diff plus the manifest
  regeneration, and gated on the same `check`. main has no branch
  protection (`docs/kb/main-unprotected.md`), so the gate is the
  workflow's own wait, not a required check.
- A daily run that fails (red check, merge conflict with a Conductor
  bump) shows as a red job; the next run recomputes from main.

## If rejected

Delete `release.yml` and `release_due.py`; releases go back to the
Owner's hand-cut `chore(release)` PR.
