#!/usr/bin/env python3
"""eval-append-only: fails a branch that rewrites or deletes an eval record.

`evals/results/` and `plugin-evals/records/` hold dated evidence that is
added to and never changed (ADR-0012, ADR-0019). The tree alone cannot
tell an edited record from a new one, so this reads a diff: the working
tree against the commit where the branch left origin/main (ADR-0151).
Only an added file passes. A rename is reported as a deletion.

A base it cannot find is a problem, never a pass. A record that really is
wrong is superseded by a new dated one.

  python3 tools/eval_append_only.py
"""
import sys

import cli
from knowledge_plane import repo_root

LABEL = "eval-append-only"
BASE = "origin/main"
RECORDS = ("evals/results", "plugin-evals/records")
GIT_TIMEOUT = 60


def check(root, git):
    """Problem strings for every existing record this branch changed."""
    at = ["-C", str(root)]
    try:
        base = git([*at, "merge-base", BASE, "HEAD"]).stdout.strip()
    except cli.CLI_FAILURES as err:
        return [f"{LABEL}: cannot find where this branch left {BASE}:"
                f" {cli.detail(err)} — run `git fetch origin main` (add"
                " --unshallow in a shallow clone)"]
    try:
        out = git([*at, "diff", "--name-status", "-z", "--no-renames",
                   "--diff-filter=a", base, "--", *RECORDS]).stdout
    except cli.CLI_FAILURES as err:
        return [f"{LABEL}: git diff failed: {cli.detail(err)}"]
    fields = out.split("\0")[:-1]
    return [f"{LABEL}: {path} is {'deleted' if status == 'D' else 'rewritten'}"
            "; an eval record is append-only, so add a new dated one"
            for status, path in zip(fields[::2], fields[1::2])]


def main(argv, root=None, git=None):
    """`python3 tools/eval_append_only.py` — exit 0 when every change to
    the records is an addition, 1 with problems, 2 on an argument."""
    usage = "usage: python3 tools/eval_append_only.py (takes no arguments)"
    if argv:
        print(usage)
        return 0 if argv in (["-h"], ["--help"]) else 2
    return cli.report(LABEL, check(root or repo_root(),
                                   git or cli.runner("git", GIT_TIMEOUT)))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
