# Recommended Companion Tools

Every skill in `idea-to-prod` works on a bare install — **no third-party
tool, MCP server, or extra plugin is required.** This page lists optional,
Tier-1 verified companion tools (evaluated in
`mattbutlerengineering/ai-tooling` with `MEASURED` or `RUN` evidence) —
plus a clearly labeled Tier-2 section of source-audited (`REVIEW`)
candidates pending hands-on runs — that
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
| [`context7`](https://github.com/upstash/context7) (MIT, `RUN`) | Models frequently design against outdated library APIs | Live docs prevent wrong signatures before code is written (`goal:quality`) | MCP (`https://mcp.context7.com/mcp`): `claude`, `codex`, `agy`, `opencode` | Network dependency + schema tokens; fallback: read official docs directly |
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
| [`deepsec`](https://github.com/vercel-labs/deepsec) (Apache-2.0, `RUN`) | Non-Claude harnesses need portable static security scanning | 198 matchers, 1,847 self-tests; 5/5 TP / 0/4 FP in evaluation across repos (`goal:quality`) | `npx deepsec` (all 6 CLIs) | Static rules miss business-logic auth flaws; fallback: manual Security pass |
| [`web-quality-skills`](https://github.com/addyosmani/web-quality-skills) (MIT, `MEASURED`) | Web/UI apps need perf, SEO, and Core Web Vitals checks beyond baseline polish | Specialized audit checklists complement `polish` (`goal:quality`) | `npx skills add addyosmani/web-quality-skills -g` | Router namespace cost — install on web/UI repos only; fallback: `polish` alone |

### Ship & Operate

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`claude-code-action`](https://github.com/anthropics/claude-code-action) (MIT, `RUN`) | Opened PRs wait on humans for routine review and minor fixes | Async `@claude` PR/issue review and fix workflows in CI (`goal:autonomy`, `goal:speed`) | GitHub Actions YAML (all repos) | API spend + CI secret (`ANTHROPIC_API_KEY` or OIDC; never commit tokens); restrict fork permissions; fallback: standard PR review |
| [`resolving-merge-conflicts`](https://github.com/mattpocock/skills) (MIT, `MEASURED`) | Rushed conflict resolution silently drops one branch's intent | Traces both sides before resolving and re-runs checks (`goal:quality`) | `npx skills add mattpocock/skills@resolving-merge-conflicts -g` | Small router namespace cost; fallback: standard `git` merge/rebase |
| [`ccusage`](https://github.com/ccusage/ccusage) (MIT, `MEASURED`) | Retrospectives guess cost impact instead of citing spend | Daily/session/model token and cost reports from local logs (`goal:speed`) | `npx ccusage@latest` | Local logs only; model pricing tables can lag; fallback: omit or mark spend unobserved |
| [`abtop`](https://github.com/graykode/abtop) (MIT, `MEASURED`) | Runaway sessions burn tokens before post-hoc log analysis | Live TUI comparing token/cost burn across active sessions (`goal:speed`) | `brew install abtop` or `cargo install abtop` (local interactive terminal) | Interactive only; fallback: `ccusage` after the run |

### Outer Loop & Multi-Session

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`claude-squad`](https://github.com/smtg-ai/claude-squad) (AGPL-3.0-only, `RUN`) | Supervising concurrent worktree agents across raw terminals drops state | TUI managing parallel isolated agent sessions (`goal:autonomy`) | `brew install claude-squad` (macOS, Linux; `go install` fails on its module path) | Requires an interactive TTY; fallback: standard harness subagents/worktrees |
| [`orca`](https://github.com/stablyai/orca) (MIT, `RUN`) | Teams want an MIT-licensed all-in-one parallel-agent ADE or scriptable headless orchestrator (`orca serve`/`orcad`) across 30+ CLIs (`claude`, `codex`, `agy`, `opencode`, `omp`) | Parallel git-worktree fan-out and scriptable headless orchestration (`goal:autonomy`, `goal:speed`) | Desktop app / `orca serve` headless runtime | Electron surface, default-on PostHog telemetry on new installs, default-on agent hooks, and pairing server binding `0.0.0.0` — disable telemetry/hooks if used; fallback: `claude-squad` or `implement-queue` native worktrees |
| [`github-mcp-server`](https://github.com/github/github-mcp-server) (MIT, `MEASURED`) | Restricted environments without `gh` CLI diverge across ad-hoc API scripts | Official typed GitHub MCP for repos, issues, PRs, and Actions (`goal:autonomy`) | Remote/local MCP (`GITHUB_TOKEN` env var; never inline) | Schema tokens + auth surface — prefer `gh` CLI when already installed; fallback: `gh` CLI |

### Skill Safety & Research

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`SkillSpector`](https://github.com/NVIDIA/SkillSpector) (Apache-2.0, `MEASURED`) | Third-party `SKILL.md` files execute as trusted instructions | Scans external skills for prompt-injection and supply-chain payloads before install (`goal:quality`) | `pip install skillspector` (Python 3.12+) | Heuristic false positives on security examples; fallback: manual read before install |
| [`last30days`](https://github.com/mvanhorn/last30days-skill) (MIT, `MEASURED`) | Fast-moving harness features go stale within months | Engagement-weighted 30-day research feeds `automate` Step 2 (`goal:quality`) | `npx skills add mvanhorn/last30days-skill -g` | Network-bound & credit-consuming; popularity never replaces repo friction; fallback: skip |

### Knowledge Base, Memory & Architecture Visuals

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`claude-mem`](https://github.com/thedotmack/claude-mem) (`MEASURED`) | Sessions repeatedly rediscover the same repo quirks and gotchas | Persistent timeline & semantic recall feeding `knowledge-base` Step 2a (`goal:speed`, `goal:quality`) | Claude Code plugin (`claude-mem@thedotmack`) | Local store + Claude scope; `docs/kb/` stays authoritative with human promotion; fallback: `tools/kb.py` |
| [`claude-reflect`](https://github.com/BayramAnnakov/claude-reflect) (`MEASURED`) | Repeated user corrections vanish when a session ends | Turns recurring corrections into reviewable rule/KB proposals (`goal:quality`) | Claude Code plugin (`claude-reflect@claude-reflect-marketplace`) | Claude Code only; human review before commit; fallback: `tools/kb.py harvest` |
| [`documentation-and-adrs`](https://github.com/addyosmani/agent-skills) (MIT, `MEASURED`) | Docs drift into uncategorized prose without ADR rationale | Diátaxis structure & ADR patterns complementing `docs/kb/` (`goal:quality`) | `npx skills add addyosmani/agent-skills@documentation-and-adrs -g` | Small router namespace cost; fallback: existing repo templates |
| [`archify`](https://github.com/tt-a1i/archify) (Apache-2.0, `RUN`) | Diagrams drawn from memory miss real dependencies and import cycles | 29/29 doctor, 9/9 arch & seq, 6/6 XSS escaped; catches import cycles (`goal:quality`, `goal:speed`) | Portable skill / CLI across all 6 CLIs | Static limits on dynamic dispatch; fallback: source inspection + `tools/svg_check.py` |
| [`graphify`](https://github.com/Graphify-Labs/graphify) (`MEASURED`) | Tightly coupled module clusters hide during `deepen` and diagramming | Structural knowledge-graph views reveal coupling clusters fast (`goal:speed`, `goal:quality`) | `pip install graphifyy` (two `y`s) / skill | Maintenance overhead on churning trees; fallback: standard repo search |

### Safety, Guardrails & Worktree Isolation

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`cc-safety-net`](https://github.com/kenryu42/cc-safety-net) (MIT, `MEASURED`) | Unattended runs risk destructive git/shell commands | PreToolUse guard blocking 24/32 destructive commands, 0/24 FP, ~65 ms/call (`goal:quality`, `goal:autonomy`) | `npm install -g cc-safety-net`, then its Claude Code hook | ~65 ms/call latency; fallback: harness permission rules |
| [`gstack`](https://github.com/garrytan/gstack) (MIT, `MEASURED`) | Autonomous edits drift past target directories | `/careful` (26/32 blocked) + `/freeze` directory scoping (11/11 verified) (`goal:quality`, `goal:autonomy`) | Hook / skill | 2/24 false positives on commit-message flag variants; fallback: `autorun` stop rules |
| [`worktrunk`](https://github.com/max-sixty/worktrunk) (MIT OR Apache-2.0, `MEASURED`) | Raw git worktree commands are verbose and risk dirty removal | 3/3 clean lifecycle fixture at half the commands + dirty guard (`goal:speed`, `goal:autonomy`) | `brew install worktrunk` (`wt`) (all 6 CLIs) | Binary install; fallback: `git worktree` |
| [`sandcastle`](https://github.com/mattpocock/sandcastle) (MIT, `RUN`) | AFK loops need OS-level blast-radius containment | Sandboxed wrapper for unattended loops (`goal:autonomy`, `goal:quality`) | `npm install -D @ai-hero/sandcastle` | Sandbox setup overhead; fallback: harness sandbox |
| [`nono`](https://github.com/nolabs-ai/nono) (Apache-2.0, `REVIEW`) | Kernel-level isolation without daemon sprawl | Single-binary kernel sandbox with L7 proxy and rollback (`goal:autonomy`, `goal:quality`) | `brew install nono` | Review-level evidence; kernel support required |

### Review, Browser, TDD, Eval, Spend & Brevity (Wave 2)

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`code-review`](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/code-review) (Apache-2.0, `MEASURED`) | Single-pass review misses defects on large diffs | 4-agent parallel PR review with confidence scoring (`goal:quality`) | Claude Code plugin (`code-review@claude-plugins-official`) | Claude Code only + tokens; fallback: `review` seven passes |
| [`pr-review-toolkit`](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/pr-review-toolkit) (Apache-2.0, `MEASURED`) | Silent failures and type-design flaws evade quick reads | 6 dimension-specific review lenses (`goal:quality`) | Claude Code plugin (`pr-review-toolkit@claude-plugins-official`) | Claude Code only + tokens; fallback: `review` seven passes |
| [`brooks-lint`](https://github.com/hyhmrright/brooks-lint) (MIT, `MEASURED`) | Design decay slips past bug- and security-only reviews | Maintainability/design-decay reviewer beside Design pass (`goal:quality`) | Portable skill / CLI | Complements, never replaces, correctness/security review |
| [`tdd-guard`](https://github.com/nizos/tdd-guard) (MIT, `RUN`) | Agents sometimes write implementation before failing tests | PreToolUse hook enforcing red-green-refactor (`goal:quality`) | `npm install -g tdd-guard` | **Caveat (observed):** model judgement blocked compliant edits twice in evaluation |
| [`chrome-devtools-mcp`](https://github.com/ChromeDevTools/chrome-devtools-mcp) (Apache-2.0, `MEASURED`) | Web perf, LCP/CLS, console, and network defects need live traces | DevTools MCP for CWV, Lighthouse, and `capture` repros (`goal:quality`) | MCP: `npx chrome-devtools-mcp@latest` (`claude`, `codex`, `agy`, `opencode`) | Browser + schema cost; fallback: `NOT RUN` |
| [`playwright-cli`](https://github.com/microsoft/playwright-cli) (Apache-2.0, `MEASURED`) | Eager MCP schema loading inflates context cost | Plain-shell browser checks without MCP schemas (`goal:speed`, `goal:quality`) | `npm install -g @playwright/cli` (all 6 CLIs) | Less ergonomic for long sessions; fallback: Playwright MCP or `NOT RUN` |
| [`promptfoo`](https://github.com/promptfoo/promptfoo) (MIT, `RUN`) | Structural lint cannot catch behavioral prompt regressions | Declarative CI-gated assertions on prompt/skill outputs (`goal:quality`) | `npx promptfoo` | Eval half only; red-team half requires vendor endpoints |
| [`agentlint`](https://github.com/mauhpr/agentlint) (MIT, `RUN`) | Instruction files drift into broken structure | Static linter for `CLAUDE.md`, `AGENTS.md`, `SKILL.md` (`goal:quality`) | `pip install agentlint` (all 6 CLIs) | Complements `tools/lint.py` |
| [`codeburn`](https://github.com/getagentseal/codeburn) (MIT, `MEASURED`) | Multi-harness runs lack unified spend tracking | Retrospective cross-tool AI-spend breakdown (`goal:speed`) | CLI across local logs | Treat dollar figures as estimates |
| [`repomix`](https://github.com/yamadashy/repomix) (MIT, `RUN`) | External defect handoffs dump irrelevant repo files | Packs minimal repro slice with token counts (`goal:speed`, `goal:quality`) | `npx repomix` | Respect `.gitignore` to avoid secrets |
| [`i-have-adhd`](https://github.com/ayghri/i-have-adhd) (MIT, `MEASURED`) | Non-Claude CLIs lack Claude output styles for brevity | Live `codex exec` A/B: **−50.0% output tokens, −43.6% latency**, verdict L26→L1 (`goal:speed`) | Portable skill / rules | Optional beside `house-voice` & `voice_grade.py` |

### Specialized Domain, Security, UI & Optimization (Wave 3)

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`fastmcp`](https://github.com/PrefectHQ/fastmcp) (Apache-2.0, `RUN`) | Custom Python MCP servers add boilerplate | High-level Pythonic MCP framework (`ADOPT \| RUN`) (`goal:speed`, `goal:quality`) | `pip install fastmcp` | Consumer Python MCP repos only |
| [`ghostsecurity/skills`](https://github.com/ghostsecurity/skills) (Apache-2.0, `MEASURED`) | Deep auth/injection bugs escape basic regex | 102-vector SAST + verifier audit (`goal:quality`) | Claude Code skill | Claude Code only; reproduce leads |
| [`cloudflare/security-audit-skill`](https://github.com/cloudflare/security-audit-skill) (MIT, `RUN`) | Security-sensitive repos need pre-release sweeps | Deep whole-repo security audit (`goal:quality`) | Portable skill | Run inside an OS-enforced sandbox |
| [`skylos`](https://github.com/duriantaco/skylos) (Apache-2.0, `RUN`) | Python repos hide dead code & unused symbols | Read-only Python scanner beside `knip` (`goal:speed`) | `pip install skylos` (all 6 CLIs) | Verify dynamic refs before deleting |
| [`modern-web-guidance`](https://github.com/GoogleChrome/modern-web-guidance) (Apache-2.0, `MEASURED`) | Web/extension UIs use obsolete platform APIs | Offline `guides/` Markdown reference (`goal:quality`) | Offline `guides/` or telemetry opt-out | Opt out of npm CLI default telemetry |
| [`hallmark`](https://github.com/Nutlope/hallmark) (MIT, `MEASURED`) | Full redesigns drop existing marketing content | `--before`/`--kept` preservation (`goal:quality`) | Portable skill / CLI | Greenfield marketing/editorial pages |
| [`ui-ux-pro-max`](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) (MIT, `MEASURED`) | Native mobile/desktop UIs fall outside web CSS | SwiftUI, React Native, Flutter, Compose, WPF, WinUI, Avalonia guidance (`goal:quality`) | Portable skill | Skip on backend-only repos |
| [`gepa`](https://github.com/gepa-ai/gepa) (MIT, `RUN`) | Hand-tuning descriptions plateaus quickly | Offline evolutionary optimizer for scorable prompts/skills (`goal:quality`, `goal:speed`) | `pip install gepa` | Requires objective offline eval + API spend |

### Spec Review, Compiled Guardrails, Codemods & Minimalism (Wave 4A)

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`elephant-goldfish-model`](https://github.com/google/elephant-goldfish-model) (Apache-2.0, `MEASURED`) | Non-trivial Markdown design specs and PRDs accumulate unchallenged assumptions and structural gaps before code is written; PR diff reviewers only run after coding | 5-stage fresh-context "Goldfish" spec review + `egm-drift-report` catches specification defects before coding starts (`goal:quality`, `goal:speed`) | Complete plugin across `claude`, `codex`, `agy`, `opencode`, `omp` (skill-only install breaks `agents/` and `resources/` lookups) | Requires a host with fresh-context subagents; fallback: self-review + `review` Spec conformance pass |
| [`ratchet`](https://github.com/itsthecsguy/ratchet) (MIT, `MEASURED`) | Prose guardrails in `CLAUDE.md`, `AGENTS.md`, and `SKILL.md` rely on voluntary agent compliance and silently degrade over long sessions | Compiles prose rules into a ~5 MB zero-LLM/zero-network Rust `PreToolUse` hook with `fix:` replacements — measured 3/3 lint defects (0 FP) and 14/14 hook deny/allow (`goal:quality`, `goal:autonomy`) | Native Rust binary (`ratchet lint` / `ratchet setup`) across all 6 CLIs | Complements `agentlint` (lint-only) and `cc-safety-net` (fixed destructive-command list); fallback: harness permission rules + `tools/lint.py` |
| [`gitingest`](https://github.com/coderamp-labs/gitingest) (MIT, `MEASURED`) | External defect handoffs and upstream repo inspections need a single prompt-ready text digest without leaking secrets | Measured out-of-the-box secret exclusion plus instant public-repo `hub→ingest` URL trick (`goal:speed`, `goal:quality`) | `pip install gitingest` (CLI across all 6 CLIs) | Overlaps `repomix` — install one serializer, not both (`gitingest` for URL trick + default secret hygiene, `repomix` for heavy config/formatting control); quiet logger in scripts; fallback: targeted `git diff` / file excerpts |
| [`ts-morph`](https://github.com/dsherret/ts-morph) (MIT, `RUN`) | Large TypeScript/JavaScript structural refactors and multi-file codemods are error-prone via regex/text edits and slow turn-by-turn | Deterministic TypeScript Compiler API wrapper for repeatable AST codemods verified on real JS/TS sources (`goal:quality`, `goal:speed`) | `npm install -D ts-morph` (Node/TS repos across all 6 CLIs) | TS/JS repos only; pairs with `serena` (interactive LSP edits) for batch transforms; fallback: manual/LSP edits + test suite |
| [`ponytail`](https://github.com/DietrichGebert/ponytail) (MIT, `MEASURED`) | `lean` cuts bloat after code exists; agents that habitually over-build benefit from a preventive minimalism ruleset before writing code | Measured across 30 hidden-test coding runs to curb speculative abstractions and unrequested complexity (`goal:quality`, `goal:speed`) | Portable skill / Claude Code plugin across harnesses | `SessionStart` hook carries per-session context tax — adopt only when over-engineering is an observed habit; fallback: `lean` + `tools/lean_markers.py` |
| [`agentskills`](https://github.com/agentskills/agentskills) (Apache-2.0, `ADOPT` reference) | Cross-harness skills need a single authoritative format spec when authoring or porting `SKILL.md` frontmatter and directory conventions | Canonical open `SKILL.md` specification (`agentskills.io`) prevents harness-specific format drift (`goal:quality`) | Reference spec (nothing to install) | Reference only; fallback: `docs/pipeline-protocol.md` + `tools/lint.py` |

### Memory, Cost Control, Browser & Observability (Wave 4B)

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`hindsight`](https://github.com/hindsightai/hindsight) (MIT, `MEASURED`) | `claude-mem` is Claude Code-only; teams running `codex`, `agy`, `opencode`, or `omp` lack cross-harness persistent semantic memory and conflict-detecting reflection | Postgres (`pg0`+`pgvector`) retain/recall/reflect memory server across 24 harnesses; measured 22/25 @1 and 24/25 @3 recall (vs 16/25 keyword scan) and flagged contradictory facts on reflect (`goal:speed`, `goal:quality`) | `pip install hindsight-all` or Docker (MCP + 24-harness wrapper) | Heavy local footprint (~1.4 GB + embedded Postgres); keep `docs/kb/` authoritative and prefer `claude-mem` if Claude-Code-only; fallback: `tools/kb.py` |
| [`agentmemory`](https://github.com/rohitg00/agentmemory) (Apache-2.0, `MEASURED`) | Teams wanting cross-harness MCP persistent memory without Hindsight's Postgres/Docker footprint need a lighter Node engine | Hybrid BM25 + free on-device embeddings + knowledge-graph RRF retrieval over MCP with zero paid LLM API (`goal:speed`, `goal:quality`) | `npm install @agentmemory/agentmemory` (MCP server) | Keyless BM25 matches grep (enable on-device embeddings for semantic recall); `docs/kb/` stays authoritative; fallback: `tools/kb.py` |
| [`TokenEconomizer`](https://github.com/microsoft/TokenEconomizer) (MIT, `RUN`) | Repeated sessions in the same repo re-discover environment quirks, keep unused tool schemas loaded, and spin in failure loops — orthogonal to inline output compression (`headroom`) | Zero-dependency Python 3.10+ stdlib-only plugin for `envfacts` micro-skills, tool pruning, and per-turn failure-loop intervention nudges (`goal:speed`, `goal:autonomy`) | Python 3.10+ plugin (`claude`, `codex`, Copilot CLI) | Local state under `~/.tokeneconomizer` (`0o700`), hooks fail open; review generated `envfacts`; fallback: `docs/kb/` + `autorun` stop rules |
| [`agent-browser`](https://github.com/vercel-labs/agent-browser) (Apache-2.0, `RUN`) | Shell-first verification and demo flows want terse one-shot browser commands over a persistent Chrome daemon without MCP schema overhead | ~40 terse shell commands (refs, forms, screenshots) over a persistent Chrome daemon (`goal:speed`, `goal:quality`) | `npx agent-browser` / CLI across all 6 CLIs | **Measured caveat:** every pointer action costs ~5.07 s; skip `chat` unless using `AI_GATEWAY_API_KEY`; pick one of `playwright` MCP, `playwright-cli`, or `agent-browser`; fallback: `tools/ui_audit.py` + `NOT RUN` |
| [`claude-hud`](https://github.com/jarrodwatts/claude-hud) (MIT, `RUN`) | Long interactive Claude Code sessions hit compaction and rate limits without live in-pane context awareness | Lightweight stdin-to-stdout statusline HUD showing live context-window fill, active tools, subagents, and rate limits (`goal:speed`) | Claude Code plugin | Claude Code exposes only one `statusLine` slot — adopt only if free; fallback: `/context` + `abtop`/`ccusage` |
| [`roundtable`](https://github.com/Kostakurta8/roundtable) (MIT, `MEASURED`) | Multi-subagent sessions hide how much output and spend came from child subagents vs the main thread during retrospectives | 100% local, read-only session replay and per-agent cost/output breakdown — measured 7/7 exact fixture quantities (`goal:speed`, `goal:quality`) | Local CLI/UI over Claude Code session logs (zero API calls) | Claude Code session log format only; fallback: `ccusage` / `codeburn` |
| [`tokencost`](https://github.com/AgentOps-AI/tokencost) (MIT, `RUN`) | Custom Python LLM pipelines need pre-flight prompt cost estimation before making API calls | Offline token/cost estimation across 400+ models from bundled pricing tables (verified exact to the cent on OpenAI models) (`goal:speed`) | `pip install tokencost` (Python library) | Library only (cannot observe CLI sessions — use `abtop`/`ccusage`); Claude token counting calls Anthropic's remote beta API and requires an API key; fallback: `ccusage` / `codeburn` |
| [`herdr-app`](https://github.com/herdrdev/herdr-app) (Apache-2.0, `RUN`) | Teams supervising multi-harness sessions (`claude`, `codex`, `agy`, `opencode`, `omp`) who want a cross-platform native desktop GUI instead of `tmux`/`claude-squad` | Cross-platform GPUI desktop client (macOS/Linux/Windows+WSL) on `herdr-core` with agent-agnostic status tracking (`goal:autonomy`, `goal:speed`) | Native app + `herdr-core` (`hc`) across harnesses | Set `"telemetry": false` in config; built-in `changes` mod is a read-only diff preview; fallback: `claude-squad` or standard worktrees |

### Reviewed Candidates — Tier 2 (`REVIEW`, pending hands-on run)

These candidates passed source-grounded Safety Gate audits in
`mattbutlerengineering/ai-tooling` (`Evidence: REVIEW`) and fill distinct
gaps, but have not yet been run hands-on to graduate to Tier 1.

| Tool | Why we add it | Concrete benefit (ADR-0135) | Install / CLIs | Cost, caveat & fallback |
| --- | --- | --- | --- | --- |
| [`CodexBar`](https://github.com/steipete/CodexBar) (MIT, `REVIEW`) | Live remote quota windows and reset countdowns are invisible to local-log tools (`ccusage`, `abtop`) | Tracks quota windows, reset countdowns, and balances across 120 AI providers (`goal:speed`) | macOS menu bar / Linux Qt app / `codexbar` CLI | Zero telemetry, **significant credential/Keychain/cookie surface by design**; fallback: `ccusage`/`abtop` |
| [`docling`](https://github.com/docling-project/docling) (MIT, `REVIEW`) | `markitdown` loses layout fidelity on dense multi-column PDFs, tables, and formulas | Structured PDF/OCR extraction into `DoclingDocument` JSON/Markdown (`goal:quality`) | `pip install docling` | Heavy ML/torch/HF model footprint; fallback: `markitdown` |
| [`emilkowalski/skills`](https://github.com/emilkowalski/skills) (MIT, `REVIEW`) | Web motion, gesture physics, and Apple/React Native animation audits fall outside general CSS checks | 23 pure-Markdown skills + 2 cheatsheets (Safety Gate PASS) (`goal:quality`) | `npx skills add emilkowalski/skills` (select non-overlapping skills) | Selectively install to avoid router bloat; fallback: `polish` alone |
| [`crit`](https://github.com/tomasz-tomczyk/crit) (MIT, `REVIEW`) | Reviewing multi-file plans, diffs, and HTML inline in terminals is slow | Standalone Go CLI + browser human-review workbench across `git`/`jj`/`sl` and all 6 CLIs (`goal:quality`, `goal:speed`) | `brew install crit` | Browser UI + local server; fallback: `gh pr diff` / terminal review |
| [`open-code-review`](https://github.com/alibaba/open-code-review) (Apache-2.0, `REVIEW`) | `code-review` and `pr-review-toolkit` are Claude Code-only | Multi-harness Go CLI code-review runner (`ocr`) across `claude`/`codex`/`agy`/`opencode` (`goal:quality`) | `npm install -g @alibaba-group/open-code-review` (`ocr`; `claude`/`codex`/`agy`/`opencode`) | Review-level evidence; fallback: `review` seven passes |
| [`strix`](https://github.com/usestrix/strix) (Apache-2.0, `REVIEW`) | Offensive pentest tooling like `shannon` carries `AGPL-3.0` licensing | Permissive Apache-2.0 active AI pentesting CLI for isolated/disposable staging targets (`goal:quality`) | Python 3.12+ CLI (`strix-agent`) | **Isolated staging only** — never run against production; fallback: `deepsec`/`ghostsecurity/skills` |
| [`code-on-incus`](https://github.com/coipond/coi) (MIT, `REVIEW`) | Autonomous Linux loops need stronger full-VM isolation than process hooks | Go 1.26 Linux Incus full-VM system containers + opt-in active defense (pause/auto-kill), zero telemetry (`goal:autonomy`, `goal:quality`) | Go CLI (`coi`, Linux Incus) | Linux/Incus prerequisite; fallback: `sandcastle` or harness sandbox |
| [`agent-desktop`](https://github.com/vercel-labs/agent-desktop) (Apache-2.0, `REVIEW`) | Browser MCPs cannot automate native macOS/Linux/Windows desktop apps | Pure accessibility-tree (AX/UIA/AT-SPI) GUI automation with zero telemetry and secret-redacted traces (`goal:quality`) | Rust binary / CLI | Use `--stdin` for secrets; avoid unauthenticated `--cdp` on shared hosts; fallback: `NOT RUN` |
| [`herdr`](https://github.com/herdrdev/herdr) (Apache-2.0, `REVIEW`) | Teams want a lightweight Electron-free, `tmux`-free terminal multiplexer with worktrees | Single-binary Rust multiplexer with built-in Git worktrees and 22 agent screen-detection manifests (`goal:autonomy`, `goal:speed`) | Native Rust binary | Review-level evidence; fallback: `claude-squad` or `git worktree` |
| [`t3code`](https://github.com/pingdotgg/t3code) (MIT source, `REVIEW`) | Local TUIs cannot monitor or drive running agents from web or mobile | Multi-surface control plane (desktop/web/iOS/Android + headless `t3` server) with DPoP-scoped auth (`goal:autonomy`) | Desktop/web/mobile + `t3` server | Default-on `minimal` telemetry, Electron/cloud relay surface, brand trademark policy; fallback: `claude-squad` |
| [`xerj`](https://github.com/xerj-org/xerj) (Apache-2.0 engine, `REVIEW`) | Large multi-format repos (code, docs, logs, PDFs, SQLite) need unified local hybrid search | Single-binary Rust search engine & MCP server with explicit egress discipline (`goal:speed`) | Native Rust binary / MCP | Set `XERJ_DISABLE_FEEDBACK=true`; release-only Query-1/1.5 model crates are proprietary; fallback: `ripwire`/`codegraph` |

## Names that belong to someone else

Many tools above share a name with an unrelated package. Install only from
the command in the row, or from the linked repository when the row gives
none; never guess `npx <name>` or `pip install <name>`.

On 2026-12-27 nothing in the registries tied these packages to the linked
repository. A name missing here has not been vouched for.

- On npm: `agentlint`, `archify`, `claude-hud`, `claude-squad`,
  `code-review`, `codegraph`, `context7`, `crit`, `fastmcp`,
  `github-mcp-server`, `graphify`, `gstack`, `hallmark`, `headroom`,
  `hindsight`, `markitdown`, `nono`, `orca`, `ponytail`, `ratchet`,
  `roundtable`, `sandcastle`, `serena`, `strix`, `tokencost`.
- On PyPI: `agent-desktop`, `agentmemory`, `ccusage`, `claude-mem`,
  `code-review`, `codegraph`, `crit`, `github-mcp-server`, `gstack`,
  `hallmark`, `headroom`, `hindsight`, `knip`, `nono`, `orca`, `ponytail`,
  `ratchet`, `repomix`, `roundtable`, `sandcastle`, `serena`, `strix`.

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
| `OpenSpec`, `software-factory-plugin` | Overlapping spec/SDLC frameworks that duplicate `idea-to-prod`'s own stage pipeline and living-spec artifact ownership. |
| `documentation-writer` | Overlaps `documentation-and-adrs` (the chosen Diátaxis/ADR companion pick). |
| `verification-before-completion` | Iron-law fresh-verification discipline is already built natively into `implement` and `verify` (measured narrow gain only on smaller Haiku-class models at ~16% extra spend). |
| `cmux` | Split license (`GPL-3.0-or-later` app + `BUSL-1.1` server) and macOS-only; prefer MIT `claude-squad` or Apache-2.0 `herdr-app`. |
| `openwork` | Split license (MIT core + source-available `ee/` control plane); prefer pure-MIT `opencode` for coding fleets. |
| `FreeHand` | Standalone experimental coding-agent harness rather than a companion tool for `idea-to-prod` skills. |
| `herdr-over9k` | Niche layout/mod bundle tied to `herdr` 1.x with platform-specific caveats (Linux `/proc` gaps on macOS, silent Superwhisper auto-hook). |
| `awesome-claude-code` | `CC-BY-NC-ND-4.0` license; pointer list only, not an installable companion tool. |
| `lightpanda` | `AGPL-3.0` license, default-on telemetry, and text-only layout. |
| `deepseek-harness`, `earendil-works/pi` | Standalone coding-agent harnesses rather than companion tools for `idea-to-prod` skills. |
| `paperclip` | Heavy general AI-company control plane — excessive bloat for dev-only loops. |
| `awesome-design-md` | Visual moodboard only; 50/124 sheets declare `getdesign.md` license and 14/99 primary buttons fail WCAG AA. |
