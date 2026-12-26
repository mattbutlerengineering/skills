---
stage: architect
run: product | feature:<slug> | maintenance:<slug>
date: YYYY-MM-DD
# ux: skipped — <ux-reason from prd.md>   (only when UX Design was skipped)
# over-budget: <reason>                    (only above 1,500 words)
---

# Architecture: <title>

<!-- Every line is a decision, a contract, a cited fact or a check.
     Ambiguity mid-draft? Mark it inline at the exact clause:
     `[NEEDS CLARIFICATION: <question>]`. -->

## Approach

<Up to 80 words: the shape of the solution. Link the PRD; do not restate it.>

## Existing system

<!-- A file claim cites `path:line` and quotes that line; the checker compares
     them. Write `none: new repository` when there is no code yet. -->

| Fact | Evidence | Quote | Constrains |
|---|---|---|---|
| <caller, test pin, schema or limit this change touches> | <`path:line`, or command and result> | <text on that line> | <component> |

## Constraints

<!-- Every limit and exclusion the user, PRD, brief or standards state. Or: none -->

| Constraint | Source | Met by |
|---|---|---|
| <limit or exclusion, in their words> | <document or person> | <how the design respects it> |

## Components

### <Component name>

- Owns: <one responsibility>
- Files: <create | modify | delete `path`>

## Data model

<!-- Omit when unchanged. -->

<Changed entities, fields and invariants only. Per access pattern: query, consistency.>

## Interfaces & contracts

<!-- Omit when unchanged. Each interface answers, where it can happen: empty
     input; malformed input; boundary value; run twice; two at once; timeout
     or partial failure; untrusted data reaching a shell, path or credential. -->

### <Interface name>

```
<exact signature, endpoint or schema change>
```

| Condition | Caller sees |
|---|---|
| <valid input> | <exact output> |
| <invalid or boundary input> | <exact error> |
| <timeout or partial failure, if it crosses a process> | <result; safe to retry?> |

## Decisions & alternatives

| Decision | Rejected | Deciding evidence | ADR |
|---|---|---|---|
| <choice> | <alternative> | <fact or source; `docs/standards.json` slug if one applies> | <link, or none> |

## Assumptions

<!-- Every gap you filled without an answer or evidence, including performance
     and scale claims with no measurement. Or: none -->

| Assumption | If false |
|---|---|
| <what was assumed> | <what changes> |

## Acceptance criteria

<!-- Every component is named by a row here or by a decision; else cut it.
     One row per PRD `AC-n`, text copied exactly; a change goes to the PRD
     first. Maintenance run: one row per expected behaviour in `defect.md`. -->

| ID | WHEN / THEN | Component | Check |
|---|---|---|---|
| <AC-n> | <copied from the PRD> | <name> | <test or command, and expected result> |

<!-- Add only when the trigger holds, else leave out:
## Flow                — one Mermaid sequence diagram; a flow crosses 3+ components or a process.
## Rollout & rollback  — persisted data, a public contract or a deployed service changes.
## Behaviour changes   — one rule replaces another: input, old result, new result.
-->
