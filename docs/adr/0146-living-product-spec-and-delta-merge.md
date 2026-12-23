# Lightweight living product spec and delta-merge convention

- Status: accepted
- Date: 2026-12-23

## Context

`docs/research/spec-driven-sdlc.md` shortlist #5 and
`docs/kb/software-factory-repos-survey.md` (2026-12-12) previously
deferred OpenSpec-style living specs because no observed consumer repo
showed staleness pain and OpenSpec's `archive.ts` merge engine carried
2,428 lines of concurrent-writer and rename-safety overhead.

Consumer repo `mattbutlerengineering` now exhibits that exact pain
(issue #2527, ADR-0135 metric **`goal:speed`** — lead time):

- **43 feature runs** (6.7 MB of markdown) under `docs/features/`, with
  no single current-state spec per capability.
- **7 overlapping Hospitality availability runs** (`availability-hub`,
  `availability-config-fold`, `availability-config-usability`,
  `availability-holidays-copy`, `availability-phone-tonight`,
  `availability-scenario-ux`, `availability-setup-hierarchy`).

Brownfield runs modifying an existing capability pay repeated multi-run
orientation cost to reconstruct current behavior from historical run
directories.

Historical survey notes (`docs/research/spec-driven-sdlc.md` and
`docs/kb/software-factory-repos-survey.md`) remain unedited dated
records; this ADR records the new consumer evidence and supersedes their
deferral of living specs.

## Decision

Adopt an opt-in, lightweight living product spec convention with zero
merge-engine machinery:

1. **Authored layout (`docs/spec/<product>/<capability>.md`).**
   Each living capability spec lives at exactly two levels beneath
   `docs/spec/`, with lowercase kebab-case `<product>` and
   `<capability>` names (`^[a-z0-9][a-z0-9-]*$`). It is authored
   current-truth documentation — not derived state and not a manifest,
   consistent with ADR-0004. Repos with no `docs/spec/` remain clean.
2. **Required sections and requirement IDs.**
   Each `<capability>.md` contains three `##` sections outside fenced
   code blocks:
   - `## Current shipped behavior` — concise statement of how the
     capability behaves in production today.
   - `## Invariants` — rules that must hold across changes.
   - `## Requirements` — unique `REQ-` entries (e.g. `REQ-001` or
     `REQ-AVAIL-01`, matching `^REQ-(?:[A-Z][A-Z0-9]*-)*\d+$`), each
     citing at least one safe repo-relative automated test path in
     backticks or a markdown link (e.g. `` `tests/test_availability.py` ``
     or `tests/availability_test.py::test_fallback`).
3. **UTF-8 byte cap: 16,384 bytes (16 KiB) per file.**
   16,384 bytes keeps a capability spec comfortably inside a single
   context read and below the 20,000-byte `SKILL.md` post-compaction
   ceiling (`tools/lint.py`), forcing growing capabilities to split into
   focused capability files instead of recreating a multi-megabyte
   archive.
4. **Optional `ADDED / MODIFIED / REMOVED` delta section in `prd.md`.**
   `skills/prd/TEMPLATE.md` includes an optional
   `## Spec deltas (optional)` section with `### ADDED`, `### MODIFIED`,
   and `### REMOVED` subsections. Runs that do not modify a living
   capability spec omit it.
5. **Manual/agent delta-fold at `ship` and `operate` (not a merge
   engine).**
   We explicitly decline to build an OpenSpec-style `archive.ts` merge
   engine, concurrent-writer lock, or automated rename resolver. At
   `ship` (post-release), when `prd.md` carries non-empty spec deltas,
   the agent edits the target `docs/spec/<product>/<capability>.md`
   directly and runs `tools/spec_lint.py`. At `operate`, the agent
   confirms those deltas match shipped behavior (folding any deferred or
   post-launch correction directly) and re-runs `tools/spec_lint.py`.
6. **Standalone stdlib validator (`tools/spec_lint.py`).**
   Follows the repo's problem-string contract (`spec-lint: ...`), exits
   `0` when clean or when `docs/spec/` is absent, exits `1` on problems,
   and validates nesting depth, kebab-case naming, UTF-8 decoding,
   the 16,384-byte UTF-8 budget, required sections, and unique
   `REQ-` IDs linked to automated test paths. Exposed via
   `tools/factory.py spec-lint` and kept outside `tools/lint.py` so the
   core plugin lint stays lean.

## Consequences

- Brownfield runs touching an existing capability read one ≤16 KiB
  current-state spec rather than mining overlapping historical run
  directories (`goal:speed`).
- Zero merge-engine maintenance overhead; `tools/spec_lint.py` is small,
  offline, and stdlib-only.
- Existing repos without `docs/spec/` see zero churn or new gate
  failures.
