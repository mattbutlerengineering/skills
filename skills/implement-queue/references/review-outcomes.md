# Review outcomes

What the orchestrator does with a review. Moved verbatim from
[reviewer-contract.md](reviewer-contract.md), so a reviewer does not
load it.

## Restoring a voided review

When the branch, `HEAD` or `git status --porcelain` after the review
differs from before it, undo exactly the difference and nothing else.
The Owner's uncommitted work is in the checkout too. A plain branch
switch leaves `--porcelain` unchanged, so the branch and `HEAD` are
compared too, not only the status.

1. Record the branch (`git branch --show-current`) and `git rev-parse
   HEAD` before every dispatch. If the branch changed, `git switch
   <branch>` (or `git switch --detach <sha>` when HEAD was detached). If
   `HEAD` moved on the same branch (a commit or a reset), stop and hold
   the PR for a human: undoing it would rewrite the Owner's branch.
2. List the paths whose `--porcelain` line is new or changed. A path
   that was already dirty before the dispatch cannot be told apart from
   the reviewer's edit to it: stop and hold the PR for a human.
3. Restore each remaining tracked path with `git restore --staged
   --worktree -- <path>`, and remove each remaining untracked path by
   name.
4. Snapshot again. It must equal the before-snapshot line for line; if
   not, stop and hold the PR for a human.
5. Re-dispatch the review into a worktree.

Never `git reset --hard`, `git clean`, or `git stash` here: each takes
work that is not the reviewer's.

## Retry policy

Flags so far counts the PR's comments that record a flag or a
specialist block: a comment whose first line is a
`reviewer-verdict: flag` line, or one whose header lines carry a
`specialist-verdict: block` line (below), counted once if it carries
both. The header lines are those after the `Head:` line and before the
first finding or heading; a finding that quotes the marker never
counts. Only comments authored by the queue's own account count (the
author rule of [merge-train.md](merge-train.md) step 1), so a later
session counts the same flags this one posted. The count is cumulative
across every head the PR has had and includes the verdict comment just
posted, so a PR's first flag or block reads 1.

| Flags so far | Action                                                                                                                  |
| ------------ | ----------------------------------------------------------------------------------------------------------------------- |
| 1            | Send the reviewer's issues, and each blocking specialist's reasons, to a new worker on the same branch (no new PR); it fixes with TDD and changes nothing those issues and reasons do not need, then the gate runs again as a re-review. |
| 2            | Label the issue `needs-review`, comment the reviewer's output, do not merge.                                            |
| 3 or more    | Label `stealable` and move on.                                                                                          |

**Deferred findings.** After a re-review the orchestrator files its
`deferred` findings as one new issue, whatever the verdict: the title
`Review follow-ups for #<PR>`, the body each finding verbatim with its
file and line and the line `Found in the re-review of #<PR> at
<headSha>`, and the labels the repo requires of a plain issue. It
never gets `ready`: the Owner decides whether a follow-up enters the
queue, so the queue does not feed itself. The verdict comment links
the issue. No `deferred` findings, no issue. When the issue cannot be
filed, the findings stay in the verdict comment and the report says
so.

A specialist `block` follows the same table. The verdict comment's
first line is the universal reviewer's, so it reads `pass` when only a
specialist blocked; the comment therefore records each block on a line
of its own after the `Head:` line,
`specialist-verdict: block (<reviewer>)`, with `<reviewer>` the
specialist's name, and that line is what the count reads.
