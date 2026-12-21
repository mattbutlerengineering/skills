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
   `refs/remotes/origin/main` second (verify locally with
   `python3 <this skill's directory>/../../tools/queue_helper.py check-update-branch <old-head> <new-head> origin/main`,
   or after `git fetch origin`; `gh api
   repos/{owner}/{repo}/commits/<head> --jq '[.parents[].sha]'` lists
   them). A branch that was already up-to-date makes no commit, and any
   other head, an author's own merge of `main` included, is a mismatch:
   handle it as step 1 does. When the PR is not enqueued (e.g. on a repo
   without auto-merge), wait until CI is green on the adopted head
   (including every `required_check` if set) before running
   `merge-command` (and, if `--auto` is rejected on that green, `CLEAN`
   PR or repo without auto-merge, its single direct-merge fallback
   without `--auto`, never on red, pending, or unproven CI).
4. Before acting on a red, stuck, or missing check after the update,
   classify the failure (default helper:
   `python3 <this skill's directory>/../../tools/queue_helper.py classify-ci [file|-]`)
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
