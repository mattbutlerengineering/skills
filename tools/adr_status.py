#!/usr/bin/env python3
"""adr-status: every ADR in a repo's docs/adr/ with its status and standing, as JSON.

Facts only, per ADR-0062: the review skill's ADR compliance pass (issue
#684) checks a diff against the ADRs this tool calls live, and never
reads a status line itself. Which files are ADRs, their status and their
standing have one owner, knowledge_plane's ADR record (issue #747) — the
same reading gates detectors C, D and K use: only full supersession
retires a decision, so "superseded in part by" and "amended by" stay live.

Standing, per ADR (knowledge_plane.standing):
  active        accepted, or amended by a later ADR
  provisional   recorded without live confirmation — live, held softer
  partial       superseded in part — live outside the superseded part
  retired       superseded by a later ADR — not checked
  unrecognized  no status, or one outside the grammar (a repo with its
                own convention); the raw text is reported for the
                reviewer to read

A repo with no docs/adr/ has no ADRs to check: an empty list, not an
error. Same seam discipline as board.py: functions take `root` and read
real files under it, tested against tempfile fixture trees.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import cli
from knowledge_plane import adr_file_number, adr_records

_README_ADR_FILE = re.compile(r"(?:\./)?([0-9]+-[A-Za-z0-9._-]+\.md)")


def _entry(root, record):
    path, by = record["path"], record["superseded_by"]
    return {"id": f"ADR-{record['number']}",
            "file": path.relative_to(root).as_posix(),
            "title": record["title"],
            "status": record["status"],
            "standing": record["standing"],
            "superseded_by": f"ADR-{by}" if by else None}


def gather(root):
    """(model, problems). The problems are a root that is not a
    directory and an ADR that cannot be read (knowledge_plane.read_adrs,
    issue #855); everything else is a fact inside the model."""
    root = Path(root)
    if not root.is_dir():
        return None, [f"adr-status: {root} is not a directory"]
    records, problems = adr_records(root)
    if problems:
        return None, [f"adr-status: {problem}" for problem in problems]
    records = sorted(records, key=lambda record: (int(record["number"]),
                                                  record["path"]))
    return {"adrs": [_entry(root, record) for record in records]}, []


def next_number(root):
    """(number_str, problems): next free 4-digit ADR number in docs/adr/."""
    model, problems = gather(root)
    if problems:
        return None, problems
    if not model["adrs"]:
        return "0001", []
    highest = max(int(entry["id"].split("-", 1)[1]) for entry in model["adrs"])
    return f"{highest + 1:04d}", []


def check_index(root):
    """Problem strings for drift between docs/adr/ files and README.md."""
    root = Path(root)
    model, problems = gather(root)
    if problems:
        return problems
    adr_dir = root / "docs" / "adr"
    readme = adr_dir / "README.md"
    files = {Path(entry["file"]).name for entry in model["adrs"]}
    if not files and not readme.is_file():
        return []
    if not readme.is_file():
        return [f"adr-status: missing docs/adr/README.md ({len(files)} ADR(s) unindexed)"]
    text, problem = cli.read_file(readme, "docs/adr/README.md", str)
    if problem:
        return [f"adr-status: {problem}"]
    listed = set(_README_ADR_FILE.findall(text))
    for name in sorted(files - listed):
        problems.append(f"adr-status: docs/adr/{name} is not listed in docs/adr/README.md")
    for name in sorted(listed - files):
        problems.append(f"adr-status: docs/adr/README.md lists missing file {name}")
    return problems


REFS_SHOWN = 10


def _cited_in(root, token, git):
    """` (cited in: ...)` for the files here that hold TOKEN, code
    included: a renumber changes them all together. "" when none does."""
    try:
        out = git(["-C", str(root), "grep", "-lzIwF", "--untracked",
                   "-e", token]).stdout
    except subprocess.CalledProcessError as err:
        if err.returncode == 1:  # git grep's "no match"
            return ""
        raise
    refs = sorted(p for p in out.split("\0") if p)
    more = len(refs) - REFS_SHOWN
    return (f" (cited in: {', '.join(refs[:REFS_SHOWN])}"
            + (f" and {more} more" if more > 0 else "") + ")")


def check_collisions(root, base, git=None):
    """(problems, exit_code): each ADR number this branch adds, against
    BASE's ADRs and against each other. The working tree counts, so an
    ADR not yet committed is checked too."""
    root = Path(root)
    if not root.is_dir():
        return [f"adr-status: {root} is not a directory"], 2
    run = git or cli.runner("git")

    def names(*args):
        out = run(["-C", str(root), *args, "--", "docs/adr/"]).stdout
        return sorted(p for p in out.split("\0") if p)

    def by_number(paths):
        found = {}
        for rel in paths:
            parsed = adr_file_number(Path(rel).name)
            if parsed is not None:
                found.setdefault(int(parsed[0]), []).append(rel)
        return found

    try:
        fork = run(["-C", str(root), "merge-base", base,
                    "HEAD"]).stdout.strip()
        # --no-renames: a renumbered ADR is an added file, not a rename.
        diff = ("diff", "--name-only", "--relative", "-z", "--no-renames")
        added = by_number(
            names(*diff, "--diff-filter=A", fork)
            + names("ls-files", "--others", "--exclude-standard", "-z"))
        # A base ADR this branch removed or renamed frees its number.
        gone = set(names(*diff, "--diff-filter=D", fork))
        taken = by_number(p for p in names("ls-tree", "-r", "--name-only",
                                           "-z", base) if p not in gone)
        problems = []
        for number, paths in sorted(added.items()):
            token = f"ADR-{number:04d}"
            clashes = [(rel, taken[number], base) for rel in paths
                       if number in taken]
            clashes += [(rel, paths[:1], "this branch") for rel in paths[1:]]
            note = _cited_in(root, token, run) if clashes else ""
            problems += [
                f"adr-status: collision on {token}: {rel} conflicts with"
                f" {', '.join(others)} on {where}{note}"
                for rel, others, where in clashes]
    except cli.CLI_FAILURES as err:
        return [f"adr-status: git check failed: {cli.detail(err, every_line=True)}"], 2
    return problems, (1 if problems else 0)


USAGE = ("adr-status: usage: python3 tools/adr_status.py"
         " [--next-number | --check-index | --check-collisions <base>] [root]")


def main(argv):
    """`python3 tools/adr_status.py [root]` — root defaults to the working
    directory, the way the review skill invokes it from a target repo."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    args = list(argv)
    if args and args[0] == "--next-number":
        if len(args) > 2:
            print(USAGE)
            return 2
        root = args[1] if len(args) == 2 else "."
        num, problems = next_number(root)
        if problems:
            return cli.report("adr-status", problems)
        print(num)
        return 0
    if args and args[0] == "--check-index":
        if len(args) > 2:
            print(USAGE)
            return 2
        root = args[1] if len(args) == 2 else "."
        return cli.report("adr-status", check_index(root))
    if args and args[0] == "--check-collisions":
        if len(args) not in (2, 3):
            print(USAGE)
            return 2
        base = args[1]
        root = args[2] if len(args) == 3 else "."
        problems, code = check_collisions(root, base)
        if code == 2:
            for problem in problems:
                print(problem)
            return 2
        return cli.report("adr-status", problems)
    if args and args[0].startswith("-"):
        print(USAGE)
        return 2
    if len(args) > 1:
        print(USAGE)
        return 2
    root = args[0] if args else "."
    model, problems = gather(root)
    if problems:
        return cli.report("adr-status", problems)
    print(json.dumps(model, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
