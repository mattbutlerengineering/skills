# Description tuning and routing hygiene

The YAML `description:` field is always in context before a skill body
loads. Its job is **routing**, not documentation.

## Trigger-only vs workflow summaries

Lead with **when** the agent should load the skill (user phrasings,
situations, artifact states) and end with **when it should not**
(`Not <neighbor> (<its job>)`). Avoid narrating internal steps: a
step-by-step summary can nudge the model to follow the shorter summary
instead of loading and obeying the full body.

Before rewriting an existing, eval-tuned description just to remove a
summary clause, test the edit against routing evals (see
`docs/research/workflow-summary-descriptions.md`). An untested rewrite can
trade a hypothesized body-following issue for a real routing regression.

## Budgets and strict YAML safety

| Check | Limit | Why |
| --- | --- | --- |
| Listing budget | `<= 300` chars | Keeps all skill descriptions inside harness listing caps |
| `omp` byte limit | `<= 1,024` UTF-8 bytes | Multi-byte punctuation can pass char checks and still drop on `omp` |
| YAML form | One bare scalar line | Avoid `: ` inside the text, leading quotes/brackets, or block scalars (`\|`, `>`) so strict and simple parsers agree |
| `SKILL.md` size | `< 20,000` bytes | Prevents late sections (like Rules) from clipping after context compaction |

## Disambiguating with `Not X`

Name the closest neighboring skills and distinguish them in 2–4 words
each:

- Good: `Not automate (which automation to add), ux-writing (UI copy) or lean (code).`
- Weak: `Do not use for other tasks.` (adds zero routing signal)

Check every pair of adjacent skills (`automate`, `audit`, `lean`,
`knowledge-base`, `ux-writing`, or whichever skills share vocabulary in
the target repo).

## Reading offline lexical diagnostics

Run `python3 tools/trigger_eval.py --offline` (free, no model call):

- **Pairwise similarity warning (`>= 0.35`)**: two descriptions share too
  many content words. Replace shared filler words with concrete nouns
  that distinguish the two jobs.
- **Zero-overlap queries**: a routing test prompt shares no tokens with
  the expected skill's description. Either the user phrasing is missing
  from the trigger clause or the prompt belongs to another skill.
- **Top-1 / top-3 recall and collisions**: lexical ranking misses
  semantics, so treat regressions as a tripwire to inspect — never as
  `LEDGER.md` graduation evidence.

## Writing routing cases (`evals/routing.json`)

Append new cases only (never rewrite existing eval cases):

- **`direct`** — explicit request naming the task/skill vocabulary.
- **`situational`** — symptom-first prompt that never names the skill.
- **`near-miss`** — borderline prompt that shares words with a neighbor
  (one per close neighbor), carrying a `notes` field stating the exact
  boundary.
