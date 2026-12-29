---
summary: Evaluation of kunchenguid/firstmate (ed7ea46): declined runtime/watcher/teardown imports; harness quirks overlap #2532, rest lack ADR-0135 evidence here.
sources: skills/implement-queue/references/harness-needs.md, skills/implement-queue/references/loop-and-cleanup.md, skills/implement-queue/references/worker-finish.md, skills/implement-queue/references/worker-brief.md, tools/reap_worktrees.py, docs/adr/0135-project-goal-and-prioritization.md
verified: ac504c23
related: software-factory-repos-survey, skills-repos-survey-2026-12-12
checked-against: GitHub API reads of kunchenguid/firstmate at ed7ea46a36af068badcd1c2adbcd268f3e75cd55 (2026-12-23); read not run, not cloned
checked: 2026-12-23
max-age: 90d
---

# kunchenguid/firstmate evaluation (issue #2528)

Evaluated `kunchenguid/firstmate` at commit `ed7ea46` (read via `gh api`,
never cloned or executed) against our `implement-queue` references and
`tools/reap_worktrees.py`. Re-check by reading the named paths at a newer
commit of `kunchenguid/firstmate`.

## Verdict

- **Do not adopt as a dependency or replace `implement-queue`.**
  `firstmate` is a bash/Node terminal-multiplexer supervisor with 273
  entries in `bin/` and 19 harness adapter docs. Pulling any runtime
  layer into this stdlib-only plugin would break our hard conventions
  and spike the ADR-0135 overhead ratio.
- **External composition works as-is.** Running `skills` stage skills
  inside `firstmate` crewmate worktrees requires no repo changes here.
- **No new follow-up issues filed.** Harness adapter quirks that clear
  the ADR-0135 bar were scoped in issue `#2532` (closed 2026-12-23); the
  remaining `firstmate` patterns either target interactive TUI panes
  that our plugin does not launch or have no recorded incident in this
  repo.

## Deep-read comparison

### 1. Harness adapter contracts (`agy.md`, `claude.md`, `codex.md`)

Read from `.agents/skills/harness-adapters/references/harness/` plus
`bin/fm-agy-trust.sh`. Our
`skills/implement-queue/references/harness-needs.md` covers
dispatch-level fallbacks (missing Agent/Task tool, remote session
creation, stale `task_summary` polling, partial Agent-tool features),
not interactive TUI pane edge cases.

- **Antigravity (`agy.md`, `bin/fm-agy-trust.sh`):**
  - Process names are `agy` (1.2.0 Linux) or `antigravity` (1.5.6 mise
    Linux, 1.5.20 Homebrew macOS); sandbox init `exe` counts only when
    `argv[0]` basename is `agy` or under path component
    `antigravity-cli` (`bin/fm-agy-process-lib.sh`). No env marker is
    reliable (`AGENT=1` is inherited; `CLAUDECODE` is not cleared).
  - Folder-trust pre-registration writes **both** logical and resolved
    cwd paths to `~/.gemini/antigravity-cli/settings.json`
    `trustedWorkspaces` because `agy` compares the logical cwd, and an
    unanswered dialog redirects the turn into `agy`'s scratch directory.
    Refuses anything except a linked worktree of the spawning project.
  - `.agents/hooks.json` (agy 1.4.9): every top-level key is parsed as
    a named hook spec; an extra top-level key such as `version` silently
    disables the entire file. `PreToolUse` prints nothing to allow, and
    a JSON object without `decision` denies.
  - Rendered-tail fallback matches pinned `esc to cancel` for busy and
    reports `unknown agy-regex` when absent (never idle, because long
    turns scroll the row out). `? for shortcuts` marks idle;
    `Generating...` beside the spinner is not a signal.
  - `--effort` accepts `low|medium|high` (`xhigh`/`max` omitted).
- **Claude (`claude.md`):**
  - Three interactive dialogs are not suppressed by
    `--dangerously-skip-permissions` in TTY mode: workspace trust
    (pre-registered in `${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json`),
    external `CLAUDE.md` imports (sending Escape records a permanent
    decline: `hasClaudeMdExternalIncludesApproved: false`,
    `hasClaudeMdExternalIncludesWarningShown: true`), and once-per-machine
    bypass-permissions (avoided by `--permission-mode auto`).
  - `skillListingBudgetFraction` (default `0.01`) drops descriptions
    from least-invoked skills first; opt-in per home in
    `.claude/settings.local.json`, never tracked project settings.
  - `StopFailure` (Claude Code 2.1.317) replaces `Stop` on API errors,
    honors `asyncRewake: true` and exit 2, and cools down via
    `FM_CLAUDE_STOPFAILURE_REWAKE_COOLDOWN` (default `300` seconds).
  - Ghost text in empty composers is disabled via process-scoped
    `CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false` (`--prompt-suggestions`
    only covers print/SDK mode).
- **Codex (`codex.md`):**
  - Skills invoke as `$<skill>` (`/<skill>` is rejected as unrecognized
    command). Leading `$` opens an autocomplete popup that swallows fast
    Enter; `bin/fm-send.sh` settles 1.2s only when `harness=codex`.
  - Hook trust modal ("Hooks need review") starts on "Review hooks" and
    cannot be answered without arrow keys; crewmates disable hooks
    rather than using `--dangerously-bypass-hook-trust` (which runs
    untrusted hooks) and use `-c notify=` for turn-end.
  - Pane workers have no live-verified semantic busy source
    (`codex-unverified`). Stop hooks run with PWD at the project root
    and no `CODEX_PROJECT_DIR` / `CODEX_WORKSPACE_ROOT` / `CODEX_CWD`.
  - Native async Stop park verified on codex-cli 0.163.0 via
    `bin/fm-codex-stop-park.sh` (`codex queue --thread`).

### 2. Zero-token supervision and wedge classification

Read from `bin/fm-busy-lib.sh` (1,367 lines, 61 KB), `bin/fm-watch.sh`
(5,813 lines, 303 KB), and `docs/wedge-alarm.md` (44 lines).

- `fm-busy-lib.sh` writes one atomic line per task
  (`v1 gen=<token> seq=<uint> state=<busy|idle|unknown> source=<token>
  event=<token> ts=<epoch>`), enforces a per-harness trusted-source
  table, and fails closed to `unknown` (never `idle`) on missing,
  malformed, stale, or untrusted records.
- If a record is still the untouched `fm-spawn` seed and the captured
  tail matches a trust, sign-in, or first-run screen, it reclassifies
  to `unknown launch-prompt` rather than falsely reading `busy`.
- `fm-watch.sh` absorbs wakes only on positive execution evidence,
  escalates stuck panes with `demand-deep-inspection` and optional
  `PERMANENTLY-WEDGED` caps, and defers wedges when worktree files are
  actively written (`wedge_defer_writing`) or an external wait is
  declared (`paused:`). `docs/wedge-alarm.md` adds process-group-bounded
  (10s) out-of-band alerts with a discard test seam
  (`FM_WEDGE_ALARM_EXEC`).
- Our `implement-queue` already avoids stale-summary polling by
  relying on external signals (`harness-needs.md`: pushed branches, open
  PRs, issue comments) and bounds workers with the 45-minute check-in
  plus 10-minute grace (`worker-finish.md`).

### 3. Landed-work teardown proof and `ship` vs `scout` split

Read from `bin/fm-teardown.sh` (4,388 lines, 208 KB),
`bin/fm-landed-lib.sh` (79 lines), and `bin/fm-brief.sh` (905 lines,
60 KB).

- `fm-teardown.sh` refuses dirty/untracked worktrees
  (`--untracked-files=all`), proves work landed via remote-tracking
  refs, merged PR heads (`refs/pull/<n>/head`, ancestor or
  whitespace-exact patch IDs), or content-in-default tree proof
  (`git merge-tree --write-tree`, Git 2.38+), and records pending
  backlog closes atomically (`state/<id>.backlog-close`, `mode=retain`
  for open captain calls). It runs `git clean -ffdq` only on scratch
  (`kind=scout`) or `--force` returns to clear nested git repos.
- `fm-landed-lib.sh` keeps one shared `jq` predicate distinguishing
  shipped PRs, completed scout reports, local-only completions, and
  captain-hold rows so answered questions or reportless scouts never
  render as shipped deliveries.
- `fm-brief.sh` separates `--scout` (read-only deliverable
  `report.md`, scratch worktree, no branch/push/PR) from ship
  `--mode <no-mistakes|direct-PR|local-only>`, and splits
  `## Captain's intent` from `## Firstmate spec`.
- Our `tools/reap_worktrees.py` (439 lines, stdlib Python) already
  enforces clean checks (`IN_PROGRESS` git ops, `--untracked-files=all
  --ignore-submodules=none`, `assume-unchanged` / `skip-worktree` flags),
  `lsof -w +D` idle check, no-open-PR check, locked and nested-worktree
  guards (by `os.stat` dev/ino), cross-repo PR rejection, full-ref
  `refs/remotes/origin/main` ancestry, and merged PR `pull/<n>/head`
  ancestry (including `--search <tip>` for retry workers).
- Observed internal drift (not a `firstmate` import):
  `skills/implement-queue/references/loop-and-cleanup.md` also documents
  reaping closed-unmerged PR worktrees, while `tools/reap_worktrees.py`
  (`test_tip_merged`) only reaps merged PRs and `origin/main` ancestors.
  Keeping unmerged worktrees is fail-safe, so no issue was filed from
  this survey.
- Our `worker-brief.md` item 9 already covers no-PR evidence and
  already-resolved outcomes; read-only research runs via `audit`,
  `deepen`, or `automate`.

### 4. Clone refresh and lock-recovery guards

Note: issue #2528's initial evaluation pointed at `fm-teardown.sh` for
`packed-refs.lock` recovery, but at `ed7ea46` that guard lives in
`bin/fm-fleet-sync.sh` and `bin/fm-lock-lib.sh` (104 lines);
`fm-teardown.sh` shares `fm-lock-lib.sh` for worktree `index.lock`.

- `fm-lock-lib.sh` proves a lock stale only when (1) it exists, (2)
  `lsof` proves no live holder on both the lock file and its companion
  directory (missing `lsof` or error fails safe as live), and (3) mtime
  age meets a caller threshold (30s in `fm-fleet-sync.sh`).
- `fm-fleet-sync.sh` auto-recovers only a clean detached HEAD that is an
  ancestor of `origin/<default>`, verifies each candidate is its own
  clone root (preventing git discovery from walking up), and reports
  every other state loudly as `STUCK:` without forcing or stashing.
- `fm-ff-lib.sh` resolves `refs/heads/<default>` instead of `HEAD` so a
  primary checkout stranded on a feature branch cannot propagate.
- Where it cuts worktrees itself, our `implement-queue` cuts them from
  `refs/remotes/origin/main` with `--no-track` and never advances local
  `main`, so detached-HEAD recovery and local-branch fast-forward do
  not apply. No orphaned `packed-refs.lock` failure is recorded in
  this repo.

## Dispositions

| Candidate | Metric | Disposition |
|---|---|---|
| `firstmate` bash/multiplexer runtime (`bin/`, 273 entries) | overhead ratio | Declined: violates stdlib-only plugin constraint and adds large maintenance drag with no named metric gain |
| Live-verified quirks in `agy.md`, `claude.md`, `codex.md` (`.agents/hooks.json` top-level `version`, `skillListingBudgetFraction`, `$<skill>` vs `/<skill>`, Codex hook-trust modal) | unattended share / escape rate | **Tracked** in issue `#2532` (closed 2026-12-23); no duplicate issue opened |
| `agy` `trustedWorkspaces` logical-path pre-registration and `CLAUDE.md` Escape-decline trap | unattended share | Declined for now: specific to interactive TUI pane launchers (`fm-spawn.sh`); plugin uses harness-native subagent dispatch with no recorded failure |
| `fm-watch.sh` / `fm-busy-lib.sh` daemon + `launch-prompt` sidecar state + `wedge-alarm` | unattended share / overhead ratio | Declined: 364 KB of pane-watching bash for PTY workers; `harness-needs.md` and `worker-finish.md` already cover remote/plugin bounds |
| `fm-teardown.sh` landed proof, `fm-landed-lib.sh`, `fm-brief.sh` `--scout` split | escape rate / overhead ratio | Declined: `tools/reap_worktrees.py` already covers our core safety invariants in 439 lines of stdlib Python; `worker-brief.md` covers no-PR evidence outcomes |
| `fm-lock-lib.sh` stale `packed-refs.lock` proof & `fm-fleet-sync.sh` clone recovery | unattended share | Declined: clean fail-safe design, but zero recorded `packed-refs.lock` incidents here and `implement-queue` does not fast-forward local `main` |
| Unpromoted `data/learnings.md` memory and nautical persona / Relay / voice relay | none | Declined: conflicts with ADR-0078 (`knowledge-base`) and moves no ADR-0135 metric |

## Not verified

- `kunchenguid/firstmate` was read via `gh api` at `ed7ea46`; none of
  its scripts or tests were run, and `docs/verification/agy.md` was
  checked for existence only (sha `3c6e2b8`), not re-read line by line.
- Only `agy.md`, `claude.md`, `codex.md` were deep-read; the other 16
  harness adapter docs (including `opencode.md` and `omp.md`) were left
  to `#2532`, now closed; whether it read them was not checked.
- Star count, license file, and release cadence were not re-queried.
- No closed-PR or transcript sweep was run for rare `packed-refs.lock`
  or `agy` trust-dialog failures outside this repo's tracked issues and
  KB pages.
