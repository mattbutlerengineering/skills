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
from knowledge_plane import adr_file_number, adr_records, unfenced
from protocol import drop_commented_lines

_README_ADR_FILE = re.compile(r"(?:\./)?([0-9]+-[A-Za-z0-9._-]+\.md)")
# A table row, a list item, or a line that opens with a link or a file name.
_INDEX_LINE = re.compile(r"\s*(?:\||[-*+]\s|\d+[.)]\s|\[|(?:\./)?\d+-)")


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
    directory, and an ADR or a docs/adr that cannot be read
    (knowledge_plane.read_adrs, issue #855); everything else is a fact inside the model."""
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


_REF = r"(?:\[ADR-\d{1,6}\]\([^()\s]*\)|ADR-\d{1,6}\b)"
# A sentence or field that opens with it and names ADRs alone, to its end:
# "in part", "'s choice", "(its clause)" or ": only" after one means part.
_SUPERSEDES = re.compile(
    rf"(?:^|(?<=[.;]\s))[\s*_+-]*(?:(?:this (?:adr|decision|record)|it)\s+)?supersedes[\s*_:]+"
    rf"(?P<refs>{_REF}(?:(?:\s*(?:,|&|\band\b))+\s*{_REF})*)\s*(?:[.;](?=\s|$)|$)",
    re.IGNORECASE)


def _unmarked(root, records):
    """A problem for each ADR that a later one wholly supersedes, above its
    first section, while its own status still reads as live."""
    by_number = {int(record["number"]): record for record in records}
    problems = []
    for later in records:
        if later["standing"] == "unrecognized":  # proposed or rejected: not in force
            continue
        blocks = [[]]
        for _, line in unfenced(drop_commented_lines(later["lines"])):
            if line.startswith("## "):
                break
            if not line.strip() or re.match(r"\s*(?:[-*+]\s|#|\|)|[*_]*\w+:", line):
                blocks.append([])
            blocks[-1].append(line.strip())
        for match in (m for block in blocks for m in _SUPERSEDES.finditer(" ".join(block).strip())):
            for number in re.findall(r"ADR-(\d+)", re.sub(r"\([^()]*\)", "", match["refs"]), re.IGNORECASE):
                old = by_number.get(int(number))
                if old and old is not later and old["standing"] in ("active", "provisional", "partial"):
                    problems.append(
                        f"adr-status: {old['path'].relative_to(root).as_posix()} has status {old['status']!r}, but"
                        f" ADR-{later['number']} supersedes it: make that `superseded by ADR-{later['number']}`")
    return problems


def check_index(root):
    """Problem strings for drift between docs/adr/ files and README.md, and
    for a superseded ADR whose status line does not say so."""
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
    # Prose may name a file that is no entry (the `0001-slug.md` pattern).
    entries = {name for line in text.splitlines() if _INDEX_LINE.match(line)
               for name in _README_ADR_FILE.findall(line)}
    for name in sorted(files - listed):
        problems.append(f"adr-status: docs/adr/{name} is not listed in docs/adr/README.md")
    for name in sorted(entries - files):
        problems.append(f"adr-status: docs/adr/README.md lists missing file {name}")
    return problems + _unmarked(root, adr_records(root)[0])


REFS_SHOWN = 10


def _cited_in(root, number, git):
    """` (cited in: ...)` for the files here that cite ADR NUMBER at any
    digit width, code included: a renumber changes them all together. ""
    when none does."""
    try:
        out = git(["-C", str(root), "-c", "submodule.recurse=false",
                   "-c", "grep.fullName=false", "grep", "--no-color",
                   "-lzIwE", "--untracked", "-e",
                   f"ADR-0*{number}"]).stdout
    except subprocess.CalledProcessError as err:
        if err.returncode == 1:  # git grep's "no match"
            return ""
        raise
    refs = sorted(p for p in out.split("\0") if p)
    more = len(refs) - REFS_SHOWN
    return (f" (cited in: {', '.join(refs[:REFS_SHOWN])}"
            + (f" and {more} more" if more > 0 else "") + ")")


def _by_number(paths):
    """{ADR number: [path]} for the ADR files in PATHS: the .md files
    directly in docs/adr/, as knowledge_plane.adr_paths reads them. An
    ADR's own diagram or draft is not another ADR."""
    found = {}
    for rel in sorted(set(paths)):
        path = Path(rel)
        parsed = adr_file_number(path.name)
        if parsed and path.suffix == ".md" \
                and path.parent.as_posix() == "docs/adr":
            found.setdefault(int(parsed[0]), []).append(rel)
    return found


def check_collisions(root, base, git=None):
    """(problems, exit_code): each ADR number this branch adds, against
    BASE's ADRs and against each other, as committed and as the working
    tree has them."""
    root = Path(root)
    if not root.is_dir():
        return [f"adr-status: {root} is not a directory"], 2
    run = git or cli.runner("git")

    def names(*args):
        out = run(["-C", str(root), *args, "--", "docs/adr/"]).stdout
        return {p for p in out.split("\0") if p}

    def changed(kind, *commits):
        # --no-renames: a renumbered ADR is an added file, not a rename.
        return names("diff", "--name-only", "--relative", "-z",
                     "--no-renames", f"--diff-filter={kind}", *commits)

    try:
        try:
            fork = run(["-C", str(root), "merge-base", base,
                        "HEAD"]).stdout.strip()
        except subprocess.CalledProcessError as err:
            if err.returncode != 1:
                raise
            return [f"adr-status: git check failed: {base} and HEAD have no"
                    " merge base here (a shallow clone needs git fetch"
                    " --unshallow)"], 2
        on_base = names("ls-tree", "-r", "--name-only", "-z", base)
        untracked = names("ls-files", "--others", "--exclude-standard", "-z")
        found = {}  # (number, path, others, where), an ordered set
        # HEAD is what ships, the working tree what is about to; judged
        # apart, so an uncommitted rename is not two ADRs.
        for added, gone in (
                (changed("A", fork, "HEAD"), changed("D", fork, "HEAD")),
                (changed("A", fork) | untracked, changed("D", fork))):
            # A base ADR this branch removed or renamed frees its number.
            taken = _by_number(on_base - gone)
            # A path the base holds too is the same ADR, not a second one.
            for number, paths in _by_number(added - on_base).items():
                if number in taken:
                    found.update(dict.fromkeys(
                        (number, rel, ", ".join(taken[number]), base)
                        for rel in paths))
                found.update(dict.fromkeys(
                    (number, rel, paths[0], "this branch")
                    for rel in paths[1:]))
        notes = {number: _cited_in(root, number, run)
                 for number in {clash[0] for clash in found}}
        problems = [
            f"adr-status: collision on ADR-{number:04d}: {rel} conflicts"
            f" with {others} on {where}{notes[number]}"
            for number, rel, others, where in sorted(
                found, key=lambda clash: clash[0])]
    except cli.CLI_FAILURES as err:
        return [f"adr-status: git check failed: {cli.detail(err, every_line=True)}"], 2
    return problems, (1 if problems else 0)


USAGE = ("adr-status: usage: python3 tools/adr_status.py"
         " [--next-number | --check-index | --check-collisions <base>] [root]")


def main(argv):
    """`python3 tools/adr_status.py [root]` — root defaults to the
    project around the working directory, the way the review skill invokes it."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    args = list(argv)
    if args and args[0] == "--next-number":
        if len(args) > 2:
            print(USAGE)
            return 2
        root = args[1] if len(args) == 2 else cli.project_root("docs/adr")
        num, problems = next_number(root)
        if problems:
            return cli.report("adr-status", problems)
        print(num)
        return 0
    if args and args[0] == "--check-index":
        if len(args) > 2:
            print(USAGE)
            return 2
        root = args[1] if len(args) == 2 else cli.project_root("docs/adr")
        return cli.report("adr-status", check_index(root))
    if args and args[0] == "--check-collisions":
        if len(args) not in (2, 3):
            print(USAGE)
            return 2
        base = args[1]
        root = args[2] if len(args) == 3 else cli.project_root("docs/adr")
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
    root = args[0] if args else cli.project_root("docs/adr")
    model, problems = gather(root)
    if problems:
        return cli.report("adr-status", problems)
    print(json.dumps(model, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
