# Phase 4: worktree cleanup, telemetry persistence, recurring use

Moved verbatim from [SKILL.md](../SKILL.md), which links here from the step
that needs it. A phrase such as "this file", "above", "below" or
"the Rules" can name SKILL.md or a part of it.

## Empty worktrees

- Remove a worktree this session's dispatch cut when its worker ended
  with no commit, a clean tree and no remote branch: the `reap` hook's
  evidence of a merge can miss such a worktree, so the session does not
  rely on it. It is the
  orchestrator's own worktree only: never one it did not cut, never one
  with a PR. All four checks must hold. `git -C <path> rev-list --count
  refs/remotes/origin/main..HEAD` prints 0, after `git fetch origin`.
  `git -C <path> status --porcelain --untracked-files=all` prints
  nothing. `git ls-remote origin refs/heads/<branch>` prints nothing.
  `lsof -w +D <path>` prints nothing, so no live process holds it. On a
  pass, `git worktree remove <path>` (never `--force`), then `git
  branch -D -- <branch>`, safe because no commit is ahead of main. A
  failed check or a failed `git` call leaves the worktree and its
  branch in place and is reported with its path.

## Reaping stale and closed-PR worktrees

Where available, run the shipped reaper (`--apply` only to remove; dry
run by default):
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/reap_worktrees.py [--apply | --no-fetch]`.

The `Empty worktrees` rule above handles only 0-commit worktrees cut by
the current session, and a `reap` hook that checks only direct
`headRefOid` equality or `refs/remotes/origin/main` ancestry misses
orphaned worktrees whose PRs received `update-branch` commits before
merge or were closed unmerged. Apply the rules below when reaping stale
worktrees (or when authoring a repo's `reap` hook):

- **Fetch and scope.** Run `git fetch origin --prune` first; if the
  fetch fails, remove nothing. Inspect only agent worktrees under the
  repo's worktree directory (for example `.claude/worktrees/`). Never
  touch the checkout the session runs in, a locked worktree
  (`git worktree lock`), or a worktree that is a parent directory of
  another listed worktree (check by file identity, not path text,
  because `.git/info/exclude` can hide a nested worktree from `status`).
- **Safety invariants (all required).** Every check below must pass
  before any removal; any failed check or non-zero `git`/`gh` exit
  leaves the worktree and its branch in place and reports the path with
  the failed check:
  1. **Clean.** No git operation is in progress:
     `git -C <path> rev-parse --absolute-git-dir` exits 0 and that
     directory contains none of `rebase-merge`, `rebase-apply`,
     `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG`, or
     `sequencer` (a rebase can leave a clean tree detached on `main`'s
     tip). Then `git -C <path> status --porcelain --untracked-files=all
     --ignore-submodules=none` exits 0 and prints nothing (overriding
     `status.showUntrackedFiles` and `diff.ignoreSubmodules`). Finally,
     `git -C <path> ls-files -v -z` exits 0 and no entry carries a
     lowercase tag (`assume-unchanged`) or `S` (`skip-worktree`) whose
     file exists in `<path>` (an absent `S` entry is normal outside a
     `git sparse-checkout` cone).
  2. **Idle.** `lsof` is on `PATH`, `<path>` exists, and
     `lsof -w +D <path>` prints nothing on stdout or stderr (`lsof`
     exits 1 for both an idle directory and an error, so read stdout and
     stderr, never the exit code).
  3. **No open PR.** When the worktree is on a local branch `<branch>`
     (the porcelain `branch` line without `refs/heads/`), confirm no
     open PR has head `<branch>`: `gh pr list --head <branch> --state
     open` exits 0 and prints nothing on stdout (REST twin in cloud
     sessions: `gh api 'repos/{owner}/{repo}/pulls?state=open&head=<owner>:<branch>&per_page=100'
     --paginate --slurp --jq '[.[][]] | length'` prints `0`). A detached
     worktree has no branch and skips this check.
- **Tip preservation (at least one case required for `<tip>`, the
  worktree's `HEAD` commit).**
  - **Merged PR with `update-branch` (or retry) commits.** Either
    `git merge-base --is-ancestor <tip> refs/remotes/origin/main` exits
    0 (always use the full ref `refs/remotes/origin/main`, never bare
    `origin/main`), or `<tip>` equals or is an ancestor of a merged
    same-repo PR's head targeting `main`. Query merged same-repo PRs for
    `<branch>` (and, when a retry worker used a different local branch
    name, search merged PRs by `--search <tip>`), rejecting any
    cross-repo PR (`isCrossRepository: true` /
    `.head.repo.full_name != .base.repo.full_name`):
    - Default: `gh pr list --head <branch> --base main --state merged --json number,headRefOid,isCrossRepository`
    - REST twin: `gh api 'repos/{owner}/{repo}/pulls?state=closed&head=<owner>:<branch>&base=main&per_page=100' --paginate --slurp --jq '[.[][] | select(.merged_at != null and .head.repo.full_name == .base.repo.full_name) | {number, headRefOid: .head.sha}]'`
    Validate that `<number>` is a positive integer and
    `<merged-head-oid>` is a full commit SHA before passing either to
    `git`. If `<merged-head-oid>` is not already local
    (`git cat-file -e <merged-head-oid>^{commit}`), fetch its pull ref
    with `git fetch --no-tags origin pull/<number>/head`. Confirm
    `git merge-base --is-ancestor <tip> <merged-head-oid>` exits 0. This
    reaps worktrees whose PR received `update-branch` or retry commits
    remotely before squash-merge while keeping any worktree that gained
    unmerged local commits after merge.
  - **Closed-unmerged or superseded PR.** When the worktree is on
    `<branch>` (never detached) and no open or merged PR covers `<tip>`,
    query closed-unmerged same-repo PRs for `<branch>` (`mergedAt` /
    `merged_at` is null and `isCrossRepository` is false):
    - Default: `gh pr list --head <branch> --state closed --json number,headRefOid,mergedAt,isCrossRepository` (keep only entries with `mergedAt == null` and `isCrossRepository == false`)
    - REST twin: `gh api 'repos/{owner}/{repo}/pulls?state=closed&head=<owner>:<branch>&per_page=100' --paginate --slurp --jq '[.[][] | select(.merged_at == null and .head.repo.full_name == .base.repo.full_name) | {number, headRefOid: .head.sha}]'`
    Validate `<number>` and `<closed-head-oid>`, fetch
    `git fetch --no-tags origin pull/<number>/head` if
    `<closed-head-oid>` is not local, and confirm `<tip>` equals
    `<closed-head-oid>` or
    `git merge-base --is-ancestor <tip> <closed-head-oid>` exits 0. This
    verifies `<tip>` is preserved on the closed PR's pull ref (whether
    the PR was abandoned or superseded by another PR), so unpushed local
    commits made after the PR closed are never discarded.
- **Removal.** On a pass, read `git worktree list --porcelain -z` once
  more: keep the worktree when its record is no longer the one that was
  checked, because a commit made meanwhile would go with the branch.
  Then run `git worktree remove <path>` (never `--force`), and then, if the worktree had a branch other than `main`,
  `git branch -D -- <branch>` (`--` prevents a branch name starting with
  `-` from parsing as an option; `-D` is needed because squash-merged
  and closed-unmerged tips are off `refs/remotes/origin/main`, and is
  safe only after the preservation check above passes). Do not delete
  remote branches here. Any failed check or failed command leaves the
  worktree and its branch in place and is reported with its path.

## Telemetry persistence

- Persist the telemetry the session appended, once per iteration, not
  per worker: an ephemeral checkout loses it, and one PR per row races
  its own auto-merge. Batch every row the iteration appended into one
  commit on one branch. Name the branch for the session as well as the
  date (`chore/queue-telemetry-<date>-<session-id>`), so two sessions
  never share one. Restore or rebase the tracked metrics file from
  `origin/main` after `git fetch origin`, never from the local `main`,
  which may be stale.

## Recurring use

The interval is a minimum gap between iterations, not a bound on one
iteration, and an iteration that waits on CI can outlast it. A
re-invocation in the same session while an iteration is in flight
continues that iteration and never starts a second one: a loop tick
that fires then joins the one in flight and does nothing new, and the
next iteration starts only after the report. A session with no memory
of an iteration in flight cannot tell, and Phase 0 step 4 shows it the
`in-progress` issues and recently pushed PRs that iteration holds, which
it leaves alone like any other listed there.

## Counting queue-driven PRs

Moved from [worker-brief.md](worker-brief.md): no worker needs it. A
report that counts the merged PRs this queue drove keys on the
`Driver: implement-queue` line the worker brief puts last in every PR
body. The search only pre-filters (it matches the phrase loosely), so
this command selects on the exact line and counts the merged PRs that
carry it, up to the `--limit` bound of 1000:

    gh pr list --state merged --limit 1000 --json body \
      --search '"Driver: implement-queue" in:body' \
      --jq '[.[] | select((.body // "") | test("(?m)^Driver: implement-queue\\s*$"))] | length'

**Cloud sessions (REST twin).** `gh pr list` is GraphQL-backed and
returns HTTP 403 in Claude Code Remote
([cloud-sessions.md](cloud-sessions.md)). Use the REST `search/issues`
endpoint instead, substituting `<owner>/<repo>` explicitly (`gh api`
only expands `{owner}/{repo}` in the endpoint path, not inside `-f`
values):

    gh api -X GET search/issues \
      -f q='repo:<owner>/<repo> is:pr is:merged "Driver: implement-queue" in:body' \
      -f per_page=100 \
      --paginate --slurp \
      --jq '[.[].items[] | select((.body // "") | test("(?m)^Driver: implement-queue\\s*$"))] | length'

`--slurp` is required with `--paginate`: without it, `--jq` runs once
per page and prints one count per page instead of a single total.
GitHub's search API caps results at 1,000 (and returns HTTP 422 if
pagination reads past result 1,000); when `total_count` exceeds 1,000,
partition the query by date range (for example,
`merged:2026-01-01..2026-06-30`) and sum the partitions.
