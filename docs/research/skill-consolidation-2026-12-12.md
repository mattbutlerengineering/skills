# Skill consolidation: which of the 31 can merge, and what else should change

Research note for issue #2448, 2026-12-12. Analysis only; no skill, eval
definition, protocol table or plugin version changed. Nothing here ran a model:
every number is computed offline from the files in this repo or read from an
already-recorded eval result. Evidence labels: "measured" is a number computed
for this note; "read" is quoted from a repo file; [INFERENCE] is derived and
not tested.

## Answer first

Merge none of them now. One pair (`pipeline-board` + `assembly-line`) is
recorded as a conditional merge seed; everything else is kept, and four
wording and size seeds replace what the issue suspected would be merges.

The reason is the metric, not caution. ADR-0135 declines a change that moves
no metric. The two metrics a merge could move are:

- **Routing accuracy feeding unattended share.** The recorded 2026-12-05 run
  (196 cases, 169 passed) has a confusion table with **zero** cross-fires
  between any two skills. Every failure was silence (`none`), never the
  wrong skill; the one exception is `next` firing `idea` twice. Near-duplicate
  descriptions are not currently costing routing accuracy, so a merge has no
  measured routing gain to claim. The failures sit in `lean` (silent 16 of 27
  runs), `knowledge-base` (11 of 30), `polish` (9 of 30), `next` (6 of 30) and
  `autorun` (6 of 15); those are wording problems, not overlap.
- **Overhead ratio.** A merge is itself a PR under `skills/**`, which ADR-0135
  counts as delivered product work, not overhead. Its saving is a smaller
  maintained surface later. That saving is small: the whole description
  listing is 7,086 characters across 31 skills (mean 229, max 292), and the
  repo-wide footprint of a candidate skill outside ADRs, fixes, features and
  KB pages is 8 to 37 files each.

## Method

A throwaway script in the session scratchpad (not committed; it is 70 lines of
standard library) read each `skills/*/SKILL.md` and measured:

1. Description length in characters and words.
2. `SKILL.md` lines plus reference-file lines.
3. Trigger-phrase overlap: the description text before its first " Not "
   clause, stop words removed, pairwise Jaccard similarity of the word sets.
4. How many other skills a description names in its "Not X" tail.
5. Who-calls-whom: mentions of each skill name in every other skill's
   markdown (`SKILL.md` and references), exact-word, hyphen-aware.
6. Files outside ADRs, fixes, features, research, KB and eval results that
   name the skill (a proxy for what a merge must touch).

Routing evidence is read from `evals/results/trigger-2026-12-05.json` and
case counts from `evals/routing.json`. Invocation counts per skill are not
recorded anywhere offline, so "how often each skill is invoked" is not
available; the LEDGER's maturity column is the nearest proxy: 11 skills are
`used-once` and 20 are `draft` with no real run.

## What the measures show

- **Trigger overlap is low everywhere.** The highest trigger-word Jaccard in
  the repo is 0.20 (`prd`/`verify`, `prd`/`ux-design`), driven by the filler
  words "asks", "produces", "interviews". Inside the four candidate groups:
  audit-style 0.00 to 0.03 for all ten pairs; UX group 0.00 to 0.09;
  drive-many-items 0.00 to 0.10 (`conduct`/`implement-queue`); visuals 0.00 to
  0.16 (`animated-diagram`/`assembly-line`, on "animated", "html", "page",
  "readme"). A lexical measure understates semantic overlap, which is why the
  recorded confusion table is the stronger evidence; both agree.
- **The "Not X" tails are mutual and bounded.** Descriptions name 0 to 4
  neighbours. The longest tails are `audit`, `knowledge-base`, `ux-patterns`
  and `ux-writing` (4 each). Tails exist because the 2026-07 eval runs showed
  near-misses need them (LEDGER reading of 2026-07-03); removing them is
  untested.
- **Size.** Descriptions run 173 to 292 characters, all one line. `SKILL.md`
  runs 58 to 373 lines; the heaviest are `implement-queue` (373, plus 15
  reference files, 1,539 lines), `conduct` (363), `knowledge-base` (241),
  `doctor` (239), `automate` (204) and `prisma-migrations` (203, plus 1,137
  reference lines). `lint.py` sets no `SKILL.md` size cap.
- **Callers.** Every utility skill is directly invoked by design (ADR-0023),
  so "only caller is another skill" returns an empty set. The nearest cases:
  `launch-demo` is fired by `ship` when `docs/launch-demo.json` says so and
  is also directly invokable; `animated-diagram` is mentioned only by
  `pipeline-board` (as the source of its dark palette, not a call);
  `house-voice` and `knowledge-base` are mentioned by no other skill.

## Ranked decisions

Ranked by expected metric movement, highest first. Each states the original
reason for the split, whether the merge answers it, and the metric.

### 1. `pipeline-board` + `assembly-line`: conditional merge (seed)

- Original reason (read, the two descriptions): static SVG of active runs
  versus an animated HTML factory view with history replay and GIF export.
  Their "Not" clauses name each other and no one else. ADR-0124 records why the
  page bundles three.js; no ADR records why they are two skills.
- Evidence (measured): 83 and 92 lines of `SKILL.md`; 2 and 0 reference files;
  two thin tools (`tools/board.py` 123 lines, `tools/assembly_line.py` 294);
  both `draft`; each is mentioned by the other and nowhere else; trigger pass
  3/3 and 4/4 on 2026-12-05 with no cross-fire, so the split is not hurting
  routing today.
- Metric: overhead ratio only (one fewer skill row, one fewer pair of
  adjacency eval cases, one fewer mirrored description). It does not move
  routing accuracy.
- What the merge must answer: the two outputs differ in kind (SVG for a
  README versus a three.js page), so the merge is one description with a
  `static` or `animated` choice, not shared code. It touches `protocol.py`
  `UTILITY_SKILLS`, two LEDGER rows, 7 routing cases, the README table and the
  plugin version through the next release PR.
- Verdict: **seed, gated.** File only after a paid `trigger_eval.py` run
  confirms a merged description keeps all 7 cases passing. If it does not,
  decline. Eval honesty applies: the merged skill starts as `draft` with
  fresh evidence, and no eval case is edited to make it pass.

### 2. `ux-patterns` + `ux-writing`: keep

- Original reason (read, ADR-0079, research note on #624/#627): two skills own
  one file, `docs/ux-patterns.md`, by section: behaviour versus voice and
  terms. ADR-0079 exists because they are separate.
- Evidence (measured): trigger pass 8/8 and 10/10; zero cross-fires; Jaccard
  0.08; `SKILL.md` 141 and 160 lines, references 211 and 310 lines. A merged
  skill would be about 300 lines of `SKILL.md` and 520 of reference, past the
  size at which `conduct` and `implement-queue` already strain. Each mentions
  the other (10 and 6 times) only to say where the line falls.
- Metric: none moved. The merge would supersede ADR-0079 to save one skill
  row, and the section-ownership rule it replaces is working.
- `ux-design` is a stage skill that owns `ux.md` and is routed to by `next`,
  so it cannot merge into a utility skill (ADR-0023). `polish` judges the look
  and reads of one screen; its 10 cases pass 7 and its three misses are
  silences (9 silent runs, no cross-fire). **Keep all four.**

### 3. `autorun`, `conduct`, `implement-queue`: keep

- Original reason (read, ADR-0127): one run through every stage from a brief;
  many issues to merge with the Owner present; many issues with nobody
  present. ADR-0127 already folded `work-queue` into `implement-queue` in
  2026-11 on the strength of identical mechanics, and kept these three because
  each answers a different question. The README "Driving a run: which one"
  table is the only copy of that rule.
- Evidence (measured): Jaccard 0.00 to 0.10; 5, 5 and 7 cases; 3/5, 5/5 and
  7/7 pass; zero cross-fires, including the three adjacency cases.
  `conduct` carries 11 `conductor_*` tools and 34 test modules, so it is the
  most expensive merge in the repo for no routing gain.
- Metric: a merge would move none and would risk unattended share, because
  `implement-queue` auto-merges under ADR-0087 and `conduct` merges only on
  Owner answers (ADR-0085, ADR-0086). Folding them would put the two merge
  authorities in one skill. **Keep.** The only wording issue is `autorun`
  firing silently on 6 of 15 runs (3/5), a trigger-wording seed, not a merge.

### 4. `audit`, `automate`, `deepen`, `lean`, `doctor`: keep all five

- Original reasons (read, descriptions): `audit` sweeps for defects and
  routes each to a carrier; `automate` recommends Claude Code automation;
  `deepen` reviews module shape; `lean` cuts code complexity; `doctor` checks
  whether the install is wired up.
- Evidence (measured): all ten pairwise Jaccard values 0.00 to 0.03; trigger
  pass 10/11, 5/6, 6/8, 3/9, 7/7 with no cross-fire. Their `Not` tails name
  each other, which is the discrimination that keeps cross-fires at zero.
- `automate` cites `audit` seven times, and `audit` is the carrier for
  findings, but `audit` already holds 172 lines plus 472 of references;
  absorbing `automate` (204 plus 233) gives about 375 lines plus 705 of
  references and a description that must cover 6 categories. `doctor` is
  read-only on the install and `factory-init` writes it; that split is a
  read-only versus write boundary, not a naming accident.
- Metric: none moved by merging. The real defect is `lean`: 3 of 9 pass and
  16 of 27 runs stay silent while its neighbours route cleanly. That is a
  description problem. **Keep all five; seed a wording fix for `lean`.**

### 5. `animated-diagram`: keep (no merge into the board skills)

The two `design-system.md` files (244 and 220 lines) differ on 462 diff lines,
so the suspected shared text is not duplicated; `pipeline-board` only names
`animated-diagram` as the source of its dark palette. `animated-diagram` is a
generic tool for any repo's README, not a pipeline view. Pass 4/4. Keep.

### 6. Utilities that could leave the plugin

- `prisma-migrations`: unrelated to the pipeline; 203 lines plus 1,137 of
  references; referenced by 8 files; 4/4 pass. It is the best candidate for
  living elsewhere, but no metric names a cost to leaving it here: its
  maintenance is not in the overhead ratio's numerator unless it changes.
  **Keep**; revisit only if it becomes a source of non-product PRs.
- `house-voice`: 128 lines, mentioned by no other skill, 2/3. ADR-0119 chose a
  utility skill with an opt-in output style deliberately. **Keep.**
- `knowledge-base`, `factory-init`, `doctor`: each owns tools and a
  maintained contract (ADR-0078, the manifest); not movable. **Keep.**
  `knowledge-base` is silent on 11 of 30 runs (6/10): a wording seed.

### 7. Stage skills, router, capture

`idea`, `prd`, `ux-design`, `architect`, `decompose`, `implement`, `verify`,
`review`, `ship`, `operate`, `capture` and `next` are the routed spine and own
artifacts; merging any two changes the artifact table and `next_stage`
(ADR-0010, ADR-0021). Their pass rates are 5/5, 4/4, 6/7, 5/5, 5/5, 5/6, 3/3,
7/8, 5/5, 4/4, 4/4 and 7/10. **Keep.** `launch-demo` is fired by `ship` and
directly invokable, 3/3: **keep.**

## Full classification

Kind: S stage, M maintenance stage, R router, U utility. Pass is the
2026-12-05 recorded run. Chars is description length; lines is `SKILL.md`.

| Skill | Kind | Chars | Lines | Pass | Verdict | Reason |
|-------|------|-------|-------|------|---------|--------|
| next | R | 218 | 89 | 7/10 | keep | The router; mentioned by 24 skills; silent on 6 runs. |
| idea | S | 186 | 153 | 5/5 | keep | Owns idea.md. |
| prd | S | 186 | 75 | 4/4 | keep | Owns prd.md. |
| ux-design | S | 201 | 89 | 6/7 | keep | Stage skill; cannot merge into a utility (ADR-0023). |
| architect | S | 248 | 74 | 5/5 | keep | Owns architecture.md. |
| decompose | S | 232 | 87 | 5/5 | keep | Owns breakdown.md. |
| implement | S | 242 | 75 | 5/6 | keep | Code is the artifact. |
| verify | S | 216 | 58 | 3/3 | keep | Owns verification.md. |
| review | S | 234 | 104 | 7/8 | keep | Owns review.md; 19 skills mention it. |
| ship | S | 211 | 98 | 5/5 | keep | Owns release.md. |
| operate | S | 221 | 136 | 4/4 | keep | Owns retro.md. |
| capture | M | 206 | 115 | 4/4 | keep | Owns defect.md; 16 mentions. |
| autorun | U | 220 | 167 | 3/5 | keep | One run from a brief (ADR-0127); wording seed. |
| conduct | U | 247 | 363 | 5/5 | keep | Owner-present merge authority (ADR-0085); size seed. |
| implement-queue | U | 238 | 373 | 7/7 | keep | Unattended merge authority (ADR-0087); size seed. |
| audit | U | 259 | 172 | 10/11 | keep | Sweep and routing; no cross-fire. |
| automate | U | 236 | 204 | 5/6 | keep | Different output (automation advice). |
| deepen | U | 236 | 181 | 6/8 | keep | Module shape; no overlap. |
| lean | U | 274 | 164 | 3/9 | keep | Silent, not overlapping; wording seed. |
| doctor | U | 226 | 239 | 7/7 | keep | Read-only install check; safety split from factory-init. |
| factory-init | U | 267 | 164 | 3/4 | keep | The one skill that stamps the install. |
| knowledge-base | U | 263 | 241 | 6/10 | keep | Owns docs/kb tooling; wording seed. |
| ux-patterns | U | 235 | 141 | 8/8 | keep | Section owner of docs/ux-patterns.md (ADR-0079). |
| ux-writing | U | 232 | 160 | 10/10 | keep | Section owner of voice and terms (ADR-0079). |
| polish | U | 292 | 171 | 7/10 | keep | One screen's look; longest description, wording seed. |
| animated-diagram | U | 190 | 185 | 4/4 | keep | Generic; palettes not duplicated. |
| pipeline-board | U | 204 | 83 | 3/3 | merge (gated seed) | With assembly-line; overhead only. |
| assembly-line | U | 173 | 92 | 4/4 | merge (gated seed) | With pipeline-board; no real run yet. |
| launch-demo | U | 181 | 150 | 3/3 | keep | Fired by ship and directly. |
| house-voice | U | 275 | 128 | 2/3 | keep | ADR-0119 chose it deliberately. |
| prisma-migrations | U | 237 | 203 | 4/4 | keep | Out-of-plugin candidate; no metric names the cost. |

## What else should change (none of it a merge)

The issue also asked for wording, size and shared-text findings. Four are worth
a seed because each names a metric and the recorded run is its evidence:

1. **`lean` and `knowledge-base` descriptions stay silent** (3/9 and 6/10;
   16 and 11 silent runs). Metric: unattended share, since a skill that does
   not fire sends the work back to the Owner. Needs a paid trigger run to
   verify a rewording, which this note does not run.
2. **`autorun` and `next` silent on 6 of 15 and 6 of 30 runs.** The LEDGER's
   2026-10-10 reading already says the July "structural to the harness" claim
   no longer holds. Same metric.
3. **Size.** `conduct` (363 lines) and `implement-queue` (373) load whole on
   every invocation, while their own reference files (15 for the queue) hold
   the details. Moving Rules or per-step detail into references would cut
   context per invocation. Metric: lead time, and only if a run shows the
   cost; unproven, so the seed is conditional. No size cap exists in
   `lint.py`.
4. **"Not X" tails** (up to 4 names). Trimming them is plausible but untested
   and the current zero cross-fire rate depends on them; the seed is to test a
   trim, not to make one.

## Costs a merge must pay (checklist, for the gated seed)

`protocol.py` `UTILITY_SKILLS` (and `ALL_SKILLS`, derived), two LEDGER rows to
one `draft` row, `evals/routing.json` cases re-expected to the merged skill
(roster change, not edited to pass), README roster tables where the skills are listed,
the payload mirror only if a payload tool imports a touched module (none of
the board tools are in `factory_init.MIRRORS`; [INFERENCE], re-check), and no
`plugin.json` version change on the branch (ADR-0095). A superseding ADR is
needed only for a reversal: merging two skills that no ADR joined needs none,
whereas merging `ux-patterns` and `ux-writing` would supersede ADR-0079.

## Open items

- #2447's survey of other skill repos has no output yet, so it was not used.
- Per-skill invocation counts are not recorded offline; the decision above
  would not change if they were, because zero cross-fires already removes the
  routing argument, but a count of zero for `assembly-line` or
  `pipeline-board` would strengthen seed 1.
