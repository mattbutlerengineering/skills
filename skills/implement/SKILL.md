---
name: implement
description: Use when a breakdown exists and it's time to write code — working through work items test-first, checking them off as acceptance criteria are met — or when the user says to start building, start coding, or start working through the breakdown.
metadata:
  author: Matt Butler
---

# Implement

Work through the run's breakdown item by item, test-first — `breakdown.md`,
or in a maintenance run with `re-entry: implement` every unfenced
checkbox in `defect.md`, whatever section holds it (the protocol's
"Where the breakdown lives"). This stage produces no
document — the code is the artifact, and progress is the checkboxes.

## Process

1. Read `../../docs/pipeline-protocol.md` for run discovery and gating.

2. **Soft gate.** Predecessor artifact: `breakdown.md` — or, in a
   maintenance run with `re-entry: implement`, `defect.md` with its
   `## Work items`; never backfill a `breakdown.md` there, the router reads
   only `defect.md`'s boxes. Run
   `python3 <this skill's directory>/../../tools/pipeline.py gate <run-dir> implement`.
   If missing, apply soft gating (for a trivial change, the backfill can be a three-item
   breakdown — but make the items and criteria real).

3. **Pick the next item.** Run
   `python3 <this skill's directory>/../../tools/pipeline.py next-item <run-dir>`
   to list checked/total progress and unblocked items whose blockers are all
   checked. Confirm the pick with the user if several are eligible.

4. **Per item, test-first:**
   - Turn the item's acceptance criterion into a failing test at the highest
     seam the codebase offers (prefer existing test seams over new ones).
   - Watch it fail for the right reason.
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
   - Refactor with the tests green.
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
   boxes and never sees the new chain. A
   deviation from `architecture.md` that passes the protocol's "When to
   write an ADR" test gets an ADR (superseding or amending one it
   contradicts), cited from the Notes entry — never a silent divergence.

6. **Hand off.** Run
   `python3 <this skill's directory>/../../tools/pipeline.py next-item <run-dir>`
   (and `python3 <this skill's directory>/../../tools/lean_markers.py` if any
   `lean:` comments were added). When every checkbox is checked (a box inside a fenced
   code block, or not followed by whitespace, is not a work item), the
   stage is complete; next
   stage is Verify. Commit the artifact on the run's branch — the
   protocol's "Commit at the stage boundary" section owns the rule and the
   commit subject.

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
