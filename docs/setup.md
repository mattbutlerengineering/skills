# Setting up a repo

What it takes to initialize the `idea-to-prod` pipeline plugin in a repo
and confirm it works. Repo-agnostic — nothing here is specific to one
project.

> Note: the stamped work-order factory subsystem (`factory-init`,
> `tools/factory/`, `conduct`, and the stamped workflows) was retired
> under [ADR-0145](adr/0145-retire-work-order-factory-subsystem.md).
> Installing the plugin is the complete setup.

## 1. Install the plugin

Follow the harness instructions in the [README](../README.md#install)
(Claude Code, Antigravity, Codex, Grok, oh-my-pi, or `npx skills`).
Every skill works on a bare install — no third-party tools, MCP servers,
or other plugins required.

- [ ] Plugin installed
- [ ] `/next` resolves (Claude Code, Antigravity, Grok), `$next` (Codex),
      or `/skill:next` (omp). On Grok a colliding name is
      `/idea-to-prod:next`.

## 2. Verify the install

Run `/doctor` (or `/idea-to-prod:doctor`) in the target repo. It checks
read-only that every skill resolves, `docs/pipeline-protocol.md` is
readable, any existing run artifacts parse cleanly, and no linked
worktree points `core.hooksPath` at another checkout.

A clean install ends with:

```
doctor: 0 problem(s) — tier 0 ok
```

Confirm both runtime behaviors:

- [ ] `/next` announces the right state (on a repo with no artifacts it
      routes to Idea rather than guessing).
- [ ] Invoking a stage skill directly (`/prd`, `/architect`) offers a
      backfill instead of blocking when its predecessor is missing
      (soft gating, ADR-0005).

## 3. Optional: unattended issue queue (`implement-queue`)

To drain ready GitHub issues in parallel worktrees with independent
review and a serial merge train, create `.claude/implement-queue.md` in
the target repo declaring your queue profile (frontmatter keys and
hooks). See [skills/implement-queue/SKILL.md](../skills/implement-queue/SKILL.md)
for the schema and [profile-migration.md](../skills/implement-queue/references/profile-migration.md)
for the optional hooks (`fast-path`, `changed-files`, `verdict`, `reap`,
`merge-command`).

## 4. Optional: project knowledge base (`knowledge-base`)

To keep non-inferable project facts (invariants, gotchas, ADRs) indexed
inline in `CLAUDE.md` / `AGENTS.md`, invoke `/knowledge-base` to
initialize `docs/kb/` and maintain it with `kb.py index` and `kb.py drift`.

The same skill records decisions (`docs/adr/`) and meeting outcomes
(`docs/meetings/`), and answers "why is this file built this way" with
`trace.py <path>`, which needs full git history (`git fetch --unshallow`).

## 5. Optional: recommended companion tools

Every skill works on a bare install, so nothing extra is required. When you
want faster loops, stronger mechanical evidence, or measured token spend,
see [recommended-tools.md](recommended-tools.md) for Tier-1 verified
companion tools (`context7`, `codegraph`/`ripwire`, `playwright` MCP,
`security-guidance`/`deepsec`, `ccusage`, and more), why each is added,
its measured benefit, multi-CLI setup notes, and deliberate exclusions.
