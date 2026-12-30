# Execute mode (`improve execute <plan>`)

Run **only** when the user explicitly invokes `improve execute <plan>`.
Planning modes never enter this file and never edit source files.

## 1. Validate inputs before cutting a worktree

1. Confirm `<plan>` exists, is readable, and contains **Exact scope** and
   **Verification commands**. If missing, stop and ask the user to
   complete or regenerate the plan with `improve plan`.
2. Inspect `git status` in the primary checkout without disturbing any
   dirty or untracked files.
3. Resolve the default remote branch (`origin/main` or `origin/HEAD`).

## 2. Cut an isolated git worktree (`--no-track`)

Never commit directly to `main` or modify the user's active branch:

```sh
git fetch origin <default>
git worktree add --no-track -b improve/<slug> <worktree-path> refs/remotes/origin/<default>
```

Using `--no-track` prevents `origin/<default>` from becoming the new
branch's upstream, so a mistaken bare push cannot target `main`. Choose a
clean sibling or temp path (for example `.claude/worktrees/improve-<slug>`
or `/tmp/improve-<slug>`).

## 3. Execute across the 6 supported CLIs

All six harnesses run the exact same plan inside the isolated worktree:

| CLI | Isolation / execution path |
| --- | --- |
| **Claude Code** | Run via `Agent` with worktree isolation (or execute inside the cut worktree) |
| **Codex** | Run via subagent or `codex exec` inside the orchestrator-cut worktree (`$<skill>`) |
| **Antigravity** | Run via `invoke_subagent` with `Workspace: "share"` or `"branch"`, or execute inside the cut worktree |
| **OpenCode** | Execute directly inside the orchestrator-cut worktree |
| **oh-my-pi (`omp`)** | Execute via `task` / `bash` tools inside the orchestrator-cut worktree (`/skill:<skill>`) |
| **Grok** | Execute directly inside the orchestrator-cut worktree |

If a subagent runs the plan, pass the full plan contents (or absolute
path) and remind it that it inherits none of this skill's context.

## 4. Follow TDD steps and stop conditions

1. Carry out the plan's **Ordered TDD steps** in sequence: write the
   failing test (RED), implement the minimal change (GREEN), refactor only
   within **Exact scope**.
2. Run every command in **Verification commands** verbatim inside the
   worktree and keep its real exit code and summary output.
3. **Respect stop conditions:** if a referenced file or symbol changed, a
   verification fails twice, or the fix needs edits outside **Exact
   scope**, stop immediately and report what you found rather than
   improvising.

## 5. Commit on the branch and report cleanly

1. Confirm `git status` and `git diff --stat` inside the worktree contain
   only files listed in **Exact scope**.
2. Commit on `improve/<slug>` with a clear message referencing the plan
   filename.
3. Report:
   - Worktree path and branch name (`improve/<slug>`)
   - Commit SHA and changed files
   - Exact verification commands run with exit codes and key output
   - Any stop condition hit, skipped check, or follow-up decision
4. Do **not** push, open a PR, merge, or delete the worktree unless the
   user explicitly asked for that step.
