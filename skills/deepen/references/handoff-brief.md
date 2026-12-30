# The hand-off brief

Step 6 ends in a brief for one chosen candidate. Write it for the weakest
plausible executor: a different, cheaper agent with no memory of this
review. Everything it needs is in the brief, and everything in the brief
comes from files you opened yourself, never from an explorer's report.

It goes where the repo already puts work: a `capture` condition brief, a
plain issue, or a `docs/backlog.md` seed. It is not a file of its own.

## Sections, in order

1. **Title** — what will be true after: "One interface for order intake".
2. **Stamp** — `git rev-parse --short HEAD` the brief was written at. An
   executor that finds the cited code moved stops and reports (see STOP).
3. **Why** — the problem in glossary terms, one short paragraph, and the
   metric or test it improves (leverage, locality, a simpler test).
4. **Current state** — the interface as it reads today, with the real
   excerpts and `file:line` ranges, and the call sites enumerated: count,
   list, and what each does.
5. **Target interface** — the interface agreed in step 5: signatures plus
   the invariants, ordering and error modes. Its seam, its adapters, and
   where each adapter is constructed.
6. **Commands** — the exact test, lint and typecheck commands, from recon.
7. **Steps** — ordered, each with its own verification command and the
   output expected. The test-ordering rule fixes the order: new tests at
   the intended interface first, against today's code; the deepening; then
   the old shallow-module tests deleted in the same change, and the diff
   says which coverage moved where.
8. **Scope** — files in scope, files out of scope, and the neighbours that
   look related and must not be touched.
9. **Done when** — commands and expected results, not "works correctly".
10. **STOP conditions** — where the executor halts and reports instead of
    improvising: the cited code has moved, a caller cannot be written
    against the agreed interface, a test needs the old internals, the
    baseline is red before any change.
11. **Maintenance note** — what later changes interact with this module,
    and what to watch in review.

## Quality bar

- No reference to this conversation, the report, or another brief.
- A secret value never appears; cite `file:line` and kind only.
- Every step has a command. Every command has an expected result.
- A design the real callers cannot use is not a brief; it is a proposal to
  change the callers, and the brief says so and prices it.
