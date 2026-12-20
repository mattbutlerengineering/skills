---
summary: Survey of Pocock's skills, superpowers, spec-kit, anthropics/skills (2026-12-12): only lesson kept is a SKILL.md size guard, since implement-queue's Rules section sits past byte 20,000.
sources: docs/adr/0135-project-goal-and-prioritization.md, skills/implement-queue/SKILL.md, tools/lint.py#check_skill_size
verified: a1799edf450d543e00043d34db64fc857ddf0783
related: verification-survey-2026-12
checked-against: the GitHub API commit and release-note text of four repos on 2026-12-12; not reproduced locally, and no repo's scripts were run
checked: 2026-12-12
max-age: 90d
---

# What popular skills repos changed, 2026-09-12 to 2026-12-12

Issue #2447. Every external claim below is a suspicion read from a commit
message, diff or release note; none was reproduced here. Each lesson names
its ADR-0135 metric or is dropped.

## Repos surveyed, and why

Criterion: stars plus a push inside the window, plus anyone whose
vocabulary we borrow. Read through `gh api`, never cloned or run.

| Repo | Stars | Why |
|---|---|---|
| mattpocock/skills | 346k | Named in the issue; `deepen` and `lean` descend from his ideas. About 100 commits in the window. |
| obra/superpowers | 337k | Closest workflow kit: brainstorm, plan, subagent-driven build. Releases v7.0.1, v7.0.2, v7.1.0 with measured claims. |
| github/spec-kit | 155k | Spec-driven kit, daily commits; mostly extension-catalog churn. |
| anthropics/skills | 207k | Reference packaging; Office and claude-api skill refreshes only. |
| anthropics/knowledge-work-plugins | 38k | Already credited in `skills/knowledge-base/SKILL.md`; window is plugin version bumps. |

Not surveyed: #2444 (factory repos) and #2445 (verification) own their lists.

## Recent changes seen

Pocock (`mattpocock/skills`):

- Added `implement-spec`, `to-tickets`, `wayfinder`, `chief-of-staff`,
  `perfect-docs` (in progress), `software-factory` (a glossary skill);
  moved `retro` to the end of the main flow (389f5d2); renamed
  CONTEXT.md to GLOSSARY.md (e484a80).
- Rewrote prompts in small, one-line commits, each with a changeset naming
  the failure it fixes: `grilling` words questions so "yes" accepts the
  recommendation (95249b0), and "done" now means every fact looked up
  (1fffdf0); `handoff` dates the document and says its claims may be stale
  (4536c43); `diagnosing-bugs` diffs a forced mutation against a pristine
  copy (f3fc563); `tdd` adds a "mock drift" anti-pattern (5bcbaba).
- Subagents: start each with a fresh context window, not a fork (7739eae,
  a496f55, f72828b). Stated reason: some harnesses (Codex) fork by default,
  which throws away the clean context a subagent exists for.
- CI: every SKILL.md's frontmatter is parsed with the installer's own YAML
  parser (3720905), after a description with a colon broke strict parsers
  (9201b96).
- Packaging: plugin version declared in marketplace.json and synced on
  release (9169c92); AGENTS.md became the instructions file and the
  CLAUDE.md symlink was dropped because zip installers refuse symlinks
  (26fa27a).

superpowers (squashed release commits, so the notes carry the signal):

- v7.0.1: any SKILL.md past 20,000 characters is cut at that point when
  Claude Code re-attaches it after compaction. Their reported session lost
  a five-round limit and ran 18 fix rounds. Fix: move late sections to
  `references/` and add `tests/skill-size/test-skill-size.sh`, failing at
  20,000 bytes (2ce8aa1).
- v7.0.1 and v7.1.0: brainstorming retuned twice after users found its
  questions formulaic; they report 6 of 35 opening replies asking "why"
  after the change, down from 15 of 35, and a design doc skipped in 24 of
  24 runs before one change and 3 of 24 after (522986d, 2ce8aa1).
- v7.1.0: cleanup now asks before removing a worktree with uncommitted
  files; they report the agent deleted them in 24 of 24 runs on v7.0.2 and
  in 0 of 9 after. Executors branch off main: 21 of 21 commits to main
  before, 0 of 21 after.
- v7.1.0: agent-filed issue and PR templates require a human-written
  summary; agent PRs for issues someone else filed are refused.

spec-kit: mostly extension and preset catalog bumps. Content fixes were
small gating ones: require the spec before generating a checklist
(c10160c), link a plan to its spec by relative path (b10918f), and a code
review scope line limiting findings to what the PR introduces (644d3ed).

anthropics/skills: Office-skill and claude-api refreshes; no workflow change.

## Lessons kept (non-inferable)

1. **Late sections of a long SKILL.md may vanish after compaction.**
   `skills/implement-queue/SKILL.md` is 20,662 bytes and its `## Rules`
   section starts after byte 20,000 (`head -c 20000` ends inside the
   label-creation text just before it). Whether Claude Code truncates at
   20,000 characters is superpowers' claim, not reproduced here; the byte
   count and position are measured. `tools/lint.py` has no size check.
   Metric: escape rate (a queue run that loses its Rules after compaction
   is a quality escape). Filed as a seed, see `docs/backlog.md`.

## Lessons declined, with reason

- **Fresh-context subagent sentence.** The failure is a harness default on
  Codex; our dispatching skills run on Claude Code, which starts a fresh
  context for subagents. Moves no measured metric here. Revisit if a second
  harness becomes a target.
- **Frontmatter parse in CI.** `tools/lint.py` already checks each skill's
  frontmatter fields. Whether it uses a strict YAML parser is unchecked;
  a stdlib-only repo cannot add one (CLAUDE.md hard convention).
- **Handoff dating, mock-drift, grilling wording, diff-the-mutation.** Their
  claims are prompt rewrites with no stated measurement. The mutation check
  is already held in memory (`prove-the-mutation-landed.md`).
- **Brainstorming tuning and design-doc skip rates.** Their numbers come
  from their own runs on their own skill; `idea` and `prd` differ. Moves no
  metric without our own run.
- **Worktree removal asks about uncommitted files.** `tools/reap_worktrees.py`
  already inspects `git status --porcelain` with untracked files included
  and is a dry run unless `--apply`.
- **Human-written-summary templates, refuse agent PRs.** Our PRs are agent
  work by design (ADR-0135 autonomy); adding the gate would raise overhead.
- **marketplace.json version and AGENTS.md rename.** Packaging changes with
  no evidence they move a metric for us; `plugin.json` version rules in
  CLAUDE.md stand.

## Recurrence

One-off, not scheduled. A scheduled pass is a new process, and ADR-0135
rule 4 allows one only with a register row naming the metric and the
escape it would have caught. This pass found one candidate in five repos,
and the weekly retro routine was retired for the same overhead reason.
Re-run by hand when a lesson is wanted: `gh api
"repos/<owner>/<repo>/commits?since=<date>"` and read the release notes.
