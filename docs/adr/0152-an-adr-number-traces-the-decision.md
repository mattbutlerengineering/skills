# An ADR number traces the decision

- Status: accepted (Owner, 2026-12-29)
- Date: 2026-12-29

Amends [ADR-0092](0092-a-derived-trace-view-joins-the-knowledge-owners-over-time.md):
its decision 2, for which a typed id resolves to its run. Replaces
decision 3 of [ADR-0150](0150-trace-answers-for-a-file-and-reads-meeting-records.md),
which read an ADR as its own file only when no run cites it. The Owner
chose this in session ("Show the decision").

## Context

Measured on 2026-12-29 at `e57da01`:

- 101 of the 151 ADRs are cited by a run. `trace.py` on such a number
  reported a run, not the decision.
- 78 of them are cited by more than one run, so the report was about
  whichever came first. `ADR-0036` is cited by 64 runs, and gave the
  tickets and requirements of a run about coding standards.
- The same kind of key gave two kinds of report, and which one depended
  on whether some run happened to cite the number.

A PRD or a work order belongs to one run. A decision does not: it
outlives the run that made it, and many later runs cite it.

## Decision

1. **`trace.py ADR-NNNN` reports the ADR's own file,** cited by a run or
   not. It is the report that the file's path gives.
2. **The runs that cite it are named in a note,** five at most and a
   count of the rest. A run that the ADR cites, or that changed in the
   same commit, is in REQUIREMENTS instead.
3. **A number with no file in `docs/adr/` still resolves to a run that
   cites it.** When two files hold one number, the first is reported and
   a note names the other.
4. **PRD and work-order ids are unchanged.** So are an issue or a
   `docs/kb/` page that leads to a run through an ADR it cites.

## Consequences

- Who relied on `trace.py ADR-NNNN` for a run's report traces the run's
  ref, which the note gives.
- A report on a decision reads files and git only, so it no longer calls
  `gh`.
- **Metric (ADR-0135):** lead time. The first call answers the question,
  where it took a second one. There is no baseline, so this is a claim.
