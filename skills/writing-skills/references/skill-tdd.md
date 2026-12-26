# Skill TDD and cross-harness portability

Skills are executable guidance. Treat them with the same RED–GREEN–REFACTOR
discipline used for code so every line earns its place in context.

## RED — Capture baseline failure first

Before writing `SKILL.md`:

1. Pick 1–3 realistic tasks where you expect the skill to help.
2. Add at least one **pressure scenario** (time pressure, a tempting
   shortcut, a subtle edge case, or an ambiguous prompt between two
   neighboring skills).
3. Run the scenario *without* the skill loaded.
4. Record verbatim what went wrong: skipped steps, invented conventions,
   wrong tool choices, or rationalizations ("this is small, so I'll skip…").

If the baseline agent already succeeds cleanly with no errors, you do not
need a new skill for that behavior.

## GREEN — Write the smallest fix

Draft only what addresses the recorded RED failures:

- Keep decision logic, step ordering, and hard rules in `SKILL.md`.
- Move long tables, templates, worked examples, and deep references into
  `references/*.md`, linked conditionally from the step that uses them.
- Explain **why** each rule matters instead of shouting ALL-CAPS bans.
  Reasons generalize to unseen inputs; bare prohibitions invite clever
  workarounds.
- Re-run the exact RED scenarios with the skill loaded and verify each
  recorded failure mode disappears.

## REFACTOR — Prune and verify across harnesses

1. **Delete by default.** Read every paragraph and ask: *if I remove this,
   which observed failure returns?* Remove no-ops, obvious advice, and
   historical sediment from earlier drafts.
2. **Audit both budgets.** Shorten verbose prose to lower context load;
   flatten nested conditionals and duplicated checklists to lower cognitive
   load.
3. **Add one edge case you haven't tested yet** and re-run. If a new
   failure appears, patch the root rule rather than tacking on a one-off
   caveat.

## Cross-harness portability checklist (6 CLIs)

| CLI | Check |
| --- | --- |
| **Claude Code** | Bare YAML frontmatter; works as `/<skill>` and `/idea-to-prod:<skill>`; no undocumented local-only hooks assumed |
| **Codex** | Invocation prose notes `$<skill>` rather than assuming `/<skill>` only; stays under 20 KB body |
| **Antigravity** | `.antigravity-plugin/plugin.json` metadata stays in lockstep; no `experimental` key; self-contained references |
| **OpenCode** | Survives standalone `npx` bundle rewriting (plugin-root tool calls written as `<this skill's directory>/../idea-to-prod-runtime/tools/...`, no hardcoded repo absolute paths) |
| **oh-my-pi (`omp`)** | `description` stays `<= 1,024` **UTF-8 bytes** (not just chars); no `omp`-only URI scheme links in shared prose; notes `/skill:<skill>` |
| **Grok** | Uses shared `.claude-plugin/` manifests — no duplicate `.grok-plugin/` directory |

When a skill is truly cross-harness, all six CLIs read the exact same
`SKILL.md` and `references/` files with zero forked bodies.
