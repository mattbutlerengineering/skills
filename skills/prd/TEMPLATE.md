---
stage: prd
run: product | feature:<slug>
date: YYYY-MM-DD
ux: required | not-applicable
# ux-reason: <one-line rationale>   (only when ux is not-applicable)
---

# PRD: <title>

<!-- Ambiguity mid-draft? Mark it inline at the exact clause:
     `[NEEDS CLARIFICATION: <question>]`. The clarify pass resolves every
     marker before the PRD's approval gate. -->

## Problem statement

<The problem from the user's perspective. Inherit and sharpen idea.md.>

## Solution

<The solution from the user's perspective — what exists when this ships.>

## Actors

- **<Actor>** — <who they are in one line>

## User stories

1. As a <actor>, I want <feature>, so that <benefit>.

## Success criteria

<!-- One trigger and one observable result each, in the user's terms. Cover
     edge cases and failure modes, each with its own ID. IDs are never reused
     or renumbered. -->

- [ ] **AC-1** WHEN <actor does something> THEN <observable result>
- [ ] **AC-2** WHEN <edge case or failure> THEN <what the actor sees>

## Out of scope

- <Real exclusions someone might reasonably have expected in scope.>

## Open questions

- <Question> — <who/what can answer it>

## Spec deltas (optional)

<!-- Omit when this run does not change a living capability spec under
     docs/spec/<product>/<capability>.md (ADR-0146). -->

### ADDED

- **REQ-001**: <new shipped behavior> — `<test-path>`

### MODIFIED

- **REQ-001**: <updated shipped behavior> — `<test-path>`

### REMOVED

- **REQ-001**: <retired behavior and reason>
