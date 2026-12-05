#!/usr/bin/env python3
"""worker-context: one subagent's peak context and compaction count, read
from its transcript, for implement-queue's `telemetry` hook (#2404).

    python3 tools/worker_context.py <agent-transcript.jsonl>...

Several files (a glob can match more than one for an agent id) report the
largest value of each field, never a sum.

Prints {"peak_context_tokens": N, "compactions": N}. The peak is the
largest single request's input, cache creation, cache read and output
tokens, or a larger `preTokens` on a `compact_boundary` record. The
transcript entry format is internal to Claude Code and changes between
versions, so a file carrying neither reports null for both, never zero.
Reads only; prints no transcript content. Exit 0 read, 1 no or unreadable
transcript, 2 usage.
"""
import json
import sys

from cli import json_lines, read_file

LABEL = "worker-context"
USAGE = (f"{LABEL}: usage: python3 tools/worker_context.py"
         " <agent-transcript.jsonl>...")
USAGE_FIELDS = ("input_tokens", "cache_creation_input_tokens",
                "cache_read_input_tokens", "output_tokens")


def _count(value):
    return type(value) is int and value >= 0


def _request_tokens(row):
    """The tokens of the request a transcript row records, or None."""
    message = row.get("message")
    usage = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict):
        return None
    counts = [usage[name] for name in USAGE_FIELDS
              if _count(usage.get(name))]
    return sum(counts) if counts else None


def measure(text):
    """The two telemetry fields for one transcript's text."""
    sizes, compactions = [], 0
    for _lineno, row, _error in json_lines(text):
        if not isinstance(row, dict):
            continue
        size = _request_tokens(row)
        if row.get("subtype") == "compact_boundary":
            compactions += 1
            meta = row.get("compactMetadata")
            size = meta.get("preTokens") if isinstance(meta, dict) else None
        if _count(size):
            sizes.append(size)
    seen = bool(sizes or compactions)
    return {"peak_context_tokens": max(sizes, default=None),
            "compactions": compactions if seen else None}


def main(argv):
    if argv in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    if not argv:
        print(USAGE)
        return 2
    reports = []
    for path in argv:
        text, problem = read_file(path, path, str)
        if text is None:
            print(f"{LABEL}: {problem or 'no transcript at ' + path}")
            return 1
        reports.append(measure(text))
    print(json.dumps(_largest(reports)))
    return 0


def _largest(reports):
    """Each field's largest value over the reports, null where all are.
    Never a sum: two files for one agent id may repeat the same records."""
    return {name: max((report[name] for report in reports
                       if report[name] is not None), default=None)
            for name in reports[0]}


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
