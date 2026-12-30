---
name: prd
description: Use when turning problem context into formal requirements — actors, scope, out-of-scope, and checkable success criteria — or when asked for a PRD directly. Produces prd.md. Not idea (raw hunch) or architect (technical design).
metadata:
  author: Matt Butler
---

# PRD

Turn an idea brief into requirements: what we're building, for whom, what
"done" means, and what we're explicitly not doing. Interview-driven — intent
lives in the user's head, not in the codebase.

## Process

1. Read only these sections of `../idea-to-prod-runtime/docs/pipeline-protocol.md`:
   "Runs and run directories", "Soft gating", "Run scale",
   "Artifact frontmatter", and "The UX Design conditional"
   (do not load the whole file; read another section when a step names
   it).

2. **Soft gate.** Predecessor artifact: `idea.md`. Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py gate <run-dir> prd`
   to check predecessors deterministically. If missing, apply the
   protocol's soft-gating options (backfill interview or proceed with logged
   assumptions). A feature run entering at PRD backfills: write a minimal
   `idea.md` from what the user has said, because proceeding with
   assumptions leaves Idea pending and `next` routes the run back to it.

3. **Interview.** One question at a time, with your recommended answer where
   you have one. Cover:
   - Who are the actors? (Name them precisely — they become the user-story
     vocabulary.)
   - What can each actor do that they can't today? (These become user
     stories: "As an <actor>, I want <feature>, so that <benefit>.")
   - What are the measurable success criteria? (Verify will test against
     these — vague criteria here means unverifiable work later.)
   - **Does this work have a user-facing surface?** The answer sets the
     `ux:` frontmatter field (`required` or `not-applicable`) that decides
     whether the UX Design stage runs. It depends on the feature, not the
     project. If `not-applicable`, also capture a one-line rationale (e.g.
     "CLI only, no user-facing surface") — it becomes the `ux-reason:`
     frontmatter field, which Architect echoes when recording the skip.
   - What is out of scope? (Push for real exclusions, not padding.)
   - What open questions remain, and who can answer them?

4. **Write the artifact.** Fill `TEMPLATE.md` (in this skill's directory)
   into the run directory as `prd.md`, with protocol frontmatter including
   the `ux:` field (and `ux-reason:` when `ux: not-applicable`). Scale to the run: a feature PRD is roughly a page; a
   product PRD is comprehensive. When the run's `idea.md` has a
   `## The demo` holding a script, copy it into a success criterion worded
   "WHEN the demo script runs THEN the demo runs as written", with the script as its checkable body; an
   absent or none demo writes no criterion. An ambiguity you hit mid-section that
   the interview did not settle gets an inline marker at the exact clause
   — `[NEEDS CLARIFICATION: <question>]` — rather than a guess; "Open
   questions" stays for what is genuinely open at the artifact's close.
   When modifying a capability tracked under
   `docs/spec/<product>/<capability>.md`, record changes in the optional
   `## Spec deltas (optional)` section (`ADDED` / `MODIFIED` / `REMOVED`);
   otherwise omit it.

5. **Clarify (bounded).** If `prd.md` carries markers, run one clarify
   pass before hand-off (ADR-0071):
   - Ask at most **5** questions per pass, one at a time, prioritized by
     the artifact's own section headings (Problem statement, Success
     criteria, Scope, Actors, Open questions) — no invented taxonomy.
   - Write each answer back immediately, under a dated
     `### Clarifications / Session YYYY-MM-DD` heading in `prd.md`, and
     remove the resolved marker from its clause (not struck through).
   - While resolving, check for unquantified claims ("prominent display"
     with no measure) and turn them into checkable criteria.
   - Markers left after the pass mean the PRD is not ready for approval:
     resolve every `[NEEDS CLARIFICATION: ...]` marker before handing off
     to UX Design or Architect.
   - **Fresh-eyes testability & assumption check**: verify each success
     criterion names a concrete check, confirm `## Out of scope` rules out
     the closest tempting addition, and confirm zero unresolved
     `[NEEDS CLARIFICATION]` markers remain. Run
     `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py check-artifact <run-dir>/prd.md`
     to verify frontmatter (`ux:`, `ux-reason:`), zero remaining markers,
     and actor consistency. The same pass works ad hoc on
     `architecture.md`, prioritized by its headings (Components, Data
     model, Interfaces & contracts, Decisions & alternatives).

6. **Hand off.** Next stage is UX Design if `ux: required`, otherwise
   Architect. Say which and how to get there. Commit the artifact on the
   run's branch — the protocol's "Commit at the stage boundary" section
   owns the rule and the commit subject.

## Optional companion tools

`prd` works fully on a bare install — nothing below is required. When
already installed, these optional tools bring external inputs cleanly into
requirements drafting:

- **`markitdown`** ([`microsoft/markitdown`](https://github.com/microsoft/markitdown)):
  converts binary product briefs, PDFs, Office docs, or screenshots into
  clean Markdown before drafting requirements and success criteria.
- **`last30days`** ([`mvanhorn/last30days-skill`](https://github.com/mvanhorn/last30days-skill)):
  checks recent ecosystem and user discussions when scoping unfamiliar
  domains or verifying external constraints.
- **`elephant-goldfish-model`** ([`google/elephant-goldfish-model`](https://github.com/google/elephant-goldfish-model)):
  Apache-2.0 (`MEASURED`) 5-stage fresh-context "Goldfish" spec review
  for non-trivial PRDs before architecture begins. Install as a complete
  plugin (skill-only install breaks `agents/` and `resources/` lookups);
  requires a host with fresh-context subagents.
- **`docling`** ([`docling-project/docling`](https://github.com/docling-project/docling), MIT, `REVIEW`):
  Tier-2 structured PDF/OCR/table extraction when `markitdown` loses
  layout fidelity (heavy ML/torch/HF model footprint).

**Fallback:** draft directly from `idea.md` and the user's answers.

## Rules

- Requirements, not design: no architecture, no data models, no technology
  choices. If the user volunteers one, park it in Open questions for the
  Architect stage.
- Every user story names a real actor from the actor list.
- Success criteria are numbered `**AC-n**` and written `WHEN` / `THEN`,
  with edge cases and failure modes as their own criteria. Each must be
  checkable by a person or a test — if you can't imagine the check, rewrite
  it.

## Installed by the skills CLI

This copy came from this repo's `npx` branch. The plugin root these
steps name is the sibling folder `../idea-to-prod-runtime/`, which holds the
pipeline protocol, `CONTEXT.md`, and every tool under `tools/`. Where a
step runs a tool from the plugin root, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/<tool>.py`. Two
plugin features are absent: the `/idea-to-prod:<skill>` names (use
`/<skill>`) and the house-voice output style.
