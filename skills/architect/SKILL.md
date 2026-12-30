---
name: architect
description: Use when requirements exist and the technical design is needed (architecture, data model, stack, interfaces). Produces architecture.md. Not deepen (shape of existing code), decompose (work items) or prisma-migrations (schema changes to a database).
metadata:
  author: Matt Butler
---

# Architect

Produce the technical design: approach, components, data model, interfaces,
stack. Draft-first — most answers live in the upstream artifacts and the
existing codebase, so draft from those and interview only where a genuine
trade-off exists. Technical design only: no UX (upstream), no scheduling
(downstream).

## Process

1. Read only these sections of `../idea-to-prod-runtime/docs/pipeline-protocol.md`:
   "Runs and run directories", "Soft gating", and
   "Artifact frontmatter"
   (do not load the whole file; read another section when a step names
   it).

2. **Soft gate.** Predecessor artifacts: `prd.md`, plus `ux.md` when the PRD
   says `ux: required` — or, in a maintenance run (`re-entry: architect`),
   `defect.md` alone; never backfill a PRD into `docs/fixes/`. Run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py gate <run-dir> architect`.
   If missing, apply soft gating.

3. **Study before drafting.** Feature runs: read the code the change
   touches. For each file to modify, search for its callers, the tests
   that pin it, and generated or mirrored copies; missed ones are how past
   designs failed. Product runs: settle language, framework, storage and
   deployment target first.

4. **Load applicable standards.** Read the target repo's
   `docs/standards.json` if present — never the plugin's own copy beside
   this skill (an unbootstrapped repo has none yet — proceed). Filter to
   statements whose `domain` fits what the design touches: `all`, none, or
   the repo's own name for that part (`api`, `billing`). A decision that bears on one cites its `slug`
   under "Decisions & alternatives".

5. **Draft.** Read [`references/canon.md`](references/canon.md), then fill
   `TEMPLATE.md` (in this skill's directory):
   - Every line is a decision, a contract, a cited fact or a check. Delete
     the rest; never restate the PRD.
   - A claim about existing code carries `path:line` plus the quoted line, or
     a command and its result. Read the line; never cite from memory.
   - A gap filled without an answer or evidence goes under `Assumptions`.
   - Design only what a success criterion needs.
   - Contracts are exact signatures and values, not function bodies; answer
     [`references/contract-questions.md`](references/contract-questions.md).
   - At most 1,500 words of prose (tables and code blocks are free). Cut before adding an
     `over-budget:` reason.

6. **Surface the trade-offs.** Present the draft with the 2–4 decisions that
   genuinely could have gone another way, each with your recommendation.
   Revise on feedback.

7. **Write ADRs sparingly.** Read the protocol's "When to write an ADR"
   section and apply its test to each decision in the draft. Write an ADR for each one that
   passes all three legs, following its shape, placement, status and
   numbering rules — run
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/adr_status.py --next-number`
   for the next free number and `adr_status.py` to check existing ADRs —
   and cite it from that decision's line in the artifact.
   A decision that fails any leg keeps only its one-line record.

8. **Write the artifact.** Walk the closing checklist in
   [`references/canon.md`](references/canon.md), then run these checks:
   - **Paraphrase First**: restate "what this proposes" and "how the existing
     system works" in 2–5 sentences; fix any gap.
   - **Zero-design-choice readiness**: confirm the draft leaves no unmade
     design choice that would force an implementer to invent a schema, API
     signature, or error-handling policy.
   - **Cold-reader pre-implementation check**: every PRD success criterion
     has an `Acceptance criteria` row; challenge implicit assumptions and
     flag any PRD↔Architecture drift.
   Then save as `architecture.md` in the run directory with
   protocol frontmatter. If UX Design was skipped, echo it:
   `ux: skipped — <ux-reason from prd.md>`. Validate with
   `python3 <this skill's directory>/../idea-to-prod-runtime/tools/pipeline.py check-artifact <run-dir>/architecture.md`.
   Then, if the repo has `apps/marketing/src/content/designs/README.md` or
   the owner asked for this design to be published, follow
   [`references/readable-design.md`](references/readable-design.md) — on
   every save, revisions included.

9. **Hand off.** Next stage is Decompose. Commit the artifact on the run's
   branch — the protocol's "Commit at the stage boundary" section owns the
   rule and the commit subject.

## Optional companion tools

`architect` works fully on a bare install — nothing below is required.
When already installed, these optional tools reduce stale assumptions and
whole-file context reads:

- **`context7`** ([`upstash/context7`](https://github.com/upstash/context7)):
  query live, version-specific library and framework docs via MCP during
  Steps 3 and 5 instead of designing against stale training-data APIs.
- **`codegraph`** ([`colbymchenry/codegraph`](https://github.com/colbymchenry/codegraph))
  or CLI-first **`ripwire`** ([`redhat-et/ripwire`](https://github.com/redhat-et/ripwire)):
  map component boundaries, call graphs, and prior art without dumping
  whole files into context (`ripwire` is zero-dep C++23 with 96–99.9%
  measured byte reduction and explicit `counts_floor`/`unproven` honesty
  flags).
- **`markitdown`** ([`microsoft/markitdown`](https://github.com/microsoft/markitdown)):
  convert binary PDF, Office, image, or HTML specs into clean Markdown so
  design inputs are readable directly.
- **`fastmcp`** ([`PrefectHQ/fastmcp`](https://github.com/PrefectHQ/fastmcp)):
  Apache-2.0 (`ADOPT | RUN`) Python MCP server framework when the design
  includes building a custom MCP server.
- **`elephant-goldfish-model`** ([`google/elephant-goldfish-model`](https://github.com/google/elephant-goldfish-model)):
  Apache-2.0 (`MEASURED`) 5-stage fresh-context "Goldfish" spec review
  and `egm-drift-report` to catch design defects before coding starts.
  Install as a complete plugin (skill-only install breaks `agents/` and
  `resources/` lookups); requires a host with fresh-context subagents.
- **`docling`** ([`docling-project/docling`](https://github.com/docling-project/docling), MIT, `REVIEW`):
  Tier-2 complex PDF/OCR/table extraction where `markitdown` loses layout
  fidelity (heavy ML/torch/HF model footprint).
- **`crit`** ([`tomasz-tomczyk/crit`](https://github.com/tomasz-tomczyk/crit), MIT, `REVIEW`):
  Tier-2 Go CLI + browser human-review workbench for plans and diffs
  across `git`/`jj`/`sl`.
- **`xerj`** ([`xerj-org/xerj`](https://github.com/xerj-org/xerj), Apache-2.0 engine, `REVIEW`):
  Tier-2 single-binary Rust local multi-format search & MCP server (set
  `XERJ_DISABLE_FEEDBACK=true`; release-only Query-1/1.5 model crates are
  proprietary).

**Fallback:** read source files and official documentation directly;
never block when an optional tool is absent.

## Rules

- Prefer boring technology and existing patterns; novelty needs a stated
  reason.
- When the design replaces one rule or implementation with another, list
  the accepted behaviour changes from a comparison of the two rules — run
  both over the inputs where they differ — not from the reproductions that
  motivated the change.
- No work breakdown, estimates, or sequencing — that's Decompose.

## Installed by the skills CLI

This copy came from this repo's `npx` branch. The plugin root these
steps name is the sibling folder `../idea-to-prod-runtime/`, which holds the
pipeline protocol, `CONTEXT.md`, and every tool under `tools/`. Where a
step runs a tool from the plugin root, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/<tool>.py`. Two
plugin features are absent: the `/idea-to-prod:<skill>` names (use
`/<skill>`) and the house-voice output style.
