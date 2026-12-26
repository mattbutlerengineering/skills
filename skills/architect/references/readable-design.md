# The readable design

A plain-language version of `architecture.md` for a person to read on a
website. `architecture.md` stays the source of truth.

A repo publishes readable designs when it has
`apps/marketing/src/content/designs/README.md`. That README owns the file
name, format, supported Markdown and publishing commands: read it and follow
it. Committing a file there publishes it.

## Whether to write it

| Design comes from                                             | Do                                                             |
| ------------------------------------------------------------- | -------------------------------------------------------------- |
| A public repo that publishes, nothing sensitive in the design | Write it                                                       |
| A private repo, or a design with sensitive detail             | Ask the owner; write it only on an explicit yes                |
| A repo that does not publish                                  | Nothing, unless the owner asks for this design to be published |

Sensitive detail: secrets, unfixed vulnerabilities, personal data, private
repo detail, or anything the owner would not post publicly. With nobody to
ask, write nothing. Whenever you write nothing, say so and why at hand-off.

When the owner asks to publish a design from a repo that does not publish,
write the file in their checkout of the publishing repo, on its own branch
and pull request, using `origin:` as its README describes. `origin:` is
shown publicly: for a private source use a neutral value such as
`a private repository`, unless the owner approves the name. Nothing there
detects a later change to the source.

## What goes in it

Write for someone who will not read `architecture.md`: no `path:line`,
signatures or tables, and no term left unexplained.

- **Problem**: from `prd.md` (maintenance run: `defect.md`).
- **Approach**: the shape of the solution.
- **Decisions**: the main ones, each with what was rejected and why.
- **Acceptance criteria**: what a user can do when it is done. `architecture.md`
  holds only the IDs, so take the meaning from `prd.md` or `defect.md`.

Add nothing the artifacts do not say.

## Keeping it current

Write it after `architecture.md` passes its check. A commit hook may reformat
`architecture.md`, so format it with the repo's formatter before hashing.
Commit it together with the readable file and everything the publishing
README's commands changed (such as the sitemap and slug list), then run that
README's check again on the committed files.

Whenever `architecture.md` changes later, rewrite the affected parts of the
readable file from it and repeat those steps. Re-apply "Whether to write it"
to the changed content: new sensitive detail goes in only on an explicit yes,
and with nobody to ask, leave that detail out. Never edit the readable file on
its own.
