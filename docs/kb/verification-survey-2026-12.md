---
summary: How outside repos prove work done versus our verify stage and gates; ranked gaps (no automated vacuous-test canary, coarse kb staleness, env-vs-patch failures), each with its ADR-0135 metric.
sources: skills/verify/SKILL.md, tools/run_tests.py, docs/adr/0135-project-goal-and-prioritization.md
verified: 1520344c4aaeb6e838dbb3ca33748b5886a11f40
related: gates-scan-every-doc, cross-pr-merge-hazards, main-unprotected
---

# Verification survey: what others do, where we are weak

Research for issue 2445. Read 2026-12-12. Every outside claim below is a
suspicion until reproduced: only the README, docs page or config page named
was read, never run, and no outside repo was cloned.

## Selection criteria

Repos that publish how they decide work is done: a grading harness (SWE-bench,
Inspect AI), an agent benchmark that runs model-written code (aider's
benchmark), a mutation tester that checks whether tests can fail (mutmut,
StrykerJS), and an agent that leaves grading to outside (mini-swe-agent).
Fetched pages were thin; where a page was silent the row says so, and silence is not evidence of absence.

## What each says counts as proof (as read)

| Repo | Proof of done | Who checks | False-pass handling stated |
|---|---|---|---|
| SWE-bench (evaluation guide) | Repo tests run after the patch: resolved means "The patch made the required tests pass" | The harness, outside the agent | Five outcomes, not two: resolved, unresolved, empty patch, error, and ambiguous (cause "could be the environment or the patch"). Results cache by run_id plus instance_id, so a re-run reuses the first result. Verified subset is "expert-verified solvable"; the page gives no method. |
| aider benchmark | Code "saved into files that pass unit tests"; pass_rate counts tasks with all tests passing | The harness, in a docker container | Reports a test_timeouts count per run; no retry or flake rule stated. Warns it runs LLM code "without any human review". |
| Inspect AI (scorers page) | A scorer per task: text match, model-graded, choice, math | A scorer, optionally another model | Wrong answers contribute 0.0; accuracy reported with stderr. Epoch reduction not stated on the pages read. |
| mutmut | A test must fail when the code is mutated | The tool | A mutant on a line no test runs is "no tests", reported without running; only tests that reach a statement run against it; incremental, re-tests only functions whose source changed. Stated limit: a change elsewhere "is not noticed". |
| StrykerJS | Mutation score against thresholds | The tool | break defaults to null, so the build never fails on the score; set it and a low score exits 1. high and low only color reports. |
| mini-swe-agent | Not stated; points to SWE-bench for scoring | External | Not stated. |

## Ours, with evidence from this repo's history

- verify stage: criteria list, quoted evidence, NOT RUN named in the Summary
  (skills/verify/SKILL.md; detectors H and the fail-closed roll-up). Strong on
  honesty, but the evidence is the agent's own transcript of its own run.
- CI: four gates on every PR; run_tests.py reads the last "Ran N tests"
  line, so an empty run is not silently green.
- Vacuous tests are found by hand. e133251 (two vacuous tests, two tools that
  dropped their own problems) came from a manual sweep; no tool in tools/
  does the empty-the-collection run, so it is only a recipe in auto-memory.
  The 2026-08-30 sweep found 51 static candidates but only one reachable gap,
  so a static check over-reports.
- A mutation that does not land reads as a passing test: twice in one session
  (memory: prove-the-mutation-landed). The guard is a human habit, not code.
- Gate exit masked by a pipe: a failing gates.py committed twice on 2026-10-25
  (memory: gate-exit-masked-by-tail). Detectors H and M fire exactly where the
  commit is written.
- assertIn over a whole file passed while two of three copies were wrong
  (memory: assertin-cannot-see-duplicate-copies).
- Green alone, red together: 2 of 44 green PRs on 2026-10-07 (cross-pr-merge-hazards).
  main is unprotected (main-unprotected), so nothing re-tests after a sibling lands.
- Environment failures read as patch failures: a check stuck pending with
  conclusion success, and a push with zero workflow runs on 2026-11-20
  (memory: gh-checks-stuck-and-missed-pr-events). Handled by hand each time.
- Verification upkeep cost: 61 of 836 commits since 2026-10-01 are kb
  re-verify commits, about 7 percent, none of them product work (ADR-0135
  overhead ratio).

## Ranked improvements

Each is a seed in docs/backlog.md or declined here. No issues were filed.

1. Automated vacuous-test canary (seed). Metric: escape rate. Evidence: e133251
   and the 2026-08-30 sweep, both manual; mutmut's "no tests" class (code no
   test reaches) is the same idea made a tool. An on-demand free offline tool
   that empties each registered collection and runs the suite, listing
   collections nothing fails on.
2. Finer kb staleness (seed). Metric: overhead ratio. Evidence: the 61
   re-verify commits; mutmut re-tests only functions whose source changed.
   Today a page goes stale when any cited file changes. Suspicion: most of
   those commits found the claim still true; count that before building.
3. Classify a failing check as environment, patch or ambiguous in the merge
   train (seed). Metric: unattended share. Evidence: SWE-bench's five outcomes;
   the 2026-11-20 stuck and zero-run glitches needed a human.
4. Record repeat count and variance with each eval result (seed, low
   confidence). Metric: escape rate. Evidence: Inspect reports stderr; our
   eval_trends.py names flake rate in a note but this survey did not check
   whether results carry a repeat count. Suspicion until read.
5. Evidence not authored by the verifier (declined). Outside harnesses grade
   outside the agent, and our verify quotes the agent's own run. Declined:
   CI already reruns the four gates independently on every PR, so the
   incremental gain names no metric it moves.
6. A numeric mutation-score gate like Stryker's break (declined). Stryker's
   default never fails, and setting it needs a mutation tool we lack; item 1
   comes first and moves the same metric more cheaply.
7. Sandbox worker runs like aider's docker advice (declined). It is about
   safety, not verification, and moves none of the four metrics.
8. Automating the pair merge test (declined). Covered in cross-pr-merge-hazards;
   2 of 44 is a low rate and the merge queue stays off by decision.

## Not verified

No outside claim was reproduced. SWE-bench's FAIL_TO_PASS and PASS_TO_PASS
definitions and Inspect's epoch reducers were not found in the pages read.
The overhead share counts commit subjects containing "re-verify", not product versus non-product paths.
