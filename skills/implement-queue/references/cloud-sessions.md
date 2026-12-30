# Cloud sessions: REST first, optional MCP twins

Moved verbatim from [SKILL.md](../SKILL.md), which links here from the step
that needs it. A phrase such as "this file", "above", "below" or
"the Rules" can name SKILL.md or a part of it.

**Cloud sessions.** Each `gh` command in this file states an intent;
`gh api` REST is the primary cloud fallback. In Claude Code Remote (CCR)
the GraphQL-backed `gh issue|pr` subcommands (`list`, `view`, `edit`,
`checks`, `merge`, `update-branch`) return HTTP 403 while `gh api`
REST calls succeed, and `mcp__github__*` tools were retired (only
`subscribe_pr_activity` remains), so `gh api` REST is the only working
cloud path in CCR. A profile written for a cloud session names the REST
twin of each default above (`preflight`'s check-runs read and
`changed-files` are REST already). Where `gh` is absent altogether
(`spawn gh ENOENT`), the REST twins have no binary to run through; a
GitHub MCP tool may be used **only if actually present in the session's
tool list**, never assumed available in CCR (where `mcp__github__*`
tools were retired):

- `preflight`: REST `gh api repos/{owner}/{repo}/commits/<sha>/check-runs --paginate`
  (Phase 0, step 2; with a `required_check`, a name or a list of names,
  every named check must be present and `completed` with `success`; one
  with no check run may be a commit status, read with
  `gh api repos/{owner}/{repo}/commits/<sha>/status --paginate`),
  with `<sha>` from
  `gh api repos/{owner}/{repo}/branches/main --jq .commit.sha` and the
  push-run read as `gh api 'repos/{owner}/{repo}/actions/runs?head_sha=<sha>&event=push'`;
  re-run: `gh api -X POST repos/{owner}/{repo}/actions/runs/<run-id>/rerun-failed-jobs`.
  MCP (only if present in the session's tool list): `actions_list` with
  `method: list_workflow_runs`, filtered to `branch: main` and
  `event: push`, keeping only runs whose `head_sha` is the head; with a
  `required_check` (a name or a list of names), `method: list_workflow_jobs`
  on each kept run to find the job of every name (missing once every
  kept run has settled is red, as above); re-run: `actions_run_trigger`
  with `method: rerun_failed_jobs`.
- Open PRs (Phase 0): REST
  `gh api 'repos/{owner}/{repo}/pulls?state=open&per_page=100' --paginate`
  (`.head.sha` is the head; read every page so the list is not
  truncated). MCP (only if present): `list_pull_requests`, state open.
- Claim (Phase 1): REST
  `gh api 'repos/{owner}/{repo}/issues?labels=ready&state=open&per_page=100' --paginate`,
  dropping every entry that carries a `pull_request` key (the REST
  issues endpoint returns pull requests too). MCP (only if present):
  `list_issues` with `labels: ["ready"]`, state open; no entry carries a
  `pull_request` key there, so nothing to drop.
- Phase 0 step 5 ([lifecycle.md](lifecycle.md)): REST — the `has-pr`
  list is
  `gh api 'repos/{owner}/{repo}/issues?labels=has-pr&state=open&per_page=100' --paginate`,
  the no-state-label count reads
  `gh api 'repos/{owner}/{repo}/issues?state=open&per_page=100' --paginate`,
  and the `agent-failed` count reads
  `gh api 'repos/{owner}/{repo}/issues?labels=agent-failed&state=open&per_page=100' --paginate`,
  each dropping every entry that carries a `pull_request` key; the
  stale-`in-progress` count reuses step 4's list, whose twins
  [preflight.md](preflight.md#step-4-another-queue-session) gives, and
  the timeline reads are REST already. MCP (only if present):
  `list_issues` with `labels: ["has-pr"]`, with
  `labels: ["agent-failed"]`, and with state open alone; the timeline
  has no MCP twin, so with no `gh` every `has-pr` issue is reported,
  never changed, and no `in-progress` issue is counted stale. The
  reconcile's count for
  [the closed-unmerged rule](lifecycle.md#a-pr-closed-unmerged) is the
  same timeline read; with no `gh` it cannot be read, so the reconcile
  sets `agent-failed`.
- The already-resolved close ([lifecycle.md](lifecycle.md#already-resolved)):
  REST `gh api -X PATCH repos/{owner}/{repo}/issues/<N> -f state=closed -f state_reason=completed`.
  MCP (only if present): `issue_write` with `method: update`,
  `state: closed` and `state_reason: completed`.
- `transition`: REST `gh api -X POST repos/{owner}/{repo}/issues/<N>/labels -f 'labels[]=<to>'`
  then `gh api -X DELETE repos/{owner}/{repo}/issues/<N>/labels/<from>`,
  one pair per swap in the Labels table. MCP (only if present):
  `issue_read` with `method: get_labels`, then `issue_write` with
  `method: update` and `labels` set to the full resulting set, never
  only the label added.
- `ci-status`: REST `gh api repos/{owner}/{repo}/commits/<head-sha>/check-runs --paginate`
  **and** `gh api repos/{owner}/{repo}/commits/<head-sha>/status --paginate`,
  with `<head-sha>` from `gh api repos/{owner}/{repo}/pulls/<N> --jq .head.sha`.
  The second holds the commit statuses, through which some CI services
  report instead of check runs; `gh pr checks` lists both kinds. Judge
  them with the tool, never by eye: pipe what both print, one after the
  other, to
  `python3 <this skill's directory>/../idea-to-prod-runtime/tools/queue_helper.py ci-status <head-sha>`,
  with one `--required '<name>'` for each `required_check` name. Only exit
  0, `ci-status: green`, is green. Exit 1 names what is red, pending or
  missing (`nothing succeeded`: every check was skipped or neutral); exit 2 says what
  could not be read, and one more read may help. A `cancelled` check run is
  red; a `skipped` or `neutral` one is neither red nor a success. The
  top-level `state` of the second read decides nothing: it is `pending`
  at `total_count` 0 too, when no service reports there. MCP (only if present):
  `pull_request_read` with `method: get_check_runs` and with
  `method: get_status`.
- `changed-files`: REST (already the default)
  `gh api repos/{owner}/{repo}/pulls/<N>/files --paginate` (every
  `filename` plus every `previous_filename`, checked against
  `gh api repos/{owner}/{repo}/pulls/<N> --jq .changed_files`). MCP: no
  verified MCP twin. `pull_request_read` with `method: get_files` is not
  a source until a run records that it reports a rename's
  `previous_filename`. With no `gh` the default cannot run, so every PR
  needs a human merge, unless the profile's own `changed-files` hook
  names another source that lists both paths of a rename.
- `merge-command`: REST `gh api -X PUT repos/{owner}/{repo}/pulls/<N>/merge -f merge_method=squash -f sha=<sha>`
  once `ci-status` is green (the endpoint answers 409 when the head is
  no longer `<sha>`), then
  `gh api -X DELETE repos/{owner}/{repo}/git/refs/heads/<branch>`.
  REST has no `--auto`: the train merges a green PR itself instead of
  enqueuing it, so the pin at merge time is the whole protection and
  nothing is left to disable. MCP (only if present):
  `merge_pull_request` with `merge_method: squash` and `expectedHeadSha`
  set to the gated head; it merges at once too, and has no branch-delete
  twin, so the branch is left to the repo's delete-on-merge setting and
  reported.
- `update-branch`: REST `gh api -X PUT repos/{owner}/{repo}/pulls/<N>/update-branch`.
  MCP (only if present): `update_pull_request_branch`.
- The verdict comment (gate step 5) and the fast-path comment (gate
  step 3): REST
  `gh api -X POST repos/{owner}/{repo}/issues/<N>/comments -F body=@<file>`
  (or `-f body=<text>`), where `<N>` is the pull request number
  (GitHub's issue-comments endpoint accepts PR numbers). MCP (only if
  present): `add_issue_comment`, which takes a pull request number too.

Tool names above are the GitHub MCP server's (a host may prefix them);
treat every MCP entry as optional — use it only if actually present in
the session's tool list, never assumed available in CCR (where
`mcp__github__*` tools were retired and only `subscribe_pr_activity`
remains). With neither `gh` nor an available MCP tool for the intent, a
stated hook cannot run: fail closed. Claim nothing you cannot
transition, merge nothing you cannot check, and report the missing
capability.

## A capability gap is not a permission refusal

A **permission refusal** is the session's runtime, an auto-mode
classifier, or the Owner saying no to a merge or to an oversight/gate
action: a denied permission prompt, a tool-use rule or classifier that
blocks the call (for example, an `"Undermining Oversight"` refusal on
posting a verdict comment, posting a fast-path comment, or applying a
merge-trigger label), or any refusal not named below, a 403 with another
message included. Inability to spawn a distinct reviewer when the
harness lacks subagent dispatch ([gate.md](gate.md)) is treated the same
way. A permission refusal fails closed and ends every route for the rest
of the session: try no alternate route — no REST call, no MCP tool, no
other `gh` subcommand or tool workaround, and never bypass or
self-approve (the Merge policy in SKILL.md). Leave the PR open and
unmerged, and emit a clear status report handing the PR off for human or
distinct-session review.

A **capability gap** is the environment unable to run the command at
all, and nobody refused anything. Each has one next step:

- `gh pr merge` answers HTTP 403 `GitHub GraphQL not available from
  Claude Code sessions`: run the REST `merge-command` twin above.
- `gh` is absent (`spawn gh ENOENT`): run the MCP `merge-command` twin
  only if `merge_pull_request` is actually present in the session's tool
  list (never assumed available in CCR, where `mcp__github__*` tools
  were retired); otherwise fail closed, leave the PR open and unmerged,
  and report the missing capability.

A twin merge owes what the default owed. It deletes the branch (the
delete the profile's `merge-command` hook states, else the REST twin's
`DELETE`); where no delete can run, as with the MCP twin, it reports
the branch by name. And before the train starts its next PR, it
waits for the merge to land on `main` and until the `preflight` read
is green on `main`'s new head (every `required_check` name when set);
a red `main` stops the train. A twin call that is itself refused is a
permission refusal.
