# On-demand tools

Tools this repo keeps outside CI and outside `make check`. `CLAUDE.md`
names them and points here; read a tool's entry before running it.

On demand only (real model runs, costs money, never CI; both need
the `claude` CLI):

- `python3 tools/trigger_eval.py` — routing eval (`--offline` runs a free
  offline lexical routing and pairwise description-similarity diagnostic,
  never writing to `evals/results/` or `LEDGER.md`)
- `claude plugin eval . --scaffold --model claude-sonnet-5
  --judge-model claude-haiku-4-5 --max-cost-usd 15 --no-publish
  --allow-tools Write Edit "Bash(python3 *)" "Bash(git *)"` — per-skill
  with/without-plugin delta over `plugin-evals/` (the manifest's
  `experimental.evals`, so `evals/results/` is never written; ADR-0081).
  `--tag <skill>` runs one suite. Output lands in gitignored
  `plugin-evals/results/`. A cited run's `aggregate-result.json` is
  copied unedited to append-only `plugin-evals/records/<date>[-N].json`.
  It is eval evidence and never graduates LEDGER maturity.
  <!-- drift-ignore: aggregate-result.json -->

Also on demand, but free and needing nothing installed — a review
pre-pass, deliberately **not** a gate:

- `python3 tools/test_canary.py [--target module.ATTR ...]` — vacuous-test
  canary (docs/kb/verification-survey-2026-12.md): empties each registered
  collection (`lint.CHECKERS`, `protocol.STAGES`, `factory.VERBS`, etc.)
  in an isolated child process without mutating source files on disk,
  runs its owning test modules, and reports any collection that still
  passes when empty (`SURVIVED`). Tests that fail with the collection
  intact too are a probe error, not a kill. Exit 0 when every target is
  killed, 1 on any survivor or probe error, 2 on bad usage. Free,
  offline, and outside `make check`. `python3 tools/factory.py test-canary` is the
  same tool.
- `python3 tools/one_owner.py` — which facts this repo's own Python modules
  state twice (the same value in two modules, or two functions reading
  the same payload keys), as `one-owner:` problem strings. It is outside
  `make check` and outside every workflow, so a finding never colours
  main red — it is a question for a human. A deliberate second owner is
  recorded with a `# one-owner:` marker at the definition it excuses
  (ADR-0061), and the pass re-derives that carve-out in both directions
  on every run.
- `python3 tools/decompose_signals.py` — Decompose outcome signals (re-plan,
  design gaps routed to Architect, review-traced findings) per run and in
  aggregate, read from the git refs the clone already holds, each
  boundary labelled observed or inferred (ADR-0109). Free and outside
  every gate, like `one_owner.py`. It never fetches: PR head refs count
  only after the manual `git fetch origin
  '+refs/pull/*/head:refs/remotes/pr/*'`, and a shallow clone (a cloud
  session's) is a problem until `git fetch --unshallow`. `--record` writes the result
  append-only to `evals/results/decompose-signals-<date>[-N].json`, on a
  clean `docs/` only; factory evidence, never LEDGER evidence.
- `python3 tools/eval_trends.py` — a per-surface pass-rate trend view over the
  records the repo already holds (`evals/results/`, `plugin-evals/records/`),
  grouped by comparable suite and case set, each rate with a Wilson 95
  percent interval, and cost per pass where a plugin record carries a cost
  (ADR-0115; the metric set and its failure modes are in
  `docs/research/eval-quality-metrics-2026-10-21.md`). Free, read-only and
  outside every gate: it makes no model or network call and writes nothing,
  so it also sits outside `make check`. Below the minimum (30 cases in every
  record, 2 distinct days) it prints an inventory and `REFUSED` lines in
  place of a trend, and a refusal exits 0 (it is data); only a malformed
  record exits 1. It measures recorded history only and moves no LEDGER
  maturity. `python3 tools/factory.py eval-trends` is the same tool.
- `python3 tools/goal_metrics.py [--days 28] [--append
  docs/factory/goal-metrics.jsonl]` — ADR-0135's four goal metrics over
  merged PRs: lead time, escape rate, unattended share and overhead ratio.
  It reads `gh` (one PR listing plus one REST commit read per product PR,
  about a minute), writes only with `--append`, and exits 1 with nothing
  written on a failed or truncated read. The escape rate falls back to
  "a later `fix` PR touched the same shipped file" whenever a fix names no
  PR with `Fixes-PR: #N`, so it over-counts until that trailer is in use.
  It also lists the `docs/process-register.md` rows with no real catch
  in 60 days (`sunset_flags`, ADR-0135's sunset rule).
  An Owner touch is an Owner-login commit, review or comment; an agent
  that comments as the Owner's account counts as a touch. It is a
  measurement, never a gate. No workflow runs it since ADR-0145, so a new
  row lands only when someone runs it with `--append` and commits it.
  `python3 tools/factory.py goal-metrics` is the same tool.
- `python3 tools/decompose_lessons.py` — the Decompose lessons ledger (ADR-0113):
  contrast pairs of a hit run and a clean run, from the three outcome
  signals only, collapsed to voted, sourced lessons in
  `docs/factory/decompose-lessons.jsonl`, plus a treated-versus-untreated
  re-plan comparison. Free, outside every gate and making no network
  call, like `decompose_signals.py`. With no argument it only reads;
  `update` is the one writer and the Owner runs it. No command takes
  lesson text from a person, and the tool ships no lesson.
  <!-- drift-ignore: docs/factory/decompose-lessons.jsonl -->
- `python3 tools/decompose_grade.py <breakdown.md> <architecture.md> [<prd.md>]` —
  scores a produced Decompose breakdown against the architecture it was
  drafted from and prints one line per defect (a component no item names, a
  dangling `Blocked by`, an uncheckable `Accept` line, an item spanning more
  than three components), exit 0 clean, 1 with defects, 2 on bad input
  (ADR-0114). Free and outside every gate, making no model or network call,
  like the two above. It is calibrated to fixture-spelled breakdowns and is
  not a retroactive audit of shipped runs. Its harness counterpart,
  `plugin-evals/decompose/`, is authored and has never been run; there is no
  LEDGER change.
- `python3 tools/voice_grade.py <reply.md> [<reply.md> ...]` — prints each
  reply's proxy token count and one line per house-voice slop pattern
  found outside code, exit 0 clean, 1 on any slop, 2 on bad input
  (ADR-0119). Free and offline, outside every gate and outside `make
  check`, like the three above. The count is a proxy, not Claude's
  tokenizer: it is valid only for comparing two replies to the same
  prompt. `python3 tools/factory.py voice-grade` is the same tool.
- `python3 tools/permission_canary.py [--harness NAME]... [--json] [--keep]`
  — permission parity across the installed harnesses (#2603,
  `docs/harnesses.md`): a deny rule, a read-only subagent and a hook,
  reported `pass`, `fail` or `not verified`. Temporary projects are built
  only for installed Claude Code, Codex, OpenCode (no hook) and Grok. Exit 0 when nothing failed (not a parity claim), 1 on
  a fail, 2 on bad usage. No model call; it runs the installed harness
  binaries, which may make their own network requests. With `--keep` the
  temporary tree stays and is yours to delete. Never evidence that a
  project's own rules carried over, or that a `not verified` row is safe.
  `python3 tools/factory.py permission-canary` is the same tool.
- `python3 tools/spec_lint.py [root]` — validates optional living product
  specs under `docs/spec/<product>/<capability>.md` (ADR-0146): layout
  depth, lowercase kebab-case names, UTF-8 decoding, 16,384-byte UTF-8
  cap, required `##` sections (`Current shipped behavior`, `Invariants`,
  `Requirements`), and unique `REQ-` IDs linked to automated test paths.
  Absent `docs/spec/` reports 0 problems and exits 0; exit 1 on problems,
  2 on bad usage. Free and offline, outside `make check`.
  `python3 tools/factory.py spec-lint` is the same tool.
- `python3 tools/svg_check.py <file.svg|file.html> [--embed-width PX] [--animated]` — refuses a DTD or
  entity without expanding it, names every duplicate id, dangling
  `url(#…)` or `href`, external link and missing root `width`/`height` in
  a diagram SVG (or in each SVG inlined in an HTML page, which needs no
  root size), and reports its smallest text size at the embed width
  (default 830px), scaled by the `transform` attributes and inline styles
  around it. Exit 0 clean, 1 with defects, 2 when the file was not
  checked. Free and offline, outside every gate and outside `make check`,
  like the four above. The size is a report, never a failure.
  `animated-diagram`'s step 7 runs it. `python3 tools/factory.py svg-check` is the
  same tool.
- `python3 tools/reap_worktrees.py [--apply | --no-fetch]` — reaps merged, idle
  worktrees under `.claude/worktrees/` by the four tests in
  `.claude/implement-queue.md` `## reap`. A dry run unless `--apply`: it
  removes no worktree or branch, but it fetches and prunes remote-tracking
  refs unless `--no-fetch` (refused with `--apply`), and fetches a merged
  PR's head by its pull ref when test 4 needs it and it is not local
  (never under `--no-fetch`). Never `--force`, never
  the main checkout or a worktree elsewhere (listed with its size), and a
  failed command or fetch is a failure, never a pass. Root-only and outside
  every gate (ADR-0128); it needs `git`, `gh` and `lsof`.
  <!-- drift-ignore: .claude/worktrees/ -->

External, never a dependency and never CI (the repo is stdlib-only):
installed into a throwaway virtualenv outside the repo, and a review
pre-pass only, like the free tools above:

- NVIDIA SkillEvaluator (`skillevaluator`, a pip package) — validates a
  skill against the Agent Skills spec. Install with `uv venv --python
  3.12 <tmp>/.venv && uv pip install --python <tmp>/.venv/bin/python
  skillevaluator`, then per skill `<tmp>/.venv/bin/skillevaluator validate
  skills/<name> --tiers 1 -r json -o <tmp>/r/<name>`. Tier 1 is offline
  and free. Tier 2 needs an embedding provider key
  (`SKILL_EVAL_EMBEDDING_PROVIDER=nv_build` with `NVIDIA_API_KEY`, or
  `openai` with `OPENAI_API_KEY`) and does not run offline; Tier 3 (live
  agent evaluation) needs a model key, the `skillevaluator[tier3]` extra
  (it imports `harbor`) and Docker, and costs money. Neither has been run
  on this repo: the Owner chose (2026-11-15) to skip them rather than add
  a model-provider key (NVIDIA Build, OpenAI, Anthropic for Tier 3, or an
  OpenAI-compatible local endpoint via `SKILL_EVAL_LLM_BASE_URL` /
  `SKILL_EVAL_EMBEDDING_BASE_URL`), so `trigger_eval.py` and `claude
  plugin eval` remain the measures of skill behaviour. Per-skill
  checks also belong on the export described next, as
  `<tmp>/repo/skills/<name>`. A
  plugin-level run goes over a `git archive origin/main
  .claude-plugin skills` export, never the checkout: on the checkout it
  walks `.claude/worktrees/` and did not finish in 10 minutes, and even
  the 744 KB export takes over 10 minutes. Exit 0 pass, 1 changes
  required (any failed Tier 1 validator). It is good for the spec's
  schema (it found the missing `metadata.author`), secrets and
  unicode-smuggling scans, and a second opinion on description overlap.
  Its `author_format` validator (high, blocking) wants `metadata.author`
  as `Name <email@host>`; the Owner declined that (2026-11-15) because it
  would publish an email address, so every skill still exits 1 at Tier 1
  on it. Do not re-propose the format without the Owner.
  Never evidence for (false positives on this repo's skills, observed
  2026-11-15 with skillevaluator 0.9.0 at origin/main 81adfe1):
  - PII-CRITICAL on any `scheme://user:password@host` URL, placeholders
    included (`USER:PASSWORD@HOST` fails too); `prisma-migrations`'
    examples need the password segment.
  - Security "Hidden Instructions" on the repo's own HTML-comment
    markers: the md-claims ignore marker, the drift-ignore marker and SVG
    authoring comments.
  - "Tool misuse", "anti-refusal" or "credential access" on text that
    forbids the thing or names it in a diagnostic (a sentence forbidding
    a hard git reset, a mention of the netrc file).
  - "Whitespace padding" on Markdown table column alignment.
  - Quality deductions for a missing `version`, `## Purpose`,
    `## Limitations`, `## Troubleshooting` or `## Examples`, for long
    descriptions, and for a `TEMPLATE.md` in a skill root: generic
    template rules that conflict with this repo's skill contract (one
    plugin version, ADR-0095; trigger-tuned descriptions).
  Also never evidence for (second pass, observed 2026-11-15 with
  skillevaluator 0.9.0 at origin/main 7a11059):
  - "Unexpected nesting depth for general skill" on every skill: the
    checkout's folder is itself named `skills`, so paths read
    `skills/skills/<name>`. On the `git archive` export the finding
    disappears.
  - "Broad description without negative triggers": it matches literal
    "Do NOT use" phrasing only, and flags descriptions that state their
    boundaries in the house style ("Not `doctor` (...)", "Designing the
    data model is architect; ..."). Of eight flagged, only `architect`
    truly lacked one, and its description now names its boundaries.
  - "Deeply nested references" when a references file cross-links a
    sibling reference: in all five flagged skills (`deepen`,
    `implement-queue`, `lean`, `polish`, `review`) the sibling is also
    linked directly from SKILL.md, so nothing is two levels deep.
  - "Resource-based skill lacks documentation of available resources"
    on `prisma-migrations`, whose SKILL.md lists all three `assets/`
    files.
  - "missing-reference" caveats (info): they mean only that link targets
    outside the skill folder were not inspected. `lint.py` covers
    cross-skill references; open any other target, since nothing checks
    it (ADR-0145).
  - "Description contains vague words" (`factory-init`) and "uses
    first/second person" (`house-voice`, whose "my" sits inside quoted
    user phrases): keyword hits on specific, third-person descriptions.
