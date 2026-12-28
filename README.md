# idea-to-prod

A multi-harness plugin of lifecycle-pipeline skills (Claude Code primary;
Antigravity, Codex, Grok, OpenCode and oh-my-pi supported) that guide work from a raw
idea all the way to production. Each stage produces an artifact the next stage
consumes; the artifacts themselves are the pipeline state.

![The skill map: the pipeline stages as a closed loop with the router inside it, a maintenance run entering from outside, and the utility skills grouped in cards by the moment you reach for them.](docs/assets/skill-map.svg)

## Goal

Deliver product outcomes faster, with higher quality, with more autonomy.
How it is measured and how it decides priority: [ADR-0135](docs/adr/0135-project-goal-and-prioritization.md).

## Install

**Claude Code** (primary):

```
/plugin marketplace add mattbutlerengineering/skills
/plugin install idea-to-prod@skills
```

Then verify it: run `/idea-to-prod:doctor`. A clean install ends its
report with

```
doctor: 0 problem(s) — tier 0 ok
```

(anything else on the line names the problem and its fix).

**Antigravity (`agy`):** installs the full plugin natively via
`.antigravity-plugin/plugin.json`
([ADR-0144](docs/adr/0144-antigravity-and-codex-supported-harnesses.md)).

```
agy plugin install https://github.com/mattbutlerengineering/skills
```

Invoke `/next` or ask naturally in any workspace. To verify a local
checkout, run `agy plugin validate .`.

**Codex (`codex`):** installs the full plugin natively via
`.agents/plugins/marketplace.json` and `.codex-plugin/plugin.json`
([ADR-0144](docs/adr/0144-antigravity-and-codex-supported-harnesses.md)).

```
codex plugin marketplace add mattbutlerengineering/skills
codex plugin add idea-to-prod@skills
```

Invoke `$next` (or pick a skill from `/skills` or by prompt).

**Grok:** the same marketplace. Grok reads `.claude-plugin/` directly
([ADR-0076](docs/adr/0076-grok-supported-harness.md)).

```
grok plugin marketplace add mattbutlerengineering/skills
grok plugin install idea-to-prod --trust
```

Invoke `/next`, or `/idea-to-prod:next` when that name collides with a
built-in.

**oh-my-pi (omp):** the skills also run under [omp](https://omp.sh). The root
`package.json` declares them as a Pi package (`pi.skills`), so omp discovers all
of them once the repo is on its package path:

```
git clone https://github.com/mattbutlerengineering/skills
omp --skill ./skills/skills/next   # or add the cloned dir as a Pi package
```

Fallbacks: omp inherits `.claude` skills on first run, or copy `skills/*` into
`~/.pi/agent/skills/`.

**OpenCode (`opencode`):** installs every skill standalone from this repo's
generated `npx` branch via the [skills CLI](https://github.com/vercel-labs/skills)
([ADR-0120](docs/adr/0120-skills-cli-installs-from-a-generated-branch.md)) — no
extra tracked plugin manifest:

```
npx skills add mattbutlerengineering/skills#npx -a opencode
```

OpenCode discovers standalone skills under `.opencode/skills/` or
`.agents/skills/`. Keep the generated `idea-to-prod-runtime` skill installed
beside them so plugin-root paths (`docs/pipeline-protocol.md` and `tools/`)
resolve. Invoke `/next` or ask naturally.

See [`docs/harnesses.md`](docs/harnesses.md) for the full five-harness matrix
(install paths, discovery surfaces, dispatch fallbacks, known limits, and
recorded smoke checks).

**Other agents (`npx skills`):** the third-party
[skills CLI](https://github.com/vercel-labs/skills) installs every skill
into Cursor, Windsurf and the other agents it supports (and also works
for Claude Code, Antigravity and Codex if you prefer standalone skill
copies over native plugins), from this repo's generated `npx` branch:

```
npx skills add mattbutlerengineering/skills#npx
```

Add `--all` to skip the prompts, `-a claude-code` (or another agent) to
pick the agent, and `-g` to install for every project. The CLI copies each
skill's folder alone, so the branch adds one support skill,
`idea-to-prod-runtime`, holding the pipeline protocol and the `tools/`
scripts, and points every other skill at it. Keep it installed
beside them. Two plugin features are absent from this install: the
`/idea-to-prod:<skill>` names (use `/<skill>`) and the house-voice output
style. The branch is rebuilt by `npx_bundle.py` on every release and never
edited by hand
([ADR-0120](docs/adr/0120-skills-cli-installs-from-a-generated-branch.md)).

Every skill works on a bare install of any of these harnesses — no
third-party tools, MCP servers, or other plugins required. For optional,
Tier-1 verified companion tools that add live docs, browser checks,
security scanning, and spend tracking — with the reason and measured
benefit of each — see
[`docs/recommended-tools.md`](docs/recommended-tools.md).

## Usage

Two ways in:

- **Guided:** invoke `/next` (Claude Code, Antigravity, Grok, OpenCode), `$next`
  (Codex), or `/skill:next` (omp).
  On Grok, a name that collides with a built-in stays available as
  `/idea-to-prod:next`. It reads your repo's artifact state, tells you where
  the run stands, and hands off to the right stage skill.
- **Direct:** invoke any stage skill (`/prd`, `/architect`, … — `$prd` on
  Codex, `/skill:prd` on omp, `/idea-to-prod:prd` on Grok when the bare
  name collides) to enter mid-stream. If a predecessor artifact is
  missing, the skill offers a quick backfill — it never blocks.

The pipeline runs at three scales: a **product run** (greenfield; artifacts
at your repo's `docs/` root), a **feature run** (artifacts under
`docs/features/<slug>/`, scaled down — a feature PRD is a page, not a book),
and a **maintenance run** (a defect, regression, refactor, or dependency
upgrade; artifacts under `docs/fixes/<slug>/`, entering at the capture step
and re-entering the pipeline at the depth recorded in its brief).

## Stages

| Skill | Stage artifact | Style |
|-------|----------------|-------|
| `next` | — (router) | reads state, routes |
| `idea` | `idea.md` | interviews you |
| `prd` | `prd.md` | interviews you |
| `ux-design` | `ux.md` (skipped if no UI surface) | interviews you |
| `architect` | `architecture.md` | drafts, then asks about trade-offs |
| `decompose` | `breakdown.md` | drafts |
| `implement` | code (+ checkboxes in `breakdown.md`) | test-first execution |
| `verify` | `verification.md` | drafts evidence |
| `review` | `review.md` | drafts findings |
| `ship` | `release.md` | checklist-driven |
| `operate` | `retro.md` | closes the loop → next idea |
| `capture` | `defect.md` (seeds a maintenance run) | interviews you |

Beside the stages, the plugin ships utility skills
([ADR-0023](docs/adr/0023-utility-skills.md)) that act on the work
surrounding the pipeline rather than a run's artifacts. The figure above
places each one at the moment you reach for it; the same moments fill the
table's Moment column.

| Skill | Moment | Why it matters |
|-------|--------|----------------|
| `audit` | Before a run exists | Finds what to improve when no defect is named: read-only, every finding reproduced before it is reported, each routed to a backlog seed or a run. Its claims scope checks whether the docs are still true — the shipped md_claims.py settles links, paths and commands by lookup, then a judgement pass that also runs headless from CI. |
| `automate` | Before a run exists | Recommends the hooks, subagents, skills and MCP servers a repo is missing, each priced and tied to a friction it removes; never scaffolds them. |
| `knowledge-base` | Before a run exists | Keeps the project facts an agent cannot get from the code (invariants, gotchas, the why with its ADR) in `docs/kb/`, indexed inline in CLAUDE.md, AGENTS.md or GEMINI.md by the shipped kb.py tool; ingest proposes itemised edits for a human to promote, and lint flags pages whose cited code changed since they were verified. Also files decisions and meeting outcomes, and answers why a file is built the way it is from the ADRs, runs and meetings linked to it (trace.py). |
| `writing-skills` | Before a run exists | Guides authoring, pruning, and testing cross-harness `SKILL.md` files: overlap and trigger checks, RED-GREEN-REFACTOR skill TDD, progressive disclosure under the 20 KB body budget, bare YAML descriptions, and deterministic validation across Claude Code, Codex, Antigravity, OpenCode, omp, and Grok. |
| `deepen` | Reshaping what's built | Finds shallow modules whose interfaces cost nearly as much to learn as their implementations, confirms each at its real call sites, and designs the deeper interface with you. |
| `lean` | Reshaping what's built | Argues for less: climbs a fixed ladder (does this need to exist, is it already in the repo, the standard library, the platform) before building, or hands back a numbered cut-list for a diff or tree, each deletion backed by a reference search; never cuts trust-boundary validation, data-loss handling, security or accessibility. |
| `polish` | Reshaping what's built | Takes a built interface from working to considered: establishes who it is for and what the design system already decided, applies one named move, and judges the rendered result rather than the code; it starts where `ux-design` stops. |
| `improve` | Reshaping what's built | Turns codebase audits (all 11 categories, reusing `audit`'s recon and playbook) or a targeted request into self-contained `plans/*.md` for cheap-executor handoff across five modes (`improve`, `improve quick`, `improve <category>`, `improve plan`, and explicit worktree-isolated `improve execute <plan>`). |
| `ux-writing` | Reshaping what's built | Audits and rewrites the words in an interface as a set: inventories the strings in the code, grades them against a UX-writing rubric and the project's voice and terms, and applies only the rewrites you approve; changes wording, never facts. |
| `ux-patterns` | Reshaping what's built | Derives how the product behaves — confirm or undo, loading, errors, empty states, validation, focus — from the code into a project file, `docs/ux-patterns.md`, asking only the judgement calls, then audits screens against it for consistency. |
| `autorun` | Driving a run | Drives a whole run end to end from a one-time brief, one fresh subagent per stage, logging an assumption wherever the brief runs out. |
| `implement-queue` | Driving a run | Drains a repo's ready GitHub issues unattended: one TDD worktree worker per issue, CI and a distinct reviewer on every PR, then a serial merge train; stops at reviewed, green PRs unless the repo's queue profile opts in to auto-merge. |
| `launch-demo` | Around a pull request | Writes a shipped feature's launch copy in plain words and records a short narrated video whose every line is a sentence of it, from the run's artifacts or the pull request; copy only, with the reason, when a recorder is missing. |
| `animated-diagram` | Drawing pictures | A diagram that moves on its own, connectors streaming in execution order, as a pause-able HTML page or a pure SVG a README plays inline. |
| `pipeline-board` | Drawing pictures | Places every active run on its current stage as a swimlane SVG, with placement stated by the shipped board.py tool rather than re-derived. |
| `assembly-line` | Drawing pictures | Draws every run in the repo as a crate on an animated isometric factory floor, with finished runs on Completed shelves, hover detail, a replay of the repo's history and a GIF export for READMEs; facts stated by the shipped assembly_line.py tool. |
| `doctor` | Checking the install | Answers whether the plugin install is wired up and run artifacts parse cleanly, read-only, reporting each problem with the fix rather than applying it. |
| `prisma-migrations` | Looking things up | Reference for getting a Prisma schema change to every database safely: `migrate dev` versus `migrate deploy` versus `db push`, deploy ordering, baselining a database built without migrations, CI/CD wiring and failed-migration recovery, with copyable workflow and script templates. |
| `house-voice` | Around every reply | Sets a voice for the agent's own replies: the answer first, no ceremony or tells of generated prose, every fact and payload kept, and full length where safety needs it; an opt-in output style carries it into every session, and it never rewrites persisted artifacts. |

### Driving a run: which one

Two skills drive work without a person moving it stage by stage: one run
end to end, or a queue of ready issues unattended
([ADR-0127](docs/adr/0127-work-queue-folds-into-implement-queue.md),
[ADR-0145](docs/adr/0145-retire-work-order-factory-subsystem.md)).

| | `autorun` | `implement-queue` |
|---|---|---|
| **Why it exists** | One run, every stage: a feature goes from idea to ship on a brief collected once, instead of the live interview `next` asks at every stage | Many issues with nobody present: a routine or loop drains the ready issues |
| **Scope** | 1 run, idea → ship | Ready issues, implement → PR |
| **Owner's time** | The brief up front, then only a stop-and-surface gap or a ship or merge decision | None while it runs; reads the report |
| **Sessions** | 1, the orchestrator | 1, local or a scheduled cloud routine |
| **Agents in flight** | 1 fresh subagent per stage, in sequence | Workers up to the profile's max_workers, plus a distinct reviewer per PR (none on the fast path) |
| **Worktrees** | None; works in the run's checkout | 1 per worker |
| **Merges** | Never; a green PR waits for the Owner | Only when the queue profile opts in |
| **Started by** | The Owner | A routine or loop, or the Owner |

`implement-queue` is the default way a ready issue gets picked up;
`autorun` drives one run end to end from a brief.
Any driver that takes a ready issue in a repo the queue runs in, a
repo's own routine included, claims it through
[the queue's claim step](skills/implement-queue/references/claim.md) and
ends its PR body with a `Driver: <name>` line, so the queue sees the
work as taken and leaves that PR alone
([ADR-0130](docs/adr/0130-every-driver-claims-a-ready-issue-through-the-queues-claim-step.md)).

This repo's own assembly line is live at
[mattbutlerengineering.github.io/skills](https://mattbutlerengineering.github.io/skills/),
rebuilt from main on every push by
[`.github/workflows/pages.yml`](.github/workflows/pages.yml).

`lean`, `polish`, `review`, `ux-writing`, `ux-patterns`, `house-voice`, `writing-skills` and `improve` restate,
in this pipeline's terms, ideas from open-source work —
[Ponytail](https://github.com/DietrichGebert/ponytail),
[Impeccable](https://github.com/pbakaus/impeccable),
[jakubkrehel/skills](https://github.com/jakubkrehel/skills),
[ux-writing-skill](https://github.com/content-designer/ux-writing-skill),
[web-interface-guidelines](https://github.com/vercel-labs/web-interface-guidelines),
[caveman](https://github.com/JuliusBrussee/caveman),
[stop-slop](https://github.com/hardikpandya/stop-slop),
[mattpocock/skills](https://github.com/mattpocock/skills),
[superpowers](https://github.com/obra/superpowers),
[anthropics/skills](https://github.com/anthropics/skills) and shadcn's `improve` skill (MIT)
— and each skill says what it borrowed. `review` borrowed jakubkrehel/skills'
removed-side reading of a diff and BMAD-METHOD's verification-gap lens
(both MIT, restated).

The shared rules (run discovery, orientation table, soft gating, frontmatter
conventions) live in [`docs/pipeline-protocol.md`](docs/pipeline-protocol.md).

## Development

- [`CONTEXT.md`](CONTEXT.md) — canonical vocabulary
- [`docs/adr/`](docs/adr/) — architecture decision records and their status
- [`LEDGER.md`](LEDGER.md) — per-skill maturity (draft / used-once / battle-tested)
- `python3 tools/lint.py` — structural lint of the install, router, and eval surface (the `CHECKERS` tuple in [`lint.py`](tools/lint.py) is the authoritative list); runs in CI on every PR and every push to main
- `python3 tools/kb.py drift` — instruction-file drift: dangling paths, make targets and package scripts that nothing defines, skill and agent tables, and slash commands in `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `.claude/rules` and `.agents/rules` ([`kb_drift.py`](tools/kb_drift.py)); runs in CI on every PR and every push to main
- `python3 tools/eval_append_only.py` — refuses a branch that rewrites or deletes a recorded eval result; runs in CI on every PR and every push to main
- `python3 tools/run_tests.py` — the full offline suite, one process per test module in parallel: pipeline protocol, eval seams, and the plugin tools, mostly against fixture trees plus pins on the real repo; runs in CI on every PR and every push to main (`python3 -m unittest discover tests` is the same suite serially)
- `python3 tools/trigger_eval.py --record` — routing eval: which skill fires for each query in [`evals/routing.json`](evals/routing.json) (needs the `claude` CLI; costs real runs)
- [`docs/output-evals.md`](docs/output-evals.md) — on-demand output evals grading skill artifacts against expectations

## License

MIT, except `trigger_eval.py`, which is derived from Apache-2.0-licensed code
from the skill-creator plugin — see [`NOTICE`](NOTICE) and
[`licenses/Apache-2.0.txt`](licenses/Apache-2.0.txt).
