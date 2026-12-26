# Old vs new `architect` format: no quality gain (2026-12-25)

Question (ADR-0148's merge gate): does the new format specify more of the
behaviour that past reviews found missing, without more prose?

## Method

- Cases: `decompose-lessons`, `reviewer-blind-cutoff`,
  `gate-timeline-timestamp-trust`, `pr-body-preflight`.
- Input: the repo at the parent of each design's commit, plus the run's
  upstream brief, re-initialised without history.
- Arms: `architect` from `origin/main` (old) and from PR #2604 (new), 3 runs
  per case, headless, `claude-sonnet-5-6`, Claude Code 2.1.358, identical prompt.
- Key: 10 serious contract gaps from those runs' `review.md`, written before
  any run. Scored 0/1/2 by `claude-opus-5-6` and `claude-sonnet-5-6`, files
  named by random id.

## Result

| | Old | New |
|---|---|---|
| Score, Opus grader | 48/60 | 48/60 |
| Score, Sonnet grader | 52/60 | 51/60 |
| Median prose words (no tables, code) | 1,620 | 538 |
| Median total words | 2,045 | 2,518 |
| Designs over 1,500 prose words | 9/12 | 0/12 |
| Median turns | 32 | 37.5 |
| Run cost, 12 designs | $8.55 | $8.33 |

- Graders agreed exactly on 53/60 items.
- The briefs alone score 3/20 (Opus), so inputs did not supply the answers.
- Both arms scored low on the same two items: measuring coverage from real
  command shapes, and validating the lessons file.

Mean words in the new format's largest sections: Interfaces & contracts 684,
Acceptance criteria 501, Existing system 290, Decisions 232.

## Limits

- Four cases, three runs: shows direction, not significance.
- The old skill already scores 80-87%, leaving little room to detect a gain.
  These gaps mostly do not recur with the current skill and model.
- Graders can tell the formats apart, so blinding is partial.
- The Sonnet grader swapped quotes between two files that had identical scores.
- The inputs' PRDs number no `AC-n` criteria, so AC matching was not exercised.
- `check-artifact` passing (new 12/12, old 0/12) is not evidence: only the new
  arm was told its rules.
- Not measured: false claims, unrequested scope, or defects at implementation.

## Defect audit of the same 24 designs

`claude-opus-5-6` audited each case's six designs against the pre-design
repository, files named by random id.

| Count over 12 designs | Old | New |
|---|---|---|
| False claims (of claims checked) | 9 (of 162) | 8 (of 181) |
| Unrequested work | 22 | 25 |
| Silent guesses | 30 | 36 |
| Ignored constraints | 17 | 17 |
| Self-contradictions | 13 | 14 |
| Missing for an implementer | 46 | 44 |
| Deletable words | 2,533 | 6,840 |

One auditor, no second grader; counts are its judgement.

## Changes made from it (not yet measured)

- Removed: `Constraints` section, component tracing, diagrams, copied
  criterion text.
- Added: a fresh-context review step, and contract questions grouped from
  143 past contract findings.

The revised skill has not been run. Test it on these four cases and on two
not used to derive the changes (`size-band-calibration`,
`decompose-outcome-signals`).

## Round two: the revised format (`v2`)

The revised skill (fresh-context review, contract questions, removed
sections): 3 runs on each original case, and old vs `v2` on two cases not
used to derive the changes. All 48 designs (old, first new, `v2`) were audited
together, shuffled, by `claude-opus-5-6`.

| Per design, mean | Old (4 cases) | First new | `v2` | Old (2 holdout) | `v2` (holdout) |
|---|---|---|---|---|---|
| Defects and gaps | 12.2 | 13.2 | 11.8 | 12.2 | 10.8 |
| False claims / checked | 14/157 | 9/173 | 12/162 | 4/78 | 3/97 |
| Total words (median) | 2,044 | 2,518 | 2,064 | 2,160 | 2,189 |
| Prose words (median) | 1,620 | 538 | 608 | 1,618 | 713 |
| Deletable words | 242 | 811 | 290 | 353 | 368 |
| Run cost | $0.71 | $0.69 | $1.01 | $0.86 | $1.31 |

- `v2` minus old, defects per design over 6 cases: -0.72 (permutation
  p = 0.24). Not distinguishable from no effect.
- 10-item key: old 50/60, first new 48/60, `v2` 49/60.
- The review subagent ran in 18/18 `v2` runs and added about 45% to cost.
- One auditor, asked to find problems, reported about 12 per design in every
  arm. It may be insensitive to real differences.
- The same auditor model gave different counts for the same files between
  rounds, so compare only within a table.

**Conclusion:** none of the format or process changes measurably improved
design quality. `v2` halves prose at equal total length and defect rate.

## Decision

The Owner kept the format as a readability and traceability change and removed
the review step. The format without that step has not been run as such; the
closest measured arm is the first new format, which had none.
