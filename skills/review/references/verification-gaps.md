# Verification-gap pass

Look specifically for **tests or checks that exist in the diff (or cover
the diff) yet would stay green if the behavior broke**. A passing test
suite proves only what its assertions would fail on.

This lens restates the four verification-gap shapes from BMAD-METHOD's
`verification-gap.md` review prompt
([bmad-code-org/BMAD-METHOD](https://github.com/bmad-code-org/BMAD-METHOD),
MIT); nothing is copied verbatim.

## The four shapes

1. **Regression gap** — a new branch, guard, edge case, or bug fix has no
   assertion that would fail if that branch were deleted or inverted.
   Watch for `assertIn` over a whole file when multiple copies exist,
   broad `try/except` blocks that swallow errors silently, or helper
   collections that can be emptied without breaking any test.
2. **Missing-adoption gap** — a new check, guard, validator, or shared
   helper was added and unit-tested in isolation, but real callers or
   entry points in the diff never call it.
3. **Broken-verification gap** — a test is skipped, conditionally
   bypassed, asserts on a mock's own canned return value instead of the
   code under test, catches the assertion/error it claims to verify, or
   runs zero test cases silently. Check a suspect boundary mock against
   the dependency's documented contract or a recorded response. For
   example, a mock that throws on HTTP 404 can hide a missing status
   check when the real client returns a response.
4. **Stale-verification gap** — `verification.md` or test assertions
   reflect an earlier version of the code (old commit, old fixture, or a
   criterion amended after the last run) and were never re-run against
   the final diff.

## Evidence bar

File a finding **only** when you can name the specific unguarded
regression:

- **What mutation** to the changed code (e.g., deleting line X, returning
  early, emptying collection Y) would break the intended behavior.
- **Why the existing tests stay green** under that mutation.

Never file generic "add more tests" or coverage-percentage nits. If you
cannot name a concrete regression the tests miss, the pass is clean.
