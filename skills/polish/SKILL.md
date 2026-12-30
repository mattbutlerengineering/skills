---
name: polish
description: Use when a UI or page should look and read better — "looks generic", "critique this screen", "review the page, not the code", "too busy", "spacing is off", accessibility (contrast, focus order, labels), phone layout, loading/empty/error states. Not ux-design, ux-writing or review.
metadata:
  author: Matt Butler
---

# Polish

Take a user-facing interface from working to considered.

Left alone, a model designs the average of everything it has seen: a
competent, familiar interface that belongs to no product in particular,
and that people now recognise on sight. Nothing in it is wrong. Nothing
in it was chosen. This skill replaces defaults with decisions — and
checks them by looking at the result, not by reasoning about the code.

This is not a stage in the lifecycle pipeline and it owns no run
artifact. The pipeline's UX Design stage settles flows and screens and
deliberately stops short of visual decisions; this skill starts where
that one stops, and it works just as well in a repo that has never heard
of the pipeline.

## Process

### 1. Find out what is already decided

Four things outrank this skill's taste. Read them before forming an
opinion.

- **Who the surface is for.** The people using it, what they came to do,
  and the situation they are in when they do it. Inside a run that is
  `prd.md` and `ux.md`. Outside one it is the README, the product's own
  copy, and the user. Ask only for what you cannot find, one question at
  a time; if you must go on without an answer, state the assumption in
  the report's first lines.
- **The design system that exists.** Tokens, theme, component library,
  the screens beside this one. Read the code and look at the neighbours.
  A project with no design document is not a blank canvas: its existing
  screens are the system, written down or not.
- **The project's UX patterns.** If `docs/ux-patterns.md` exists, read
  it: its behaviour rules and its Voice & terms are decisions already
  made, and a move that breaks one is a finding, not a refinement. This
  skill reads that file and never writes it — behaviour rules belong to
  `ux-patterns`, wording to `ux-writing`.
- **The direction the user gave.** A stated aesthetic, era, palette, or
  typeface is honoured even where
  [`references/tells.md`](references/tells.md) would warn against it.
  Steering a clear brief toward your own taste is a failure, not a
  refinement.

### 2. Name the surface's job

One product has surfaces with different jobs, and what counts as good
differs between them. Decide which this is from the surface, not from
the product:

| Job | Typical surfaces | What good looks like |
|---|---|---|
| **Convince** | Landing page, pricing, campaign | One message, one action. Expression is the point, and sameness is the risk |
| **Work** | App screens, dashboards, forms, settings, admin | Scanning, density, consistency, predictability. Character lives in the precise details |
| **Read** | Docs, articles, help, changelogs | A comfortable measure, clear hierarchy, steady rhythm. The interface recedes |

A tool's landing page is still **convince**. A fashion brand's help
centre is still **read**.

### 3. Choose the move

One move per pass. [`references/moves.md`](references/moves.md) has each
in full: when it applies, what to do, and when it is done.

| Move | What it is for |
|---|---|
| **critique** | Judge before touching: hierarchy, clarity, load. Findings, no edits |
| **inspect** | Measured technical quality: accessibility, small screens, theming, rendering cost. Findings, no edits |
| **refine** | The final pass: alignment, spacing, consistency with the system |
| **pare** | Too much on the screen: remove until removing more would cost the user something |
| **amplify** | Timid and bland: commit to one strong idea |
| **calm** | Shouting: one emphasis, not six |
| **states** | Empty, loading, error, long, and partial states, designed rather than left to chance |
| **copy** | The words in the interface: labels, buttons, errors, empty states |
| **motion** | Motion that explains a change, and none that only decorates |

When the ask names no move, run **critique** first and propose the one
or two moves it supports. Do not run them all: nine passes over one
screen is how a design loses the thing that was good about it.

### 4. Read the tells — before and after

[`references/tells.md`](references/tells.md) lists the defaults that
mark an interface as nobody's: the font that is on everything, the
purple gradient, the card inside the card. Check the surface against it
before editing, and check your own work against it afterwards.

It is not a ban-list to match patterns against. The test for every entry
is the same: *was this chosen for this product, and can you say why?* A
default the brief asks for, or one the existing system uses on purpose,
is not a tell.

### 5. Change it inside the system

- **Refining keeps the identity.** Tokens, components, behaviour, and
  factual copy outside the scope of the ask stay as they are. Replace
  the look only when a redesign was asked for.
- **Values come from the system.** A colour, size, or radius the system
  lacks is added to the system, not typed inline where it will drift.
- **Invent no facts.** No made-up testimonials, customer logos, metrics,
  or claims. Placeholder content is marked as placeholder, where the
  user will see the mark.
- **The accessibility floor is not a style choice.** Text contrast,
  visible focus, keyboard reachability, labelled controls, a
  reduced-motion path, and targets big enough to hit survive every move
  — including the ones that make things bolder or quieter.
- **Named blockers are high severity on sight.** The six floor items
  above and the eight below outrank every other finding, whatever the
  surface's job. The list sets severity and adds no rule or step; it
  is what makes "ranked by who is locked out" checkable:
  - Loss of content or function at 320px wide or at 200% zoom.
  - Meaning carried by colour alone.
  - A destructive action with no confirm or undo.
  - Truncation with no way back to the full text.
  - Content hidden past a scroll edge with no cue that more is there.
  - An error that names no recovery.
  - A semantic colour used against its meaning, such as red for success.
  - A state change carried by motion alone.

### 6. Look at it — twice, then stop

Reasoning about a stylesheet is how a screen ends up correct on paper
and wrong on the glass.

- **Render it and look.** At a narrow width and a wide one. First run
  the static pattern scan:
  `python3 <this skill's directory>/../idea-to-prod-runtime/tools/ui_audit.py --mode polish [repo root] [paths...]`
  (checks deterministic WCAG 2.2 code patterns from `references/moves.md`
  before visual review; "nothing was checked" means that it reads no file
  of this kind, such as a native screen). Then render the surface in each
  theme the product ships. With real-length content: the long name, the
  empty list, the error. With the keyboard alone.
- **Measure what you claim.** A contrast ratio is computed, not
  eyeballed. A size is read from the rendered element, not from the
  stylesheet you meant to apply.
- **Two looks.** Make the whole change, then look. Fix what that look
  shows as one batch, look a second time to confirm, and stop. A third
  look is the user's decision: an agent inspecting its own work in a
  loop buys less with every pass.
- **If it cannot be rendered, say so first.** No browser, an app that
  will not start, a native target with no simulator: the report's first
  line says the surface was not seen, and everything after it is a
  reading of the code. A critique of an interface nobody looked at,
  presented as one that was, is worse than no critique.

### 7. Report, and hand off what is not yours

Say what changed and why, in terms of the person using the surface; what
was deliberately left alone; and what could not be verified.

- **A flow problem** — a missing step, the wrong screen, a journey that
  does not hold together — is not polish. Inside a run it routes back to
  `ux-design`; this skill does not redraw a flow on its own authority.
- **A defect in the code behind the interface** goes to `review`.
- **Polish the breakdown does not cover** is logged under the
  breakdown's Notes, or raised with the user, rather than slipped into
  an unrelated item.
- **With no run open,** work worth doing later is a seed for the
  backlog, or a maintenance run via `capture`. This skill never writes
  the backlog itself.

## Optional companion tools

`polish` works fully on a bare install — nothing below is required. When
already installed, these optional tools turn visual and web-quality checks
into measured evidence:

- **Playwright MCP** ([`microsoft/playwright-mcp`](https://github.com/microsoft/playwright-mcp)):
  renders the surface at 320px/wide viewports, 200% zoom, and
  keyboard-only navigation using accessibility snapshots and computed
  styles instead of eyeballing stylesheets.
- **`web-quality-skills`** ([`addyosmani/web-quality-skills`](https://github.com/addyosmani/web-quality-skills)):
  on web/UI repos, pairs for Core Web Vitals, performance, SEO, and
  extended accessibility audits beyond the baseline floor.
- **`modern-web-guidance`** ([`GoogleChrome/modern-web-guidance`](https://github.com/GoogleChrome/modern-web-guidance)):
  Apache-2.0 (`MEASURED`) offline `guides/` Markdown reference for modern
  frontend web and Chrome extension UIs (read local Markdown offline or
  opt out of the npm CLI's default telemetry).
- **`hallmark`** ([`Nutlope/hallmark`](https://github.com/Nutlope/hallmark)):
  MIT (`MEASURED`) for greenfield marketing/editorial web pages or full
  redesigns needing `--before`/`--kept` preservation.
- **`ui-ux-pro-max`** ([`nextlevelbuilder/ui-ux-pro-max-skill`](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill)):
  MIT (`MEASURED`) cross-platform design-system guidance for native
  mobile (`SwiftUI`, `React Native`, `Flutter`, `Jetpack Compose`) and
  desktop (`WPF`, `WinUI`, `Avalonia`) surfaces.
- **`emilkowalski/skills`** ([`emilkowalski/skills`](https://github.com/emilkowalski/skills), MIT, `REVIEW`):
  Tier-2 collection of 23 pure-Markdown motion, gesture, and Apple/React
  Native animation-audit skills (Safety Gate PASS; install selectively).

**Fallback:** run `tools/ui_audit.py --mode polish` and state on the
report's first line that the surface was not rendered.

## Rules

- The brief wins, then the existing system, then this skill's taste. In
  that order.
- One move per pass, and name it. "Make it better" gets a critique
  first.
- Critique and inspect are read-only. They produce findings; they do not
  edit.
- Never invent a fact to fill a layout.
- The accessibility floor survives every move.
- Look at the rendered result. If you could not, say so before anything
  else.
- Two looks, then stop.
- A tell is a default nobody chose, not a pattern that is forbidden.

## Installed by the skills CLI

This copy came from this repo's `npx` branch. The plugin root these
steps name is the sibling folder `../idea-to-prod-runtime/`, which holds the
pipeline protocol, `CONTEXT.md`, and every tool under `tools/`. Where a
step runs a tool from the plugin root, run
`python3 <this skill's directory>/../idea-to-prod-runtime/tools/<tool>.py`. Two
plugin features are absent: the `/idea-to-prod:<skill>` names (use
`/<skill>`) and the house-voice output style.
