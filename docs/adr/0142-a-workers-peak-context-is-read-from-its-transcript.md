# A worker's peak context is read from its transcript

- Status: accepted
- Date: 2026-12-05

The implement-queue telemetry row carries `peak_context_tokens` and
`compactions` (#2404), read by `tools/worker_context.py` from the
subagent's transcript. The Agent tool's `totalTokens` and `usage` cover
the final request only, not the whole run
(https://code.claude.com/docs/en/hooks). Without compaction that figure
may already be close to the peak; after one it can sit far below it, and
it counts no compactions. The new fields add information mainly there.
The metric served is escape rate (ADR-0135).

A glob over the transcript directories can match more than one file for
an agent id. The tool takes them all and reports the largest value of
each field, never a sum, since the files may repeat records.

The docs record a `compact_boundary` entry with `preTokens` in subagent
transcripts (https://code.claude.com/docs/en/sub-agents). A `PostCompact`
hook was not used: its documented input carries no token count, and a
hook would have to be installed in every consumer repo. OpenTelemetry
was not used: it needs a collector the queue does not have.

The entry format is internal to Claude Code and may change
(https://code.claude.com/docs/en/sessions), so a transcript the tool
cannot read this way yields empty fields, never zero.

The tool is root-only and imports the mirrored `cli.py` for its guarded
read and JSON-lines walk, which adds the pair (`worker_context`, `cli`)
to ADR-0091's table.
