---
name: doctor
description: Use to check read-only whether the pipeline plugin is installed correctly here — skills, protocol, run artifacts, backlog grammar, or worktree hooks. Not next (where a run stands).
metadata:
  author: Matt Butler
---

# Doctor

Answer one question about the repo you are standing in: **is the
idea-to-prod plugin wired up correctly here?** Strictly read-only. Doctor
runs the checks that are already there and interprets what they say; it
never writes a file, never commits, and never opens an issue. Naming the
command to run is the end of its job.

## Process

Run the shipped read-only checker from the target repo root and surface its
output verbatim:

    python3 <this skill's directory>/../idea-to-prod-runtime/tools/doctor.py [repo root]

Pass `--all-runs` to inspect completed runs too, or `--json` for
machine-readable output. The tool runs all four Tier 0 checks below
deterministically; stop and report any nonzero exit or problem line
without editing files.

### Tier 0 — plugin side (any repo)

1. **Every skill resolves.** Ask the harness for the installed skills and
   confirm the pipeline set is there: `next`, the stages (`idea`, `prd`,
   `ux-design`, `architect`, `decompose`, `implement`, `verify`, `review`,
   `ship`, `operate`), the maintenance entry `capture`, and the utility
   skills. `doctor.py` resolves both native plugin checkouts and standalone
   `npx` (`idea-to-prod-runtime`) sibling skill layouts regardless of the
   parent folder name.

2. **The protocol and manifests are readable.** Read the pipeline protocol
   from the installed plugin (`docs/pipeline-protocol.md` two levels above
   this skill's base directory). Read the installed plugin's version too,
   from `.claude-plugin/plugin.json` in `../idea-to-prod-runtime/` beside this skill's base
   directory, and name it in the report above the summary
   (`plugin: idea-to-prod <version>`). Where sibling harness manifests are
   present (`.antigravity-plugin/plugin.json`, `.codex-plugin/plugin.json`,
   `package.json` `pi.skills`), `doctor.py` also checks version lockstep,
   Antigravity's forbidden `experimental` key, and `pi.skills` paths.
   Plugin caches (Claude Code, Antigravity, Codex) refresh only when that
   version moves, so a stale cache looks exactly like a current one until
   something names the number.

3. **Any run artifacts parse.** Walk the candidate run directories (`docs/`
   plus every `docs/features/*/` and `docs/fixes/*/`). Skip every run the
   protocol calls complete (a reached `release.md`, a populated
   `retro.md`, or a `summary.md` left by compaction) unless the user asks
   for every run, and say how
   many complete runs you skipped. For each artifact present in the runs
   left, check what the protocol requires: a frontmatter block that
   parses, a `stage:` matching the artifact, a `run:` naming its own
   directory (`product`, `feature:<slug>`, `maintenance:<slug>`), a real
   `date:`, an `id:` no other `prd.md` declares (every run), plus
   the conditionals — `ux:` on a `prd.md`, `re-entry:` on a `defect.md`,
   and a `ux-reason:` whenever `ux: not-applicable`. Report which run you
   would orient to and what its next stage would be, so the user can check
   the answer against what they expect. If `docs/backlog.md` exists, check
   every line against the seed grammar. If opt-in `docs/spec/` exists,
   `doctor.py` validates living product specs via `spec_lint.py`.

   A repo with no artifacts at all is not a problem — it is a greenfield
   repo, and Idea is the honest answer.

4. **No linked worktree runs another checkout's hooks.** A linked
   worktree shares the main checkout's git config, so a `core.hooksPath`
   that is absolute and points outside the worktree (husky's
   `<main>/.husky/_` is the usual one) makes a branch that edits a hook
   run the main checkout's old hooks instead (#2057). Skip this when
   the directory is not a git repository or has no linked worktree.
   Otherwise read `git worktree list --porcelain`, and for each linked
   worktree read `git -C <worktree> config --get core.hooksPath`. Report
   each one whose value is absolute and not under that worktree, naming
   the worktree and the path. Fix: a per-worktree relative path, `git -C
   <worktree> config extensions.worktreeConfig true` then `git -C
   <worktree> config --worktree core.hooksPath <relative-dir>`. Print
   the commands; never run them.

### Report

5. One label-prefixed line per problem, each naming the fix, then a
   summary line:

       DOCTOR [tier 0]: docs/features/foo/prd.md has no ux: field — add `ux: required` or `ux: not-applicable` with `ux-reason:`
       doctor: 1 problem(s) — tier 0 1 problem(s)

   A clean install ends with exactly this line, word for word:

       doctor: 0 problem(s) — tier 0 ok

   A check that could not run is reported as not run, never as clean.

## Permission parity (only on request)

When the user asks whether deny rules, subagent limits or hooks survive a
move to another harness, run

    python3 <this skill's directory>/../idea-to-prod-runtime/tools/permission_canary.py

and surface its output verbatim. The tool itself writes its projects to a
temporary directory and makes no model call; that is not a sandbox, since the
harness binaries run as you. `not verified` is never a pass, and it tests each
harness's own config format, not your project's rules.

## Optional companion tools

`doctor` works fully on a bare install — nothing below is required. When
already installed, these optional read-only scanners provide deeper
instruction and skill-safety checks beyond `tools/doctor.py`:

- **`agentlint`** ([`mauhpr/agentlint`](https://github.com/mauhpr/agentlint)):
  MIT static linter for `CLAUDE.md`, `AGENTS.md`, and `SKILL.md`
  structure (`goal:quality`).
- **`ratchet`** ([`itsthecsguy/ratchet`](https://github.com/itsthecsguy/ratchet)):
  MIT (`MEASURED`) `ratchet lint` check catching broken links, stale
  paths, and malformed rule blocks in guidance files (`goal:quality`).
- **`SkillSpector`** ([`NVIDIA/SkillSpector`](https://github.com/NVIDIA/SkillSpector)):
  Apache-2.0 (`MEASURED`) scanner for third-party `SKILL.md` folders
  checking prompt-injection and supply-chain payloads (`goal:quality`).

**Fallback:** run `tools/doctor.py` alone; never install or mutate the
repo during a health check.

## Rules

- Read-only, without exception. Print the command; never run the one that
  writes.
- Degrade honestly. Name every check that did not run and why.
- Doctor never advances a run, never edits an artifact, and never fires
  from the router — it is a utility skill, invoked directly.
- Distinguish a broken install from a clean greenfield repo: an empty
  repo is a valid state.

## Installed by the skills CLI

This copy came from this repo's `npx` branch. The plugin root these
steps name is the sibling folder `../idea-to-prod-runtime/`, which holds the
pipeline protocol, `CONTEXT.md`, and every tool under `tools/`. Where a
step runs a tool from the plugin root, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/<tool>.py`. Two
plugin features are absent: the `/idea-to-prod:<skill>` names (use
`/<skill>`) and the house-voice output style.
