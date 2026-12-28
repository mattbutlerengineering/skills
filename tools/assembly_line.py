#!/usr/bin/env python3
"""assembly_line: the factory model for one repo — every run exactly once
(active, completed or attention), its ladder, its dated station history
and its work orders — and the self-contained page that draws it
(feature:assembly-line).

Facts only, per ADR-0062: placement and attention come from board.gather
verbatim, stage rules from protocol, breakdown rows from
knowledge_plane. The page derives nothing; it draws this model.
"""
import argparse
import base64
import json
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

import board
import cli
from knowledge_plane import breakdown_rows, run_dirs
from protocol import (MAINTENANCE_STAGE_ARTIFACTS, RUN_ARTIFACTS,
                      STAGE_ARTIFACTS, breakdown_path, is_maintenance_run,
                      read_frontmatter)

COMPLETED = "completed"
# Every station on the floor, in belt order: the maintenance ladder's
# entry (capture) beside the feature ladder, then the warehouse.
STATIONS = ([MAINTENANCE_STAGE_ARTIFACTS[0][0]]
            + [stage for stage, _ in STAGE_ARTIFACTS] + [COMPLETED])
IMPLEMENT = "implement"
# Implement writes no artifact of its own; the run leaves it when
# Verify's artifact lands (PRD-0021 §Success criteria, Replay).
LEAVES_IMPLEMENT = dict(STAGE_ARTIFACTS)["verify"]
# The page template and the vendored library (ADR-0124), beside the
# tool as dashboard.html is beside dashboard.py; each vendored file is
# inlined at the template's __<NAME>__ slot.
HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "assembly_line.html"
VENDOR = {"three-core": HERE.parent / "vendor" / "three" / "three.core.js",
          "three-module": HERE.parent / "vendor" / "three" / "three.module.js"}


def _artifact_day(path):
    """The artifact's frontmatter `date:` as an ISO day, or None when
    the file is absent or carries no readable date."""
    if not path.is_file():
        return None
    try:
        value = (read_frontmatter(path) or {}).get("date")
    except (OSError, ValueError):
        # A file not in UTF-8 (UnicodeDecodeError is a ValueError) has no
        # readable date; raising here turned a run the board places
        # normally into an attention entry.
        return None
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip()[:10]).isoformat()
    except ValueError:
        return None


# one-owner: board.run_entry (ADR-0061) — consumes the {stage, state} ladder dicts emitted by board.run_entry
def _history(run_dir, ladder, status, fallback_day):
    """Station arrivals in belt order. The run enters its first station
    on that station's artifact date and reaches each later station on
    the date of the artifact that completed the station before it.
    Skipped, missing and done-ahead stages are never visited. A missing date
    takes the previous arrival's day; a day earlier than the previous
    arrival is raised to it; a run with no dates at all enters on
    fallback_day. Every such arrival, and every arrival sharing its day
    with another of the same run, is `inferred`."""
    table = dict(MAINTENANCE_STAGE_ARTIFACTS if is_maintenance_run(run_dir)
                 else STAGE_ARTIFACTS)
    visited = []
    for row in ladder:
        if row["state"] in ("done", "current"):
            visited.append(row["stage"])
        if row["state"] == "current":
            break
    if status == COMPLETED:
        visited.append(COMPLETED)
    if not visited:
        return []
    def day_of(name):
        # A day after fallback_day (the generation date) is a typo, not
        # a fact: read as missing, it cannot push last_day past today.
        day = _artifact_day(run_dir / name)
        return None if day is None or day > fallback_day else day

    # The run enters on its FIRST artifact's date — the earliest of all,
    # not the first visited station's own (a fix run holding an idea.md
    # visits capture first, though idea.md came before defect.md).
    own = day_of(table[visited[0]])
    days = [day for day in (day_of(name) for name in RUN_ARTIFACTS) if day]
    start = min(days) if days else fallback_day
    hops = [[visited[0], start, own != start]]
    for before, station in zip(visited, visited[1:]):
        name = LEAVES_IMPLEMENT if before == IMPLEMENT else table[before]
        day = day_of(name)
        previous = hops[-1][1]
        if day is None or day < previous:
            hops.append([station, previous, True])
        else:
            hops.append([station, day, False])
    counts = {}
    for _, day, _ in hops:
        counts[day] = counts.get(day, 0) + 1
    return [{"station": station, "day": day,
             "inferred": inferred or counts[day] > 1}
            for station, day, inferred in hops]


def _row_title(row):
    """A breakdown row's title: its WO title when it carries one, else
    the line's own text after the box, bold marks dropped, up to the
    em-dash metadata clause."""
    if row["title"]:
        return row["title"]
    text = row["text"].split("]", 1)[1].replace("**", "")
    return text.split(" — ")[0].strip()


def _work_orders(run_dir, ladder):
    """Every breakdown row (title, done) for a run at or past Implement;
    [] before it. Progress is today's: checkbox ticks carry no date."""
    reached = [row["stage"] for row in ladder
               if row["state"] in ("done", "current")]
    if IMPLEMENT not in reached:
        return []
    path = breakdown_path(run_dir)
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [{"title": _row_title(row), "done": row["done"]}
            for row in breakdown_rows(lines)]


def _is_run(run_dir):
    return any((run_dir / name).is_file() for name in RUN_ARTIFACTS)


def _attention(root, run_dir, reason):
    ref, kind, slug = board.run_identity(root, run_dir)
    return {"ref": ref, "kind": kind, "slug": slug,
            "dir": str(run_dir.relative_to(root)), "status": "attention",
            "station": None, "ladder": [], "reason": reason,
            "history": [], "work_orders": []}


def _parent_attention(root, parent, reason):
    """A run parent (docs/features, docs/fixes) that cannot be listed:
    an attention entry like a run's, but it is no run, so it carries no
    kind or slug, and its ref is its directory."""
    rel = str(parent.relative_to(root))
    return {"ref": rel, "kind": None, "slug": None, "dir": rel,
            "status": "attention", "station": None, "ladder": [],
            "reason": reason, "history": [], "work_orders": []}


def _placed(root, run_dir, entry, status, fallback_day):
    current = next((row["stage"] for row in entry["ladder"]
                    if row["state"] == "current"), None)
    return {"ref": entry["ref"], "kind": entry["kind"],
            "slug": entry["slug"], "dir": entry["dir"], "status": status,
            "station": current if status == "active" else COMPLETED,
            "ladder": entry["ladder"], "reason": None,
            "history": _history(run_dir, entry["ladder"], status,
                                fallback_day),
            "work_orders": _work_orders(run_dir, entry["ladder"])}


def gather(root, clock=None):
    """(model, problems). board.gather's one repo-level problem — no
    docs/ tree — is this tool's too: (None, [it]). Otherwise every run
    directory holding a run artifact is in `runs` exactly once: active
    as board places it, attention with board's reason, and every other
    run is complete (orientation's word) and sits in Completed."""
    root = Path(root)
    placed, problems = board.gather(root, clock)
    if problems:
        return None, problems
    active = {entry["dir"]: entry for entry in placed["runs"]}
    attention = {entry["dir"]: entry["reason"]
                 for entry in placed["attention"]}
    today = placed["generated"][:10]
    # docs/features or docs/fixes that cannot be listed is no run: one
    # attention entry under the parent's path, with board's reason and
    # no run kind (#2180). The runs the walk still sees are placed.
    unreadable = []
    dirs = run_dirs(root, unreadable)
    runs = [_parent_attention(root, parent, attention.get(
                str(parent.relative_to(root)), board.reason(err)))
            for parent, err in unreadable]
    for run_dir in dirs:
        rel = str(run_dir.relative_to(root))
        try:
            if rel in attention:
                runs.append(_attention(root, run_dir, attention[rel]))
            elif rel in active:
                runs.append(_placed(root, run_dir, active[rel], "active",
                                    today))
            elif _is_run(run_dir):
                entry = board.run_entry(root, run_dir)
                runs.append(_placed(root, run_dir, entry, COMPLETED, today))
        except (OSError, ValueError) as err:
            runs.append(_attention(root, run_dir, board.reason(err)))
    days = [hop["day"] for run in runs for hop in run["history"]]
    last_day = max(days + [today])
    model = {"generated": placed["generated"], "repo": placed["repo"],
             "stations": STATIONS, "runs": runs,
             "timeline": {"first_day": min(days or [last_day]),
                          "last_day": last_day}}
    return model, []


def _read(path, binary=False):
    """(content, problem) for one shipped page file — hand-written
    rather than cli.read_file (ADR-0075), as dashboard.py reads its
    page: an absent file is a problem here, not a fact."""
    try:
        return (path.read_bytes() if binary
                else path.read_text(encoding="utf-8")), None
    except (OSError, UnicodeDecodeError) as err:
        return None, f"assembly_line: cannot read {path}: {err}"


def render(model, template, vendor):
    """The page: template with the model inlined as JSON — every `<`
    escaped (as u003c) so no string in it can close the script block or
    open an HTML escape state (a comment opener before a script tag
    leaves the template's own close tag inert) — and each vendored
    file (name -> bytes) inlined as base64 at its __NAME__ slot. One
    pass over the template, so no text a slot receives is itself read
    as a slot."""
    fills = {"__MODEL__": json.dumps(model).replace("<", "\\u003c")}
    for name, content in vendor.items():
        slot = "__" + name.upper().replace("-", "_") + "__"
        fills[slot] = base64.b64encode(content).decode("ascii")
    pattern = re.compile("|".join(re.escape(slot) for slot in fills))
    return pattern.sub(lambda hit: fills[hit.group(0)], template)


def _target(args):
    if args.publish:
        directory = Path(args.publish)
        directory.mkdir(parents=True, exist_ok=True)
        return directory / "index.html"
    if args.out:
        return Path(args.out)
    handle, name = tempfile.mkstemp(prefix="assembly-line-", suffix=".html")
    os.close(handle)
    return Path(name)


def main(argv):
    """`python3 tools/assembly_line.py [root] [--out PATH | --publish DIR]` —
    writes the page (default: a new file in the system temp directory,
    outside the repo's tracked tree) and prints its absolute path."""
    parser = argparse.ArgumentParser(prog="python3 tools/assembly_line.py")
    parser.add_argument("root", nargs="?")
    parser.add_argument("--summary", action="store_true",
                        help="print a JSON summary line after the page path")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--out")
    where.add_argument("--publish")
    args = parser.parse_args(argv)
    model, problems = gather(args.root or cli.project_root("docs"))
    if problems:
        # board's problems carry board's label; this summary counts them,
        # so they carry this tool's (#2301).
        return cli.report("assembly_line", [
            re.sub(r"^board:", "assembly_line:", problem)
            for problem in problems])
    template, problem = _read(TEMPLATE)
    vendor = {}
    for name, path in ([] if problem else VENDOR.items()):
        vendor[name], problem = _read(path, binary=True)
        if problem:
            break
    if problem:
        return cli.report("assembly_line", [problem])
    try:
        target = _target(args)
        target.write_text(render(model, template, vendor), encoding="utf-8")
    except OSError as err:
        return cli.report("assembly_line",
                          [f"assembly_line: cannot write the page: {err}"])
    print(target.resolve())
    if args.summary:
        runs = model["runs"]
        print(json.dumps({
            "repo": model["repo"],
            "active": sum(1 for r in runs if r["status"] == "active"),
            "completed": sum(1 for r in runs if r["status"] == "completed"),
            "attention": sum(1 for r in runs if r["status"] == "attention"),
            "as_of": model["generated"],
        }))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
