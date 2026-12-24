# Recommended Companion Tools

Friction-indexed catalog of optional, Tier-1 verified companion tools
evaluated in `mattbutlerengineering/ai-tooling` (`MEASURED` or `RUN`
evidence only). Every `idea-to-prod` skill works on a bare install
without any tool on this page.

**The bar stays friction, not presence.** Recommend a tool here only
when Step 2 located concrete friction in the target repo that matches
its trigger — never because a marker file exists or because a tool is
popular. Check [`cli-surfaces.md`](cli-surfaces.md) before emitting a
config snippet for a target CLI, and never embed secret values.

## Plan, Architect, and Implement (code intelligence & docs)

| Tool | Category | Friction trigger | Why add it | Benefit (evidence & ADR-0135 metric) | Target CLIs / install | Cost & failure mode |
| --- | --- | --- | --- | --- | --- | --- |
| [`context7`](https://github.com/upstash/context7) (MIT, `RUN`) | MCP server | Agents invent deprecated or wrong API signatures for fast-moving libraries/frameworks | Fetches live, version-specific documentation instead of relying on stale training weights | Fewer compile/runtime API-mismatch fixes (`goal:quality`) | MCP: `claude`, `codex`, `agy`, `opencode` (`https://mcp.context7.com/sse`) | Network dependency + MCP schema tokens in every turn; silently stale if library isn't indexed |
| [`codegraph`](https://github.com/colbymchenry/codegraph) (MIT, `MEASURED`) | MCP server | Agents repeatedly read entire files or grep blindly to trace callers and module boundaries | Maintains a structural code-intelligence graph for targeted queries | Cuts context reads and speeds navigation (`goal:speed`) | `npm install -g @colbymchenry/codegraph` (MCP auto-wire on `claude`; verify others) | Index/sync overhead + MCP schema tokens; stale index misleads callers if watcher stops |
| [`ripwire`](https://github.com/redhat-et/ripwire) (Apache-2.0, `MEASURED`) | CLI / MCP | Same structural-navigation friction where MCP servers or Node dependencies are unwanted | Zero-dep C++23 CLI-first alternative/complement to `codegraph` with explicit uncertainty flags | 96–99.9% byte reduction measured; honest `counts_floor`/`unproven` flags prevent silent under-counting (`goal:speed`, `goal:quality`) | Local binary / CLI across all 6 CLIs | Requires building or installing native binary; check language coverage before recommending |
| [`serena`](https://github.com/oraios/serena) (MIT, `MEASURED`) | MCP server | Heavy cross-file symbol renames or type-aware refactors break text-search edits | Adds LSP-backed symbol retrieval and surgical refactoring | Safer multi-file refactors with fewer missed call sites (`goal:quality`, `goal:speed`) | `uvx --from git+https://github.com/oraios/serena serena start-mcp-server` (scope per-project) | Heavy LSP startup + schema tokens; keep `execute_shell_command` off where harness already has shell |
| [`markitdown`](https://github.com/microsoft/markitdown) (MIT, `MEASURED`) | CLI / MCP | Requirements, specs, or architecture notes arrive as PDFs, Office docs, images, or HTML that agents cannot read cleanly | Converts binary documents into clean Markdown on demand | Lets agents consume real specs directly without manual copy-paste (`goal:speed`, `goal:autonomy`) | `pip install 'markitdown[all]'` across all 6 CLIs | Large optional dependency footprint; OCR/layout loss on complex tables (spot-check numbers) |

## Verify, Polish, and Review (quality & security)

| Tool | Category | Friction trigger | Why add it | Benefit (evidence & ADR-0135 metric) | Target CLIs / install | Cost & failure mode |
| --- | --- | --- | --- | --- | --- | --- |
| [`playwright` MCP](https://github.com/microsoft/playwright-mcp) (Apache-2.0, `RUN`) | MCP server | `ux: required` runs ship without live viewport, keyboard, focus, or `axe` evidence | Drives a real browser using text accessibility snapshots instead of screenshot guessing | Lower per-action token cost than screenshots; real DOM/keyboard/a11y verification (`goal:quality`) | MCP: `npx @playwright/mcp@latest` (`claude`, `codex`, `agy`, `opencode`) | Browser binary download + MCP schema tokens; flaky selectors or missing headless libs in CI |
| [`stryker-js`](https://github.com/stryker-mutator/stryker-js) (Apache-2.0, `RUN`) | Drift detector (CLI) | JS/TS suites hit high coverage yet regressions slip past assertions that never fail | Runs mutation testing to prove tests actually catch behavior changes | Exposes vacuous tests before merge (`goal:quality`) | `npm install -D @stryker-mutator/core` across all 6 CLIs | Slow on full repos — scope to critical modules or changed files |
| [`security-guidance`](https://github.com/anthropics/claude-plugins-official) (`MEASURED`) | Plugin | Repeated security review catches on injection, unsafe patterns, or secrets in diffs | First-party in-loop regex + LLM diff + commit-time cross-file security checks | Catches security issues before output leaves the implement loop (`goal:quality`) | Claude Code plugin (`security-guidance@claude-plugins-official`) | Claude Code only; regex heuristics can produce false positives on fixtures/docs |
| [`deepsec`](https://github.com/vercel-labs/deepsec) (Apache-2.0, `RUN`) | Drift detector (CLI) | Non-Claude harnesses or multi-language repos need repeatable static security scanning before review/ship | Portable static scanner with 198 matchers and 1,847 self-tests (5/5 TP, 0/4 FP in evaluation) | Multi-harness security coverage without plugin lock-in (`goal:quality`) | CLI across all 6 CLIs | Static patterns miss business-logic auth flaws; never replaces manual Security pass |
| [`web-quality-skills`](https://github.com/addyosmani/web-quality-skills) (MIT, `MEASURED`) | Skill | Web/UI repos repeatedly miss Core Web Vitals, SEO, perf, or extended WCAG checks after baseline polish | Adds specialized web quality audit playbooks alongside `polish` | Deeper web/UI checks beyond the 6-item accessibility floor (`goal:quality`) | `npx skills add addyosmani/web-quality-skills -g` (portable `SKILL.md`) | Router namespace cost — install only on web/UI repos |
| [`SkillSpector`](https://github.com/NVIDIA/SkillSpector) (Apache-2.0, `MEASURED`) | Drift detector (CLI) | Repo installs or vendors third-party skills/prompts without vetting for prompt injection | Scans skill folders for prompt-injection and supply-chain payloads before activation | Reduces prompt-injection risk when adopting external skills (`goal:quality`) | `git clone https://github.com/NVIDIA/SkillSpector` (no PyPI package) | Extra vetting step + manual clone; heuristic false positives on security-example text |

## Ship, Operate, Outer Loop, and Research

| Tool | Category | Friction trigger | Why add it | Benefit (evidence & ADR-0135 metric) | Target CLIs / install | Cost & failure mode |
| --- | --- | --- | --- | --- | --- | --- |
| [`github-mcp-server`](https://github.com/github/github-mcp-server) (MIT, `MEASURED`) | MCP server | Ad-hoc GitHub API shell scripts diverge, or a headless/restricted environment lacks authenticated `gh` CLI | Official GitHub MCP covering repos, issues, PRs, Actions, and search | Consistent typed API surface when `gh` is unavailable (`goal:autonomy`) | Remote/local MCP (`claude`, `codex`, `agy`, `opencode`) | Auth surface (`GITHUB_TOKEN` env var; never inline) + schema tokens — prefer `gh` CLI when already installed and authenticated |
| [`claude-code-action`](https://github.com/anthropics/claude-code-action) (MIT, `RUN`) | Drift detector / CI workflow | PRs wait on human reviewers for routine triage, small fixes, or review comments | Runs async `@claude` PR/issue review and fixes inside GitHub Actions | Cuts PR turnaround time without local sessions (`goal:autonomy`, `goal:speed`) | GitHub Actions workflow across all repos | API spend + CI secret management (`ANTHROPIC_API_KEY` or OIDC); avoid granting broad push permissions on untrusted forks |
| [`resolving-merge-conflicts`](https://github.com/mattpocock/skills) (MIT, `MEASURED`) | Skill | Rebase/merge conflicts keep losing one side's intent or skipping post-resolution checks | Structured intent-preserving resolution: trace both sides, resolve, re-run checks | Fewer broken merges during parallel worktree work (`goal:quality`) | `npx skills add mattpocock/skills@resolving-merge-conflicts -g` | Small router namespace cost; still requires running the repo's real test suite |
| [`ccusage`](https://github.com/ccusage/ccusage) (MIT, `MEASURED`) | CLI (outer loop) | Retrospectives guess token/cost impact instead of citing actual session spend | Parses local coding-agent session logs into daily/session/model token and cost reports | Gives `operate` objective spend data beside lead time (`goal:speed`) | `npx ccusage@latest` across local log-producing CLIs | Reads local logs only; pricing estimates drift when model rates change |
| [`abtop`](https://github.com/graykode/abtop) (MIT, `MEASURED`) | CLI (outer loop) | Comparing efficiency across concurrent agent runs requires digging through logs after the fact | Live terminal TUI tracking token burn and cost across active sessions | Spots runaway sessions before budget burns (`goal:speed`) | Native release binary (local interactive terminal) | Interactive only; no value in headless CI |
| [`headroom`](https://github.com/headroomlabs-ai/headroom) (`MEASURED`) | Proxy / CLI | Massive test logs, JSON payloads, or command outputs repeatedly overflow agent context windows | Compresses verbose tool output before it reaches the model | Preserves context headroom and cuts input tokens without changing prose voice (`goal:speed`, `goal:autonomy`) | `pip install "headroom-ai[all]"` or `npm install headroom-ai` | Extra runtime layer; aggressive compression can drop rare error lines — inspect raw output when debugging |
| [`claude-squad`](https://github.com/smtg-ai/claude-squad) (MIT, `RUN`) | CLI (multi-session) | Supervising several parallel worktree agent sessions across raw terminal tabs causes dropped reviews or lost state | Terminal TUI wrapping parallel agent sessions in isolated worktrees | Interactive visibility for concurrent runs (`goal:autonomy`) | `go install github.com/smtg-ai/claude-squad@latest` | Requires Go + interactive TTY; redundant if the harness already isolates and monitors workers |
| [`last30days`](https://github.com/mvanhorn/last30days-skill) (MIT, `MEASURED`) | Skill | Teams keep evaluating stale 6-month-old tool practices when deciding what automation to add | Engagement-weighted research across recent community posts and releases | Optional fifth recon source in `automate` Step 2 (`goal:quality`) | `npx skills add mvanhorn/last30days-skill -g` | Network-bound and credit-consuming; popularity never substitutes for located repo friction |

## Deliberately excluded (do not recommend)

Do not recommend these tools in `automate` reports without new evidence
reversing the reason below:

| Tool / group | Why excluded |
| --- | --- |
| `beads` | Retired as an issue tracker in `idea-to-prod` repos — GitHub issues are the only tracker (ADR-0083). |
| `GSD`, `feature-dev`, `agent-skills`, `superpowers`, `spec-kit` | Full lifecycle/spec frameworks that duplicate `idea-to-prod`'s own stage pipeline and split artifact ownership. |
| `caveman` | Prose output brevity is already covered natively by `house-voice` (without extra plugin install). |
| `impeccable` | UI polish moves and anti-tell checks are already restated natively in `polish`. |
| `skill-creator` | Cross-harness skill authoring, description budgets, and skill TDD are already covered natively by `writing-skills`. |
| `CLIProxyAPI` | High-risk: embeds upstream CLI OAuth IDs, spoofs TLS fingerprints, and fails open when `host`/`api-keys` are empty. |
| `crush` | `FSL-1.1-MIT` source-available license, default-on PostHog telemetry, and no workspace-trust gate before plugins/rc files. |
| `shannon` | `AGPL-3.0` license; avoid recommending copyleft offensive tooling by default. |
| `ego-lite` | Closed-source Chromium fork; unsigned DMG strips quarantine; shared cookie jar with no CDP denylist. |
| `stagehand` | Undocumented opt-out PostHog telemetry and silent cloud promotion when `BROWSERBASE_API_KEY` is set. |
| `vet` v0.2.16 | Observed silent fail-open Codex parser bug (exited `0` on 5/5 planted defects). |
| `knip` (as a blind CI gate) | Declined as a gate — zero-config runs flagged `.claude/settings.json` hook commands and dynamic `safeRequire` paths as unused (56% of flagged files were false positives). May only appear as an optional, configured TS-repo sweep hint in `lean`. |
