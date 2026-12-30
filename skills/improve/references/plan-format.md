# Self-contained plan format (`plans/NN-<slug>.md`)

A plan written by `improve` is read by a **cheaper or weaker executor**
working without the planner's session context. If the executor has to
re-research the codebase to figure out what to touch, the plan failed.

## Naming and numbering

- Write plans under `plans/` at the target repo root:
  `plans/01-<slug>.md`, `plans/02-<slug>.md`, ... (zero-padded priority
  order, lowercase kebab-case slug).
- Inspect any existing files in `plans/` first. Do not overwrite an
  unrelated plan; continue numbering after the highest existing prefix or
  confirm with the user if updating an existing plan.

## Required template

```markdown
# <Imperative title>

- **Plan:** `plans/NN-<slug>.md`
- **Category:** `<one of the 11 categories>`
- **Priority:** `<P1 | P2 | P3>`
- **Repo root:** `<absolute path>`
- **Base commit:** `<short SHA from git rev-parse --short HEAD>`
- **Impact:** `<what concrete defect, cost, or risk this removes>`

## Problem and reproduced evidence

State the exact failing behavior, risk, or inefficiency with file:line
citations and the exact command + output that reproduced it at
`<base_commit>`.

## Exact scope

### Files to change
- `path/to/test_file` — add/update `<TestName>` covering ...
- `path/to/source_file` — modify `<symbol>` to ...

### Non-goals
- Explicitly list what the executor must NOT touch (adjacent refactors,
  version bumps, unrelated failing tests, formatting-only diffs).

## Ordered TDD steps

1. **RED:** Write failing test(s) in `path/to/test_file` asserting
   `<exact expected behavior>`. Run `<test command>` and confirm it fails
   for the expected reason.
2. **GREEN:** Make the minimal change in `path/to/source_file` (`<symbol>`)
   described below:
   - `<exact contract, edge cases, error handling, return shape>`
   Run `<test command>` and confirm it passes.
3. **REFACTOR (only if needed):** Trim dead code introduced by the change
   while keeping the diff minimal.

## Verification commands

List every command verbatim with its expected exit code and key output:

```sh
<test command>       # expect exit 0
<lint/type command>  # expect exit 0
<smoke command>      # expect <specific line or exit code>
```

## Pitfalls and stop conditions

- Known traps (encoding, permissions, lockstep files, generated outputs,
  sandbox limits).
- **Stop and hand back** instead of improvising if:
  - a file or symbol named above does not match `<base_commit>`,
  - a verification command fails twice after a targeted fix,
  - the fix requires changing files outside **Exact scope**, or
  - a design choice arises that this plan did not make.
```

## Plan quality bar

Before returning the summary, check every emitted plan:

- Zero "explore the repo to find..." or "update callers as appropriate"
  placeholders — name the exact callers found during planning.
- Zero secret values (name environment variables and stores only).
- Every path, symbol, and verification command was checked at
  `<base_commit>`.
- Strict TDD order: failing test before implementation.
