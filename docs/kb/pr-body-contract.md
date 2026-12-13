---
summary: A PR body needs a WO id or a "No work order:" line plus Closes #N; B skips locally, only the gh pr create hook catches it early.
sources: tools/gates.py, tools/knowledge_plane.py, tools/validator.py, tools/pr_body_preflight.py, .github/workflows/validator.yml
verified: 35094808575fb40b9328a92e197f693f48a89370
related: gates-scan-every-doc
---

# The PR body is gated on CI, and pre-checked by a hook

`gates.check_pr_traceability` (detector B) reads the pull request body
from the CI event payload. Locally there is no payload, so B **skips
silently** — `python3 tools/gates.py` passes on your machine and the
`pull_request` run fails. It reads like a flaky check; it is not. Only
the `pull_request` run (and a `workflow_dispatch` with `-f pr=<N>`)
carries a body: `validator.yml`'s push run is `main` only, so a PR branch
gets no push run and B never fires on `main`'s own pushes. A
`workflow_dispatch` with no `pr` (what the bot pushes to `main` send,
ADR-0138) checks `main`'s tip and carries no body either, so B skips.

One local catch exists: `pr_body_preflight.py`, a PreToolUse hook in
`.claude/settings.json`, refuses a `gh pr create` whose body fails B
(exit 2, B's strings from `gates.pr_body_problems`, the rule's one
owner). It reads an inline body, a heredoc substitution, a body file
that exists, and a same-call heredoc: `cat > F <<'EOF'` followed in the
same command by `gh pr create --body-file F` is judged on the heredoc's
text, when the writer surely ran, nothing between it and the reader
could have changed F, and nothing before the writer opens a descriptor
onto F or redefines the commands that run. Only that exact writer binds:
`printf` or `tee` to F, a heredoc left unquoted whose body holds `$`, a
backtick or a backslash, and any command between writer and reader that
may rewrite F get a "not checked" note instead. A body file is read as it
is on disk: a truncating redirect earlier in the same command (`> F`,
then `gh pr create -F F`) is not modelled, so a stale passing file is
judged. It fails open: a body it
cannot read (`--fill`,
`--web`, a shell expansion, another repository, a binding it cannot
establish, a `--dry-run`, a command over 256 KB) gets a "not checked"
note and passes; since #2262 the note reaches the agent as the hook's
additional context (a hook's stderr on exit 0 is invisible). `gh pr new`
and `gh pr -R o/r create` are judged like `gh pr create`. A PR opened any
other way, or edited later, is judged by CI's B alone.

The body must carry both, judged after HTML comments are blanked
(`gates._blank_html_comments`, the engine H, M and O share; #1907, #2450): the PR template's own comment is never the
author's declaration, and a WO id or `Closes #N` inside `<!-- ... -->`
counts for nothing. An unclosed `<!--` hides the rest of the body only
when it opens a line, as GitHub renders it; one mid-line or in a code
span is literal text and hides nothing (#2136), unless a later line of the
same paragraph closes the mid-line one (#2418 also reads HTML blocks as
tags, so the rule holds inside them).

1. A work-order id (a four-digit `WO-` token), **or** a waiver line
   matching `No work order: <reason>` (`gates.NO_WO_DECLARATION`; the
   reason must be non-empty).
2. A closing keyword with an issue number — `Closes #N`, `Fixes #N`,
   `Resolves #N` (`knowledge_plane.CLOSES_TOKEN`; the past forms
   `Closed`, `Fixed` and `Resolved` and a colon, `Closes: #N`, match
   too). The waiver does not excuse this half.

Three traps when fixing a red B:

- Issues #178 and #181 are permanent state (the gate queue and the
  improvement journal). Never write `Closes #178` or `Closes #181` to
  satisfy the gate.
- Fix the body, don't re-run the failed job. `edited` is a trigger, so
  the edit itself re-runs the check; a re-run replays the payload it was
  dispatched with, stale body and all (issue #216). A factory-opened PR
  gets no events at all — dispatch `validator.yml` with `-f pr=<N>`.
- A body that only says "Partially addresses #N" has no closing keyword
  and fails B. A PR toward a multi-part issue needs its own issue to
  close, split from the parent.
- `gh pr edit` can exit 1 with a Projects (classic) GraphQL deprecation
  error (`repository.pullRequest.projectCards`), leaving the body
  unchanged and the check red. The REST call works:
  `gh api -X PATCH repos/{owner}/{repo}/pulls/<N> -F body=@<file>`
  (observed 2026-11-09, #1631).

## Quoted tokens, and the job an edit does not re-run

Added 2026-10-10 (from #650).

- The needs-review-label job (`validator.py`'s uncited-skip gate) reads
  a four-digit `WO-` token as a **claim** unless it sits inside a fenced
  block or on a `>` blockquote line (`validator._unquoted`, fences by
  `knowledge_plane.unfenced`). Inline backticks do
  **not** quote it, so a body that merely mentions an order in prose
  makes the job try to flip that order's mirror.
- B and the validator read `Closes #N` differently. B takes it from the
  whole body (HTML comments aside), but the validator's legs resolve the
  work order from a Closes line outside fences and blockquotes only
  (#2164): GitHub closes nothing from a code block, so a fenced Closes
  line passes B and flips no label.
- That job runs only on `opened`/`reopened` or `workflow_dispatch`, not
  on `edited`. Fixing its body does not re-run it: close and reopen the
  PR, or `gh workflow run validator.yml --ref <branch> -f pr=<N>`.

## Stacked PRs never close their issues

Added 2026-10-10 (from #652). GitHub honours `Closes #N` only when the PR
merges into the **default** branch. A PR merged into a parent branch
never closes its issue, not even after the parent lands on `main`, so
the fixed issue looks open and unfixed to an audit. Close it by hand, or
put the `Closes` line on the PR that reaches `main`. The validator's
`merged-label` job agrees since #2166: a merge into a non-default base
marks no order `wo:merged`.

