# Worker Bash shapes

The one owner of the Bash shapes a worktree-isolated worker may use
(#2319). `implement-queue` (its worker brief and its work-order brief)
and `autorun` copy the block below verbatim into the prompt of every
worker they dispatch with `isolation: "worktree"`. Each of them cites
this file; none restates the block.

Why: the harness refuses a worktree-isolated worker's command it cannot
prove stays inside the worktree. A harvest of 505 transcripts over 14
days in one consumer repo counted 169 such refusals: commands too
complex to check (heredocs, compounds), git aimed at a folder or
redirected elsewhere, a string run through a shell, and a change of
directory. Every refusal costs the worker a turn and a retry.

## The block to copy

> **Bash shapes.** This worker runs worktree-isolated, and the harness
> refuses any command it cannot prove stays inside the worktree.
> - One plain command per call: no heredoc, no `&&`, `||`, `;` or `|`
>   compound, no `$(...)` or backticks, no `bash -c` or `eval`.
> - Never `cd`. Name every file by its absolute path.
> - Write file content through the Write or Edit tool, never through
>   the shell (`echo >`, `cat >`, `tee`, `sed -i`).
> - Run git as `git -C <absolute worktree path> <subcommand>`.
> - Run gh with `--repo <owner>/<repo>` on every call.
> - Logic with more than one step goes in a script written to the
>   scratchpad directory and run as one plain command
>   (`python3 <absolute script path>`).
> - A refused command is reshaped to these rules, never retried as it
>   was.
