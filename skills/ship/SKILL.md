---
name: ship
description: Use when reviewed work is ready for production — pre-flight checks, release steps, rollback plan — or the user asks to ship, release, deploy, push it out to users, go live, or cut a release. Produces release.md.
metadata:
  author: Matt Butler
---

# Ship

Get the reviewed change into production deliberately: pre-flight, release,
post-release. Checklist-driven — the artifact is the record that each step
actually happened. "Production" means wherever users get this work: a
deployment, a published package, an installable plugin, a merged release
branch.

## Process

1. Read only these sections of `../idea-to-prod-runtime/docs/pipeline-protocol.md`:
   "Runs and run directories", "Soft gating", "Artifact frontmatter",
   and "The Ship outcome"
   (do not load the whole file; read another section when a step names
   it).

2. **Soft gate.** Predecessor artifact: `review.md` with no unfixed critical
   findings. Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py gate <run-dir> ship`
   and check both predecessor artifacts with
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py check-artifact <run-dir>/review.md`
   and `<run-dir>/verification.md`. If missing or blocked, apply soft gating — shipping past an
   unfixed critical requires the user to say so explicitly, logged in the
   artifact.

3. **Pre-flight.** Confirm and record each; step 7 says what to do with
   one that does not hold (a red verification routes back instead),
   before anything is released:
   - Verification is green (`verification.md` has no unresolved failures;
     step 2's `gate` names a criterion that records FAIL, which is resolved
     only where a later check in the file passes it).
   - No secrets in the diff; required configuration exists in the target
     environment.
   - Migrations/data changes have a tested forward path.
   - Each ADR the run added has a number free on the base branch and a
     row in `docs/adr/README.md`'s index, and an ADR it supersedes says
     so in its own status line — verify with
     `python3 <this skill's directory>/../idea-to-prod-runtime/tools/adr_status.py --check-collisions <base>`
     and `--check-index`; a collision renumbers per the
     protocol's "When to write an ADR" numbering rule.
   - The rollback plan exists and is concrete: the actual commands or steps
     to undo this release, not "revert if needed", and its trigger: the
     observation that makes you run them (a smoke check failing, an error
     rate above a stated number, a named user flow breaking), decided now
     rather than mid-release. Beside the steps it
     records the door (one-way or two-way) and the blast radius in the
     words of the protocol's Pull request body section, so `release.md`
     and the PR body make the same call.

4. **Launch brief.** Ask the tool that owns the repo's launch-demo
   config; never read the config yourself. From the repo root run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/launch_demo.py config`. If it
   prints the verdict `SHIP`, load the `launch-demo` skill through the
   harness's skill-loading mechanism (a skill tool where one exists,
   otherwise a read of the skill file), run it for this run, commit what
   it wrote on the branch, and add one numbered Release-log entry
   quoting the tool's reason line(s) and its verdict verbatim. If it
   prints `ON-DEMAND` or `NONE` (no config in this repo), do nothing
   and write nothing. A problem exit means the config exists but cannot
   be read. Add one numbered Release-log entry quoting those problem
   lines verbatim, so a malformed config is never silently skipped. The
   hook never blocks a release: a COPY-ONLY verdict and a problem exit
   are each one log line, and the release proceeds.

5. **Release.** If `release.md` already records `outcome: prepared`, this
   pass is the write-back and releases nothing on its own: read the pull
   request `pending-merge:` names and record what it reached, per the
   protocol's "The Ship outcome" section.
   - Merged: it reached `released`, so apply step 7's pre-flight rule and
     validation, and fix what that reports from the run's own record. Only
     if it is still `released` and validation passes, run step 6's intake
     bullet (close the intake issue and its duplicates); this pass skips
     the rest of step 6.
   - Still open: leave `prepared` and name the pull request in your
     report. Only when the user, or the brief, now authorizes the release
     is it a new release, and it uses that pull request. Being asked to
     continue the run is not that authorization.
   - Closed unmerged: leave `prepared` and name the pull request; the user
     decides whether to ship again or abandon the run. Only when they say
     to ship again is it a new release.

   Without that answer, go to step 8 and not on to the release below.

   For a new release, execute the project's release mechanism step by
   step, recording each command/action and its result as it happens.
   Version and tag according to the project's convention. Without release
   authorization — an unattended run's prepare-and-stop default — push the
   branch, open the pull request, and stop there: the artifact records
   `outcome: prepared` and `pending-merge: <PR url>`, and the run stays
   at Ship until the merge is written back. For any `fix:` PR, put a
   line starting with `Fixes-PR: #<pr>` (when repairing a prior PR's
   regression) or `Fixes-PR: none` (for a standalone fix) in the PR
   body so `escape_rate` does not fall back to file-overlap guessing.

6. **Post-release.** Check the shipped thing actually works where users get
   it (smoke check the deployed surface, install the published package).
   Record the evidence.
   - A maintenance run seeded from a tracker intake issue (`intake:` in
     `defect.md` frontmatter): close that issue — and any
     `intake-duplicates:` — with a comment referencing the run directory.
     "Closed" on the tracker means fixed in a release, not "a run
     started" (the protocol's tracker-mirror section).
   - **Living spec delta-fold (when applicable).** If `prd.md` carries a
     non-empty `## Spec deltas (optional)` section (`ADDED` / `MODIFIED`
     / `REMOVED`), edit the matching
     `docs/spec/<product>/<capability>.md` directly to reflect the
     shipped behavior, invariants, and `REQ-` entries linked to automated
     tests (max 16,384 UTF-8 bytes; no merge engine). Validate with
     `python3 <this skill's directory>/../idea-to-prod-runtime/tools/spec_lint.py`.

7. **Write the artifact.** Fill `TEMPLATE.md` (in this skill's directory)
   into the run directory as `release.md` with protocol frontmatter,
   including the `outcome:` the release actually reached — `released`,
   `rolled-back`, or `prepared` with its `pending-merge:` — as the
   protocol's "The Ship outcome" section defines them. Tick a pre-flight
   item only when it holds; in a `released` run, one that stays unticked
   says `accepted by <who>` or `n/a`. Nobody accepts a red verification
   here: it routes back (step 3), and a write-back stays `prepared`.
   Only the user accepts an item, so settle each one before step 5
   releases anything: with nobody to ask,
   take step 5's prepare-and-stop path, or leave a write-back `prepared`,
   finish steps 7 and 8, and name the item in your report; never write an
   acceptance nobody gave. Validate with
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py check-artifact <run-dir>/release.md`.

8. **Hand off.** Delivery is complete once `outcome:` is `released` or
   `rolled-back` and the run leaves the active queue (ADR-0147); next
   stage is Operate on demand once there is real usage to reflect on.
   With `outcome: prepared` the run stays active at Ship until the
   merge is written back (step 5). Commit the artifact on the run's
   branch — the protocol's "Commit at the stage boundary" section owns the
   rule and the commit subject.

## Optional companion tools

`ship` works fully on a bare install — nothing below is required. When
already installed, these optional tools streamline PR triage and conflict
resolution during Steps 3 and 5:

- **`claude-code-action`** ([`anthropics/claude-code-action`](https://github.com/anthropics/claude-code-action)):
  optional GitHub Actions workflow for async `@claude` PR review and
  follow-up fixes once a pull request opens.
- **`resolving-merge-conflicts`** ([`mattpocock/skills`](https://github.com/mattpocock/skills)):
  optional intent-preserving conflict resolution (trace both sides,
  resolve, re-run checks) when rebasing a release branch against moved
  `main`.

**Fallback:** run standard `git` conflict resolution and normal PR review.

## Rules

- Never ship on a red verification — route back instead.
- Record what actually happened, including hiccups; a clean-looking release
  log that omits the retry is a lie to the next release.
- If the release fails midway, the rollback plan runs and the artifact
  records both — a failed ship is a valid, complete `release.md`
  (`outcome: rolled-back`).
- **Maintenance runs**: scale per the protocol's Run scale section — a
  scoped fix may be a single commit merge; a refactor or upgrade gets
  the full pre-flight. The rollback plan is always present, even when
  the release is small.

## Installed by the skills CLI

This copy came from this repo's `npx` branch. The plugin root these
steps name is the sibling folder `../idea-to-prod-runtime/`, which holds the
pipeline protocol, `CONTEXT.md`, and every tool under `tools/`. Where a
step runs a tool from the plugin root, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/<tool>.py`. Two
plugin features are absent: the `/idea-to-prod:<skill>` names (use
`/<skill>`) and the house-voice output style.
