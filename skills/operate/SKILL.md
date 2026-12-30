---
name: operate
description: Use when shipped work has been in users' hands — capture feedback and run a retrospective — or the user asks how the release is landing in production, or what we learned post-launch. Produces retro.md, closing the post-launch loop.
metadata:
  author: Matt Butler
---

# Operate

Close the loop: gather what actually happened after shipping, compare it to
what the run intended, and turn the difference into the next run's input.
Scoped to feedback capture and retrospective — not monitoring infrastructure.

## Process

1. Read only these sections of `../idea-to-prod-runtime/docs/pipeline-protocol.md`:
   "Runs and run directories", "Soft gating", "Artifact frontmatter",
   "The Ship outcome", and "The Operate population"
   (do not load the whole file; read another section when a step names
   it).

2. **Soft gate.** Predecessor artifact: `release.md` with a reached
   outcome. Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py gate <run-dir> operate`.
   If it records `outcome: prepared`, resolve that before
   anything else, per the protocol's "The Ship outcome" section: read the
   pull request `pending-merge:` names through the forge CLI; merged →
   rewrite `outcome: released` with `released-at:`, then finish what
   `ship` does on this pass (`../ship/SKILL.md`, step 7's pre-flight rule
   and validation, then step 6's intake bullet). Settle each unticked
   item under `## Pre-flight`: tick it only when it holds, otherwise ask
   the user whether to write `accepted by <who>` or `n/a`. Nobody accepts
   a red verification: it routes back to Implement. For that, or with no
   user to ask, put `outcome: prepared` back without `released-at:`, stop
   and name the item; never write an acceptance nobody gave. Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py check-artifact <run-dir>/release.md`,
   fix what it reports from the run's own record (an older `release.md`
   may lack its `Door:` or `Blast radius:` line), and commit the
   artifact. Only then close the intake issue and its duplicates when
   `defect.md` names them. Not merged → stop and name the pull request.
   A retro is never written over a release that is still waiting. If
   `release.md` is missing, apply soft gating.

3. **Let it breathe.** If the release just happened, say so and offer to
   return once there's real usage to reflect on — a retro written an hour
   after shipping reflects hopes, not outcomes.

4. **Count the population, then capture outcomes.** First the population
   line: `users-observed:` — how many people used the shipped thing — and
   `signal-source:` — where that count came from — go in the frontmatter.
   `0` is a valid answer, and with it no outcome may read as landing,
   adopted or used: its signal is `unobserved` and "what happened"
   records state, not use. Then, against `prd.md`'s success criteria and
   `idea.md`'s success-in-one-sentence: what actually happened? Gather
   whatever signal exists — user feedback, your own usage, error reports,
   the absence of complaints — and label the strength of each honestly
   (anecdote vs. pattern). The run's own debt is never counted as
   feedback: an issue created before the run's merge, or whose body says
   it was deferred from the Review stage or cites the run's `review.md`
   or `verification.md`, is the run's own — list it under Open debt and
   count it toward nothing. The protocol's "The Operate population"
   section owns both rules. If `prd.md` carries a non-empty
   `## Spec deltas (optional)` section (`ADDED` / `MODIFIED` / `REMOVED`),
   confirm the delta-fold landed in `docs/spec/<product>/<capability>.md`
   — fold any deferred or post-launch correction directly and re-run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/spec_lint.py`.

5. **Retrospect on the run itself.** Walk the stages: where did the pipeline
   help, where did it drag, which artifact earned its keep, which stage got
   skipped or backfilled and was that right? Keep / change / stop — a few
   sharp entries beat an exhaustive ceremony.

6. **Retrospect on the environment.** The run's own record of its
   mistakes is `verification.md`'s failures, `review.md`'s findings and
   the run breakdown's Notes (`breakdown.md`, or `defect.md` in a
   maintenance run with `re-entry: implement`). For each mistake, name the check, pointer or
   rule that would have caught it, and classify it: **mechanical** (a
   deterministic check would have caught it — a lint rule, a hook, a CI
   job) or **judgement** (only a reader could — a
   `CLAUDE.md` or `AGENTS.md` line, or a standards statement). A
   mechanical mistake gets a check, never a prose rule; a prose rule is
   what the mistake already slipped past. Propose the carrier as an
   existing thing — the checker, detector, hook, job or file that would
   hold it. A repo whose own check command runs under no hook and no CI
   job has no guardrail at all; record that as a finding rather than
   treating it as the baseline. The structure restates the `retro` skill
   in mattpocock/skills (MIT, Matt Pocock); the words are this pipeline's.

7. **Seed the next runs.** Every gap, complaint, and "next time" becomes a
   one-line idea seed — the natural input to the next Idea-stage run. For
   maintenance runs, the defect or degradation itself becomes a seed for
   preventive work: if the same bug recurs, the retro asks whether the
   pipeline missed a regression test, a review finding, or a design
   constraint that should have been captured earlier. Append each seed to
   `docs/backlog.md` via
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py backlog append --from <run-ref> "<seed text>"`
   as a well-formed entry per the protocol's seed-backlog
   section, creating the file if absent — never rewrite existing lines.

8. **Write the artifact.** Fill `TEMPLATE.md` (in this skill's directory)
   into the run directory as `retro.md` with protocol frontmatter, the
   population line included. Validate with
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py check-artifact <run-dir>/retro.md`.
   This closes the post-launch loop (delivery already left the active
   queue when `release.md` reached its outcome, ADR-0147). Commit the artifact on the run's branch — the
   protocol's "Commit at the stage boundary" section owns the rule and the
   commit subject. Then, for a feature or fix run, offer Compaction
   (below).

## Compaction (offered after the retro)

With `retro.md` committed, offer to collapse a feature or fix run
directory into one `summary.md`. Run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py compact-plan <run-dir>`
first to compute the keep-list, delete-list, and inbound links. Offer it once and act only on the
user's yes; silence or "not now" leaves the run as it is. Never compact
the product run at `docs/`, since that directory holds the project's own
docs too. Finished runs are records nobody edits, and on a busy repo
they soon hold most of the markdown under `docs/` (#2058).

- **Write `summary.md`** in the run directory, with protocol
  frontmatter (`stage: operate`, `run:`, `date:`, plus `id:` when
  `prd.md` declares one). Its body holds what was built, the pull
  request(s), the key decisions and every logged assumption, pointers
  to the verification evidence (the commands, CI runs and results
  `verification.md` names), and the retro's population line, lessons
  and seeds. Name the commit the compaction starts from, so
  `git show <sha>:<path>` restores any deleted artifact.
- **Keep the files that resolve typed ids.** Keep `prd.md` when its
  frontmatter declares an `id:`, because `trace.py` and a reader
  resolve a `PRD-####` citation only against `prd.md` frontmatter. Keep
  `breakdown.md` when a row carries a work-order id, because a
  `WO-####` citation resolves only against breakdown rows. `retro.md`
  declares no typed id, so it goes with the rest.
- **Repoint links before deleting.** Search the repo outside the run,
  and the files the run keeps, for links and path citations into the run
  directory, since each one dangles once its file is gone.
  `compact-plan` lists the inline Markdown links in `.md` files. To find
  the rest (reference-style links, plain text, code), search outside the
  run for its slug, and in the files the run keeps for the name of each
  file that goes. Point each one at
  `summary.md`, or keep the file it names.
- **Detach a readable design** whose `source:` names the run's
  `architecture.md`: replace `source` and `source-sha256` with `origin:`,
  following
  `../architect/references/readable-design.md`, and
  run the publishing README's check.
- **Delete everything else** with `git rm` (git history keeps it). A
  file git ignores stays; `compact-plan` names it.
  Commit on the run's branch with the subject
  `docs(<slug>): compact — <one line>`.

A run directory holding `summary.md` and no `retro.md` is complete
(the protocol's "Artifacts are the state"). Orientation never reads it
as a fresh run: `next` and `board.py` leave it out, and
`assembly_line.py` places it under Completed only while it keeps
`prd.md` or `breakdown.md`, since a directory holding no stage
artifact is no run to it. These tools still read a compacted run:

- `trace.py` reads a kept `prd.md` or `breakdown.md`
- `decompose_signals.py` (and `decompose_lessons.py` through it)
  measures every working-tree `breakdown.md`, complete runs included,
  so a run whose breakdown was deleted drops out of its sample

## Optional companion tools

`operate` works fully on a bare install — nothing below is required. When
already installed, these optional tools replace spend estimates with
measured token and cost data during Step 5:

- **`ccusage`** ([`ccusage/ccusage`](https://github.com/ccusage/ccusage)):
  parses local coding-agent session logs into daily, session, and model
  token/cost reports so `retro.md` cites real spend beside lead time.
- **`abtop`** ([`graykode/abtop`](https://github.com/graykode/abtop)):
  live terminal TUI for watching and comparing token burn across active
  sessions.
- **`codeburn`** ([`getagentseal/codeburn`](https://github.com/getagentseal/codeburn)):
  MIT retrospective cross-tool AI-spend analysis when a run spans multiple
  coding harnesses (treat dollar figures as estimates).
- **`claude-hud`** ([`jarrodwatts/claude-hud`](https://github.com/jarrodwatts/claude-hud)):
  MIT (`RUN`) Claude Code statusline HUD showing live context fill,
  active tools, subagents, and rate limits (adopt only if your single
  `statusLine` slot is free).
- **`roundtable`** ([`Kostakurta8/roundtable`](https://github.com/Kostakurta8/roundtable)):
  MIT (`MEASURED`) local read-only Claude Code session replay and
  per-agent cost/output breakdown (7/7 exact fixture quantities).
- **`tokencost`** ([`AgentOps-AI/tokencost`](https://github.com/AgentOps-AI/tokencost)):
  MIT (`RUN`) Python library for offline pre-flight cost estimates across
  400+ models (library only; Claude token counting calls Anthropic's
  remote beta API and requires an API key).
- **`CodexBar`** ([`steipete/CodexBar`](https://github.com/steipete/CodexBar)):
  MIT (`REVIEW`, Tier 2) live remote quota-window and reset-countdown
  tracker across 120 AI providers (zero telemetry; **significant
  credential/Keychain/cookie surface by design**).

**Fallback:** omit token spend or record it as unobserved.

## Rules

- Outcomes over activity: "we shipped it" is not an outcome; "it gets used
  for X" or "nobody used it" is.
- The retro judges the process and the bet, not the people.
- Feedback written outside the run directory (a feedback issue, a journal
  comment) cites the run ref or typed id it concerns (ADR-0092), so the
  trace view can tie it to the run.
- Don't skip seeding: a retro that produces no next-idea seeds usually means
  the outcome questions weren't really answered.

## Installed by the skills CLI

This copy came from this repo's `npx` branch. The plugin root these
steps name is the sibling folder `../idea-to-prod-runtime/`, which holds the
pipeline protocol, `CONTEXT.md`, and every tool under `tools/`. Where a
step runs a tool from the plugin root, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/<tool>.py`. Two
plugin features are absent: the `/idea-to-prod:<skill>` names (use
`/<skill>`) and the house-voice output style.
