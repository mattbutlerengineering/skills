# Harness needs and their fallbacks

Moved verbatim from [SKILL.md](../SKILL.md), which links here from the step
that needs it. A phrase such as "this file", "above", "below" or
"the Rules" can name SKILL.md or a part of it.

**Harness needs.** The dispatch above is written for Claude Code's Agent
tool. On Antigravity, `invoke_subagent` provides isolated workspaces
(`Workspace: "share"` or `"branch"`) and messaging (`send_message`); on
Codex, use subagents or `codex exec` in a worktree cut by the fallback
below. When the harness has no Agent/Task/subagent tool at all, use the
session-creation fallback below if available; without any dispatch tool,
Phase 2 cannot run. Once a dispatch mechanism exists, any harness that
lacks one of the four Agent-tool features below uses its fallback, and
under `source: issues` none of those four stops the run.

## No Agent or Task tool

In a remote or triggered session (such as a Claude Code Remote session
fired by a RemoteTrigger), the harness may expose **no Agent/Task tool at
all**.

- **Session-creation fallback.** When the harness exposes a
  session-creation tool (for example
  `mcp__claude-code-remote__create_session`), dispatch each worker as its
  own independent session. Each child session runs in its own container
  with its own repo clone — stronger isolation than a git worktree — so
  the orchestrator cuts no local worktree and removes none. Live runs
  expose three operational caveats that the orchestrator must account
  for:
  - **No messaging into a running child session.** Even when a
    cross-session `SendMessage` tool is present, session credentials may
    refuse delivering to another session. Treat child sessions as
    unmessageable: the 45-minute check-in in
    [the wall-clock bound](worker-finish.md#wall-clock-bound) becomes
    unconditionally stopping the child at the bound (for example with
    `interrupt_session`), with no guarantee the worker gets a chance to
    push cleanly first.
  - **Stale or frozen progress polling.** Polling a child session (for
    example with `get_session`) can return byte-identical `task_summary`
    and `updated_at` snapshots across long stretches of active work. Do
    not burn wall-clock time trusting those summary fields or judging
    liveness from them; rely on external signals (pushed branches, open
    PRs, issue comments) and coarse status or commit fields when present
    (such as `status_bucket` or
    `external_metadata.checkout_commits`/`current_branches`), not
    `task_summary`.
  - **Unrecoverable local work on stop.** Stopping or interrupting a
    child session can report unpushed local work (for example
    `unpushed_work: true`) with no tool to reach into the child container
    to recover or push it. Do not wait indefinitely or retry blindly:
    [reconcile](worker-finish.md#reconcile-before-phase-4) the issue
    strictly on what landed externally (with no PR or usable external
    outcome, treat it as "no usable change" → `agent-failed`), and post
    a comment on the issue naming the child session id so a human can
    resume it directly.

## No dispatch mechanism at all

If the harness exposes neither an Agent/Task/subagent tool nor a
session-creation equivalent (and under `source: work-orders` the
[Cloud fallback](work-orders.md#cloud-fallback) is not used),
`implement-queue` **cannot run Phase 2 at all**. Phase 0 checks for a
worker-dispatch mechanism and reports this capability gap **before**
Phase 1 claims any issues
([preflight.md](preflight.md#step-6-worker-dispatch-capability)), rather
than claiming issues into `in-progress` and discovering the gap mid-run
in Phase 2. With no dispatch mechanism, claim nothing in Phase 1 and
skip Phase 2.

## Partial Agent-tool feature fallbacks

- Per-worker worktree. Absent (no `isolation` argument): the
  orchestrator cuts each worktree after `base-freshness`, under
  `.claude/worktrees/`, with `git -C <repo> worktree add --no-track
  <path> -b <branch> refs/remotes/origin/main`. Without `--no-track`,
  a remote-tracking start point makes `origin/main` the new branch's
  upstream, so a push that names no branch can target `main`. Tell
  that worker in its brief to push with `git push -u origin <branch>`,
  never a bare `git push`. The orchestrator removes the worktree: by
  the Phase 4 empty-worktree rule when the worker ended with no commit,
  by the `reap` hook once its PR merged.
- Per-worker model. Absent (the harness refuses a per-call model):
  dispatch on the harness's default model, treat the `model` hook's
  answer as advisory, and say so once in the run report; never fail
  the batch over it. A dispatch refused with an error naming the model
  argument is re-sent once without it. A re-send that is refused too
  failed for another reason and is handled as a worker failure.
- Usage on completion. Absent: leave the usage fields empty and still
  write the row (the `telemetry` rule below).
- Messaging a running worker. Absent: dispatch needs none, and the
  45-minute check-in becomes stopping the worker at the bound (the
  Wall-clock bound below).

Under `source: work-orders`, a worker with no usage gets no row from
the consumer repo's `budget_guard.py record`, and the run report names each unrecorded
order, because the ledger then reads low. Under `source: work-orders`,
a harness without worktree isolation follows the Cloud fallback in
[references/work-orders.md](work-orders.md#cloud-fallback), not the
orchestrator-cut worktree.

## Optional companion tools for multi-session supervision

`implement-queue` requires no third-party tools or plugins. When you want
interactive visibility or async CI triage alongside unattended runs:

- **`claude-squad`** ([`smtg-ai/claude-squad`](https://github.com/smtg-ai/claude-squad)):
  optional terminal TUI for supervising concurrent worktree agent
  sessions when you prefer interactive oversight alongside autonomous
  batches (requires Go and a TTY).
- **`claude-code-action`** ([`anthropics/claude-code-action`](https://github.com/anthropics/claude-code-action)):
  optional GitHub Actions workflow for async `@claude` PR review and
  follow-up triage on queue-opened pull requests.
- **`worktrunk`** ([`max-sixty/worktrunk`](https://github.com/max-sixty/worktrunk)):
  dual MIT/Apache-2.0 Git worktree lifecycle CLI (3/3 clean on
  worktree-lifecycle fixture at half the commands of raw `git`, with a
  dirty-worktree guard) for manual inspection or cleanup beside
  `implement-queue`.
- **`cc-safety-net`** ([`kenryu42/cc-safety-net`](https://github.com/kenryu42/cc-safety-net)):
  MIT PreToolUse destructive-command guard (24/32 blocked, 0/24 false
  positives, ~65 ms/call) for unattended worker worktrees.
- **`sandcastle`** ([`mattpocock/sandcastle`](https://github.com/mattpocock/sandcastle)):
  MIT OS-level sandbox wrapper (`RUN`) for unattended AFK loops.
- **`herdr-app`** ([`herdrdev/herdr-app`](https://github.com/herdrdev/herdr-app)):
  Apache-2.0 (`RUN`) cross-platform GPUI desktop client on `herdr-core`
  (`hc`) for multi-harness supervision (set `"telemetry": false`;
  built-in `changes` mod is a read-only diff preview).
- **`orca`** ([`stablyai/orca`](https://github.com/stablyai/orca)):
  MIT (`RUN`) all-in-one parallel-agent ADE and scriptable headless
  orchestrator (`orca serve`/`orcad`) across 30+ CLIs. Electron surface,
  default-on PostHog telemetry and agent hooks on new installs, pairing
  server binding `0.0.0.0` — disable telemetry/hooks if used.
- **`herdr`** ([`herdrdev/herdr`](https://github.com/herdrdev/herdr), Apache-2.0, `REVIEW`)
  and **`t3code`** ([`pingdotgg/t3code`](https://github.com/pingdotgg/t3code), MIT source, `REVIEW`):
  Tier-2 source-audited alternatives (`herdr`: single-binary Rust
  multiplexer without Electron/`tmux`; `t3code`: remote desktop/web/mobile
  control plane with DPoP-scoped auth, default-on `minimal` telemetry).

**Fallback:** rely on `implement-queue`'s built-in subagent/worktree
dispatch and standard PR checks.
