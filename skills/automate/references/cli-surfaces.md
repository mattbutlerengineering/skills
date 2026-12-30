# CLI capability and surface map

Reference for tailoring every recommendation in `automate` to the target
CLI(s) — **Claude Code (`claude`)**, **Codex (`codex`)**, **Antigravity
(`agy`)**, **OpenCode (`opencode`)**, **oh-my-pi (`omp`)**, and **Grok
(`grok`)**. Repo-verified facts descend from
`docs/harnesses.md` and ADRs 0027, 0076,
0120, and 0144; upstream-reported quirks descend from
`docs/kb/firstmate-evaluation.md`
and are labeled as such because they are not locally reproduced here.

Never recommend a primitive a target CLI lacks without naming the fallback
in the same row. Never embed secret values in any snippet — name the
environment variable and the store it comes from.

## Capability matrix

| Category | Claude Code (`claude`) | Codex (`codex`) | Antigravity (`agy`) | OpenCode (`opencode`) | oh-my-pi (`omp`) | Grok (`grok`) |
| --- | --- | --- | --- | --- | --- | --- |
| **Instructions** | `CLAUDE.md`, `.claude/rules/*.md` | `AGENTS.md` | `AGENTS.md`, `GEMINI.md`, `.agents/rules/*.md` | `AGENTS.md` | `AGENTS.md` | `AGENTS.md`, `CLAUDE.md` |
| **Invocation** | `/<skill>`, `/idea-to-prod:<skill>` | `$<skill>` (pick from `/skills`) | `/<skill>` | `/<skill>` or skill name (no plugin prefix) | `/skill:<skill>` | `/<skill>`, `/idea-to-prod:<skill>` |
| **Hooks** | `.claude/settings.json`, `settings.local.json`, `~/.claude/settings.json` | `.codex/hooks.json`, `.codex/config.toml` `[hooks]` (`notify` works only in `~/.codex/config.toml`) | `.agents/hooks.json`, plugin root `hooks.json`, `~/.gemini/config/hooks.json` | `.opencode/plugins/*` (TS/JS plugin hooks) | `.pi/*`, `.omp/*` (no Claude-style `settings.json` hooks) | Inherits `.claude-plugin/` surface; verify hook support on installed CLI |
| **Subagents** | `.claude/agents/*.md` (frontmatter `name:` required) | `.codex/agents/*.toml` (or `codex exec` in a worktree) | Dynamic via `invoke_subagent` (`Workspace: "share"` / `"branch"`) | `.opencode/agents/*.md` | `task` / `todo` / `bash` tools (fallback, no `.claude/agents/`) | Verify subagent file discovery before recommending |
| **Skills** | `skills/*/SKILL.md`, `.claude/skills/*/SKILL.md` | `skills/*/SKILL.md` (through a plugin), `.agents/skills/*/SKILL.md` | `skills/*/SKILL.md`, `.agents/skills/*/SKILL.md` | `.opencode/skills/*/SKILL.md`, `.agents/skills/*/SKILL.md` (via `npx` bundle) | `package.json` `pi.skills`, `.pi/skills/`, `.omp/skills/` | `skills/*/SKILL.md` via `.claude-plugin/` |
| **Plugins** | `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` | `.codex-plugin/plugin.json`, `.agents/plugins/marketplace.json` | `.antigravity-plugin/plugin.json` (no `experimental` key) | Standalone `npx` bundle (`idea-to-prod-runtime`), `.opencode/plugins/*` | Root `package.json` (`private: true`, keyword `pi-package`, `pi.skills`) | `.claude-plugin/plugin.json` and `marketplace.json` (no `.grok-plugin/`) |
| **MCP servers** | `.mcp.json` (project), `~/.claude.json` (yours); never `.claude/settings.json` | `.codex/config.toml` `[mcp_servers.<name>]` | `.agents/mcp_config.json` `mcpServers` | `opencode.json` / `opencode.jsonc` `mcp.servers` (V1: `mcp`) | `.omp/mcp.json`, or a root `mcp.json` / `.mcp.json` | Verify MCP config surface on installed `grok` version |
| **Drift detectors** | CI / `Makefile` / `scripts/` (CLI-neutral) | CI / `Makefile` / `scripts/` (CLI-neutral) | CI / `Makefile` / `scripts/` (CLI-neutral) | CI / `Makefile` / `scripts/` (CLI-neutral) | CI / `Makefile` / `scripts/` (CLI-neutral) | CI / `Makefile` / `scripts/` (CLI-neutral) |

## Minimal config snippets (copy-pasteable, zero secrets)

Use these shapes when populating a recommendation's **Config snippet**
field after friction is evidenced. Substitute the repo's real command and
env var names; never put token values in config files.

### Claude Code (`.claude/settings.json` / `.mcp.json`)

```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Edit|Write",
        "hooks": [{ "type": "command", "command": "FILE=$(jq -r .tool_input.file_path) || exit 2; case \"$FILE\" in *.py) ruff check -- \"$FILE\" >&2 || exit 2 ;; esac" }]
      }
    ]
  }
}
```

The edited file's path arrives as JSON on stdin, never as an argument.
Exit code 2 shows stderr to Claude; any other failure does not reach it.
Do not pass the path through a `make` variable: `make` expands `$(…)` in a
file name and runs it.

```json
{
  "mcpServers": {
    "example": {
      "command": "uvx",
      "args": ["example-mcp"],
      "env": { "EXAMPLE_TOKEN": "${EXAMPLE_TOKEN}" }
    }
  }
}
```

### Codex (`.codex/config.toml` / `.codex/hooks.json`)

```toml
[mcp_servers.example]
command = "uvx"
args = ["example-mcp"]
env_vars = ["EXAMPLE_TOKEN"]
```

```json
{
  "hooks": {
    "Stop": [
      {
        "hooks": [{ "type": "command", "command": "make -C \"$(git rev-parse --show-toplevel)\" check >&2 && echo '{}' || exit 2" }]
      }
    ]
  }
}
```

A Codex Stop hook that exits 0 may print only JSON, so plain `make check`
output is invalid. It runs in the session's directory, which may not be the
repository root. Exit code 2 makes Codex continue, with stderr as the
reason; a check that can never pass keeps it going, so read
`stop_hook_active` from stdin where that is possible. Codex loads a
project's `.codex/` files only after the project is trusted.

### Antigravity (`.agents/hooks.json` / `.agents/mcp_config.json`)

Do **not** include a top-level `version`, `$schema`, or `hooks` wrapper in
`.agents/hooks.json` — every top-level key is a hook name you choose, with
its events inside:

```json
{
  "check": {
    "Stop": [
      { "type": "command", "command": "make -C .. check >&2 && echo '{}' || echo '{\"decision\": \"continue\", \"reason\": \"make check fails\"}'" }
    ]
  }
}
```

`Stop` takes its commands directly; `PreToolUse` and `PostToolUse` need a
`matcher` and a nested `hooks` list. A command runs from `.agents/`, hence
`make -C ..`, and must exit 0 and print JSON: a failing exit code is logged
and ignored. A check that can never pass keeps the agent going here too.

```json
{
  "mcpServers": {
    "example": {
      "command": "uvx",
      "args": ["example-mcp"],
      "env": { "EXAMPLE_TOKEN": "${EXAMPLE_TOKEN}" }
    }
  }
}
```

### OpenCode (`opencode.json` or `opencode.jsonc`)

```jsonc
{
  // Local stdio MCP server — keep secret values in the shell environment.
  "mcp": {
    "servers": {
      "example": {
        "type": "local",
        "command": ["uvx", "example-mcp"],
        "environment": { "EXAMPLE_TOKEN": "{env:EXAMPLE_TOKEN}" }
      }
    }
  }
}
```

This is the V2 layout. On V1, put `example` directly under `mcp`.

### oh-my-pi (`package.json`)

```json
{
  "private": true,
  "keywords": ["pi-package"],
  "pi": {
    "skills": ["./skills"]
  }
}
```

### Grok (`.claude-plugin/marketplace.json`)

Grok reads `.claude-plugin/plugin.json` and `marketplace.json` directly
(ADR-0076) — do not recommend a duplicate `.grok-plugin/` directory.

## Known traps and unsupported-primitive fallbacks

Separate **repo-verified facts** from **upstream-reported quirks** (not
locally reproduced in this repo):

| CLI | Trap / quirk | Source | Fallback / fix |
| --- | --- | --- | --- |
| `claude` | Agent `.md` without frontmatter `name:` is silently inert | Repo fact (`catalog.md`, `automate_scan.py`) | Add `name:` in frontmatter; no restart is needed, except under an `--add-dir` directory or after `--disable-slash-commands` |
| `claude` | `mcpServers` in `.claude/settings.json` is never read | Claude Code docs (`automate_scan.py` flags it) | Move the servers to `.mcp.json` |
| `claude` | Interactive trust / `CLAUDE.md` imports / bypass dialogs are not suppressed by `--dangerously-skip-permissions` in TTY mode; `skillListingBudgetFraction` defaults to `0.01` | Upstream-reported (`firstmate-evaluation.md`) | Keep `SKILL.md` descriptions under 300 chars; document non-interactive CI flags |
| `codex` | `/<skill>` rejected in favor of `$<skill>`; hook-trust modal requires interactive review; hooks run in the session's directory without `CODEX_PROJECT_DIR` / `CODEX_WORKSPACE_ROOT` / `CODEX_CWD` | Upstream-reported (`firstmate-evaluation.md`); hook directory from the Codex docs | Use `$<skill>` in prose; find the repo root with `git rev-parse --show-toplevel` in hooks |
| `agy` | `.agents/hooks.json` treats every top-level key as a hook spec (extra `version` key disables the file); an event such as `Stop` at the top level is read as a hook name | Upstream-reported (`firstmate-evaluation.md`) | Remove `version` / `$schema` / `hooks` wrapper keys and put events under a hook name (`automate_scan.py` flags these) |
| `agy` | `.antigravity-plugin/plugin.json` forbids Claude Code's `experimental` key | Repo fact (ADR-0144, `check_antigravity_plugin`) | Omit `experimental`; keep metadata in lockstep |
| `opencode` | No `/idea-to-prod:<skill>` plugin prefix; standalone `npx` bundle needs sibling `idea-to-prod-runtime` | Repo fact (ADR-0120, `docs/harnesses.md`) | Use bare skill names; keep runtime skill beside installed skills; put hooks in `.opencode/plugins/` or CI |
| `opencode` | A `shell` deny does not cover `opencode://` API requests from Code Mode, and an agent that denies `execute` loses web fetching (2.7.0) | Upstream release notes (`docs/harnesses.md`) | Add an `opencode_api` deny to a locked-down agent's `permissions`; allow `execute` where it must fetch |
| `omp` | Description limit is **1,024 UTF-8 bytes** (not just chars); `skill://` links fail outside `omp` | Repo fact (ADR-0027, `check_harness_portability`) | Check byte length; never emit `skill://` in shared skill prose |
| `omp` | Lacks `.claude/agents/*.md` and `.claude/settings.json` hook registries | Repo fact (`docs/harnesses.md`, ADR-0027) | Use `AGENTS.md` + CI/`Makefile` drift detectors or a skill + `task`/`bash` workflow |
| `grok` | Parallel `.grok-plugin/` duplicates `.claude-plugin/` | Repo fact (ADR-0076) | Point to `.claude-plugin/` and keep `marketplace.json` `source` valid |

## Codebase-pattern tailoring (after friction is evidenced)

Once a real friction source from step 2 is located, inspect stack and
marker files (`package.json`, `pyproject.toml`, `go.mod`, `Cargo.toml`,
`Makefile`, CI workflows) only to shape the **concrete command, matcher,
and config path** in the snippet — never to invent a recommendation.
Examples:

- Detected formatter/linter in `pyproject.toml` or `package.json` shapes
  the command inside a hook whose friction is recorded "fix lint" commits.
- Detected `Makefile` target shapes a Stop hook or CI drift check whose
  friction is a documented manual pre-commit step.
- Detected CLI config (`configured` / `installed` in `automate_scan.py`)
  determines which snippet format(s) to emit so the reader gets working
  config for the CLI they actually run.
