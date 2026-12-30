---
name: autorun
description: Use to drive one run through every stage end to end unattended from a one-time brief — don't stop to interview, log assumptions, "take it all the way to ship". Not next (one stage, live) or implement-queue (many issues).
metadata:
  author: Matt Butler
---

# Autorun (agent-driven full run)

Drive a run end to end from a brief collected once, dispatching a fresh
subagent per stage. The artifacts remain the only state between stages —
the orchestrator carries nothing a subagent can't re-read from the run
directory. The brief substitutes for live interviews; every gap in it
becomes a logged assumption, never a silent guess. It is the one-run skill
of the three that drive work; the README's "Driving a run: which one"
table says when `implement-queue` fits instead.

## Process

1. **Collect the brief — the only interview.** First read only the
   section of `../idea-to-prod-runtime/docs/pipeline-protocol.md`:
   "Runs and run directories"
   (do not load the whole file; read another section when a step names
   it; relative to this skill's base directory) and apply its
   run-discovery rule: use (or create) the run directory before writing
   anything into it. If that directory already
   holds `autorun-brief.md`, this is a resume — confirm only the gaps,
   keep the assumptions already logged, and go to step 2. Otherwise ask
   once, up front:
   - the feature or product description (what and why);
   - run scale (product or feature) and, for a feature, its slug;
   - the inputs the interview-only early stages need, since the brief is
     their only source — the Idea stage asks for these (idea/SKILL.md):
     the problem from the sufferer's view; who has it and how they cope
     today; why now; what evidence exists the problem is real (anecdote
     counts, labelled as such); the rough shape of a solution (a hunch,
     not a design); a one-sentence success statement; and the biggest
     unknowns or ways this dies; and, from Idea's ambition ladder, the
     rung to build (or "accept Showstopper"), the demo moment, the step it
     removes, and the riskiest piece with its two-day spike. A brief that
     omits one of these makes that
     stage stop-and-surface by design — so collect them up front;
   - scope boundaries (in and out), success criteria, stack or design
     constraints, anything already decided;
   - whether existing issues from the project's issue tracker should seed
     the run — if yes, they enter the breakdown as work items carrying
     their issue references (the protocol's opt-in tracker mirror,
     ADR-0026); a brief that says nothing about the tracker means no
     tracker interaction at all;
   - whether the work has a user-facing surface — this drives the PRD's
     `ux:` decision;
   - **release authorization**: the project's release mechanism and
     versioning convention, and whether this run may execute it. Absent
     an explicit yes, the default is prepare-and-stop (see step 5).
   - **operate**: an explicit `operate:` section — `wait: <N days>`
     before a retro, `minimum-signal: <what must exist first>` (one
     independent user report, an error-budget read), or `skip` (no retro
     this run). Operate runs on this section, never Ship's authorization,
     and the brief never supplies the count: `users-observed:` is counted
     from signal the stage finds, and `0` is the honest count when there
     is none (the protocol's "The Operate population" section).
   If the user has supplied these, confirm only the gaps. Write the brief
   into the run directory as `autorun-brief.md` and commit it on the
   run's branch the way a stage commits its artifact (the protocol's
   "Commit at the stage boundary" section), subject
   `docs(<slug>): autorun — brief`: a resume in a fresh checkout has
   nothing else to read. Validate the brief with
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py check-artifact <run-dir>/autorun-brief.md`
   before dispatching. The brief is not an artifact: it never counts
   toward orientation or active-run discovery. A `stop-after: <stage>`
   line naming a stage that is not on the run's own ladder (`prd` on a
   maintenance run) is refused here, before any dispatch.

   Before the first stage, run the protocol's "Open pull requests first"
   pre-flight once. The brief never answers a merge: a green pull request
   waits for the Owner's own answer and is reported, never merged. A red
   or conflicting one is fixed or named as blocked before the first
   dispatch. In a session with no Owner present, report the list and go
   on.

2. **Orient.** Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py orient --run <run-dir>`
   to apply the protocol's orientation rules to the run directory fixed in
   step 1, exactly as the `next` router would. The
   next stage is the first incomplete one; a fresh run starts at Idea. Where
   `orient` says that a file in `docs/` is counted for this run, settle it
   as `../next/SKILL.md` step 3 says before dispatching anything.

3. **Dispatch one subagent for the current stage.** Where dispatching a
   fresh agent context isn't supported, run the stage inline instead —
   either way, the artifacts stay the only state carried between stages.
   The subagent gets:
   - the stage skill to follow and the run directory;
   - the brief, as the source of interview answers;
   - standing instructions: answer interview questions from the brief;
     where the brief is silent, apply this test: if the stage skill
     presents named options with a recommended default, take that default
     and log it in the stage artifact's frontmatter under `assumptions:`
     (the protocol's `assumptions:` convention — the only place
     assumptions live); otherwise — any question with no skill-supplied
     default, including every evidentiary question — stop and surface,
     never guess; produce the stage artifact per the skill; never fabricate
     verification evidence — run the real commands;
   - when it is dispatched with `isolation: "worktree"`, the Bash shapes.
     Copy the worker Bash shapes block verbatim into the prompt of every
     worktree-isolated worker; one file owns it:
     `../implement-queue/references/worker-bash-shapes.md`.

4. **Gate between stages.** When the subagent returns, run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py boundary <run-dir> <stage>`
   to confirm the stage artifact exists, is complete per the protocol,
   passes its own `check-artifact`, and is committed on the run's branch
   (the protocol's "Commit at the stage boundary"
   section: `git ls-files --error-unmatch -- <artifact>` succeeds and
   `git status --porcelain --untracked-files=all --ignored -- <artifact>`
   prints nothing)
   before advancing. An absent, incomplete, refused or uncommitted
   artifact after dispatch is a failed stage: never advance past it, and name
   the artifact (`<run directory>/<file>`) and what it lacks when
   re-dispatching the stage and in the report. If the same stage fails
   twice in this invocation, stop and report — don't route past a
   broken stage. One exception: a `release.md` with `outcome: prepared`
   and a `pending-merge:` that `boundary` accepts is ship's terminal
   state for an unauthorized run (step 5) — the protocol keeps Ship
   pending until the merge is written back, but that is the intended
   stop, not a failed stage; never re-dispatch ship for it.

5. **Repeat 2–4 through ship** (`release.md`), with ship held to the
   release authorization in the brief. Unless the brief explicitly
   authorizes the release, ship **prepares and stops**: run the
   pre-flight checks and write `release.md` recording readiness and the
   exact release steps, but execute no externally visible release action
   — no deploy, publish, tag, or merge. The artifact records
   `outcome: prepared` and the pull request it waits on as
   `pending-merge:` (the protocol's "The Ship outcome" section), so the
   run stays at Ship until the merge is written back. And regardless of
   what the brief
   authorizes, never release unattended past unfixed critical review
   findings — stop and surface instead. A reached Ship (`outcome: released`
   or `rolled-back`) completes delivery and takes the run out of the
   active queue (ADR-0147); run operate only when the brief's `operate:`
   section says so (and never on a `prepared` Ship, which stays active
   at Ship because operate refuses a release still waiting on its merge):
   after its `wait`, once its `minimum-signal` exists, or not at
   all on `skip` — a protocol-sanctioned skip, recorded in the report,
   leaving only the post-launch retro pending (`--awaiting-retro`), not
   an active delivery run. A brief with
   no `operate:` section does not run operate; say so. A
   `stop-after: <stage>` line in `autorun-brief.md` ends the loop
   earlier: stop once the protocol's stage states (`stage_states`)
   report that stage `done` or `skipped` — not merely once its file
   exists (`breakdown.md` exists long before Implement is done) —
   without starting the next stage, and go to step 6. A `stop-after:`
   stage off the run's ladder never gets this far: step 1 refuses it. A
   spec Worker uses it to drive a run up to a human gate and stop there.

6. **Report.** Stage by stage: the artifact produced, its `assumptions:`
   entries, verification evidence, anything flagged for human review —
   including a release that was prepared but not executed (and the pull
   request it waits on), and each ADR
   written unattended (status `provisional`, per the protocol). Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py assumptions <run-dir>`
   and
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/adr_status.py`
   to aggregate every assumption from the artifacts' frontmatter and list
   all `provisional` ADRs; note
   that the run was autorun-driven and, when the brief said `skip` or
   its `operate:` condition was not yet met, that operate did not run
   and only the post-launch retro remains pending (`--awaiting-retro`).
   Autorun stops at Ship — or at Operate when
   the brief's `operate:` section ran it (step 5) — or at the brief's
   `stop-after:` stage: a reached `release.md` closes delivery out of
   the active queue, while a `prepared` release stays active at Ship,
   and operate remains available on demand once there is feedback to
   capture.

## Optional companion tools

`autorun` works fully on a bare install — nothing below is required. When
already installed, these optional guardrails harden unattended multi-stage
runs:

- **`cc-safety-net`** ([`kenryu42/cc-safety-net`](https://github.com/kenryu42/cc-safety-net)):
  MIT PreToolUse destructive-command guard (24/32 destructive commands
  blocked, 0/24 false positives, ~65 ms/call) preventing unattended
  force-pushes, hard resets, or recursive deletes.
- **`gstack`** ([`garrytan/gstack`](https://github.com/garrytan/gstack)):
  optional `/careful` destructive-command guard (26/32 blocked; caveat:
  2/24 false positives on commit-message flag variants) and `/freeze`
  directory-edit scoping (11/11 verified) to keep unattended edits inside
  target paths.
- **`sandcastle`** ([`mattpocock/sandcastle`](https://github.com/mattpocock/sandcastle), MIT, `RUN`)
  or **`nono`** ([`nolabs-ai/nono`](https://github.com/nolabs-ai/nono), Apache-2.0, `REVIEW`):
  OS/kernel-level sandboxing for unattended AFK loops when stronger
  process and network isolation than harness permissions is needed.
- **`ratchet`** ([`itsthecsguy/ratchet`](https://github.com/itsthecsguy/ratchet)):
  MIT (`MEASURED`) zero-LLM/zero-network Rust `PreToolUse` hook compiler
  turning prose `CLAUDE.md`/`AGENTS.md`/`SKILL.md` rules into enforced
  checks with `fix:` replacements (3/3 lint defects, 0 FP; 14/14 hook
  deny/allow). Complements `cc-safety-net`.
- **`TokenEconomizer`** ([`microsoft/TokenEconomizer`](https://github.com/microsoft/TokenEconomizer)):
  MIT (`RUN`) zero-dependency Python 3.10+ stdlib plugin for `envfacts`,
  tool pruning, and per-turn failure-loop intervention nudges during
  repeated unattended sessions (state in `~/.tokeneconomizer`, `0o700`).
- **`code-on-incus`** ([`coipond/coi`](https://github.com/coipond/coi), MIT, `REVIEW`):
  Tier-2 Go 1.26 Linux Incus full-VM system containers + opt-in active
  defense (pause/auto-kill), zero telemetry.

**Fallback:** enforce `autorun`'s built-in prepare-and-stop boundary and
the harness's own permission rules.

## Rules

- One subagent per stage, always fresh — state lives in the artifacts,
  not in the orchestrator's memory, and an artifact is state only once
  it is committed (step 4).
- Every assumption is written down in the artifact where it was made
  (frontmatter `assumptions:`); a silent guess is a defect.
- No externally visible release action without explicit authorization in
  the brief — prepare-and-stop is the default. Unfixed critical review
  findings block an unattended release unconditionally.
- Stop and surface instead of assuming when a gap is expensive to get
  wrong: irreversible choices, spend, external commitments.
- Conditional stages follow the protocol's skip-recording rules — skipped
  is recorded, never inferred.
- Verification is real: the verify stage runs the repo's actual commands,
  and evidence is quoted, not asserted.

## Installed by the skills CLI

This copy came from this repo's `npx` branch. The plugin root these
steps name is the sibling folder `../idea-to-prod-runtime/`, which holds the
pipeline protocol, `CONTEXT.md`, and every tool under `tools/`. Where a
step runs a tool from the plugin root, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/<tool>.py`. Two
plugin features are absent: the `/idea-to-prod:<skill>` names (use
`/<skill>`) and the house-voice output style.
