# Antigravity and Codex are supported harnesses; Claude Code stays primary

- Status: accepted
- Date: 2026-12-19
- Amends: ADR-0076

ADR-0027 and ADR-0076 made the skills multi-harness across Claude Code
(primary), oh-my-pi (omp), and Grok, while ADR-0120 added a generated
`npx` branch for third-party `npx skills add` installs. Both **Google
Antigravity (`agy`)** and **OpenAI Codex (`codex`)** now ship native
plugin installers that copy the full plugin directory — including
`docs/pipeline-protocol.md`, `tools/`, and `factory/` — so every skill
resolves its plugin-root paths natively without the `npx` bundle's
sibling runtime skill.

Neither reads `.claude-plugin/plugin.json` directly without conversion:
`agy plugin validate` requires `.antigravity-plugin/plugin.json` (and
flags Claude Code's `experimental` key as an unknown field in strict
mode), and `codex plugin marketplace add` / `codex plugin add` require
`.agents/plugins/marketplace.json` plus `.codex-plugin/plugin.json`.

## Decision

- **Five harnesses, Claude Code primary.** Claude Code keeps the primary
  marketplace plugin, the `claude`-CLI evals, and the LEDGER as its
  maturity system of record. omp (ADR-0027) and Grok (ADR-0076) stay
  supported. Antigravity and Codex join on the same neutral stage and
  router bodies (ADR-0008).
- **Native plugin manifests beside `.claude-plugin/`.**
  - **Antigravity:** `.antigravity-plugin/plugin.json` carries `name`,
    `description`, `version`, `author`, `homepage`, and `repository`
    (omitting Claude Code's `experimental` field). Verified with
    `agy plugin validate .` and `agy plugin install`.
  - **Codex:** `.codex-plugin/plugin.json` carries the same metadata
    plus `"skills": "./skills/"` and `interface`, and
    `.agents/plugins/marketplace.json` registers `idea-to-prod` at
    `{"source": "local", "path": "./"}`. Verified with
    `codex plugin marketplace add` and `codex plugin add`.
- **`.claude-plugin/plugin.json` stays the version authority, kept in
  lockstep.** `lint.check_antigravity_plugin` and
  `lint.check_codex_plugin` pin `name`, `version`, `description`, and
  `author.name` on both manifests to `.claude-plugin/plugin.json`, plus
  Codex's `skills` path and marketplace entry. `release_due.py`,
  `conductor_merge.py`, and `.github/workflows/release.yml` bump all
  three manifests together; `fast_path.py` and `.claude/implement-queue.md`
  keep all three on the human-merge gate list.
- **Utility skills stay harness-aware.** `doctor` names the Antigravity
  and Codex plugin update commands beside Claude Code's; `automate`
  sweeps Antigravity (`.agents/`, `GEMINI.md`) and Codex (`.codex/`,
  `.codex-plugin/`) surfaces; `house-voice` documents the user-global
  rules path for both; `knowledge-base` and `kb.py` support `GEMINI.md`
  beside `CLAUDE.md` and `AGENTS.md`; and `implement-queue`'s harness
  reference maps Antigravity's `invoke_subagent` workspaces and Codex's
  worktree fallback.
- **Invocation.** On Antigravity, invoke `/next` (or any skill by name
  or natural prompt). On Codex, invoke `$next` (or select from `/skills`
  or ask naturally).

## Deferred

- **Antigravity and Codex trigger-eval drivers.** `trigger_eval.py`
  stays on `claude` and `omp` (`eval_schema.HARNESSES`). Triggering
  under Antigravity and Codex is verified through their native plugin
  installers for now; LEDGER evidence remains Claude evals (the same
  deferral ADR-0027 and ADR-0076 made).
- **Conductor Worker harness adapters.** `conduct` works from an
  Antigravity or Codex session as the Conductor driving `conductor.py`,
  while `conductor_run.py`'s headless Worker subprocess remains on
  `claude` until a dedicated worker-adapter ADR adds others.
