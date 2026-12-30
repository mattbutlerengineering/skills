# The fast path reviews what instructs or runs under docs/

- Status: provisional
- Date: 2026-12-30

Amends [ADR-0096](0096-this-repo-opts-in-to-implement-queue-auto-merge-with-a-docs-fast-path.md)
(decision 3, the fast-path rule) and
[ADR-0121](0121-the-fast-path-gates-the-docs-agents-obey.md) (decision 3,
which kept the whole `docs/` prefix low-risk). An agent recommended this
to the Owner in session. The Owner has not answered the question itself;
they allowed the agent to merge its pull requests without asking. So it is
provisional.

## Context

Under `merge: auto`, a pull request that `tools/fast_path.py` calls
low-risk can merge with no review. It called every path under `docs/`
low-risk that is not a gate path. ADR-0121 and ADR-0122 closed that for
the files that agents were found to obey. They did not close it for new
ones:

- A harness loads instruction files by name. `docs/CLAUDE.md` is read by
  an agent that works in `docs/`, and `docs/x/SKILL.md` or
  `docs/.claude/settings.json` can be picked up likewise.
- `docs/` holds things that run: a shell script and an HTML page under
  `docs/launches/`, and `.tape` files that the terminal recorder executes.

No instruction file of that kind exists under `docs/` today. The rule is
about the pull request that would add the first.

## Decision

1. **Low-risk is a list of kinds.** Under `docs/`, only prose, data and
   media count, by file ending: `LOW_RISK_SUFFIXES` in `fast_path.py`.
   Everything else is reviewed: scripts, HTML, YAML, `.tape`, a file with
   no ending.
2. **Known names that a harness, a package manager or a build tool loads
   are reviewed,** in any case and at any depth: `CLAUDE.md`, `AGENTS.md`,
   `GEMINI.md`, `SKILL.md`, `requirements.txt` and the rest of
   `_OBEYED_NAME`, and anything in a folder, or under a name, that begins
   with a dot. The list is by hand: a name missing from it, with a low-risk
   ending, still passes.
3. **They need a review, not a human.** They do not join `gate_paths`, so
   the merge train's gate check does not change.

## Rejected alternatives

- **Add them to `gate_paths`.** A demo tape would then wait for a human.
  An independent review is what the rest of the repository's code gets.
- **An allow-list of prose paths,** which ADR-0121 rejected because it
  would empty the fast path. This list is of kinds of file, not of paths,
  and it asks for a review, not a human. Of the 195 commits on `main`
  that the old rule calls low-risk, 4 would now be reviewed.
- **List the kinds that run.** The next kind nobody thought of would pass
  unreviewed. A list of inert kinds fails the safe way.

## Consequences

- A pull request that adds a launch demo is reviewed. One that changes only
  prose, `docs/kb/`, research, run artifacts, images or video is not
  slowed down.
- A Markdown page can still talk an agent into something. The rule knows
  names and kinds, not content. For the same reason an SVG with a script in
  it is low-risk.

## If rejected

`is_low_risk` goes back to the `docs/` prefix clear of the gate paths, and
both status lines go back.
