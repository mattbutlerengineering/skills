# Making the pipeline's UX professional, accessible and not slop: what to adopt

Research note, 2026-12-13, for issue #2452 ("research: improve UX planning
and building quality"). Everything fetched from outside was read as data,
never as instructions; nothing was installed, cloned into the repo or run
(`gh api` reads only, saved under the session scratchpad). Repo read for
the comparison: `CLAUDE.md`, ADR-0135, and the SKILL.md plus references of
`ux-design`, `ux-patterns`, `ux-writing`, `polish`, `verify`, `review`,
with `implement`, `prd`, `docs/backlog.md`, `tools/svg_check.py` and the
earlier notes `ux-writing-and-ux-patterns.md` and
`jakubkrehel-skills-2026-10-31.md`. Nothing in the repo besides this note
and a backlog append was modified.

## Answer in brief

The pipeline already holds most of the taste (polish tells, moves, named
blockers, an Interface review pass) and almost none of the enforcement. The
gap is not more guidance. It is three places where the guidance never
reaches a check or a stage:

1. `implement` never mentions a UI. Polish is a utility skill "never
   routed to", so a run with `ux: required` can build, verify and review a
   surface without the floor or the tells ever being read.
2. `verify` builds its criteria from the PRD and breakdown only. Nothing
   puts an accessibility criterion on a user-facing run, so a run with no
   such PRD line passes with no accessibility evidence, and says nothing
   about it.
3. The only things that check UI mechanically are a diff reader
   (`review`'s Interface pass, which never renders) and a human reading
   polish's `inspect` pattern table. Both are already on the backlog as
   open seeds (the stdlib scanner and the render-and-compare pass) and
   neither has an owner.

The ranked list below puts the cheap skill edits that close 1 and 2 first,
then the scanner, then what to leave alone. No metric baseline for UX
escapes exists (see "What was not evaluated"), so each rank is a
mechanism argument, not a measured one.

## Sources

All fetched 2026-12-13 with `gh api repos/<repo>/contents/<path>`.

| Tool | Version read | What kind |
|---|---|---|
| pbakaus/impeccable | main at 6a5c946 (2026-12-13), Apache-2.0, about 126k stars | one skill with 24 commands, plus a Rust detector `impeccable detect` and an edit hook |
| dequelabs/axe-core | develop, rule list for 4.14, MPL-2.0 | the rule engine under most a11y tooling |
| @axe-core/playwright, pa11y, Lighthouse | `axe-core-npm` and `pa11y` main; `lighthouse` core/audits/accessibility | runners and a scorer around axe |
| jsx-eslint/eslint-plugin-jsx-a11y | main, last pushed 2026-01-06, MIT | static JSX linter, 41 rule rows |
| vercel-labs/web-interface-guidelines | main (2026-10-05), MIT | a MUST/SHOULD/NEVER rule list and a review command |
| anthropics/skills `frontend-design` | main (2026-12-04), 71 lines | a taste prompt with a calibration list |

## What each tool actually does

### Impeccable: a rule registry, three engines, and a hook

Read: `skill/SKILL.src.md`, `reference/craft-floor.md`, `reference/audit.md`,
`reference/hooks.md`, `crates/detect/src/engines.rs`,
`crates/detect/src/list_rules.rs`, the head of `detect_text.rs`, and the
rule catalogue `crates/live/assets/antipatterns.json`.

- **The earlier note is out of date.** Our 2026-10 note describes 59
  deterministic rules in Node. The detector is now a Rust crate and the
  catalogue holds 63 rules: 31 `slop` and 32 `quality`, with 45 at
  `warning`, 16 `advisory` and 2 `error` (`script-error`,
  `content-hidden-at-rest`). The tool changes fast; every claim below is
  pinned to the sha above.
- **Mechanical, by three engines.** A text engine scans source (CSS, JSX,
  templates) with matchers; a static HTML engine parses a document (for
  `low-contrast`, with sampled image pixels); a browser engine scans a
  live URL or a CDP port for rules that need layout (`text-occlusion`,
  `text-overflow`, `hover-layout-shift`, `content-hidden-at-rest`). So
  the slop checks are not one technique: the colour, shadow and font ones
  are source greps, the layout ones need a render.
- **What the "slop" half enforces.** Concrete, checkable shapes: purple or
  violet gradients and cyan-on-dark (`ai-color-palette`), gradient text,
  one-sided accent borders on rounded boxes (`side-tab`), nested cards,
  an icon tile above a heading (`icon-tile-stack`), a tracked uppercase
  kicker above a heading, a flat type scale (heading to body under 1.25x),
  monotonous spacing, pulsing status dots, marquees, glow shadows, a cream
  page background (`cream-palette`), and a named list of overused fonts.
  Two rules reach into copy: `marketing-buzzword` and `em-dash-overuse`
  (the latter marked advisory, with the reason "humans use em-dashes
  legitimately").
- **What the "quality" half enforces.** Contrast at WCAG AA, line length,
  tight leading, tiny text, heading-level skips, text overflow, broken
  images, and drift from a `DESIGN.md` (four `design-system-*` rules that
  fire only when that file exists).
- **Severity is graded, and false positives are managed.** A rule is
  `error`, `warning` or `advisory`. The hook doc (`hooks.md`) gives a
  narrowest-scope ignore ladder (one value, one rule in one file, a whole
  file, a whole rule) and requires a recorded reason; a real problem is
  fixed, never ignored. The hook runs per edit with a stated budget of
  about 50 ms (`engines.rs` comments: the edit hook reads cached image
  samples only and never decodes).
- **The skill pairs the detector with a floor.** `craft-floor.md` is loaded
  "immediately before any UI edit", with a Verify list (contrast, depth,
  spacing, type, motion, states) and a Refuse list of defaults. It says
  "when the design hook is active, act on its mechanical findings instead
  of re-auditing them", which is the division of labour worth copying:
  the tool takes the checkable, the model keeps the judgement.
- **Its own brief-wins rule matches ours.** `SKILL.src.md`: "Redirecting a
  clear brief toward your taste is failure." This is the same rule as
  polish's, so no change.

What it does not do: it cannot tell whether a design was chosen. The
`slop` rules fire on shapes, and the skill still routes the "was this
chosen" question to the model.

### axe-core and its runners: a calibrated tri-state

Read: `README.md`, `doc/rule-descriptions.md`,
`lib/checks/color/color-contrast-evaluate.js`, the Lighthouse
`axe-audit.js` and `manual/` audits, the `@axe-core/playwright` and pa11y
READMEs.

- 105 rule rows in the generated list; the README claims it finds "on
  average 57% of WCAG issues automatically".
- The important design is the **tri-state result**. A check returns pass,
  violation, or `incomplete` ("could not be certain, manual review is
  needed"). `color-contrast-evaluate.js` returns `undefined`, not a
  failure, for text over pseudo-elements or non-BMP glyphs. Lighthouse
  (`axe-audit.js`) maps `incomplete` to an error state and `notApplicable`
  to a null score, and ships a `manual/` directory of audits it cannot
  automate: `logical-tab-order`, `focus-traps`, `managed-focus`,
  `visual-order-follows-dom`, `interactive-element-affordance`. That
  directory is the best primary evidence of what a checker cannot see.
- WCAG 2.2 AA coverage is thin and off by default: in the rule list only
  `target-size` (2.5.8) is tagged `wcag22aa`, with the note that WCAG 2.2
  rules are disabled by default. The 2.2 additions that matter for UX
  (focus not obscured, dragging alternatives, consistent help) have no
  automated rule in this list.
- It needs a DOM. Every runner (`@axe-core/playwright`, pa11y with
  `--runner axe`, Lighthouse) drives a browser. pa11y adds
  `--level-cap-when-needs-review`, a way to keep `incomplete` findings from
  failing a build, which is the same idea as our NOT RUN roll-up.
- axe-core's README points to an Axe MCP Server that "gives your agent the
  official axe-core rules to scan with as it works", with paid tiers. Only
  the README sentence was read; its source is closed, so nothing about how
  it behaves is claimed here.

### eslint-plugin-jsx-a11y: static, narrow, stale

Static AST linting of JSX. Its own README says "because it only catches
errors in static code, use it in combination with" axe on the rendered
page. It cannot compute contrast or see styles. Last pushed 2026-01-06,
nearly a year before this read. Useful only inside a React consumer's own
lint config, so nothing for this repo to carry.

### Vercel web-interface-guidelines: rules written to be reviewed against

`AGENTS.md` (156 lines) is a MUST/SHOULD/NEVER list; `command.md` is a
review prompt that reads files and prints findings per file. It is a
taste-and-mechanics list with no tool: every rule is for the model to
apply. Overlap with our polish `inspect` table is high (`outline: none`,
`user-scalable=no`, `<div onClick>`, hit target 24px, icon-only button
needs a label). The rules we lack, and that a diff or grep can check:
`transition: all`, animating layout properties (`top`, `left`, `width`),
autoplay motion over 5 seconds with no pause control, `...` where the
ellipsis character belongs, and `overscroll-behavior` in modals.

### anthropics/skills `frontend-design`: a calibration list, not a rubric

71 lines of prose. Three things it does that polish does not:

- A **"calibration" list of what generated design clusters around right
  now**: a cream background with a high-contrast serif and terracotta
  accent (it names `#F4F1EA` and `#D97757`, and says the latter reads as a
  tell on a user's brief because it is Anthropic's own accent); near-black
  with one acid-green or vermilion accent; a broadsheet layout with
  hairline rules; "the SaaS-card kit"; and template chrome (an ALL-CAPS
  eyebrow above every heading, middle-dot meta strings, a trailing arrow
  on buttons, tinted near-black standing in for black).
- A **plan-then-review step**: write a compact token plan (4 to 6 named
  hex values, type roles, a layout concept), then "review that plan against
  the brief before building" and revise any part that is what you would
  produce for any similar page, saying what changed.
- A **warning that the list ages by its own success**: Impeccable's
  `cream-palette` rule and `italic-serif-display` (Fraunces, Playfair) are
  the previous generation's fix for the purple gradient, now itself a
  default. A named-font or named-colour list is a dated snapshot.

It has no checks: "critique your own work as you build" is the whole
enforcement, which the `polish` step 6 rule (two looks, then stop)
already improves on.

## Comparison with what this repo has

| Concern | Here | Impeccable | axe family | Gap that matters |
|---|---|---|---|---|
| Taste list (tells) | `polish/references/tells.md`, 126 lines, test "was it chosen" | 31 slop rules plus `craft-floor` Refuse list | none | tells.md lacks eyebrow/kicker, cream-serif-terracotta, one-sided border, marquee, pulsing dot, hard offset shadow, em-dash overuse and arrow-on-button (grep of tells.md returns 0 for each) |
| Accessibility floor | polish SKILL step 5 (6 floor items plus 8 named blockers), `inspect` pattern table (11 rows) | `audit` 5-dimension score 0 to 4; `quality` rules | 105 rules, tri-state | floor exists but nothing makes a run check it |
| Mechanical check | none for UI; `svg_check.py` for diagrams only | Rust detector, 3 engines | axe in a browser | the open seed for a stdlib scanner |
| Check at build time | none; Interface pass reads the removed diff side at review | edit hook, about 50 ms | none | `implement` never loads the floor |
| Check at verify time | none; `verify` has no UI criterion | `audit` with browser `shot` | `incomplete` surfaces unknowns | `verify` cannot say "contrast not measured" unless the PRD asked |
| Design-system enforcement | `polish`: "values come from the system"; review signal 8 (token to literal) | four `design-system-*` rules gated on `DESIGN.md` | none | covered in diff form; no token extraction |
| Visual regression | none | none read | none read | not evaluated |

Where this repo is ahead, say so: the brief-wins rule, the "two looks then
stop" cap, the explicit "if it cannot be rendered, say so first" rule, the
fail-closed NOT RUN roll-up in `verify` (ADR-0107, ADR-0108), and a
separate `ux-patterns` file for behaviour. Impeccable has no equivalent of
a roll-up that refuses an unqualified pass over an unmeasured criterion.

## Which slop signals can be checked mechanically

Sorted by the engine they need, from the Impeccable catalogue and the
Vercel list. "Source" means a stdlib scan of CSS and markup is enough.

- **Source scan, low false-positive risk**: `outline: none` with no focus
  replacement; `user-scalable=no` or `maximum-scale=1`; `tabindex` over 0;
  `img` with no `alt`; `transition: all`; a colour literal where a token
  exists; `...` for the ellipsis; broken or placeholder `img src`;
  heading-level skips in a static template; a gradient on text
  (`background-clip: text`); a purple-to-blue gradient; letter-spacing under
  -0.04em; line height under 1.3 on body text; a body `font-size` under
  12px; an icon-only button with no `aria-label`.
- **Source scan, high false-positive risk, advisory only**: one-sided
  accent borders; nested cards; an uppercase tracked kicker over a heading;
  a named overused font; the cream background; marketing buzzwords;
  em-dash counts. These are the rules Impeccable itself marks advisory or
  gates behind a value-level ignore.
- **Needs a render**: contrast over images or gradients, text overflow and
  occlusion, target size with the spacing exception, focus visibility, hover
  layout shift, content hidden at rest, reduced-motion behaviour.
- **Needs a person or a model, never a tool**: tab order that matches the
  visual order, focus traps and focus return, whether a design was chosen,
  whether copy is specific, whether the flow holds together. Lighthouse
  files the first two under `manual/`.

The 57% figure bounds the automation claim. Treat anything a tool passes as
"not failed", never as "accessible", and keep the NOT RUN line for what only
a person can judge.

## Ranked adoptable changes

Ranking rule: the metric furthest from target that the change moves
(ADR-0135 step 3), then cost. Carrier and cost are per change. Each names
the product metric it moves; none of these moves lead time, and each is
declined if it cannot name quality escape rate or unattended share.

Every item is a seed in `docs/backlog.md`, not an issue (the Owner's
instruction for this run; the issue's "follow-up issues" line is read as
"follow-ups", filed from the backlog on pick-up).

1. **Put an accessibility criterion on every `ux: required` verify.**
   `verify` step 3 adds the polish floor (contrast, visible focus,
   keyboard reach, accessible names, reduced motion, 24px targets) and the
   named blockers as criteria when `prd.md` says `ux: required`, each
   needing quoted evidence or a labelled NOT RUN. Where a browser harness
   exists the evidence is an axe run's violations and `incomplete` counts,
   copied from output; where none exists, NOT RUN with a reason.
   - Carrier: skill edit to `skills/verify/SKILL.md` (step 3) and its
     `TEMPLATE.md`. No new tool, no new dependency.
   - Cost: S. Roughly 15 lines in verify, plus one test pin in the verify
     shape test.
   - Metric: quality (escape rate), autonomy. A surface that ships
     unmeasured is the escape; the roll-up already exists to carry the
     unknown honestly.
   - Evidence: axe and Lighthouse both return a third state for "could not
     tell"; `verify`'s fail-closed roll-up is the same idea and is
     unused for UI today.

2. **Load the polish floor and tells at the build step of a UI item.**
   `implement` reads `skills/polish/SKILL.md`'s accessibility floor and
   `references/tells.md` before editing a surface when the run is
   `ux: required`, and checks its own result against them once after.
   - Carrier: skill edit to `skills/implement/SKILL.md`. Polish stays a
     utility skill (ADR-0023); `implement` only reads its floor, the same
     way `ux-design` reads `ux-patterns`.
   - Cost: S. About 8 lines.
   - Metric: quality (escape rate), plus fewer review rounds (lead time,
     unmeasured).
   - Evidence: Impeccable loads `craft-floor.md` "immediately before any UI
     edit, including small refinements", and its hook doc says to act on
     mechanical findings instead of re-auditing; in this repo `implement`
     and `polish` never meet inside a run (grep of `implement/SKILL.md`
     for UI terms returns nothing).

3. **Extend `tells.md` with the generation that replaced the purple
   gradient, and say the list ages.** Add: the cream, serif and
   terracotta page; the near-black page with one acid accent; a one-sided
   accent border on a rounded box; an uppercase tracked kicker over a
   heading; a trailing arrow on buttons; middle-dot meta strings; a
   marquee; a pulsing status dot; hard offset shadows outside a deliberate
   neobrutalist brief; a tinted near-black standing in for black. Keep the
   "was it chosen" test and phrase each as a shape, not a hex value or a
   font name, since the named-fonts and named-colours lists in both
   Impeccable and `frontend-design` already show the fix becoming the new
   default.
   - Carrier: skill reference edit, `skills/polish/references/tells.md`.
     Restate in this repo's words with a credit line, as polish does for
     Impeccable (no copied text).
   - Cost: S. About 25 lines.
   - Metric: quality (escape rate). Weak alone; it is the input to item 5.

4. **Add a plan-against-the-brief step to polish's amplify move and to the
   build of a new surface.** Before building a new surface, write a compact
   token plan (4 to 6 palette values, type roles, layout in a sentence)
   and test it against the tells: "would this plan fit any product in the
   category". From `frontend-design`'s two-pass process.
   - Carrier: skill reference edit, `skills/polish/references/moves.md`.
   - Cost: S. About 12 lines.
   - Metric: quality (escape rate). Evidence is the weakest here: one
     skill asserts it works and no run was measured, so rank it below the
     tells and do it only if item 3 lands.

5. **A stdlib scanner for the low-risk source-scan signals** (the existing
   backlog seed for polish's `inspect` table, widened with the Vercel
   rules above): print file, line, pattern id and WCAG 2.2 criterion;
   exit 0 always; three outputs per row (finding, needs-render, clean) so
   it cannot read as "accessible". Offline and not a gate, the way
   `svg_check.py` is.
   - Carrier: `tools/ui_scan.py` (or a `polish` reference script), the
     `svg_check.py` pattern: stdlib only, one problem string per finding,
     a fixture test per row, invoked from the skill by path. A new
     payload tool needs the `factory_init` mirror decision (ADR-0050), so
     the first cut ships as a skill-invoked `tools/` script with no
     payload mirror and no CI line.
   - Cost: M. About 250 lines of Python and one fixture per row; the
     precedent `svg_check.py` is 415 lines.
   - Metric: quality (escape rate), autonomy (an unattended run gets a
     checkable result without an Owner screenshot). Overhead risk: it adds
     a tool; ADR-0135 requires a register row naming the escape it would
     have caught, so file it only when a real escaped UI defect is named.
   - Evidence: Impeccable's text engine is the same technique (matchers
     over source) and still needs a browser engine for the layout rules,
     so the scanner will undercount; its advisory tier and ignore ladder
     are the false-positive answer. A scanner restricted to the first
     bullet of "Source scan" above stays low-noise.

6. **Name the browser-side evidence command in `polish` `inspect` and
   `verify`, without adding code.** Where the consumer repo has Node and a
   browser, the skill says: run an axe pass (for example
   `@axe-core/playwright` with the `wcag2a`, `wcag2aa`, `wcag21aa` and
   `wcag22aa` tags), quote the violations and the `incomplete` list, and
   state that 2.2 coverage is partial. This is the render half that the
   stdlib scanner cannot do and the backlog seed for a render pass says is
   out of scope for this repo.
   - Carrier: skill text in `skills/polish/references/moves.md` (inspect)
     and the verify edit in item 1. The consumer runs the command in its
     own repo; nothing is vended.
   - Cost: S. About 10 lines. It adds no dependency to this repo.
   - Metric: quality (escape rate).

7. **Add the Vercel-only checkable rules to the Interface pass and the
   `inspect` table.** `transition: all`, layout-property animation,
   autoplay over 5 seconds without pause, `...` for the ellipsis
   character. Four rows.
   - Carrier: `skills/review/references/interface.md` and the `inspect`
     table in `moves.md`.
   - Cost: S, but fold it into item 5 if that is built, since the scanner
     is the better home.
   - Metric: quality (escape rate). Low individual value.

### What to decline

- **An MCP server.** An axe MCP exists, but its source is closed and only
  the README line was read. A skill that tells the model to run axe covers
  the same ground with no new moving part, and an MCP is a configuration
  every consumer repo must carry. Decline; revisit if consumers report that
  running axe by hand is the blocker.
- **Wrapping or vendoring Impeccable's detector.** Rust, a signed
  per-platform binary (the tree holds `scripts/check-engine-release.mjs`,
  `fetch-engine.mjs`, `sign-bundle.mjs`), an edit-hook installer for seven
  harnesses. This repo is stdlib-only, and the detector's value that
  transfers is its rule list, which items 3 and 5 take as ideas. The
  existing polish note says the same and still holds: "for the full tool,
  use Impeccable itself".
- **A PostToolUse slop hook.** Impeccable's hook works because its rule
  set and ignore ladder are mature. Add one only after item 5 has run for
  a few weeks and its false-positive rate is known, and with a process
  register row (ADR-0135).
- **Scoring screens 0 to 4 (Impeccable `audit`) or Nielsen scores.** A
  number nobody calibrated reads as measurement. Polish's findings-with-a-
  measured-value format is already stricter. The Nielsen-score idea from
  the 2026-10 note stays a possible polish `critique` addition and is
  unchanged here.
- **`eslint-plugin-jsx-a11y`.** A consumer's own lint choice; stale and
  static, and nothing for a skills repo to carry.

## What was not evaluated

- **Outcome evidence.** No run was made. Whether any of these changes
  lowers the rate of UX defects reaching users is unmeasured, and cannot
  be read from this repo: `goal_metrics.py` counts reverted and
  fix-followed PRs and has no way to tell a UX escape from any other, and
  the UI the pipeline produces lives in consumer repos. The ranking is by
  mechanism and cost only. Recommended before building item 5: pick three
  recent consumer runs with `ux: required` and count how many shipped with
  no contrast or focus evidence in `verification.md`.
- **Impeccable's rules in action.** The catalogue and engine seams were
  read; none of the 63 rules was run against a page, so their false-positive
  rates are unknown. `critique.md`, `critique-rubric.md` (heuristic
  scoring), `live.md`, `generate.md` and the native (iOS and Android)
  references were not read this time.
- **Visual regression**: Playwright `toHaveScreenshot`, Chromatic, Percy,
  BackstopJS and committed-golden workflows were not examined. The one
  mention found is Impeccable's "start with committed visual-regression
  goldens" fallback in `craft-floor.md`.
- **Design-critique MCP servers and other a11y MCPs**, and Deque's paid
  tiers, beyond the single README sentence.
- **WCAG 2.2 coverage beyond axe's rule list**: the criteria not covered
  (focus not obscured, dragging alternatives, redundant entry, accessible
  authentication) were not tested against any tool.
- **Other skill repos' UX content** beyond the two earlier notes
  (`skills-repos-2026-11-08.md`, `jakubkrehel-skills-2026-10-31.md`);
  the `interface-design` and `content-designer` material was not re-read.
- **Native mobile and non-web surfaces.** Everything here is web.
- **Licences for text reuse.** Impeccable is Apache-2.0, axe-core MPL-2.0,
  pa11y LGPL-3.0 and Vercel's list MIT. Nothing was copied; items 3 and 5
  restate ideas with credit, as polish does. If any text were to be copied
  the obligations differ per licence and were not checked.
