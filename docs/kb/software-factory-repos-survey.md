---
summary: ralph, spec-kit, OpenSpec, BMAD, agent-orchestrator read 2026-12-12: BMAD's verification-gap lens and an OpenSpec-style living spec since adopted, rest declined; read before re-surveying.
sources: docs/research/spec-driven-sdlc.md, docs/research/autonomous-agent-harnesses.md, skills/review/references/verification-gaps.md, docs/adr/0145-retire-work-order-factory-subsystem.md, docs/adr/0146-living-product-spec-and-delta-merge.md
verified: 909b2dae
related: cross-pr-merge-hazards
checked-against: shallow clones of each repo's default branch at the shas below, read not run; not later commits, not each repo's docs sites, issues or release notes
checked: 2026-12-12
max-age: 60d
---

# Software-factory repo survey (issue #2444)

Re-check by cloning a repo, `git rev-parse HEAD`, and opening the file
named in each claim. Everything below was read in the file named; a
sentence marked *suspicion* was not.

## Since the survey (2026-12-28)

The text below this section is the dated record of 2026-12-12. Since then:

- The one seed shipped in #2500: the review skill's verification-gap
  pass, and `lenses-ran` in its template.
- ADR-0146 (2026-12-23) reversed the OpenSpec row: there is now an
  opt-in living spec, `docs/spec/`, whose deltas are folded in by hand
  at ship. A merge engine is still declined.
- ADR-0145 (2026-12-19) deleted `gates.py` with its lettered detectors
  (E, H and K are named below), `human_gates.py`, `work_queue.py` and
  `gate_digest.py`. A reason that rests on one of them is why the item
  was declined then, not a check that runs now.

## Selection

Public repo with over 10k stars that runs an agent through stages or a
loop, pushed within 24h of 2026-12-12 (ralph is the exception: last
push 2026-02-02, kept as the smallest reference for the loop pattern),
and not already surveyed in
`docs/research/spec-driven-sdlc.md` or
`docs/research/autonomous-agent-harnesses.md` for the same question.
Spec Kit, BMAD and OpenSpec are re-read because those notes date from
2026-08-02; ralph and agent-orchestrator are new.

| Repo | sha read |
|---|---|
| snarktank/ralph | 6c53cb0 |
| github/spec-kit | 425e9b1 |
| Fission-AI/OpenSpec | 2881824 |
| bmad-code-org/BMAD-METHOD | 466d382 |
| OrchestratorInc/agent-orchestrator | de38846 |

## How each differs from our seams

- **ralph** (`ralph.sh`, `prompt.md`): the loop ends when the agent's own
  output contains `<promise>COMPLETE</promise>`, and a story is done when
  the agent sets `passes: true` in `prd.json` itself. State is a JSON
  file plus an append-only `progress.txt`. No independent review, no
  merge step. We differ on purpose: ADR-0036 independent review and
  detector H (verdicts need literal output) exist because a
  self-attested pass is the failure they were built for.
- **spec-kit** (`workflows/speckit/workflow.yml`,
  `templates/commands/analyze.md`): a YAML workflow with `type: gate`
  steps whose verdict can be pre-supplied as an input
  (`speckit_review_spec_verdict`). `analyze` is a read-only
  prompt-driven consistency pass with stable FR-/SC- keys; it is not a
  script, so its "coverage" is model judgement. Our gates are labels
  (`human_gates.py`) and our coverage rule is in `skills/decompose`.
- **OpenSpec** (`schemas/spec-driven/schema.yaml`, `src/core/archive.ts`):
  per-change delta specs (ADDED/MODIFIED/REMOVED/RENAMED) merged into a
  living `openspec/specs/` at archive. `archive.ts` is 2428 lines, much
  of it concurrent-writer and rename safety. That is the price of the
  living spec the 2026-08 note already rated Adapt (#5).
- **BMAD** (`tools/check_help_freshness.py`, `tools/repo_invariants.py`,
  `skills/method/bmad-build-auto/`): diff-triggered gates ("add a
  skill folder, update its help and eval cases"), byte-parity of
  vendored copies, and review depth chosen by route (`quick` /
  `thorough`) and written to the plan's frontmatter (`review`,
  `review_source`, `lenses_ran`). We already have the first two as
  `lint.py` ledger and routing-coverage checks and as `gates.py` E.
- **agent-orchestrator** (`docs/scm-observer.md`, `package.json`): a
  desktop app, not a pipeline. Its `cloud:check` regenerates a schema
  and runs `git diff --exit-code`, which is our detector K and
  `kb.py index` idempotence under another name. Its PR poller keeps
  ETags and cursors that must never advance past an unpersisted
  observation; we keep no cursor (no `etag`/`cursor` in
  `tools/work_queue.py` or `tools/gate_digest.py`), so the invariant has
  nothing to protect here.

## Dispositions

| Candidate | Metric | Disposition |
|---|---|---|
| BMAD `review-prompts/verification-gap.md`: a review lens that looks for tests that exist but would not fail (skipped, too weak, made moot by the change) | escape rate | **Seed** in `docs/backlog.md`. Evidence is the prompt text; *suspicion*: that our reviewer misses these today (no escape counted against it) |
| BMAD review depth recorded as `lenses_ran` | overhead ratio | Folded into the seed above; do not build alone |
| ralph self-attested `passes` / `COMPLETE` string | none | Declined: weaker than ADR-0036 and detector H |
| ralph `progress.txt` "Codebase Patterns" written by the agent | none | Declined: unpromoted agent-written knowledge is what ADR-0078 and `knowledge-base` refuse |
| OpenSpec living spec and delta merge | lead time (*suspicion*) | Declined again: I found no repo evidence of a run missing a prior spec (not searched exhaustively); 2428 lines of merge safety is overhead the ADR-0135 ratio charges |
| spec-kit YAML workflow engine and pre-supplied gate verdicts | unattended share | Declined: labels already carry a gate verdict; a second engine adds process with no escape it would have caught |
| spec-kit `analyze` / FR-SC keys | escape rate | Already adopted (2026-08 shortlist #2); the script-vs-prompt split is unchanged |
| BMAD help-freshness and parity gates | escape rate | Already present: `lint.py` ledger and routing coverage, `gates.py` E |
| agent-orchestrator cursor invariants, schema regen diff | none | Declined: no cursor to guard; regen-diff already exists (K, `kb.py index`) |

## Not verified

- No repo's tests or scripts were run.
- Star counts, release cadence and each project's own claims about
  results were not checked.
- Whether any seeded or declined item would move its metric is judgement
  from the files above, not a measurement.
