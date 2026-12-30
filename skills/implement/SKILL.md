---
name: implement
description: Use when a breakdown exists and it's time to write code — working through work items test-first, checking them off as acceptance criteria are met — or when the user says to start building, start coding, or start working through the breakdown.
metadata:
  author: Matt Butler
---

# Implement

Work through the run's breakdown item by item, test-first — `breakdown.md`,
or in a maintenance run with `re-entry: implement` every unfenced
checkbox in `defect.md`, whatever section holds it (see "Where the
breakdown lives" under the protocol's "Maintenance-run orientation"
section). This stage produces no
document — the code is the artifact, and progress is the checkboxes.

## Process

1. Read only these sections of `../idea-to-prod-runtime/docs/pipeline-protocol.md`:
   "Runs and run directories", "Soft gating", and
   "Maintenance-run orientation"
   (do not load the whole file; read another section when a step names
   it).

2. **Soft gate.** Predecessor artifact: `breakdown.md` — or, in a
   maintenance run with `re-entry: implement`, `defect.md` with its
   `## Work items`; never backfill a `breakdown.md` there, the router reads
   only `defect.md`'s boxes. Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py gate <run-dir> implement`.
   If missing, apply soft gating (for a trivial change, the backfill can be a three-item
   breakdown — but make the items and criteria real).

3. **Pick the next item.** Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py next-item <run-dir>`
   to list checked/total progress and unblocked items. First rewrite
   each line it calls `not read as a work item` as a `- [ ]` item (`- [x]`
   when done), or put its brackets in backticks when it is no work item.
   Honor the user's requested scope and blockers; otherwise take the first
   unchecked item whose blockers are all checked. Ask only if the order
   changes a user-visible decision.

4. **Per item, test-first:**
   - Take one observable behavior at a time. Use the fastest existing
     public interface that exercises the contract. Derive the expected
     result from the criterion or a worked example, not the code under test.
   - Run that test alone. See the missing behavior fail; a broken fixture,
     missing dependency or zero tests isn't red.
   - Before writing the implementation, climb `lean`'s ladder in
     `../lean/references/ladder.md` and stop at the first rung that holds.
     Lean's floor is never cut: validation where untrusted input enters,
     error handling that prevents data loss, security controls,
     accessibility basics, anything the user explicitly asked for. A
     deliberate shortcut with a known ceiling carries a comment starting
     `lean:` that names the ceiling and what would trigger the upgrade;
     that marker is the record, so nothing about the ladder goes into
     `breakdown.md`.
   - Write the minimum implementation that passes, matching the
     architecture's contracts and the codebase's existing style.
   - **When `prd.md` says `ux: required` and the item edits a user-facing
     surface**, read `../polish/SKILL.md` (step 5's accessibility floor and
     named blockers) and `../polish/references/tells.md` before writing UI
     code, and check the built surface against them once after. (`polish`
     stays a utility skill — never run a full polish pass here.)
   - Rerun the test, then repeat for the next behavior. Refactor only on
     green. Run affected tests and their callers' checks on the final edit.
   - Check the item off where it lives (`breakdown.md`, or its checkbox
     in `defect.md`).
   - If the item carries a `(tracker: #NNN)` reference, close the mirrored
     issue via the harness's issue tooling when you check it off. Items
     with no tracker reference close nothing — a run without a tracker
     mirror is unchanged.

5. **Log deviations.** When reality disagrees with the breakdown — an item splits,
   a contract needs adjusting — log it dated under `breakdown.md`'s Notes. A
   design-level disagreement routes back to Architect, not around it — in
   a `re-entry: implement` maintenance run that means rewriting
   `defect.md` to `re-entry: architect` and carrying its open items into
   the new `breakdown.md`, or the router keeps reading `defect.md`'s
   boxes and never sees the new chain. When
   the code departs from a contract in `architecture.md`, edit that
   contract in the same commit; add no amendment section. If a readable
   design names that file as its `source`, update it in that commit too,
   following
   `../architect/references/readable-design.md`:
   re-apply its "Whether to write it" to the changed content. For a
   deviation from `architecture.md`, read the protocol's "When to write an
   ADR" section; one that passes its test gets an ADR (superseding or
   amending one it contradicts), cited from the Notes entry — never a
   silent divergence.

6. **Hand off.** Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py next-item <run-dir>`
   (and `python3 <this skill's directory>/../idea-to-prod-runtime/tools/lean_markers.py` if any
   `lean:` comments were added). When every checkbox is checked (a box inside a fenced
   code block, or not followed by whitespace, is not a work item), the
   stage is complete; next
   stage is Verify. Commit the artifact on the run's branch — the
   protocol's "Commit at the stage boundary" section owns the rule and the
   commit subject.

## Optional companion tools

`implement` works fully on a bare install — nothing below is required.
When already installed, these optional tools cut lookup churn and make
large refactors safer:

- **`context7`** ([`upstash/context7`](https://github.com/upstash/context7)):
  verify exact API signatures and breaking changes before writing code.
- **`codegraph`** ([`colbymchenry/codegraph`](https://github.com/colbymchenry/codegraph))
  or CLI-first **`ripwire`** ([`redhat-et/ripwire`](https://github.com/redhat-et/ripwire)):
  locate symbol definitions and callers cheaply without reading entire
  modules into context.
- **`serena`** ([`oraios/serena`](https://github.com/oraios/serena)):
  LSP-accurate symbol navigation and cross-file renames for heavy
  refactors. Scope per-project and keep `execute_shell_command` disabled
  where the harness already provides shell access.
- **`tdd-guard`** ([`nizos/tdd-guard`](https://github.com/nizos/tdd-guard)):
  MIT PreToolUse hook enforcing red-green-refactor TDD mechanically.
  **Caveat (observed):** relies on model judgement rather than a
  deterministic rule and blocked a compliant edit twice in evaluation —
  adopt only if you accept occasional false blocks.
- **`ts-morph`** ([`dsherret/ts-morph`](https://github.com/dsherret/ts-morph)):
  MIT (`RUN`) TypeScript Compiler API wrapper for deterministic AST
  codemods and batch TS/JS refactors (pairs with `serena` for interactive
  LSP edits).
- **`TokenEconomizer`** ([`microsoft/TokenEconomizer`](https://github.com/microsoft/TokenEconomizer)):
  MIT (`RUN`) zero-dependency Python 3.10+ stdlib plugin adding
  `envfacts` micro-skills, tool pruning, and per-turn failure-loop nudges
  (state in `~/.tokeneconomizer`, `0o700`; hooks fail open).
- **`xerj`** ([`xerj-org/xerj`](https://github.com/xerj-org/xerj), Apache-2.0 engine, `REVIEW`):
  Tier-2 single-binary Rust local multi-format search & MCP server (set
  `XERJ_DISABLE_FEEDBACK=true`; release-only Query-1/1.5 model crates are
  proprietary).

**Fallback:** use standard repository search and editor tools.

## Rules

- Surgical scope: touch only what the current item requires. Adjacent smells
  get logged, not fixed.
- When an item moves code into a different module, re-read every moved
  comment and the receiving module's docstring — especially any list of
  what it owns — against the new home.
- Never check an item whose acceptance criterion you didn't actually verify.
- Commit at item boundaries with messages naming the item, so the history
  reads like the breakdown.
- Stuck twice on the same item? Stop and re-read the architecture — the bug
  is often upstream of the code.

## Installed by the skills CLI

This copy came from this repo's `npx` branch. The plugin root these
steps name is the sibling folder `../idea-to-prod-runtime/`, which holds the
pipeline protocol, `CONTEXT.md`, and every tool under `tools/`. Where a
step runs a tool from the plugin root, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/<tool>.py`. Two
plugin features are absent: the `/idea-to-prod:<skill>` names (use
`/<skill>`) and the house-voice output style.
