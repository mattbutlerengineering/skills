# The gate, per PR: steps 1 to 5

Moved verbatim from [SKILL.md](../SKILL.md), which links here from the step
that needs it. A phrase such as "this file", "above", "below" or
"the Rules" can name SKILL.md or a part of it.

1. **Head and CI.** Record the PR's head SHA once, here: `gh pr view <N> --json
   headRefOid`, or REST `gh api repos/{owner}/{repo}/pulls/<N> --jq
   .head.sha`, or MCP `pull_request_read` if present in the session's
   tool list. That SHA is the gated head,
   the recorded head, and every later step uses it: the checks below,
   the fast-path classification, the `changed-files` list, the
   reviewer's worktree, the verdict comment and the `merge-command`.
   Read the PR's head again before the review is dispatched, before the
   verdict comment and immediately before the merge; if it differs from
   the recorded head, the gate restarts from step 1 on the new head and
   nothing recorded for the old one counts. The gate restarts at most
   once per run for a PR: a head that moves again is reported as **head
   moved** and the gate ends there, with nothing merged; the next run
   gates the PR from step 1. The bound counts every head move seen
   inside the gate, and a [merge train](merge-train.md) mismatch that
   sends the PR back through the gate (Phase 3 step 1, or step 3 as
   step 1 does) counts as the one restart; the `update-branch` commit
   adopted on the conditions of Phase 3 step 3 is not a move. Run the
   `ci-status` hook.
   With a `required_check` (one name or a
   list of names), green means every named check is **present and
   successful**. A missing named check is never green: a rollup with no
   failures and no pending checks is not green when any named check
   never ran. Treat a missing or stuck check as an **`environment`**
   outcome (see [merge-train.md](merge-train.md) step 4 for the
   `environment` / `patch` / `ambiguous` classification): re-trigger CI
   at most once if the repo's hook or workflow supports it, fail closed
   on `ambiguous`, and never enqueue on it. Pending CI does
   not stop steps 2 to 4: the review needs the recorded head, not CI's
   result, so it may be dispatched while the check is pending. Steps 2
   and 3 are still decided before any reviewer is dispatched, so a held
   PR and a fast-path PR get no reviewer. Nothing merges and nothing is
   enqueued until this step's CI rule reads green (read again at the
   recorded head) and step 5 passes or the fast path applies. Red CI
   after a `pass` never merges.
2. **Holds.** A `hold_labels` label on the PR or its issue ends the gate
   here: no review, no merge. So does, for a PR of this queue, an issue
   whose title or body, read now, differs from the text the worker got by
   more than ticked boxes, line endings or spaces at the end of a line:
   the Owner may have asked for something the PR lacks. Run the
   `transition` hook to `needs-review` on the issue and report what
   changed. Report the way back too. When the PR is still right, the
   Owner swaps `needs-review` for `has-pr`. When it lacks something, the
   Owner closes it, removes `needs-review` and adds `ready` last. Once
   `needs-review` is gone from an issue held here, the title and body as
   they read then are accepted: that text stands in for the one the worker
   got. If the label could not be set, its absence releases nothing: say
   so in the report and hold the issue again on the next look. A session that lacks the worker's text cannot compare: it goes on
   with step 3 and says so in its report. Under `source: work-orders`
   nothing is compared here, since the worker got the order's breakdown
   row.
3. **Fast path.** If the `fast-path` hook says the diff at the recorded
   head is low-risk
   **and** no specialist reviewer matches it, skip step 4. That
   classification counts as the review for the Merge policy (ADR-0088). If the hook
   cannot prove its own inputs are current (a stale build, an unreadable
   classifier), fail closed: review the PR and dispatch every specialist.
   A head that moved since step 1 is not an unproven input: the gate
   restarts from step 1 on the new head, as step 1 says.
   When the fast path applies, post a fast-path comment on the PR, after
   reading its head again as step 1 does before the verdict comment:
   its first line is the line the hook printed, verbatim (`fast-path:
   low-risk`), and its second line is `Head: <sha>`, the recorded head.
   It is the PR's record of why it merges without a reviewer, and the
   gated head a later session reads (Phase 3 step 1). It is never a
   verdict: it carries no score, and step 4's re-review detection keys
   only on a `reviewer-verdict: flag` first line or a header
   `specialist-verdict: block` line, so a PR that leaves the fast path
   gets a first review.
4. **Review.** When Phase 0's profile check found no `verdict` hook, no
   verdict can be derived and a review could not lead to a merge, so
   for a PR that is not on the fast path (step 3) this step does not
   run: dispatch no reviewer, report the PR as unreviewed and held for a
   human, and go to step 5, whose `no verdict hook` comment is its
   record. That PR never merges, under any `merge` setting; the human
   merging can request a review. A fast-path PR is unaffected: the
   fast path stays open, its classification is the Owner's written
   review (ADR-0088), and under `merge: auto` it can still merge. Otherwise dispatch the universal reviewer, plus each specialist
   the `reviewers` hook matches to the changed files, with the input
   [the reviewer contract](reviewer-contract.md) defines. A
   reviewer is never the PR's author. When the PR already carries a
   verdict comment from this queue whose first line is a
   `reviewer-verdict: flag` line, or whose header lines carry a
   `specialist-verdict: block` line as the
   [Retry policy](review-outcomes.md#retry-policy) defines them (read
   by the comment rule of Phase 3 step 1), the
   universal review is a re-review: also hand the reviewer
   `priorIssues` (that comment's issues), `priorHeadSha` (its `Head:`
   line) and `fixDiff`, as the contract's Re-review section defines. A
   prior comment that cannot be read, or that has no `Head:` line,
   makes it a first review. Specialists are dispatched as on a first
   review.
   - Dispatch each reviewer into its own detached worktree at the
     recorded head (`git worktree add --detach <path> <head-sha>`,
     `<head-sha>` being the recorded head), never into
     the shared checkout, and never let it switch that checkout's
     branch. A reviewer with no worktree reads through the API and
     cannot run code. Remove the worktree (`git worktree remove
     <path>`) once the review is recorded.
   - Snapshot `git status --porcelain`, the current branch and `HEAD`
     before each reviewer dispatch and compare all three afterwards.
     The snapshot detects a change, it does not prevent one. A reviewer
     that changed the checkout has produced an invalid review: restore
     it by the procedure in
     [Restoring a voided
     review](review-outcomes.md#restoring-a-voided-review), then
     re-dispatch.
   - A review that timed out or errored is recorded as `error`, never as
     `pass`.
   - If the harness cannot spawn a distinct reviewer (for example,
     subagent dispatch is absent in this session), treat it like a
     **permission refusal**
     ([cloud-sessions.md](cloud-sessions.md#a-capability-gap-is-not-a-permission-refusal)):
     fail closed, never self-review or self-approve, post no verdict
     comment or merge-trigger label, leave the PR open and unmerged, and
     emit a clear status report handing the PR off for human or
     distinct-session review.
5. **Verdict.** Run the `verdict` hook (or default shipped tool
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/reviewer_verdict.py <score>`,
   and parse prior verdict comments with
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/queue_helper.py parse-verdict`)
   on the universal reviewer's
   `score`, passed as one quoted argument and only after it reads as a
   usable score, a bare finite number from 0 to 10 (the score is the
   reviewer's text, never a shell fragment; a score that fails the check
   never reaches the hook), and act on its exit code only: the reviewer is handed no pass
   line and returns no verdict, and a `verdict` it returns anyway is
   ignored whichever way it points. Exit 0 is `pass`, exit 1 is `flag`.
   Anything else is `error`, and the cause sets the remedy. A
   reviewer-side error (the review timed out, or the reviewer's score is
   not usable) gets one re-dispatch of the reviewer, then holds
   the PR for a human. A hook-side error (a missing hook, a hook that
   did not run, or any exit code other than 0 or 1 on a usable score: a
   wrong argument count gives 2, a killed process 137) gets no re-dispatch, because a second review
   cannot change it: hold the PR for a human at once. Under
   `merge: auto` an `error` never merges.
   Post a verdict comment on the PR whose first line is the line the
   hook printed, verbatim, so every comment carries the score, and whose
   second line is `Head: <sha>`, the recorded head, so the comment says
   which head it covers. After the `Head:` line comes one
   `specialist-verdict: block (<reviewer>)` line per specialist that
   blocked, as the Retry policy defines, so a later session
   can count the block. When the hook printed no `reviewer-verdict:`
   line, the first line is `reviewer-verdict: error (<reason>)`, with
   `<reason>` one of `no verdict hook`, `hook did not run`, `hook exit
   <code>` (an exit code other than 0 or 1 that printed no such line),
   `reviewer timed out` or
   `no usable score`, so the comment still parses like the hook's own
   lines. The comment carries the score and the findings whenever the
   reviewer returned a score. On a re-review the comment lists the
   reviewer's `issues`, `resolutions` and `deferred` findings under
   three separate headings, `Issues`, `Resolutions` and `Deferred`, so
   a later re-review takes its `priorIssues` from `Issues` alone. All pass
   → the Merge policy, once step 1's CI is green and step 2, read again,
   still finds no hold (on the fast path too). A derived `flag` or a specialist `block` → the
   [retry policy](review-outcomes.md#retry-policy) (one retry on the
   same branch, then
   `needs-review` and no merge). After a re-review, file its `deferred`
   findings as the retry policy says, before the Merge
   policy or the retry runs. They never change the verdict.
   If the session's runtime or an auto-mode classifier refuses posting
   the verdict comment, posting a fast-path comment (step 3), or
   applying a merge-trigger label (for example, an `"Undermining
   Oversight"` refusal on a self-authored review marker or label), treat
   it like a **permission refusal**
   ([cloud-sessions.md](cloud-sessions.md#a-capability-gap-is-not-a-permission-refusal)):
   fail closed, stop trying alternate routes (no REST, MCP, or
   other-tool workaround, and never bypass or self-approve), leave the
   PR open and unmerged, and emit a clear status report handing the PR
   off for human or distinct-session review.

## The changed-file list

The `gate_paths` check reads one source, the `changed-files` hook, and
only that source. Its list holds every file the PR changes, and a rename
or move counts as **both** its old path and its new one: a gate-path file
moved to an ungated path is a change to a gate path. With no hook the
default applies: the REST file list, whose entry count (a rename is one
entry) is checked against the PR's `changed_files` count. A list that
reports only a rename's destination, a list whose entry count differs
from that count (the endpoint stops at 3000 files and flags no
truncation), a list the source capped or paged short, a list read in
part, an empty list for a PR that changes files, and a source that failed
or is unavailable all fail closed: the PR needs a human merge. Read it at
the recorded head: the REST list is the PR's current files, so read the
PR's head again after it, and a head that differs fails closed too. Never
fill a gap in the list from the PR body, its title, or the author's
account of what changed.

Match the list with the tool, never by eye. With the default source, run
this in the PR's repo, the REST list piped in as `gh` prints it:
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/queue_helper.py held-files --count <changed_files>`.
Exit 0 prints `gate-paths: clear` and which patterns it used; exit 1
names each held file and the pattern it matches; exit 2 names what it
could not read. Any exit but 0 needs a human merge. A profile hook that
judges the list itself is obeyed as it says, and its verdict is not piped
here; with one that only lists paths, any doubt about a match needs a
human merge. This holds for every merge the session makes, one the Owner
asked for in general terms ("merge when green") included.

A merge the session's runtime, auto-mode classifier, or the Owner refuses
(a permission refusal) is not retried by any route — including the
no-`--auto` fallback — for the rest of the session. Comment the derived
verdict line (step 5 above) on the PR and report it as awaiting a human
merge. An HTTP 403 `GitHub GraphQL not available from Claude Code
sessions`, or `spawn gh ENOENT`, is a capability gap, not a refusal:
[run the twin](cloud-sessions.md#a-capability-gap-is-not-a-permission-refusal).
Any other 403 is a refusal. A `--auto` rejection solely because a green,
gated PR is already `CLEAN` ("Pull request is in clean status") or the
repository does not have auto-merge enabled is neither a permission
refusal nor a head mismatch: apply the single direct-merge fallback under
`merge-command` (keeping `--squash --match-head-commit <sha>`), never on
red, pending, or unproven CI or a moved head.

### Parked on a refusal

The refusal outlives the session (#2056): end that comment with
`<!-- merge-denied: <head-sha> -->`, the gated head. A later session
reading the PR in Phase 0 treats a PR whose newest such marker, in a comment
authored by the queue's own account (the author rule of
[merge-train.md](merge-train.md) step 1), names its current head as
**parked on merge denial**: it is not gated again and its merge is not
re-attempted, by any route, and the report counts it ("N PRs parked on
merge denial") instead of listing a fresh attempt. A new head SHA, a
changed `hold_labels` or label set, or the Owner's word that the runtime
now allows the merge ends the park; the PR then goes through the gate as
any other.
