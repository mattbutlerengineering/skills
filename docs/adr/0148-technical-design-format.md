# A technical design is decisions, contracts, cited facts and checks

- Status: amended by ADR-0149
- Date: 2026-12-25

## Context

Measured over the 51 `architecture.md` files under `docs/` on 2026-12-25:

- Median 2,222 words, p90 5,073, longest 13,782; 11 cite a `path:line`.
- Decompose recorded design gaps in 2 of 37 measurable runs.
- Words and review findings correlate (Spearman 0.64), about 0.18 once
  work-item count is controlled for.
- 1 of 304 success criteria in 30 PRDs is written as when/then.

All 356 review findings in those runs, classified by five agents, one batch
each:

| Cause | All | Critical + Major (of 88) |
|---|---|---|
| Missing or wrong contract (input, errors, boundaries) | 138 (39%) | 46 |
| Implementation or test bug | 73 (21%) | 2 |
| Docs or wording | 45 (13%) | 5 |
| Unverified claim about code or a tool | 31 (9%) | 15 |
| Code ignored the design | 28 (8%) | 12 |
| Unlisted consumer or duplicate | 18 (5%) | 5 |
| Stale docs | 18 (5%) | 2 |
| Acceptance criterion missing or vague | 5 (1%) | 1 |

Confidence is medium on the ranking and low on exact shares: no
double-coding, and only 24% are firm design-caused calls.

## Decision

1. One file, `architecture.md`, plus ADRs that pass ADR-0082's test.
2. Required sections: Approach, Existing system, Components (each with a
   `Files:` line), Decisions & alternatives, Assumptions, Acceptance
   criteria. A file claim cites `path:line` and quotes it.
3. Every interface has a condition table answering empty, malformed and
   boundary input, repeated or concurrent runs, partial failure and
   untrusted data.
4. A PRD numbers its success criteria `AC-n` as WHEN/THEN. The design copies
   ID, with the component and the check, without copying its text.
5. A 1,500-word budget on prose, overridable with `over-budget: <reason>`.
   Tables and code blocks are not counted, so contracts are never cut.
6. `pipeline.py check-artifact` enforces the shape of 2 to 5, and that each
   `AC-n` is on a breakdown `Accept:` line and in `verification.md`.
7. Implement edits a contract it departs from, in the same commit.

The budget is a judgement; no source found tests design length directly.

Contract questions come from past findings
(`references/contract-questions.md`). A fresh-context review step was tried and
removed: no clear gain for about 45% more cost.

Removed after measurement: a `Constraints` section, a check that every
component is named by a criterion or decision, diagrams, and copied criterion
text. Over 12 designs each, ignored constraints were 17 with and without the
section and unrequested work 22 before, 25 after.

## Alternatives that lost

- Separate research, data-model and contracts files: Decompose, Review and
  `gate_paths` read one file, and no finding above needed more.
- Hard limit: would block a large unattended run.
- Guidance only: nothing would report an overrun.

## Consequences

- Accepted as a change of format, not a quality gain. On 6 past runs, design
  defects did not reliably differ (-0.72 per design, p = 0.24); prose halved
  and total length was unchanged:
  `docs/research/architect-format-comparison-2026-12-25.md`.

- Existing designs and PRDs are not rewritten; checks run on save.
- Metric (ADR-0135): escape rate and lead time. After 10 runs compare design
  gaps (2 of 37), median words (2,222) and review findings per work item.
- Acceptance-criteria defects were 1% of findings: decision 4 is for
  traceability, not an expected drop in defects.
- The check confirms a quote is on its line, not that it supports the claim.
  `Constraints` and `Assumptions` are only as complete as the author.
