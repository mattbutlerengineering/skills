# The claim step

The one way any driver takes a `ready` issue in a repo that runs this
queue (ADR-0130).
The queue runs it in Phase 1 for each issue of its batch. Any other
driver that picks up `ready` issues in the same repo, a scheduled
routine, a loop, a drain script or an Owner's session, runs the same
steps before it starts work on an issue. Starting work means
dispatching a worker, cutting a branch, or spending anything on the
issue. A driver that claims this way is visible to the queue: its issue
leaves `ready` and carries `in-progress`, so the queue's Phase 1 drops
it, its Phase 0 step 4 lists it and never touches it, and the files of
its open PR count against the queue's batch.

Labels are those of the [Labels table](../SKILL.md#labels). Commands
are the target repo's queue profile hooks
([the queue profile](../SKILL.md#the-queue-profile)) where it has them,
else the defaults there. Under `source: work-orders` the `wo:*` claim
in [work-orders.md](work-orders.md) replaces this file.

## What may be claimed

When composing a batch from ready issues JSON, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/queue_helper.py batch-plan [file|-] [--priorities p1,p2] [--max N]`
to sort by priority, filter open `Depends on: #N` blockers, and prevent
file-path overlap deterministically.
It also reads `Blocked by`, `Requires`, `Needs`, `Prerequisites`,
`Waiting on`, `Blocked until`, `After #N lands`, `Once #N is merged`,
`On hold until #N`, `Do not start until #N`, `Need #N first`,
`#N must land first`, `Depends on the parser (#N)`, and a `Dependencies` heading, whose list it
reads up to the first item that does not open with an issue.
It knows only the issues in its input; when each has its web address, in `url` or
`html_url`, a dependency link to another repo is left out. For each selected issue, confirm
every number in `unverified_deps` is closed before claiming: an open
dependency that is not `ready` is missing from that list, not closed.

An issue the queue's Phase 1 drop list drops is not claimable by any
driver. For a driver other than the queue, "an issue already taken in
this batch" in that list reads as an issue this driver holds.

## What GitHub says blocks it

GitHub keeps `blocked by` links between issues beside their text, where
neither `gh issue list` nor `batch-plan` shows them. Before the claim, read
`gh api repos/{owner}/{repo}/issues/<N>/dependencies/blocked_by --paginate --jq '.[] | select(.state != "closed") | .html_url'`.
If it names an issue, in this repo or another, skip the issue and report
it with what blocks it. It keeps `ready` and takes no slot of the batch:
take the next one that passes the same drops. The queue reads this in
priority order, only until its batch is full, and an issue skipped here
counts as dropped when it decides whether to run the `promote` hook. On a
404 for an issue that can be read otherwise, the server does not have these links: say so once
in the report and go on. If the read fails in any other way, claim
nothing for it and report it.

## The pre-claim read

Labels show only drivers that claimed. A driver that skipped this step
still opens a PR, and its issue keeps `ready`. So, just before the
claim transition, read the open PRs that close the issue:
`gh pr list --state open --limit 1000 --json number,closingIssuesReferences --jq '{listed: length, closing: [.[] | select(any(.closingIssuesReferences[]; .number == <N>)) | .number]}'`.
The queue's Phase 0 step 3 list cannot stand in for this read, because
a PR opened after it is missed (#1795). If `closing` names a PR, another
driver already has work on the issue: skip the issue, never touch its
labels, and report it with the PR. If the read fails, or `listed`
equals the limit (the list may be truncated), it fails closed: claim
nothing for that issue and report it.

## The claim transition

For the claim transition, the removal of `ready` comes first and
the add of `in-progress` follows. Holding an issue
[from outside](#text-the-owner-has-not-read) also removes `ready` first,
and then adds `needs-review`. Every other transition keeps the `transition` hook's order. Run the steps below as
written even when the profile's `transition` hook is one swap command.
Read `gh api -i repos/{owner}/{repo}/issues/<N>` just before the claim:
if `ready` is gone or `in-progress` is already there, another session
took it, so skip the issue and never touch its labels. Note the
whole-second time in that response's `Date` header, which is GitHub's
clock. Read the issue's timeline with
`gh api repos/{owner}/{repo}/issues/<N>/timeline --paginate --jq '.[] | select(.event == "labeled" or .event == "renamed") | [.event, .label.name, .created_at, .actor.login] | @tsv'`
to take the time of its last `ready` labeled event; when the timeline
cannot be read, or holds no `ready` labeled event, claim nothing for
it.

### Text the Owner has not read

`ready` approves the text as it was then, and an issue's author can still
edit it. An issue is from outside when the issue response's
`author_association` is not `OWNER`, `MEMBER` or `COLLABORATOR` and its
`user.type` is not `Bot`. Claim one from outside only when its text is no
newer than that `ready` event: the timeline has no `renamed` event at or
after it, and
`gh api graphql -f query='{repository(owner:"<owner>",name:"<repo>"){issue(number:<N>){lastEditedAt}}}'`
gives a `lastEditedAt` that is null or earlier. Where GraphQL is refused
(a cloud session), the issue response's `updated_at` must be no later
than the event; a later one may be a comment, a label or a second's lag,
but it may be an edit.

Otherwise claim nothing for it and hold it: remove `ready` first, with
the command below, and only on a 200 add `needs-review`. On any other
status another session took it, so touch no label. If adding
`needs-review` fails, the report also says that the issue has no state
label. Report it with the way back: the Owner reads it again, removes
`needs-review` first and adds `ready` last, because in a cloud session
any change after `ready`, the removal of a label included, holds it
again. A held issue takes no slot of the batch: take the next one that
passes the same drops.

No driver of this queue adds `ready` to such an issue, since that would
pass for the Owner's approval of an edit nobody read. Where another step
would add it (a closed PR, a claim given back, the `promote` hook), the
issue gets `needs-review` instead and is reported with the same way back.

Whoever the author is, the worker gets the title and body from that
issue response, never from a later read.

### Taking the label

Remove `ready` with
`gh api -X DELETE repos/{owner}/{repo}/issues/<N>/labels/ready`. Hold
the claim only on a 200. On any other status, a 404 included (the
documentation gives it for a label that does not exist, which this
session takes to mean another session removed `ready` first), skip the
issue, never touch its labels and report it. This claim narrows the race
window and is not a lock: the documentation gives a 404 only for a label
that does not exist, so if two removals both returned 200 two sessions
would each hold the claim. The queue's Rules keep one queue session per
repo at a time, and that Rule, not any check here, is what keeps two
claims apart; between drivers the label claim is a best-effort mutex
that makes a collision unlikely, and the secondary check below cannot
be relied on to detect one.
Then add `in-progress` with
the `transition` hook's add. Start no work before that 200 and the
add of `in-progress`. A failed add means this session won the removal
but holds no complete claim: start no work on that issue, skip it and
report it for the Owner, since it then has neither state label. After
the add, read the timeline again
with the same command and confirm, as a secondary check, exactly one
`in-progress` labeled event since the last `ready` labeled event, whose
`created_at` is at or after the time noted, comparing whole seconds, which
shows only that the event was created after this session's read. This
check catches an add that lags or failed, and an add made by another
session before this session's read; it does not detect two sessions
that both got a 200 removing `ready`. In that race both sessions add
`in-progress`, and the second add targets a label the issue already
carries. GitHub's REST documentation for "Add labels to an issue" and
the `labeled` entry under "Issue event types" do not say that such an
add creates a `labeled` event, and no `labeled` event for a label the
issue already carried appears in this repository's issue timelines
(200 issues, 354 `labeled` events, read 2026-11-15). Both sessions act
as the same account, so each can see one event created after its own
read and proceed. There
is no MCP twin for the removal,
the `Date` read or the timeline read, so a session with no `gh` cannot
run this check and must claim nothing. On an unreadable timeline after
the add, skip the issue, start no work on it, leave the label as
it is and report it. With no `in-progress` labeled event after the add
(the timeline lags, or the transition failed), skip the issue, start
no work on it, leave the label as it is and report it. With two or
more `in-progress` labeled events, or one whose `created_at` is earlier
than the time noted, another session may hold the issue, so skip the issue,
start no work on it, leave the label as it is and report it. Never
move the issue back to `ready` after a lost race, because the session
that holds it may already have started work. An issue skipped here is
not claimed by this session, so the queue's Reconcile before Phase 4
leaves it alone, a looping session's Phase 0 step 4 does not subtract
it, and the report names it for the Owner to free. An open issue with no
queue state label that was left by a claim or a hold that did not
finish, after a failed add or a session that died, is stuck and fails closed, and the
Owner frees it by adding `ready`. An issue left with `in-progress` by
two sessions that both skipped is freed by the Owner, who removes
`in-progress` and then adds `ready`.

## While a driver other than the queue holds the claim

- Its PR closes the issue (`Closes #<N>`) and ends its body with the
  line `Driver: <name>`, the driver's own name. The queue's Phase 0
  step 3 reads that line: a PR whose `Driver:` line names another
  driver is foreign to the queue whatever its issue's labels, so the
  queue never fixes, re-runs or updates it, and its failure never
  blocks the queue's claiming. A PR closing an `in-progress` issue with
  no `Driver:` line is the queue's.
- When it finishes with the issue it labels it by the queue's worker
  outcome table ([Worker brief](../SKILL.md#worker-brief)) with the
  `transition` hook. A driver that stops before starting work moves the
  issue from `in-progress` back to `ready`, or to `needs-review` when it
  is [from outside](#text-the-owner-has-not-read). It never leaves
  `in-progress` on an issue it no longer works.

## The zone lock

Before a driver touches an open PR's branch (an `update-branch`, a
rebase, a push other than its own worker's) or merges it, it takes the
profile's `lock` hook lock for the PR's zone, as the queue's Phase 3
step 2 does, and releases every lock it took when it is done, on any
exit. If another session holds it, the driver leaves that zone alone and
reports it. With no `lock` hook there is no zone lock, and the label
claim above is the only coordination between drivers. A lock kept in
the local git common dir cannot be seen by a cloud session, so a repo
whose drivers run in the cloud names a lock both can read, or has
none.
