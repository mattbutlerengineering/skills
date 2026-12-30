# Phase 3: Merge train

Moved verbatim from [SKILL.md](../SKILL.md), which links here from the step
that needs it. A phrase such as "this file", "above", "below" or
"the Rules" can name SKILL.md or a part of it.

Enqueued PRs merge as their checks go green. This phase first checks
the head of every enqueued PR, then unsticks the ones that fell behind
`main` after a sibling merged:

1. For every enqueued PR, up to date with `main` or not, compare its
   current head (`gh pr view <N> --json headRefOid`; REST `gh api
   repos/{owner}/{repo}/pulls/<N> --jq .head.sha`) with its gated head.
   The gated head is the recorded head of gate step 1 in the session
   that ran the gate. In a later session it is the `Head:` line of the
   PR's latest verdict comment or fast-path comment (gate step 3), read
   only from comments authored by the queue's own account (`gh api user
   --jq .login`; the REST comment's `user.login`) whose first line is a
   `reviewer-verdict:` line or is `fast-path: low-risk`; otherwise the
   PR has no gated head. A fast-path comment supplies a gated head only:
   it is never a reviewer pass, and gate step 4's re-review detection
   reads only `reviewer-verdict:` comments. A PR with no gated head, or a
   head that differs, is a mismatch: run `gh pr merge <N> --disable-auto`,
   send the PR back through the gate, and take no further step here for
   it. The REST, MCP, and direct-fallback (`gh pr merge` without
   `--auto`) merges are never enqueued, so they have nothing to disable
   (no MCP tool for disabling auto-merge is confirmed): their protection
   is the pin at merge time (`--match-head-commit <sha>` for the direct
   fallback).
2. Take the `lock` hook's lock for the PR's zone before touching its
   branch. If another session holds it, leave that zone alone this
   iteration and report it.
3. Read the PR's head, then run the `update-branch` hook. Where the
   repo's lockfile can drift on a server-side update, the hook says how
   to rebase and regenerate it instead. The hook's own commit is the one
   head change that is not a mismatch (see the exception in Rules): adopt
   the head after the hook as the gated head only when the hook exited 0
   having made a new commit with exactly two parents: the head read just
   before the hook first, and a commit already on
   `refs/remotes/origin/main` second, and holding exactly what a plain merge
   of the two holds (after `git fetch origin`, verify locally with
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/queue_helper.py check-update-branch <old-head> <new-head> origin/main`,
   which exits 0; the parents alone do not show an edit made inside the
   merge). A branch that was already up-to-date makes no commit, and any
   other head, an author's own merge of `main` included, is a mismatch:
   handle it as step 1 does. When the PR is not enqueued (e.g. on a repo
   without auto-merge), wait until CI is green on the adopted head
   (including every `required_check` if set), and then read
   [gate step 2](gate.md) again, whose hold ends the merge, before running
   `merge-command` (and, if `--auto` is rejected on that green, `CLEAN`
   PR or repo without auto-merge, its single direct-merge fallback
   without `--auto`, never on red, pending, or unproven CI).
4. Before acting on a red, stuck, or missing check after the update,
   classify the failure (default helper:
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/queue_helper.py classify-ci [file|-]`)
   into one of three outcomes — **`environment`**,
   **`patch`**, or **`ambiguous`** — from the check run's conclusion,
   workflow run list, and failing log tail:
   - **`environment`** — zero workflow runs started for the commit, a
     stuck check (still pending past timeout or inconsistent status),
     runner/infrastructure failure, or transient network/registry outage
     with no failing assertion from the PR's code. Re-run or re-trigger
     CI **at most once** automatically without touching the branch (never
     merge or enqueue while unproven); if the retry still fails or
     stalls, treat it as `ambiguous` and hold for a human.
   - **`patch`** — deterministic test, lint, type, build, or conflict
     failure traced to the PR's diff. Never re-run blindly: take one
     small fix in this session, or file a CI-fix issue and mark
     `agent-failed` on the original. It counts toward the circuit
     breaker.
   - **`ambiguous`** — logs unreadable, empty failure output, or cause
     could be either environment or patch. Fail closed: do not merge and
     do not retry further; hold the PR for a human with the check URL
     and observed status.

Release every lock you took when the train ends, on any exit.

## Direct-merge fallback and remote branch deletion

Moved from [SKILL.md](../SKILL.md) to keep `SKILL.md` safely below the
20,000-byte compaction ceiling.

- **Head pin:** In every `merge-command`, `<sha>` is the gated head
  ([gate step 1](gate.md)), never a head read at merge time. A refusal
  because the PR's head moved sends the PR back through the gate; never
  retry at the new head.
- **Direct-merge fallback (no `--auto`).** On repos without GitHub
  auto-merge or Merge Queue, or whenever a PR is already in `CLEAN`
  mergeable state, GitHub rejects `--auto` (e.g. "Pull request is in
  clean status" or auto-merge not enabled on the repository). When a PR
  has already passed [gate step 1](gate.md) (CI green at `<sha>`,
  including every `required_check` if set) and step 5 (reviewer pass or
  fast-path), and `gh pr merge <N> --repo <owner>/<repo> --auto --squash
  --match-head-commit <sha>` fails specifically for that reason while all
  checks are green at `<sha>`, retry **once** without `--auto`:
  `gh pr merge <N> --repo <owner>/<repo> --squash --match-head-commit <sha>`,
  preserving `--squash --match-head-commit <sha>` and following the same
  post-merge branch delete rule below. Never apply this fallback to:
  - a head-mismatch refusal (moved head — send back through the gate, never retry);
  - a permission or runtime/auto-mode classifier refusal (fail closed with no retry on any route; see [Merge policy](../SKILL.md#merge-policy));
  - red, pending, or unproven CI (never merge directly without green CI at the gated `<sha>`).
- **Remote branch delete.** The default `merge-command` carries no
  `--delete-branch`: run from a worktree, `gh` fails deleting the local
  branch that worktree holds (#2319). Delete the remote branch only once
  `gh pr view <N> --repo <owner>/<repo> --json state` reports `MERGED`,
  with `gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<branch>`;
  while the PR is not yet `MERGED`, leave the branch and repeat when it
  is.
