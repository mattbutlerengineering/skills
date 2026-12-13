# What belongs in an issue: evidence and a recommended format

Research note for issue #2449, 2026-12-12. Research only: no template, skill,
lint or manifest change. Evidence tags: "read" means I opened the issue or
file; [INFERENCE] means derived from those reads, not measured; the sample is
observational, so nothing here shows cause.

## 0. Answer in one paragraph

Keep issues as **plain markdown in a fixed section order**, not YAML issue
forms and not frontmatter. Five fields earn a place in every issue: the
problem with its evidence, the files or ADRs to read, one runnable
**Verify** line with the expected result, a **Done when** list of observable
outcomes, and **Depends on** when it applies. A sixth, a named **oracle**
for what counts as correct, is required whenever the fix has a class of
inputs. Defects add a failing-first test; chores and features add scope and
non-goals. Size, edge-case lists and a metric line are cut or left optional.
The smallest carrier is a short reference doc that the issue-writing skills
(`capture`, `audit`, the routines) point at; a lint comes only after that has
run for a while and misses are counted.

## 1. Evidence from our own issues

Sample: the 196 most recent closed issues (cost-report bot issues removed),
read by field presence with a regex pass, plus a close read of about 25.
Outcomes: 192 completed, 4 not planned. By type: 111 defect, 67 chore,
7 improvement, 6 feature, 3 docs.

### What the issues actually carry

| Field | Issues with it | Share |
|---|---|---|
| A path under `tools/`, `skills/`, `tests/` or `docs/` | 80 | 41% |
| A runnable check or the word "verify" | 74 | 38% |
| Measured or reproduced evidence | 72 | 37% |
| An acceptance or "done when" block | 26 | 13% |
| A named metric (lead time, escape, ...) | 17 | 9% |
| `Depends on` or `Blocked by` | 11 | 6% |
| A size band | 5 | 3% |
| Edge cases or non-goals | 1 | 1% |
| Body under 200 characters | 21 | 11% |

Only 9 of 196 carry any comment at all. Most issues were written by a
routine or by an agent that had just found the defect, which is why the
evidence and file fields are common: the finder had them in hand.

### Issues that merged cleanly

Pattern, read in 2423, 2397, 2376, 2425, 2327: a one-paragraph defect with
the **measured evidence inline** (counts, a table, the commit measured on),
the **file and function named**, and either a stated fix or the proposed
change with the measurement that justifies it. 2423 names the module, the
leak count per source and the regression test to add. 2397 gives the
before/after wall times for `-j 4/5/6`. Each closed with one PR and no comment.
[INFERENCE] The shared trait is that the implementer needed nothing the issue
did not already hold.

### Issues that needed rework or went around again

1. **The comment-hiding chain in `tools/gates.py`**: 2381, 2383, 2385, 2387,
   2406, 2416, 2450. Each issue reports regressions that the previous fix
   introduced. The early bodies (2381, 2383, 2385) describe the defect and say
   nothing about how to tell correct from incorrect. The later ones (2406,
   2416) add an acceptance block whose first line is "each case is checked
   against how GitHub renders the file". That oracle, and an enumerated list
   of input shapes, arrived only after four rounds. Missing information:
   **the oracle** and **the class enumerated** (the lesson already recorded
   as class-fix-enumerate-the-class-mechanically). Also missing in 2406:
   2416's `Depends on` came in late and was a single line.
2. **2440, "icm usage"** (102 characters, a link and one word). No goal,
   scope, or done condition; it was labelled `ready-for-agent` and became a
   research note (#2441) on the implementer's reading of the intent. Missing:
   **problem, scope, Done when**. This is the one clear thin-issue case in
   the sample.
3. **2407 and 2408**, closed with the batch criterion unmet. The acceptance
   criterion required "a worker batch that confirms feature X", a
   precondition outside the issue's control. Nobody ran a batch, so the
   issue could only close with the criterion unmet, and its closing comment
   says so. Missing: **a stop condition** ("if no batch runs by DATE, close
   with the evidence that exists") and who owns the precondition.
4. **2402 and 2405** open with the same measured paragraph and then split
   into "measure and cut bytes" and "evaluate sparsePaths". 2405 closed
   with evidence and handed the adoption decision to 2408. Missing:
   **scope and non-goals**, which would have said that 2405 stops at
   evidence.
5. **2329**, three comments. The acceptance run was dated 2026-12-09 and its
   runbook lived in a comment, not the body. The measured number (182) did
   not beat the baseline (169), and a new issue (#2454) followed. The
   runbook and the pass line (below 169) belonged in the body; the dated
   run also needed an owner and a place to record the result.
6. **2058 and 2100**: the same defect filed twice, folded by a comment.
   Missing: a duplicate search before filing (`gh issue list --search`),
   which costs one call.

### Which missing information mattered, ranked

| Missing item | Cases | What it cost |
|---|---|---|
| Oracle for "correct" plus enumerated input class | 1 | Four regression rounds, one escape per round |
| Done condition or runnable Verify | 2, 3, 5 | Guessed scope, criterion closed unmet, new issue |
| Scope and non-goals | 2, 4 | Split work, a decision deferred to another issue |
| Files and ADRs to read | none strongly | Present in 41%, and where absent the finder was a routine that cited a journal |
| Dependency | 1 | One late `Depends on` |
| Size, metric, edge-case list | none | Not a factor in any case read |

[INFERENCE] The sample cannot separate "the issue lacked X" from "the work
was hard"; the gates chain is a hard problem. It supports the ranking only
as far as the same missing item recurs across unrelated issues.

## 2. How the tools read an issue today

Read in `skills/implement-queue/SKILL.md` Phase 1 and `skills/conduct/SKILL.md`:

- **implement-queue** parses the `ready` label, `Depends on: #N` (dropped
  while `#N` is open), `hold_labels`, and `wo:*` labels. Its file-collision
  rule takes "the repo paths its title and body name"; an issue naming none
  is reported `files unknown` and collides with nothing. So **a named path
  is already load-bearing**: it is what keeps two workers off one file.
- **conduct** plans an issue as a `feature` or a `fix` from its labels,
  sizes it with `conductor.default_size` when no size is given, and defers
  an issue whose labels map to two types. Neither tool reads the body for
  acceptance criteria.
- **Work orders** carry criteria in `breakdown.md` rows (`Accept:` and a
  `Blocked by:` sub-bullet, read in `tools/knowledge_plane.py`), mirrored
  one way to `wo:*` issues. A WO issue needs no extra format; this note is
  about plain issues.
- **The PR body contract** (`docs/kb/pr-body-contract.md`) requires a WO id
  or a "No work order:" line plus `Closes #N`. An issue whose Done when is
  in the body gives the PR author the line to quote.

Nothing in the repo ships an issue template: `.github/ISSUE_TEMPLATE` is
absent, and `factory/templates/.github/` holds CODEOWNERS, `labels.json` and
workflows only.

## 3. Answers to the questions

### Best format

| Option | Reader (Owner) | Machine check | Fit with the tools | Verdict |
|---|---|---|---|---|
| Free prose | Good | None | Works today | The current state; fine for finders, fails for thin issues |
| Fixed markdown sections | Good | A lint can test headings | Created by `gh issue create --body-file`, the path every skill uses | **Recommended** |
| GitHub issue forms (YAML) | Good in the web UI | Required fields, web only | The web UI renders forms; an agent calling `gh issue create` bypasses them [INFERENCE] | Not recommended |
| Frontmatter in the body | Poor, shown as a table by GitHub | Parseable | No tool reads it; labels and `Depends on:` already carry the machine data | Not recommended |

Fixed markdown wins because every issue in this repo is created by an agent
or the Owner's CLI, and the two fields tools already parse (`Depends on:`,
labels) are plain lines.

### Fields that earn a place

Ranked by the ADR-0135 metric each moves.

1. **Verify**: one command and the expected output (lead time, escape).
   Evidence: cases 1, 2, 5.
2. **Done when**: observable outcomes, as a short checklist (unattended
   share: an agent can claim without asking). Evidence: cases 2, 3, 5.
3. **Oracle**: what decides "correct" when there is a class of inputs
   (escape). Evidence: case 1. Required for defects and any fix to a parser,
   renderer or matcher.
4. **Problem and evidence**: what is wrong, measured, on which commit (lead
   time). Present in 37% already; keep it first.
5. **Read first**: the files and ADRs (lead time, and the collision rule
   above). Name paths literally.
6. **Scope and non-goals**: two lines (lead time; cases 2, 4). Chores and
   features only.
7. **Depends on: #N**: only when true; tools already parse it.
8. **Stop condition**: for any issue whose Done when relies on an event
   outside the issue (case 3, case 5): a date and what to do if it does not
   happen.

### Fields cut

- **Metric moved**: the label `goal:*` already records it (ADR-0135 and
  the goal labels); a body line duplicates it and adds writing time.
- **Size band**: 3% use it, conduct defaults it, no case read turned on it.
  Estimate it at claim time, not at filing.
- **Edge-case list**: 1% use it. Replace by the oracle plus enumeration
  command (below); a hand list goes stale and constrains the fix.
- **Priority or severity prose**: labels carry it.

### Acceptance style

Use **observable outcomes**, each paired with the command that shows it.
A Given/When/Then block is worth its length only for user-facing behaviour
that `verify` checks by hand; for tool defects it restates the test. A
checklist of implementation steps ("add a helper, call it from X") invites
vacuous tests, because the test then proves the step happened, not the
outcome. Phrase the line so it fails on main today: "the test suite leaves
no entry in `$TMPDIR`" is checkable and fails before; "clean up temp files"
is not.

### Verification that fails before and passes after

State the reproduction as input, command, observed and expected, run on a
named commit. 2423 does this (empty `TMPDIR`, observed 77 entries, expected
0). For a defect, the **first Done-when line is the failing test**, named by
module. Do not write the assertion; write the observable it must pin.

### Edge cases

List none by hand unless the reporter reproduced it, then give it as a
reproduced case with its input, as 2416 does. Otherwise write the
**enumeration command** (a grep or AST sweep over every call site, per the
class-fix lesson) and the **oracle**, and leave the cases to the
implementer. Rule: list reproduced cases, enumerate the class mechanically,
never invent cases.

### Defect, feature, chore

| Type | Shape |
|---|---|
| defect | Problem and evidence, Read first, Verify (reproduction), Oracle, Done when (failing test first) |
| chore | Problem and evidence, Read first, Scope and non-goals, Verify, Done when; add Stop condition for a dated or measured chore |
| feature | As chore, plus who needs it and the outcome they see; larger ones become a pipeline run via `idea`, not an issue |
| research | Question list, sources already read, Output location, Done when; no Verify command |
| work order | Unchanged: `breakdown.md` rows are the source |

### Where over-specification starts

The line: **state outcomes, the oracle and the files, never the
implementation.** Stale-prone content is a line number, a branch name, a
fix described step by step, or counts that were true on one commit. 2406's
"line numbers refer to the #2388 branch, so start after it merges" shows
the cost: the numbers were only valid until merge. Date measurements and
name the commit; a reader then knows how old they are. If a fix is proposed,
mark it `Suggested fix` so the implementer may choose another.

## 4. The proposed format

One section order, headings fixed, empty sections omitted.

```
## Problem
<what is wrong, measured, on which commit; one paragraph>

## Read first
<paths and ADRs, one per line; this is what the collision rule reads>

## Verify
<command>  ->  <expected output or exit code>

## Done when
- [ ] <observable outcome, true on the PR branch, false on main today>

## Scope and non-goals      (chore, feature)
## Oracle                   (defect, or any fix with a class of inputs)
## Stop condition           (when Done when depends on an outside event)
Depends on: #N              (only when true; parsed by implement-queue)
```

Worked examples, one per type. Ids are placeholders; none names a real
work order.

Defect:

```
## Problem
`factory_init.py update` raises UnicodeDecodeError on a Makefile that is
not UTF-8 (measured on main at the commit of filing: traceback, exit 1).
`missing_make_targets` reads the file with a bare `read_text`.

## Read first
tools/factory_init.py, tests/test_factory_init.py

## Verify
python3 -m unittest tests.test_factory_init  ->  OK

## Oracle
The problem-string contract: a problem line, exit nonzero, no traceback.

## Done when
- [ ] A test that writes a Latin-1 Makefile fails on main and passes here
- [ ] Every other bare `read_text` on a target-repo file in the module is
      listed in the PR (the AST sweep), fixed or recorded as safe
```

Chore:

```
## Problem
`docs/kb/<page>.md` is past its max-age; its two declared commands were
last run on a commit that no longer matches main.

## Read first
docs/kb/<page>.md, skills/knowledge-base/SKILL.md

## Scope and non-goals
Re-run the declared commands and move `verified:`. Do not reword the page.

## Verify
python3 tools/kb.py lint  ->  no stale line for this page

## Done when
- [ ] `verified:` is the current main sha and `checked:` is today
```

Feature:

```
## Problem
The weekly report cannot say which process-register rows are past the
60-day sunset, so reviews rely on someone remembering.

## Read first
docs/process-register.md, tools/goal_metrics.py, ADR-0135

## Scope and non-goals
Flag rows past 60 days in the report. Not: auto-removing a row.

## Verify
python3 tools/goal_metrics.py  ->  a "past sunset" line per overdue row

## Done when
- [ ] A fixture register with one overdue row yields exactly one flag
- [ ] A register with none yields none
```

Research (a fourth shape the sample shows, 2401 and this one): Question
list, sources already read, Output path, Done when with the carrier named.

## 5. Carrier decision

Options, smallest first:

1. **A reference doc** for issue authors, linked from `capture`, `audit`
   and the routine protocols, holding the section order and the three
   examples above. No factory change, no manifest, no payload edit. Moves
   lead time and unattended share; costs one doc and a few link lines.
2. **A `.github/ISSUE_TEMPLATE/*.md` set** under `factory/templates/`, so
   the Owner's web flow starts from the sections. Adds a checksum-pinned
   template (`update-manifest`) and reaches only the web UI [INFERENCE].
   Defer until the doc has been used and the Owner files issues by hand
   often enough to matter.
3. **A lint on `gh issue create`**, a PreToolUse hook on the model of
   `pr_body_preflight.py`, checking two things only: a `Verify` or
   `Done when` heading present, and a `type:*` label named. Highest
   enforcement and highest cost (a hook, a rule owner, false rejections of
   routine issues such as research notes). Add only if, after option 1 has
   run, the count of issues lacking Done when stays above the 13% today.

Recommendation: **option 1 now**, option 3 narrowed to the two checks as the
measured follow-up, option 2 last or never.

Metric to judge it by, from ADR-0135: the share of closed issues with a
Done when and a Verify, and the number of "Review follow-ups" or
"Regressions from" issues per week (the sample holds 6 in 196). Re-count
after one month; if the follow-up count does not move, drop the carrier.

## 6. Limits

- I did not survey other repos' issue formats. #2444, #2445 and #2447 own
  that survey; reuse their repo lists when they land. The only prior list
  here, `docs/research/skills-repos-2026-11-08.md`, covers skill repos, not
  issue formats.
- The regex pass counts field presence, not quality, and 21 of the 196
  bodies are thin routine posts that were never meant to be implemented.
- No claim here is causal. The recommended fields are the ones whose absence
  recurs in the rework cases above and whose presence recurs in the clean
  ones.
