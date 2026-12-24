# Recommended Companion Tools

Every skill in `idea-to-prod` works on a bare install — **no third-party
tool, MCP server, or extra plugin is required.** This page lists optional,
Tier-1 verified companion tools (evaluated in
`mattbutlerengineering/ai-tooling` with `MEASURED` or `RUN` evidence) that
pair cleanly with specific stages when you want faster loops, stronger
mechanical evidence, or lower token spend.

Every recommendation below explains **why we add it**, **what its concrete
benefit is** (tied to [ADR-0135](adr/0135-project-goal-and-prioritization.md)
metrics: Speed, Quality, Autonomy), **how it installs across CLIs** (zero
secrets), and **its cost and bare-install fallback**.

## Quick Start — 5 Highest-Leverage Additions

1. **[`context7`](https://github.com/upstash/context7)** (`RUN`) — live,
   version-specific API docs via MCP; prevents stale training-data bugs in
   Architect and Implement (`goal:quality`).
2. **[`codegraph`](https://github.com/colbymchenry/codegraph)** (`MEASURED`)
   or CLI-first **[`ripwire`](https://github.com/redhat-et/ripwire)**
   (`MEASURED`) — structural code queries instead of whole-file reads
   (`ripwire` measured 96–99.9% byte reduction with explicit
   `counts_floor`/`unproven` honesty flags) (`goal:speed`).
3. **[`playwright` MCP](https://github.com/microsoft/playwright-mcp)**
   (`RUN`) — real browser verification via text accessibility snapshots
   (cheaper per-action than screenshots) for `ux: required` runs in Verify
   and Polish (`goal:quality`).
4. **[`security-guidance`](https://github.com/anthropics/claude-plugins-official)**
   (`MEASURED`, Claude Code) or
   **[`deepsec`](https://github.com/vercel-labs/deepsec)** (`RUN`,
   Apache-2.0, all 6 CLIs) — automated in-loop and static security checks
   before Review and Ship (`goal:quality`).
5. **[`ccusage`](https://github.com/ccusage/ccusage)** (`MEASURED`) —
   turns local session logs into real token and cost totals so Operate
   retrospectives cite measured spend instead of guesses (`goal:speed`).

## By lifecycle stage

### Plan & Architect

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`context7`](https://github.com/upstash/context7) (MIT, `RUN`) | Models frequently design against outdated library APIs | Live docs prevent wrong signatures before code is written (`goal:quality`) | MCP (`https://mcp.context7.com/sse`): `claude`, `codex`, `agy`, `opencode` | Network dependency + schema tokens; fallback: read official docs directly |
| [`codegraph`](https://github.com/colbymchenry/codegraph) (MIT, `MEASURED`) | Tracing callers across large repos burns context on full-file reads | Targeted structural queries speed architecture discovery (`goal:speed`) | `npm install -g @colbymchenry/codegraph` (MCP auto-wire on `claude`) | Index overhead + schema tokens; fallback: standard grep/file reads |
| [`ripwire`](https://github.com/redhat-et/ripwire) (Apache-2.0, `MEASURED`) | Teams that avoid Node/MCP daemons still need cheap structural queries | Zero-dep C++23 CLI; 96–99.9% byte reduction measured with honest `counts_floor`/`unproven` flags (`goal:speed`, `goal:quality`) | Native binary / CLI across all 6 CLIs | Build/install native binary; fallback: standard search |
| [`markitdown`](https://github.com/microsoft/markitdown) (MIT, `MEASURED`) | Real PRDs/specs often arrive as PDF, Office docs, images, or HTML | Converts binary specs into clean Markdown agents read directly (`goal:speed`, `goal:autonomy`) | `pip install 'markitdown[all]'` (CLI across all 6 CLIs) | Heavy optional deps + OCR caveat on dense tables; fallback: manual export |

### Implement & Lean

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`serena`](https://github.com/oraios/serena) (MIT, `MEASURED`) | Text-search renames miss overloaded symbols and cross-file types | LSP-backed symbol retrieval and surgical refactoring (`goal:quality`, `goal:speed`) | `uvx --from git+https://github.com/oraios/serena serena start-mcp-server` | Heavy LSP startup; scope per-project and keep `execute_shell_command` off where harness has shell; fallback: standard editor/search |
| [`headroom`](https://github.com/headroomlabs-ai/headroom) (`MEASURED`) | Verbose test logs and JSON outputs crowd out context mid-implementation | Compresses tool output before it reaches the model without altering prose voice (`goal:speed`, `goal:autonomy`) | `pip install "headroom-ai[all]"` or `npm install headroom-ai` | Extra layer; check raw output when debugging rare errors; fallback: pipe/head output |
| [`jscpd`](https://github.com/kucherenko/jscpd) (MIT, `RUN`) | Manual whole-tree duplication scans miss copy-pasted blocks in large repos | Multi-language duplicate detection speeds `lean` sweeps (`goal:speed`) | `npx jscpd` (CLI across all 6 CLIs) | Tune min-tokens to avoid test-fixture noise; fallback: manual inspection |
| [`knip`](https://github.com/webpro-nl/knip) (TS/JS only, optional hint) | Large TS repos hide dead files and unused deps | Surfaces candidate deletions during `lean` sweeps (`goal:speed`) | `npx knip` with explicit entry-point config | **Measured caveat:** zero-config runs flagged `.claude/settings.json` hooks & dynamic `safeRequire` paths (56% of flagged files were false positives) and exited nonzero on workflow aliases — never use as a blind CI gate; fallback: trace references directly |

### Verify, Polish & Review

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`playwright` MCP](https://github.com/microsoft/playwright-mcp) (Apache-2.0, `RUN`) | Stylesheet reading cannot prove contrast, focus, zoom, or 320px layout | Real browser checks via accessibility snapshots (cheaper per-action than screenshots) (`goal:quality`) | MCP: `npx @playwright/mcp@latest` (`claude`, `codex`, `agy`, `opencode`) | Browser binary download + schema tokens; fallback: `tools/ui_audit.py` + `NOT RUN` |
| [`stryker-js`](https://github.com/stryker-mutator/stryker-js) (Apache-2.0, `RUN`) | High line coverage can still hide vacuous assertions | Mutation testing proves JS/TS tests fail when behavior breaks (`goal:quality`) | `npm install -D @stryker-mutator/core` (CLI across all 6 CLIs) | Slow repo-wide — scope to critical modules; fallback: rely on test suite + disclose not run |
| [`security-guidance`](https://github.com/anthropics/claude-plugins-official) (`MEASURED`) | Manual security reviews miss recurring injection and secret patterns | First-party regex + LLM diff + commit-time cross-file checks in-loop (`goal:quality`) | Claude Code plugin (`security-guidance@claude-plugins-official`) | Claude Code only; heuristic false positives on fixtures; fallback: manual Security pass |
| [`deepsec`](https://github.com/vercel-labs/deepsec) (Apache-2.0, `RUN`) | Non-Claude harnesses need portable static security scanning | 198 matchers, 1,847 self-tests; 5/5 TP / 0/4 FP in evaluation across repos (`goal:quality`) | CLI across all 6 CLIs | Static rules miss business-logic auth flaws; fallback: manual Security pass |
| [`web-quality-skills`](https://github.com/addyosmani/web-quality-skills) (MIT, `MEASURED`) | Web/UI apps need perf, SEO, and Core Web Vitals checks beyond baseline polish | Specialized audit checklists complement `polish` (`goal:quality`) | `npx skills add addyosmani/web-quality-skills -g` | Router namespace cost — install on web/UI repos only; fallback: `polish` alone |

### Ship & Operate

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`claude-code-action`](https://github.com/anthropics/claude-code-action) (MIT, `RUN`) | Opened PRs wait on humans for routine review and minor fixes | Async `@claude` PR/issue review and fix workflows in CI (`goal:autonomy`, `goal:speed`) | GitHub Actions YAML (all repos) | API spend + CI secret (`ANTHROPIC_API_KEY` or OIDC; never commit tokens); restrict fork permissions; fallback: standard PR review |
| [`resolving-merge-conflicts`](https://github.com/mattpocock/skills) (MIT, `MEASURED`) | Rushed conflict resolution silently drops one branch's intent | Traces both sides before resolving and re-runs checks (`goal:quality`) | `npx skills add mattpocock/skills@resolving-merge-conflicts -g` | Small router namespace cost; fallback: standard `git` merge/rebase |
| [`ccusage`](https://github.com/ccusage/ccusage) (MIT, `MEASURED`) | Retrospectives guess cost impact instead of citing spend | Daily/session/model token and cost reports from local logs (`goal:speed`) | `npx ccusage@latest` | Local logs only; model pricing tables can lag; fallback: omit or mark spend unobserved |
| [`abtop`](https://github.com/graykode/abtop) (MIT, `MEASURED`) | Runaway sessions burn tokens before post-hoc log analysis | Live TUI comparing token/cost burn across active sessions (`goal:speed`) | Native release binary (local TTY) | Interactive only; fallback: `ccusage` after the run |

### Outer Loop & Multi-Session

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`claude-squad`](https://github.com/smtg-ai/claude-squad) (MIT, `RUN`) | Supervising concurrent worktree agents across raw terminals drops state | TUI managing parallel isolated agent sessions (`goal:autonomy`) | `go install github.com/smtg-ai/claude-squad@latest` | Requires Go + interactive TTY; fallback: standard harness subagents/worktrees |
| [`github-mcp-server`](https://github.com/github/github-mcp-server) (MIT, `MEASURED`) | Restricted environments without `gh` CLI diverge across ad-hoc API scripts | Official typed GitHub MCP for repos, issues, PRs, and Actions (`goal:autonomy`) | Remote/local MCP (`GITHUB_TOKEN` env var; never inline) | Schema tokens + auth surface — prefer `gh` CLI when already installed; fallback: `gh` CLI |

### Skill Safety & Research

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`SkillSpector`](https://github.com/NVIDIA/SkillSpector) (Apache-2.0, `MEASURED`) | Third-party `SKILL.md` files execute as trusted instructions | Scans external skills for prompt-injection and supply-chain payloads before install (`goal:quality`) | `git clone https://github.com/NVIDIA/SkillSpector` (no PyPI package) | Manual clone + heuristic false positives on security examples; fallback: manual read before install |
| [`last30days`](https://github.com/mvanhorn/last30days-skill) (MIT, `MEASURED`) | Fast-moving harness features go stale within months | Engagement-weighted 30-day research feeds `automate` Step 2 (`goal:quality`) | `npx skills add mvanhorn/last30days-skill -g` | Network-bound & credit-consuming; popularity never replaces repo friction; fallback: skip |

### Knowledge Base, Memory & Architecture Visuals

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`claude-mem`](https://github.com/thedotmack/claude-mem) (`MEASURED`) | Sessions repeatedly rediscover the same repo quirks and gotchas | Persistent timeline & semantic recall feeding `knowledge-base` Step 2a (`goal:speed`, `goal:quality`) | Claude Code plugin (`claude-mem@thedotmack`) | Local store + Claude scope; `docs/kb/` stays authoritative with human promotion; fallback: `tools/kb.py` |
| [`claude-reflect`](https://github.com/BayramAnnakov/claude-reflect) (`MEASURED`) | Repeated user corrections vanish when a session ends | Turns recurring corrections into reviewable rule/KB proposals (`goal:quality`) | Claude Code plugin (`claude-reflect@claude-reflect-marketplace`) | Claude Code only; human review before commit; fallback: `tools/kb.py harvest` |
| [`documentation-and-adrs`](https://github.com/addyosmani/agent-skills) (MIT, `MEASURED`) | Docs drift into uncategorized prose without ADR rationale | Diátaxis structure & ADR patterns complementing `docs/kb/` (`goal:quality`) | `npx skills add addyosmani/agent-skills@documentation-and-adrs -g` | Small router namespace cost; fallback: existing repo templates |
| [`archify`](https://github.com/tt-a1i/archify) (Apache-2.0, `RUN`) | Diagrams drawn from memory miss real dependencies and import cycles | 29/29 doctor, 9/9 arch & seq, 6/6 XSS escaped; catches import cycles (`goal:quality`, `goal:speed`) | Portable skill / CLI across all 6 CLIs | Static limits on dynamic dispatch; fallback: source inspection + `tools/svg_check.py` |
| [`graphify`](https://github.com/Graphify-Labs/graphify) (`MEASURED`) | Tightly coupled module clusters hide during `deepen` and diagramming | Structural knowledge-graph views reveal coupling clusters fast (`goal:speed`, `goal:quality`) | Portable CLI / skill | Maintenance overhead on churning trees; fallback: standard repo search |

## Deliberately excluded (and why)

| Tool / group | Why we do NOT recommend adding it |
| --- | --- |
| `beads` | Retired as an issue tracker — GitHub issues are the only tracker ([ADR-0083](adr/0083-github-issues-are-the-only-tracker.md)). |
| `GSD`, `feature-dev`, `agent-skills`, `superpowers`, `spec-kit` | Overlapping lifecycle/spec frameworks that compete with `idea-to-prod`'s own stage pipeline and split artifact ownership. |
| `caveman` | Prose output brevity is already handled natively by `house-voice` with no extra plugin. |
| `impeccable` | UI polish moves and anti-tell checks are already restated natively in `polish`. |
| `skill-creator` | Cross-harness skill authoring, description budgets, and skill TDD are already covered natively by `writing-skills`. |
| `CLIProxyAPI` | High-risk: embeds upstream CLI OAuth IDs, spoofs TLS fingerprints, and fails open when `host`/`api-keys` are empty. |
| `crush` | `FSL-1.1-MIT` source-available license, default-on PostHog telemetry, and no workspace-trust gate before loading plugins/rc files. |
| `shannon` | `AGPL-3.0` copyleft license; excluded as a default recommendation. |
| `ego-lite` | Closed-source Chromium binary; unsigned DMG strips quarantine; shared cookie jar with no CDP denylist. |
| `stagehand` | Undocumented opt-out PostHog telemetry and silent cloud promotion when `BROWSERBASE_API_KEY` is set. |
| `vet` v0.2.16 | Observed silent fail-open Codex parser bug (exited `0` on 5/5 planted defects). |
| `knip` (as a blind CI gate) | Declined as a gate — 56% false-positive rate on flagged files in measured TS repo ([`docs/kb/unused-code-detection.md`](kb/unused-code-detection.md)). Allowed only as a configured, manual `lean` sweep hint. |
