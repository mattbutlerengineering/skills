---
stage: verify
run: product | feature:<slug>
date: YYYY-MM-DD
---

# Verification: <title>

## Summary

<Pass/fail counts and the one-sentence verdict. Count or name every NOT RUN
/ unknown criterion, and never read as an unqualified pass over them (the
fail-closed roll-up; claim kinds in the plugin's CONTEXT.md). A zero count
("0 NOT RUN") names nothing: re-count after any criterion changes.>

## Criteria & evidence

<!-- When prd.md records `ux: required`, include the accessibility floor and
     named blockers from polish step 5 as criteria below — with quoted
     evidence (e.g. axe violations + incomplete) or a labelled NOT RUN.
     No other word is a result: a criterion only partly met is a FAIL,
     one only partly checked is NOT RUN, as is a blocked or skipped
     check. -->

### <AC-n and criterion (from prd.md), or an Accept line from breakdown.md>

- Check: <what was run/done>
- Evidence:
  ```
  <actual output — quoted, not summarized>
  ```
- Result: PASS | FAIL | NOT RUN (give the reason)

## Failures

<Each failure and where it routes (usually back to Implement), or "none.">

## Not verified

<What wasn't checked and why — no silent gaps.>
