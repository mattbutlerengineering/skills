---
stage: architect
run: product | feature:<slug> | maintenance:<slug>
date: YYYY-MM-DD
# ux: skipped — <ux-reason from prd.md>   (only when UX Design was skipped)
# over-budget: <reason>                    (only above 1,500 words)
---

# Architecture: <title>

<!-- Every line is a decision, a contract, a cited fact or a check. Say each
     thing once; never restate the brief.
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

## Components

### <Component name>

- Owns: <one responsibility>
- Files: <create | modify | delete `path`>

## Data model

<!-- Omit when unchanged. -->

<Changed entities, fields and invariants only. Per access pattern: query, consistency.>

## Interfaces & contracts

<!-- Omit when unchanged. Answer `references/contract-questions.md` for each. -->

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

<!-- One row per PRD `AC-n`; do not copy its text. Maintenance run: one row per
     expected behaviour in `defect.md`. -->

| ID | Component | Check |
|---|---|---|
| <AC-n> | <name> | <test or command, and expected result> |

<!-- Add only when the trigger holds, else leave out:
## Rollout & rollback  — persisted data, a public contract or a deployed service changes.
## Behaviour changes   — one rule replaces another: input, old result, new result.
-->
