---
name: improve
description: Turn codebase findings or a request into self-contained plans/*.md for cheap-executor handoff (improve, improve quick, improve <category>, improve plan), or run improve execute <plan> in an isolated worktree. Not audit (findings only), deepen, decompose, autorun or implement-queue.
metadata:
  author: Matt Butler
---

# Improve

Turn codebase audits or concrete improvement requests into **self-contained
execution plans** (`plans/01-<slug>.md`) written so a weaker or cheaper
executor can implement and verify them without re-researching the repo.
**The plan is the product** — planning modes never edit source code or
auto-execute what they write.

Only the explicit `improve execute <plan>` mode edits code, and only inside
an isolated git worktree — never directly on `main`.

## Modes

| Invocation | Mode | Writes |
| --- | --- | --- |
| `improve` | Full audit across all 11 categories into prioritized plans | `plans/*.md` only |
| `improve quick` | Fast high-signal pass (top churn + deterministic scans + critical paths) | 1–3 `plans/*.md` only |
| `improve <category>` | Targeted pass on one category (`correctness`, `security`, `perf`, `tests`, `debt`, `deps`, `dx`, `docs`, `direction`, `inert`, `unpinned`) | `plans/*.md` only |
| `improve plan <description>` | Turn one specific improvement request into a self-contained plan | 1 `plans/*.md` only |
| `improve execute <plan>` | Execute one selected plan inside an isolated git worktree and verify it | Isolated worktree branch only |

## Process — planning modes (read-only on source code)

### 1. Recon — reuse `audit`'s recon and shipped scanners

Read `../audit/references/recon.md` now and follow its two shared steps
(name the absolute repo root + short HEAD first, then check open PRs,
open issues, and `docs/backlog.md` before planning anything).

Run the repo's deterministic recon tools where present:

    python3 <this skill's directory>/../idea-to-prod-runtime/tools/automate_scan.py [repo root]
    python3 <this skill's directory>/../idea-to-prod-runtime/tools/adr_status.py [repo root]

Map the exact build, lint, test, and verification commands plus the
highest-churn files (`git log -n 30 --oneline`). Every command you put in
a plan must be copied from what actually exists in this tree.

### 2. Sweep and reproduce

Read `../audit/references/playbook.md` now for the 11 categories:

1. `correctness`
2. `security`
3. `perf`
4. `tests`
5. `debt`
6. `deps`
7. `dx`
8. `docs`
9. `direction`
10. `inert` (mechanisms that can never fire)
11. `unpinned` (rules satisfiable without the property they claim)

Skip the sweep for `improve plan <description>` — read only the files,
callers, and tests the request touches.

**Reproduce every lead before turning it into a plan.** Confirm the failing
command, missing assertion, dead call site, or measured bottleneck at the
current HEAD. Discard leads that die as by-design, unreachable, or already
in flight.

### 3. Write self-contained plans (`plans/*.md`)

Read [`references/plan-format.md`](references/plan-format.md) now and emit
one file per prioritized improvement (`plans/01-<slug>.md`,
`plans/02-<slug>.md`, ...).

Every plan must hand off cleanly to a cheaper executor:

- Exact file paths, symbols, and line context verified at HEAD.
- Explicit scope and non-goals so the executor does not widen the diff.
- Ordered TDD steps (failing test first, minimal edit, passing test).
- Copy-pasteable verification commands with expected outputs.
- Concrete pitfalls and stop conditions telling the executor when to stop
  and hand back instead of improvising.

Stop once `plans/*.md` are written. Report the prioritized plan table
(file, category, impact, verification summary) and remind the user which
plan they can run with `improve execute plans/NN-<slug>.md`. Never
auto-execute a plan at the end of a planning mode.

## Process — `improve execute <plan>` (explicit invocation only)

Read [`references/execute-mode.md`](references/execute-mode.md) now.

- Confirm `<plan>` exists and carries concrete verification commands.
- Cut an isolated git worktree branched off `refs/remotes/origin/<default>`
  with `--no-track` (never modify the user's checkout or commit directly
  to `main`).
- Follow the plan's ordered TDD steps inside that worktree, run every
  verification command, and commit on the worktree branch.
- If a plan assumption fails or a verification fails twice, stop and
  surface what you found instead of improvising outside the plan.

## Portability (6 CLIs)

Works across **Claude Code** (`/<skill>`), **Codex** (`$<skill>`),
**Antigravity** (`/<skill>`), **OpenCode** (`/<skill>` or bare name),
**oh-my-pi (`omp`)** (`/skill:<skill>`), and **Grok** (`/<skill>`). See
[`references/execute-mode.md`](references/execute-mode.md) for per-CLI
worktree/subagent execution notes.

## Credits

Restated in this repo's voice from **shadcn/improve** (MIT) — no upstream
text copied verbatim: "the plan is the product" strong-planner to
cheap-executor handoff and the five-mode shape (`improve`, `improve quick`,
`improve <category>`, `improve plan`, `improve execute`). Categories 1–9
align with `audit`'s playbook (`../audit/references/playbook.md`), joined
by this repo's `inert` and `unpinned` categories.

## Optional companion tools

`improve` works fully on a bare install — nothing below is required. When
already installed, these optional tools cut lookup churn and speed up
scoped lead discovery:

- **`codegraph`** ([`colbymchenry/codegraph`](https://github.com/colbymchenry/codegraph))
  or CLI-first **`ripwire`** ([`redhat-et/ripwire`](https://github.com/redhat-et/ripwire)):
  gather exact file paths, callers, and symbol context cheaply when
  authoring self-contained `plans/*.md`.
- **`deepsec`** ([`vercel-labs/deepsec`](https://github.com/vercel-labs/deepsec)):
  accelerate `improve security` lead discovery (still reproduce every
  lead before writing a plan).
- **`serena`** ([`oraios/serena`](https://github.com/oraios/serena)):
  LSP-safe symbol renames during explicit `improve execute <plan>`
  worktree runs. Scope per-project and keep `execute_shell_command`
  disabled where the harness already provides shell access.

**Fallback:** rely on `automate_scan.py`, `adr_status.py`, and standard
repository search and editing tools.

## Rules

- **Strict mode separation:** `improve`, `improve quick`,
  `improve <category>`, and `improve plan <description>` write only
  `plans/*.md`. They never edit source files and never auto-execute plans.
- **Worktree isolation in execute mode:** `improve execute <plan>` runs
  only when explicitly asked with a plan path, always in an isolated git
  worktree, and never commits directly to `main`.
- **Reuse shared assets:** cite `../audit/references/recon.md`,
  `../audit/references/playbook.md`, `tools/automate_scan.py`, and
  `tools/adr_status.py` — do not duplicate their contents here.
- **Evidence before plans:** never write a plan for an unverified hunch,
  a duplicate of an open PR/issue, or a secret value.
- **Self-contained handoff:** if a plan tells the executor to "go explore
  the repo and figure out how X works", it is unfinished — finish the
  research before writing the plan.
- **Keep `SKILL.md` lean** and portable across Claude Code, Codex,
  Antigravity, OpenCode, `omp`, and Grok.

## Installed by the skills CLI

This copy came from this repo's `npx` branch. The plugin root these
steps name is the sibling folder `../idea-to-prod-runtime/`, which holds the
pipeline protocol, `CONTEXT.md`, and every tool under `tools/`. Where a
step runs a tool from the plugin root, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/<tool>.py`. Two
plugin features are absent: the `/idea-to-prod:<skill>` names (use
`/<skill>`) and the house-voice output style.
