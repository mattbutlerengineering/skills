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
from protocol import drop_commented_lines, frontmatter_end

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
# A whole paragraph, list item or field: it names ADRs alone, and nothing
# may follow but what another ADR amends. Any other word may limit it.
_SUPERSEDES = re.compile(
    rf" {{0,3}}(?:[-*+]\s+)?[*_]*(?:(?:this (?:adr|decision)|it)\s+)?supersedes[\s*_:]+"
    rf"(?P<refs>{_REF}(?:(?:\s*(?:,|&|\band\b))+\s*{_REF})*)\s*\.?(?:\s+amends\s(?:[^.;]|\.(?!\s))*)?\s*", re.IGNORECASE)
_REF_PARTS = re.compile(r"ADR-(\d+)(?:\]\((?:\./)?([^()#]*))?", re.IGNORECASE)

_STATEMENT = re.compile(r" {0,3}[*_]*(?:(?:this (?:adr|decision)|it)\s+)?supersedes(?P<field>[*_]*:)?", re.IGNORECASE)

def _header_blocks(lines):
    """Each paragraph, list item and field above the first section, joined
    to one line. An indented line stays with the item it is under, past a
    blank line too. A list or a field right under a statement stays with
    the statement, which it may limit."""
    blocks, titled, matter = [""], False, (frontmatter_end(lines) or -1) + 1
    for number, line in unfenced(drop_commented_lines(lines)):
        line = re.sub(r"(?<=\S)\s+", " ", line).rstrip()
        rule = re.fullmatch(r" {0,3}-+", line)
        if number <= matter:
            pass
        elif re.match(r" {0,3}#{1,6}\s", line):
            if titled or not line.lstrip().startswith("# "):
                break
            titled = True
        elif rule and blocks[-1]:
            return blocks[:-1]  # the last block was a section's heading
        above = blocks[-1] or blocks[-2:][0]  # no two in a row are empty
        starts = re.match(r"(?P<item>[-*+]\s)|(?P<field>[*_]*\w+:)|#{1,6}\s|\|", line)
        stated = number > matter and _STATEMENT.match(blocks[-1])
        if re.match(r"\s{2}|\t", line) and re.match(r"[-*+]\s", above):
            blocks = blocks if blocks[-1] else blocks[:-1]
        elif starts and stated and (starts["item"] or starts["field"] and not stated["field"]):
            pass
        elif blocks[-1] and (rule or not line.strip() or starts or blocks[-1].startswith("# ")):
            blocks.append("")
        if not rule:
            blocks[-1] += f" {line.strip()}" if blocks[-1] else line
    return blocks


def _unmarked(root, records):
    """A problem for each ADR that a later one wholly supersedes while its
    own status still reads as live. Two files can share a number: then only
    a link says which one is meant."""
    successor = {}
    for later in sorted(records, key=lambda record: int(record["number"])):
        if later["standing"] == "unrecognized":  # proposed or rejected: not in force
            continue
        for match in filter(None, map(_SUPERSEDES.fullmatch, _header_blocks(later["lines"]))):
            for number, target in _REF_PARTS.findall(match["refs"]):
                found = [record for record in records if int(record["number"]) == int(number)
                         and target in ("", record["path"].name)]
                if len(found) == 1 and int(number) < int(later["number"]):
                    successor[found[0]["path"]] = later["number"]
    return [f"adr-status: {old['path'].relative_to(root).as_posix()} has status {old['status']!r}, but"
            f" ADR-{successor[old['path']]} supersedes it: make that `superseded by ADR-{successor[old['path']]}`"
            for old in records
            if old["path"] in successor and old["standing"] in ("active", "provisional", "partial")]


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
