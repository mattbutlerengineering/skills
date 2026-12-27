---
summary: knip on a real TS repo flagged 83 items, 8% false and ~6% removable; a name-based Python sweep here found 0 orphans. Declined as tool and gate (#2446).
sources: tools/lint.py#CHECKERS, tools/one_owner.py#groups, docs/on-demand-tools.md, docs/adr/0135-project-goal-and-prioritization.md
verified: 5ebe36c6
related: verification-survey-2026-12
checked-against: knip 6.55.0 with zero config on a depth-1 clone of eat-sheet.com at 7853f09 (pnpm install, 442 tracked files, every item checked by hand); a throwaway reference sweep over this repo's 1844 tracked files at 1520344; not a repo with a knip config
---

# Unused-code detection: measured, declined as a tool or gate

Issue #2446 asked whether to detect unused code and files mechanically.
Decision: no new tool and no gate. Nothing here moves a metric
(ADR-0135) that the checks already in place do not.

## knip on eat-sheet (zero config)

83 items: 9 unused files, 2 devDependencies, 1 unresolved import, 36
unused exports, 35 unused exported types. Each was checked against the
tree.

- **False positives, 5 files (56% of the file list).** `.claude/helpers/hook-handler.cjs`
  is a hook command in `.claude/settings.json`; the four helpers beside it
  are loaded by `safeRequire(path.join(helpersDir, ...))`, which no static
  import graph sees. Two more files (`scripts/acmm/backfill-metrics.js`,
  `scripts/pr-metrics.mjs`) are manual scripts named only in prose and a
  policy file: intentional, undeclared entry points. 7 of 83 is 8%.
- **True and removable, 5 items:** `src/client/components/acmm/dashboard.tsx`,
  the dead barrel `src/client/features/onboarding/index.ts`, devDependencies
  `@eslint/js` and `lighthouse` (the Lighthouse spec drives CDP by hand), and
  the hook `useVenueTheme`. That is about 6% of the report.
- **True but trivial, 70 items:** exports and types whose code is live and
  only the `export` keyword (or a barrel re-export that callers bypass by
  importing the deep path) is unused. Acting on them removes no code.
- **1 unresolved import:** a JSDoc `import("./evals/schema.js")` type
  comment naming a file that does not exist. Real, harmless.
- knip exited 2 and printed `Error loading .github/workflows/merge-queue.yml
  (Unexpected alias ...)` while still producing a report, so its exit code
  cannot back a gate on a repo with an unusual workflow file.

Reading: the file list is where the value and the false positives both
live; the export list is noise unless a repo opts in. Dynamic loads and
hook commands are the blind spot, and a stamped repo's `.claude/` has
many.

## Reference sweep for this repo

A stdlib sweep (AST imports plus a name mention in any tracked text
file, over `tools/*.py`, `tests/*.py`, `skills/*/{references,assets}/*`,
`docs/{kb,research}/*.md`) ran in about 28s wall. It found 0 orphan
tools, tests-only tools or assets. Its only hits were 4 point-in-time
`docs/research/` notes, unreferenced by design. A planted orphan was
caught, so the zero is not a dead sweep. It cannot see an unused
function, only an unreferenced file.

A throwaway function-level pass on 2026-12-27 filled that gap once: a
reachability walk over every top-level name in `tools/*.py`, with tests
not counted as callers. ADR-0145 had deleted the callers of 12 helpers,
which with their private parts came to about 350 lines that only tests
kept alive; they were removed. Three names it still reports are contracts
that tests pin on purpose (`fast_path.gate_globs`,
`protocol.STAGE_STATES`, `protocol.RETRO_POPULATION_FIELDS`). Worth
repeating by hand after a large removal, not as a gate.

Overlap: `tools/lint.py` (`named_files`) and `kb.py drift` already catch
the opposite direction, a dangling reference.
`one_owner.py` is blind to `tests/`; the sweep did not change that.

## If this is ever built

- Carrier: review pre-pass listed in `docs/on-demand-tools.md`, never CI
  (false positives would colour main red).
- Allowlist: a marker beside the entry point, in the `# one-owner:` style
  (reason required), with `docs/research/` exempt by directory.
- For a stamped TS repo, knip belongs in `skills/lean`'s sweep as a hint
  to run with a config that lists hook commands, `scripts/` and dynamic
  `require` paths as entries. Not a factory gate.
