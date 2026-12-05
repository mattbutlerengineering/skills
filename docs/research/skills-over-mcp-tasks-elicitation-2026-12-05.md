# Skills over MCP, tasks and elicitation: do they improve the pipeline?

Research for issue #2401, read 2026-12-05. Verdicts use the four metrics of
ADR-0135: lead time, escape rate, unattended share, overhead ratio.

**Result: no adoption, so no follow-up issues.** One defer, four declines.

| Feature | Verdict | Metric it would move | Why, in one line |
|---|---|---|---|
| Skills over MCP | Defer | None today (candidate: lead time of a fix reaching users) | Not supported in cloud sessions or `claude -p`, where the unattended work runs |
| MCP tasks | Decline | None shown (candidate: lead time) | One-shot `claude -p` and cloud scheduled tasks get no tasks |
| Elicitation | Decline | None (it cannot raise unattended share) | It asks a person; the Conductor already does, and unattended runs cannot answer |
| File uploads | Decline | None | Experimental draft, and the pipeline sends no files to any MCP server |
| Tool search | Decline (nothing to adopt) | None | A client feature, on by default; the plugin ships no MCP server |

## Baseline

The one row in `docs/factory/goal-metrics.jsonl` (2026-11-25, 28 days):
median lead time 0.2 hours, escape rate 0.64, unattended share 0.77,
overhead ratio 0.66 against a target of at most 0.30. Any MCP server built
here would touch no shipped path unless it shipped in the plugin, and would
be new surface to maintain.

## Environment support

From the Claude Code docs. "Not stated" means the pages read did not say.

| Feature | Interactive terminal | `claude -p` | Cloud session | Cloud scheduled task (routine) |
|---|---|---|---|---|
| Skills over MCP | Yes, v2.1.331+, listed models and sign-ins | No | No | No (inferred: it is a cloud session) |
| MCP tasks | Yes, v2.1.304+ | One-shot: no. With stream-json input and `CLAUDE_AUTO_BACKGROUND_TASKS=1`: yes | Connectors only | No |
| Elicitation | Yes (dialog) | Task questions cancel the task; with `--permission-prompts none`, any request no hook answers is cancelled | A card, where one appears | Task questions cannot be answered; plain requests not stated |
| File uploads | Not stated | Not stated | Not stated | Not stated |
| Tool search | On by default | The docs describe its behaviour in `-p` runs | Not stated | Not stated |

The pipeline's unattended work is headless or cloud. A Conductor Worker is
a one-shot `claude -p <brief>` (`tools/conductor_run.py`,
`harness_command`), and the routines under `docs/factory/` are cloud
scheduled tasks.

## Skills over MCP: defer

What the docs establish:

- A server lists skills and serves `SKILL.md` plus supporting files as MCP
  resources, with a SHA-256 manifest. The spec asks servers not to exceed
  512 files or 16 MiB per skill. The extension's proposal (SEP-2640) is
  Final; Claude Code support is public beta.
- Claude Code needs v2.1.331 or later, shows at most 100 skills per server
  (this repo has 31), and does not support MCP skills in cloud sessions,
  `claude -p`, GitHub Actions or the Agent SDK. Team and Enterprise members
  have them off until an organization turns them on. They are also off
  through cloud providers, a custom `ANTHROPIC_BASE_URL`, and with some
  compliance settings.
- A skill's name becomes `<server>:<skill>`. A changed file revokes a
  persisted approval. In auto mode a classifier decides whether a skill
  loads, without reading it.
- Anthropic scans skills only from some connectors, with limits of 100 KB
  per text file and 400 KB per skill.

Replace the plugin? No. Cloud and headless runs would lose the skills.

Complement it? The gain would be freshness: a server updates skills without
the version bump that installed caches wait for (ADR-0095). Against that:

- The skills call shipped Python tools by a path relative to the skill
  directory (`../../tools/`), for example `kb.py`, `board.py` and
  `launch_demo.py`. The extension serves a skill's own directory tree, so
  those paths point outside the skill. Each tool would have to be moved or
  copied into the skills that call it. Whether Claude Code writes served
  files to disk so a script can be run is **unverified**.
- Freshness needs a remote server. A stdio server bundled in the plugin is
  still delivered by the plugin, so it refreshes no sooner. Hosting cost is
  **unverified**: no host was priced.
- A stdlib-only server would hand-implement protocol revision 2026-07-28
  and the extension. The effort is **unverified**; no prototype was built.
- Users would see a second copy of each skill under another name beside the
  plugin's.
- No evidence was gathered that release delay costs anything measurable.

Revisit when both are true: the Claude Code docs list `claude -p` and cloud
sessions as supported, and there is a recorded case of a merged skill fix
reaching users late because of the release PR.

## MCP tasks: decline

- The candidate was a server wrapping slow work (test suite, CI wait,
  review, headless Workers). A call becomes a task only in listed session
  types, and the server decides each time.
- A one-shot `claude -p` run gets no tasks and does not wait for background
  MCP work, so Workers gain nothing. Cloud scheduled tasks get none either,
  and cloud sessions give tasks to claude.ai connectors only, not to
  `.mcp.json` or plugin servers.
- In a terminal, the gain is a call that returns while work continues.
  Claude Code already does this with background Bash commands and
  subagents, which this repo's drivers use. No measurement shows a task
  would finish any of that work sooner: it does not make a test suite or a
  CI run faster. For scale, the full test suite took 49 seconds on one
  development machine on 2026-12-05.
- A task on a remote server outlives the session and can be followed again
  on resume. A stdio server's process stops when Claude Code exits, so
  durability would again need a hosted server.

Revisit only with a measured lead-time loss that traces to a session ending
before its slow work did.

## Elicitation: decline

- Human gates and Conductor asks already reach the Owner through the
  harness's question mechanism, one per turn, and `conductor.py answer`
  records the reply (`skills/conduct/SKILL.md`, step 3). A form from a
  server asks the same person the same question, so unattended share and
  lead time do not change.
- It is not stronger proof of consent: an `Elicitation` hook can accept a
  request with no dialog.
- Unattended, nobody can answer. A task's question cancels the task in
  `claude -p`, without running `Elicitation` hooks. With
  `--permission-prompts none`, an elicitation no hook answers is cancelled.
  What a plain `-p` run without that flag does with a non-task elicitation
  is **unverified**, as is what a routine does with one.
- It would need an MCP server this repo does not have.

## File uploads: decline

The `experimental-ext-file-uploads` repository calls itself an experimental
extension, not part of the MCP specification and not yet proposed as a SEP,
with breaking changes expected; its reference implementation is described
as future. The article says "rolling out soon" with no date. The pipeline's
inputs are repository files that tools read from disk, so there is nothing
to upload. Claude Code's support is **unverified**: the MCP docs page does
not mention it.

## Tool search: decline (nothing to adopt)

Claude Code defers MCP tool definitions by default and loads them on
demand. It is a client behaviour. Its advice to server authors (server
instructions, description limits) has no target here: neither
`.claude-plugin/` manifest declares an MCP server and the repo has no
`.mcp.json`. The article's figure of over 85% context saved is the vendor's
and was not measured here.

## Not verified

- Whether Claude Code materializes MCP skill files so their scripts run.
- Hosting cost, and the effort of a stdlib-only server.
- Non-task elicitation in a plain `claude -p` run and in a routine.
- The client support matrix: its check marks did not survive the markdown
  fetch, so nothing here rests on it.
- The tool search page on platform.claude.com and the connector file docs
  were not read.
- No feature was exercised; every support claim is from documentation.

## Sources

- <https://claude.com/resources/articles/skills-over-mcp-tasks-and-more>
- <https://modelcontextprotocol.io/extensions/skills/overview>
- <https://modelcontextprotocol.io/extensions/tasks/overview>
- <https://modelcontextprotocol.io/extensions/client-matrix.md>
- <https://github.com/modelcontextprotocol/experimental-ext-file-uploads>
- <https://code.claude.com/docs/en/mcp>
- <https://code.claude.com/docs/en/headless>
- <https://code.claude.com/docs/en/hooks>
- <https://code.claude.com/docs/en/routines>
