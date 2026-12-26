# A readable design is derived from architecture.md

- Status: provisional
- Date: 2026-12-25

## Context

`architecture.md` is written for implementers (ADR-0148). The owner asked for
a version a person can read on the web
(mattbutlerengineering/mattbutlerengineering#13964). That repo's website half
(its PR #13969) publishes committed Markdown and defines the format.

## Decision

1. In a repo that publishes readable designs, Architect also writes one. It is
   derived from the artifacts and is not a run artifact: nothing routes on it.
   This amends ADR-0148's "one file" rule by this one derived file.
2. The publishing repo's README owns the format and commands;
   `skills/architect/references/readable-design.md` owns when and what.
3. A private repo or sensitive detail needs the owner's explicit yes.
4. A change to `architecture.md` updates the readable file in the same commit.

## Not settled

Whether designs from public repos that do not publish should be published
without being asked. Until the owner says, they are not.

## Alternatives that lost

- A second section or file of record: two sources of truth.
- A generator script: plain-language rewriting is not mechanical.

## Consequences

- Metric (ADR-0135): lead time, as far as the owner judges a design sooner.
  Not measured; if the pages go unread, remove the step.
- Only an in-repo source is checked for staleness, by the publishing repo.
