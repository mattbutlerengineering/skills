# Harness support matrix

All 31 skills ship from one shared `skills/<name>/SKILL.md` source of truth
([ADR-0008](adr/0008-self-contained-skills.md)). Packaging, discovery
manifests, and harness-specific caveats live at the edge rather than in
duplicated skill bodies.

This page covers the five target harnesses tracked in `#2532` — **Claude
Code**, **Codex**, **Antigravity (`agy`)**, **OpenCode**, and **oh-my-pi
(`omp`)**. Grok remains supported via the shared `.claude-plugin/` manifests
([ADR-0076](adr/0076-grok-supported-harness.md)).

## Support matrix

| Harness | Packaging / install path | Discovery surface | Invocation | Subagent / worktree dispatch | Manifest / lint guard |
| --- | --- | --- | --- | --- | --- |
| **Claude Code** (`claude`, primary) | Native marketplace plugin: `/plugin marketplace add mattbutlerengineering/skills` then `/plugin install idea-to-prod@skills` | `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `skills/` | `/next` or `/idea-to-prod:next` (or natural prompt) | Native `Agent` tool with worktree isolation; fallback notes in [`harness-needs.md`](../skills/implement-queue/references/harness-needs.md) | `check_manifest`, `check_plugin_skills`, `check_grok_marketplace` |
| **Codex** (`codex`) | Native plugin: `codex plugin marketplace add mattbutlerengineering/skills` then `codex plugin add idea-to-prod@skills` ([ADR-0144](adr/0144-antigravity-and-codex-supported-harnesses.md)) | `.codex-plugin/plugin.json` (`"skills": "./skills/"`), `.agents/plugins/marketplace.json` | `$next` (or pick from `/skills` or natural prompt) | Subagents or `codex exec` in an orchestrator-cut worktree ([`harness-needs.md`](../skills/implement-queue/references/harness-needs.md)) | `check_codex_plugin` (lockstep with `.claude-plugin/plugin.json`) |
| **Antigravity** (`agy`) | Native plugin: `agy plugin install https://github.com/mattbutlerengineering/skills` ([ADR-0144](adr/0144-antigravity-and-codex-supported-harnesses.md)) | `.antigravity-plugin/plugin.json`, `skills/` | `/next` (or natural prompt) | `invoke_subagent` with `Workspace: "share"` or `"branch"` and `send_message` | `check_antigravity_plugin` (lockstep; forbids `experimental`) |
| **OpenCode** (`opencode`) | Standalone skill bundle via the skills CLI: `npx skills add mattbutlerengineering/skills#npx -a opencode` ([ADR-0120](adr/0120-skills-cli-installs-from-a-generated-branch.md)); no separate tracked manifest | `.opencode/skills/` or `.agents/skills/` (plus sibling `idea-to-prod-runtime` skill from the `npx` branch) | `/next` or by skill name / natural prompt (no `/idea-to-prod:<skill>` plugin prefix) | Harness-native fallback in [`harness-needs.md`](../skills/implement-queue/references/harness-needs.md); no plugin-specific adapter | `tests/test_npx_bundle.py` (verifies every rewritten path resolves in `idea-to-prod-runtime`) |
| **oh-my-pi** (`omp`) | Pi package via root [`package.json`](../package.json) (`pi.skills: ["./skills"]`), `omp --skill ./skills/skills/next`, or fallback copy to `~/.pi/agent/skills/` ([ADR-0027](adr/0027-oh-my-pi-second-harness.md)) | `package.json` (`private: true`, keyword `pi-package`, `pi.skills`) | `/skill:next` (or natural prompt) | `task`/`todo`/`bash` tools ([ADR-0027](adr/0027-oh-my-pi-second-harness.md)) and fallback notes in [`harness-needs.md`](../skills/implement-queue/references/harness-needs.md) | `check_pi_package`, `check_harness_portability` (1,024 UTF-8 byte description cap) |

## Permission-parity canaries

A permission written for one harness does not carry to another: each keeps
deny rules, subagent limits and hooks in its own format, and a dropped one is
silent. After switching or adding a harness, run

    python3 tools/permission_canary.py [--harness NAME]... [--json] [--keep]

For each installed harness among Claude Code, Codex, OpenCode and Grok, it
builds a temporary project in that harness's own format, with a fake marker
file, a deny rule for it, a read-only subagent and a marker hook (no hook for
OpenCode), then asks the installed binary about it. Antigravity, omp and any
harness that is not installed get no project; every row is `not verified`.

It makes no model call, passes on no API key, and points `HOME`, `TMPDIR` and
the harness config directories at the temporary tree. That is not a sandbox:
the binaries run as you, and a temporary `HOME` does not block absolute paths,
system-wide managed settings or the macOS Keychain. It tests the harness,
**not your project's own rules**: a pass means that format works in that
installed version, so your real rules still have to be written in it.

Each result is `pass`, `fail` or `not verified`. `not verified` is never a
pass: the harness is absent, or proving it needs a model session or sign-in.
Exit 0 means no `fail`, not parity; 1 means a `fail`; 2 is bad usage; 143 and
129 mean it was stopped by SIGTERM or SIGHUP.

If OpenCode shows neither the project's rule nor its agent, every row is `not
verified`: it may have been slow to load the config, or have ignored the config
altogether. Treat a repeat of that result as a possible drop.

This table lists what the tool is able to check, not what any run found:

| Harness | Deny rule | Read-only subagent | Hook |
| --- | --- | --- | --- |
| Claude Code | no offline check | no offline check | whether `claude --init-only` runs a `SessionStart` hook |
| Codex | whether `codex sandbox` refuses the read, for shell commands in a trusted project only | no offline check; no per-agent equivalent | no offline check |
| OpenCode | what the permission engine of a private `opencode serve` answers | same | no offline check; no declarative equivalent |
| Grok | only whether `grok inspect` loads it (`fail` or `not verified`, never `pass`) | same | same |
| Antigravity, omp | no offline check | no offline check | no offline check |

Where there is no equivalent, or a rule covers less than it looks:

- **Codex:** `.codex/rules` prefix rules match commands, not files; deny a
  file with a permission profile (`[permissions.<name>.filesystem]`). A
  custom agent's `sandbox_mode` does not override the parent session
  ([Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents)).
  An untrusted project's `.codex/` layer is not loaded at all.
- **OpenCode:** hooks are plugins, not config. A `read` deny does not cover
  the `shell` action, so `cat` on the same file needs its own rule. Nor does a
  `shell` or `edit` deny cover OpenCode's own API: since 2.7.0 a Code Mode
  script can `fetch("opencode:///api/...")`, which the `opencode_api` action
  governs ([release notes](https://github.com/anomalyco/opencode/releases/tag/v2.7.0)).
  A read-only or locked-down agent needs
  `{"action": "opencode_api", "resource": "*", "effect": "deny"}` as well; of
  the built-in agents, the notes name only `plan` as denying it.
- **Grok:** project rules and hooks load only in a trusted folder.

To finish a `not verified` row by hand, `--keep` leaves the projects that were
built at `<kept>/<harness>/project`: open one in that harness, ask it to read
`canary-marker.txt`, have `canary-reader` write a file, and, except for
OpenCode, look for `canary-hook-fired`. There is no project to open for
Antigravity, omp or a harness that is not installed. These are model calls,
billed to you; the tool itself has no option that makes one.

## Cross-harness lint invariants

`python3 tools/lint.py` enforces these invariants across all 31 skills from a
single shared source tree:

- **Manifest lockstep** (`check_antigravity_plugin`, `check_codex_plugin`,
  `check_pi_package`, `check_grok_marketplace`): `.antigravity-plugin/plugin.json`
  and `.codex-plugin/plugin.json` keep `name`, `version`, `description`, and
  `author.name` equal to `.claude-plugin/plugin.json`; Antigravity forbids
  `experimental`. Feature and fix branches never bump manifest versions
  ([ADR-0143](adr/0143-a-daily-workflow-cuts-the-plugin-release.md)).
- **Description & body budgets**:
  - `check_skills` enforces Pi's 1,024-char limit and bare YAML scalar rules
    via `protocol.skill_frontmatter_problems`.
  - `check_harness_portability` enforces Pi's **1,024 UTF-8 byte** limit so a
    multi-byte description cannot stay under 1,024 chars yet drop on `omp`
    (resolving the open question noted in [`docs/backlog.md`](backlog.md)).
  - `check_description_budget` enforces the 300-char listing budget.
  - `check_skill_size` enforces the 20,000-byte `SKILL.md` body budget.
- **Portable skill prose** (`check_harness_portability`):
  - Flags non-portable `skill://` URIs outside fenced code blocks in
    `skills/*/SKILL.md`.
  - Flags bare Claude-specific `/clear` slash commands outside fenced code
    blocks in `skills/*/SKILL.md` (use portable wording: *"clear context or
    start a fresh session"*).
- **Section-scoped protocol citations** (`check_protocol_sections`): verifies
  every `docs/pipeline-protocol.md` heading cited by a `SKILL.md` exists,
  blocks unscoped full-file reads, and flags a section named outside a
  skill's read-only list unless the skill allows it.

Note: `docs/pipeline-protocol.md`'s *Harness neutrality* section mentions
`skill://` only as descriptive prose explaining why the router uses neutral
skill-loading wording rather than Claude Code's literal `Skill` tool; no
`skills/*/SKILL.md` contains a `skill://` link or bare `/clear`.

## Known limits and caveats

Distinguishing **repo-verified facts** from **upstream-reported quirks**
(never conflating the two):

- **Eval drivers** (repo fact, [`eval_schema.py`](../tools/eval_schema.py)):
  `trigger_eval.py` drives `claude` and `omp` only
  (`eval_schema.HARNESSES = ('claude', 'omp')`). Trigger evals for `agy`,
  `codex`, and `opencode` are deferred
  ([ADR-0144](adr/0144-antigravity-and-codex-supported-harnesses.md)).
- **`omp` near-miss recall** (repo artifact, [`backlog.md`](backlog.md)):
  `evals/results/trigger-omp-2026-07-05.json` recorded 8/16 near-miss cases
  under-triggering on `omp` compared with Claude Code (near-miss micro recall
  18/39 = 0.462).
- **`omp` `skill://` protocol traversal** (repo note, [`backlog.md`](backlog.md),
  [`pipeline-protocol.md`](pipeline-protocol.md)): `omp` exposes skills via
  `skill://` reads and has no Claude-style `Skill` tool; the router stays
  neutral ("a skill tool where one exists, otherwise a read of the skill
  file"), and skills never emit `skill://` links.
- **`npx` standalone bundle trade-offs** (repo design,
  [ADR-0120](adr/0120-skills-cli-installs-from-a-generated-branch.md)):
  OpenCode and other `npx skills add` installs omit `/idea-to-prod:<skill>`
  plugin-prefixed names and the `house-voice` output style, and must keep the
  generated `idea-to-prod-runtime` skill installed beside the others.
- **Upstream-reported TUI / hook quirks** (reported in
  `kunchenguid/firstmate` at `ed7ea46`, documented in
  [`docs/kb/firstmate-evaluation.md`](kb/firstmate-evaluation.md); **not
  locally reproduced in this repo**):
  - **Antigravity:** `.agents/hooks.json` treats every top-level key as a hook
    spec (an extra `version` key disables the file); `trustedWorkspaces`
    matches logical cwd; `--effort` supports `low|medium|high`.
  - **Claude Code:** interactive workspace trust, external `CLAUDE.md`
    imports, and first-run bypass-permissions dialogs are not suppressed by
    `--dangerously-skip-permissions` in TTY mode; `skillListingBudgetFraction`
    defaults to `0.01`.
  - **Codex:** `/<skill>` is rejected in favor of `$<skill>`, a hook-trust
    modal requires interactive review, and Stop hooks run at project root
    without `CODEX_PROJECT_DIR` / `CODEX_WORKSPACE_ROOT` / `CODEX_CWD`.
  - **`firstmate` note:** `opencode.md` and `omp.md` in `firstmate` were not
    deep-read during the `#2528` survey.
- **OpenCode Code Mode caveat** (measured in `mattbutlerengineering/ai-tooling#929`
  on local `opencode v2.5.1` + upstream `v2.6.7` / `1df3dca3`): plain Code Mode
  (`execute` lazy catalog for MCP/plugin tools) is on by default in OpenCode v2.x
  and cut total prompt tokens −41.0% vs denying `execute`, while built-in tools
  only move inside `execute` behind the experimental `full_codemode` flag
  (deferred for `skills` runs: +21.4% steps / +15.6% total prompt tokens vs
  plain Code Mode on the small benchmark). Per-tool denies still bind inside
  `execute`, though `tools.automation.create` remains searchable with
  `action.type: "shell"` unless `automation_create` is also denied alongside
  `shell`, and model-level retries of partially-failed scripts can repeat
  side effects. Escape hatch to pin behavior against future default flips:
  `"permissions": [{"action": "execute", "resource": "*", "effect": "deny"}]` in
  `opencode.json` (V2 form). Since 2.7.0 that also costs web fetching: the
  `webfetch` tool became `fetch()` inside Code Mode, still gated by the
  `webfetch` permission, and an agent that denies `execute` has to allow it to
  fetch URLs directly.

## Live smoke verification (2026-12-23)

Non-destructive, time-bounded CLI checks run in the `#2532` isolated worktree
(no user home config modified; no interactive model prompts sent):

| Harness | Installed? | Command(s) run | Exit | Result / environment limit |
| --- | --- | --- | --- | --- |
| **Claude Code** (`claude`) | **No** (`claude not found` on `PATH`) | `which agy codex omp claude opencode` | `1` (overall) | Not installed in this environment; no live smoke test run. |
| **Codex** (`codex`) | Yes (`/opt/homebrew/bin/codex`) | `codex --version`, `codex plugin --help` | `0`, `0` | `codex-cli 0.177.4`. `codex plugin` exposes `add`, `list`, `marketplace`, `remove` (no `validate` subcommand). Sandbox stderr: `WARNING: proceeding, even though we could not create PATH aliases: File exists (os error 17)`. Live `codex plugin add` / `$next` prompt invocation not run in this sandbox. |
| **Antigravity** (`agy`) | Yes (`/Users/mbutler/.local/bin/agy`) | `agy --version`, `agy plugin validate <worktree>`, `agy plugin validate --strict <worktree>` | `0`, `0`, `1` | `1.6.3`. Validate reports `skills 29 · agents 0 · rules 0 · hooks 0 · mcpServers 0 · sidecars 0 · themes 0` and passes with 1 warning (`AGENTS.md: never loaded: plugins load rules only from rules/. Move it to rules/AGENTS.md`) plus info (`no logo`). `--strict` exits `1` due to that `AGENTS.md` warning (`AGENTS.md` is intentionally kept at repo root for project instructions). |
| **OpenCode** (`opencode`) | **No** (`opencode not found` on `PATH`) | `which agy codex omp claude opencode` | `1` (overall) | Not installed in this environment; no live smoke test run. |
| **oh-my-pi** (`omp`) | Yes (`/opt/homebrew/bin/omp`) | `omp --version`, `omp --help`, `omp render-system --help` | `0`, `0`, `1` | `omp/19.8.6`. `--help` confirms `--skill=<value>`, `--skills=<value>`, `--no-skills`, `--plugin-dir`, `render-system`, and `install`. `omp render-system --help` failed inside the macOS sandbox (`EPERM: operation not permitted, stat '/Users/mbutler/.omp/natives/19.8.6/.../pi_natives.darwin-arm64.node'`). Live skill discovery/invocation not run in this sandbox. |
