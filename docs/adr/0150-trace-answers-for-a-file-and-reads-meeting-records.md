# Trace answers for a file, and reads meeting records

- Status: amended by ADR-0152 (accepted by the Owner, 2026-12-27)
- Date: 2026-12-27

Amends [ADR-0092](0092-a-derived-trace-view-joins-the-knowledge-owners-over-time.md):
its decision 2 (which keys `trace.py` takes, and its four sections). Its
decision 1, no new knowledge store, stands. The Owner asked in session
for one source of truth on decisions, requirements and meetings that
says why something was implemented the way it was, and chose this shape
("Build it in this repo").

## Context

Measured on 2026-12-27 at `081bd13`:

- `trace.py tools/kb.py` was refused, though eight ADRs name `kb.py`.
  The question people start from is a file, and no key accepted one.
- `trace.py ADR-0092` was refused, because no run cites that ADR.
- A decision or requirement that came out of a meeting had nowhere to
  say so. No record type held meetings.

A hosted database or a memory server would hold all three. ADR-0092
already rejected those, and its reason holds: a store outside git is a
second owner that drifts from the code it explains.

## Decision

1. **A file is a key.** `trace.py <path>` reports the ADRs, runs,
   meetings, tickets and commits linked to any file git knows, a deleted
   one included. Every link states its evidence. ADRs rank by it: the
   file cites the ADR, the ADR names the file, both changed in one
   commit, a commit message cites the ADR. DECISIONS come first so the
   byte cap cannot cut them.
2. **Weak links stay out of the lists.** A run that only mentions the
   file is counted in a note. A commit with no parent links nothing: in
   a shallow clone the edge commit touches every file, which linked
   `kb.py` to 109 runs instead of 5.
3. **An ADR no run cites is read as its own file.**
4. **A file view reads files and git only.** It never calls `gh`.
5. **A meeting is one file**, `docs/meetings/YYYY-MM-DD-<slug>.md`. It
   records outcomes, and cites the ADR, PRD, run ref or issue that each
   one produced. It has no typed id; its path is its key, and its date
   is its file name's.
6. **A meeting never decides.** It is where a decision came from. The
   ADR or the run artifact stays the owner, so when they disagree the
   meeting is only history.
7. **A meeting record is safe to publish.** It holds outcomes, never a
   transcript, and names people only when the user approves the names.
   A repo's visibility can change; its history does not.
8. **The `knowledge-base` skill records them** in a Record flow. It
   drafts, and the human promotes each item (ADR-0078).

## Consequences

- Metric (ADR-0135): lead time, by replacing the greps that precede a
  change to unfamiliar code. There is no baseline, so this is a claim,
  not a measurement.
- Nothing gates any of this. A meeting that cites nothing is found by
  no view except its own.
- Links are only as good as the citations. A file that no ADR, commit
  message or run mentions reports its commits and nothing else, and
  that is the honest answer: no reason was recorded.
- If `docs/meetings/` is still empty here 60 days from this date,
  retire decisions 5 to 8 with a superseding ADR.
