#!/usr/bin/env python3
"""trace: one dated view of ticket -> requirement -> decision -> feedback
for a key (ADR-0092, ADR-0150).

    python3 tools/trace.py <key> [--json] [--budget BYTES] [--since DATE]
                                 [--root DIR]

A key is a run ref (`feature:<slug>`, `maintenance:<slug>`, `product`),
a typed id (`PRD-####`, `ADR-####`, `WO-####`), an issue number (`#N`)
or a `docs/kb/<slug>.md` page. It resolves to one run, and the report
lists that run's history in four chronological sections — TICKETS,
REQUIREMENTS, DECISIONS, FEEDBACK — then CHANGES SINCE, every commit to
the run's artifacts from `--since` (default: the run's first commit).

A key may also be any file git knows, and an `ADR-####` (ADR-0152), or
a `docs/kb/` page whose `sources` lead to no run, is read as its own
file. An ADR with no file here is read as a run that cites it. A file's
report answers "why is this file the way it is":
the runs, ADRs, pages and meetings the file is linked to, each with the
evidence for the link. DECISIONS come first, strongest evidence first,
so the byte cap leaves out the weakest. A run that only mentions the file
is counted in a note, not listed. It reads
files and git only, never gh. A commit with no parent (an import, or
the edge of a shallow clone) links nothing, because it touches every
file at once.

An issue number no run tracks is read from git first: the commits that
landed pull request `#N` (`… (#N)` or `Merge pull request #N`), else
those whose message closes issue `#N`. The report links them as it does a
file's commits, lists the other commits that cite `#N` as FEEDBACK, and ends
with the commits' MESSAGE and FILES. An issue with neither a run nor such a
commit shows what cites `#N`, as words do.

Words that are no key at all (`merge queue`) list the ADRs, `docs/kb/` pages, runs,
meetings and commit subjects that hold every one of them, so that a key
can be picked. A word matches the start of a word in any case and in its
other forms (`retired` finds `retire`), and `merge-queue` only the two
together. The words of the question itself (`why do we use a`) are left
out. When nothing holds them all, the error says which are here at all.
A key that has a `/`, ends in a file extension or starts with a run's prefix is never read as words.

A note names the ADRs and PRDs that the traced file or run cites, and the
run refs in a traced Markdown file, that are not here: a wrong number
would else just be missing.

PAGES lists the `docs/kb/` pages whose `sources` or text name the traced
file, or that cite `#N`. It is left out when there are none, and a run's
report has none.

MEETINGS lists the `docs/meetings/YYYY-MM-DD-<slug>.md` records that
cite the run, its PRD, its issue or an ADR in the view; it is left out
when there are none.

A key is read as people write it (read_key): `12`, `adr-2`, `src/a.py:40`,
a run's folder or slug, a github.com link to this repo. A file of that
very name, a deleted one included, comes first. Without `--root` the checkout around the working
directory is read, and a path is taken from that directory first.

A report over `--budget` keeps at least three of each list, the best or
the newest, and gives the rest of the room to the lists in order. `... 40
more` or `... 7 earlier` says what each left out. In a cut list by date, what has no date comes
last and is kept like the newest.

A derived view, never a store: it is regenerated on every call, never
committed, and draws only edges the existing grammar expresses — the
typed-id tokens, `(tracker: #N)` rows and `Closes #N` lines
knowledge_plane owns, protocol's run refs, and ADR status lines with
both ends' dates. Read-only: it writes nothing.

Everything from files and git runs offline. Issue history (opened and
closed dates, label flips, issues citing the run) is the one online
input; it goes through cli's gh port and read_timelines.
With CI set, or when gh fails, the report says in one line that issue
history was not read, and still exits 0.

`--budget` caps the text report in bytes (cut at a line, with a marker
line); `--json` prints the same events uncapped, for renderers that
must not re-derive them (ADR-0062). An unresolvable key is a
label-prefixed problem string and exit 1.
"""
import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from functools import cache
from pathlib import Path
from urllib.parse import unquote

from cli import CLI_FAILURES, checkout, detail, gh_read, read_file, report, runner, shallow_edges
from knowledge_plane import (ADR_TOKEN, CLOSES_TOKEN, PRD_TOKEN, WO_TOKEN,
                             adr_file_number, adr_paths, adr_records,
                             breakdown_rows, enter, local_link_targets,
                             parse_run, read_adrs, refused, resolve_link, run_dirs,
                             sanitize, status_head,
                             unfenced,
                             work_orders)
from protocol import (MAINTENANCE_STAGE_ARTIFACTS, STAGE_ARTIFACTS,
                      frontmatter_end, frontmatter_list, parse_frontmatter, run_ref)

LABEL = "trace"
# The ways people write a key; read_key turns them into the one the rest reads.
WRITTEN_ISSUE = re.compile(r"(?:(?:pr|pull(?: request)?|issues?|gh)[\s/-]*)?#?([1-9][0-9]*)", re.IGNORECASE)
WRITTEN_ID = re.compile(r"(adr|prd|wo)[-_ ]?([0-9]{1,4})", re.IGNORECASE)
REPO_ISSUE = re.compile(r"([\w.-]+/[\w.-]+)#([1-9][0-9]*)")
GITHUB_LINK = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([\w.-]+/[\w.-]+)/"
                         r"(?:(?:issues|pull)/([1-9][0-9]*)\b|blob/([^?#]+)).*")
AT_LINE = re.compile(r"(?::[0-9]+(?:[:-][0-9]+)?|#L[0-9]+(?:C[0-9]+)?(?:-L?[0-9]+(?:C[0-9]+)?)?)$")
ISSUE_KEY = re.compile(r"#[1-9][0-9]*")
DEFAULT_BUDGET = 4096
ISSUE_WINDOW = 100
NO_DATE = "-" * 10
# REST, never `gh issue view` or `list`: those use GraphQL, which Claude
# Code cloud sessions refuse. gh fills in the braces from the checkout.
REPO = "repos/{owner}/{repo}"
NAMED_OTHERS = 5
# How many of a kind a topic lists.
TOPIC_SHOWN = 10
# How many of each list a cut report keeps, whatever comes before it.
SHOWN_AT_LEAST = 3
SECTIONS = ("tickets", "requirements", "meetings", "decisions", "feedback")
# A file view answers "why" first: the first lists get the spare room.
FILE_SECTIONS = ("decisions", "pages", "requirements", "meetings", "tickets",
                 "feedback")
MEETINGS_DIR = Path("docs") / "meetings"
# A meeting's date is its file name's, so it has one owner.
MEETING_FILE = re.compile(r"(\d{4}-\d{2}-\d{2})-[^/]+\.md")
# A line of a commit message that git or a tool added, not its author.
TRAILER = re.compile(r"(?:(?:co-authored|co-developed|signed-off|reviewed|acked|tested|reported|helped)-by"
                     r"|change-id|claude-session): \S.*|-{9}", re.IGNORECASE)
# A whole run ref: not `_feature:x_`'s last mark, nor the start of `feature:v1.2`.
RUN_REF = re.compile(r"(?<![\w:/=-])(?:feature|maintenance):[a-z0-9](?:[\w-]{0,100}[a-z0-9])?"
                     r"(?=[_-]{0,3}(?:[^\w.-]|\.(?!\w)|$))")
DECISION_STAGES = {"architect"}
FEEDBACK_STAGES = {"verify", "review", "ship", "operate"}
# The ADR's own `- Date:` line: the start of its validity window, and
# the end of the window of any ADR it supersedes.
ADR_DATE = re.compile(r"^-\s*Date:\s*(\d{4}-\d{2}-\d{2})\b")
# The same line as other ADR templates write it: bare, bold, in a table or
# in the frontmatter.
OTHER_DATE = re.compile(
    r"\s*(?:[-*+]\s+|\|\s*)?[*_]*Date[*_]*\s*[:|][*_]*\s*[\"']?(\d{4}-\d{2}-\d{2})\b", re.IGNORECASE)
# The --since argument's shape (YYYY-MM-DD).
# one-owner: goal_metrics.DATE (ADR-0061) — independent tool; sharing a one-line date regex adds unnecessary coupling
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _parse_ts(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def _is_timestamp(value):
    if not isinstance(value, str):
        return False
    try:
        return _parse_ts(value).tzinfo is not None
    except ValueError:
        return False


def _utc_z(iso):
    return _parse_ts(iso).astimezone(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def read_timelines(numbers, run, label, slug="{owner}/{repo}"):
    """({issue number: [(utc_ts, kind, label_name)]}, problems) for each
    issue in `numbers`, read through the injected gh runner."""
    events, problems = {}, []
    for number in numbers:
        path = f"repos/{slug}/issues/{number}/timeline"
        read = gh_read(["api", path, "--paginate", "--slurp"],
                       f"gh api timeline for #{number}", label=label, run=run)
        problems.extend(read.problems)
        if read.value is None:
            continue
        timeline = [ev for page in read.value for ev in page]
        admitted, refused = [], 0
        for ev in timeline:
            kind = ev.get("event")
            if kind not in ("labeled", "unlabeled"):
                continue
            name = (ev.get("label") or {}).get("name")
            if not name:
                continue
            if _is_timestamp(ev.get("created_at")):
                admitted.append((_utc_z(ev["created_at"]), kind, name))
            else:
                refused += 1
        if refused:
            noun = "event" if refused == 1 else "events"
            problems.append(
                f"{label}: timeline for #{number} refused {refused} label"
                f" {noun} with an invalid timestamp")
        events[number] = admitted
    return events, problems


def valid_day(text):
    """True when `text` is a real YYYY-MM-DD calendar day (#2000)."""
    if not DAY.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


SCALES = ("feature:", "maintenance:")


def artifact_sections():
    """[(artifact, section)] in pipeline order, from protocol's stage
    tables: the architect's artifact is a decision, verify onward is
    feedback, everything before is a requirement."""
    order = []
    for stage, artifact in (MAINTENANCE_STAGE_ARTIFACTS[:1]
                            + STAGE_ARTIFACTS):
        if artifact in dict(order):
            continue
        section = ("decisions" if stage in DECISION_STAGES else
                   "feedback" if stage in FEEDBACK_STAGES else
                   "requirements")
        order.append((artifact, section))
    return order


def _tokens(lines):
    """Every typed id the unfenced lines cite — fenced text is quoted,
    not claimed."""
    found = set()
    for _, line in unfenced(lines):
        found.update(PRD_TOKEN.findall(line))
        found.update(WO_TOKEN.findall(line))
        found.update(f"ADR-{n}" for n in ADR_TOKEN.findall(line))
    return found


def read_runs(root, notes):
    """One record per run_dirs run, from parse_run: its run ref, PRD id,
    breakdown lines, and each present artifact's lines and cited ids. An
    artifact the guarded read refuses is skipped and named in notes, as is
    a folder that cannot be opened."""
    runs, parsed = [], parse_run(root)
    notes += parsed["folder_problems"]
    for entry in parsed["runs"]:
        path = entry["path"]
        artifacts, unread = {}, False
        try:
            enter(path)
        except OSError as err:
            notes.append(f"cannot read {path.relative_to(root).as_posix()}: {err}")
            unread = True
        for name, _ in [] if unread else artifact_sections():
            text, problem = read_file(
                path / name, (path / name).relative_to(root).as_posix(), str)
            if problem:
                notes.append(problem)
                unread = True
            elif text is not None:
                lines = text.splitlines()
                artifacts[name] = {"lines": lines, "ids": _tokens(lines)}
        if not artifacts and not unread:
            # A candidate directory with no run artifact (docs/ in a repo
            # with no product run) is no run: its key must fall through
            # to "names no run directory", not an empty view and exit 0.
            continue
        runs.append({"path": path, "ref": run_ref(root, path),
                     "prd": entry["prd_id"], "breakdown": entry["breakdown"],
                     "artifacts": artifacts})
    return runs


def _citing(runs, key):
    return [run for run in runs
            if any(key in a["ids"] for a in run["artifacts"].values())]


def cites_ref(ref, text):
    """True when `text` cites a run ref. The product run's ref is a bare
    English word, so it is never matched in prose."""
    return ref != "product" and bool(re.search(
        rf"(?<![\w:-]){re.escape(ref)}(?![\w-])", text))


def _closes(run):
    """[(issue number, artifact)] for each Closes line in the run."""
    return [(int(n), name) for name, a in run["artifacts"].items()
            for _, line in unfenced(a["lines"])
            for n in CLOSES_TOKEN.findall(line)]


# --- issue history through the gh port -------------------------------

def gh_state(environ):
    """The online input's state: `skipped` is why issue history is not
    read (None while it is), `cache` the issues already viewed."""
    return {"skipped": "CI is set" if environ.get("CI") else None,
            "cache": {}, "notes": []}


def _gh(state, args, operation, run, **kwargs):
    """One gh read, or None once gh is skipped; its first failure skips
    every later read, so an absent gh is one stated line."""
    if state["skipped"]:
        return None
    read = gh_read(args, operation, run=run, **kwargs)
    if read.value is None:
        state["skipped"] = read.problems[0]
        return None
    state["notes"].extend(read.problems)
    return read.value


def _is_issue(value):
    """True for a REST issue whose dates can be ordered."""
    return (isinstance(value, dict) and isinstance(value.get("number"), int)
            and _is_timestamp(value.get("created_at"))
            and (value.get("closed_at") is None
                 or _is_timestamp(value["closed_at"])))


def view_issue(number, state, run):
    if number not in state["cache"]:
        value = _gh(state, ["api", f"{REPO}/issues/{number}"],
                    f"gh api issue #{number}", run, expect=dict)
        if value is None:
            return None
        if not _is_issue(value):
            state["skipped"] = f"gh api issue #{number} returned no issue"
            return None
        state["cache"][number] = value
    return state["cache"][number]


# --- key resolution ---------------------------------------------------

def pick(key, primary, citing):
    """(run, notes): the declaring run, else the first citing one; up to
    NAMED_OTHERS of the other citing runs are named in a note."""
    run = primary or (citing[0] if citing else None)
    others = [r["ref"] for r in citing if r is not run]
    if not run or not others:
        return run, []
    more = len(others) - NAMED_OTHERS
    return run, [f"{key} is also cited by"
                 f" {', '.join(others[:NAMED_OTHERS])}"
                 + (f" and {more} more" if more > 0 else "")]


def _adr_files(root, key):
    """The files of the ADR KEY; more than one when a number is held twice."""
    return [path.relative_to(root).as_posix() for number, path in adr_paths(root) if f"ADR-{number}" == key]


def resolve_id(root, key, runs):
    primary = None
    if PRD_TOKEN.fullmatch(key):
        primary = next((r for r in runs if r["prd"] == key), None)
    elif WO_TOKEN.fullmatch(key):
        row = work_orders(root)[0]["wo"].get(key)
        primary = row and next(
            (r for r in runs if r["path"] == row["path"].parent), None)
    found, notes = pick(key, primary, _citing(runs, key))
    own = _adr_files(root, key) if found else []
    if own:
        notes = [*notes, f"this is a run that cites {key}; for the decision itself trace {' or '.join(own)}"]
    return found, notes


def tracked_by(root, number, runs):
    """(run, notes) for the issue a run's tracker row or Closes line names."""
    row = work_orders(root)[0]["issue"].get(number)
    if row:
        return next(r for r in runs if r["path"] == row["path"].parent), []
    closing = [r for r in runs if number in dict(_closes(r))]
    if closing:
        return pick(f"#{number}", closing[0], closing)
    return None, []


def resolve_issue(root, number, runs, state, run):
    found, notes = tracked_by(root, number, runs)
    if found:
        return found, notes
    issue = view_issue(number, state, run)
    if issue is None:
        return None, [f"#{number} has no tracker row or Closes line in any"
                      f" run, and issue history was not read"
                      f" ({state['skipped']})"]
    body = issue.get("body") or ""
    for candidate in runs:
        if cites_ref(candidate["ref"], body):
            return candidate, []
    for key in sorted(_tokens(body.splitlines())):
        found, notes = resolve_id(root, key, runs)
        if found:
            return found, notes
    return None, [f"#{number} has no tracker row or Closes line in any"
                  f" run, and its body cites no run"]


def resolve_kb(root, key, runs):
    """(the run a page's sources lead to, notes); (None, []) for a page
    whose sources lead to none, which file_for reads as a file."""
    page = root / key
    try:
        page.stat()  # from Python 3.14 is_file() says False when refused
    except PermissionError as err:
        return None, [f"cannot read {key}: {err}"]
    except OSError:
        pass
    if not page.is_file():
        return None, [f"{key} does not exist"]
    text, problem = read_file(page, key, str)
    if problem:
        return None, [problem]
    sources = (parse_frontmatter(text) or {}).get("sources", "")
    for run in runs:
        rel = run["path"].relative_to(root).as_posix()
        if run["ref"] != "product" and f"{rel}/" in sources:
            return run, []
    for number, path in adr_paths(root):
        if path.relative_to(root).as_posix() in sources:
            found, notes = resolve_id(root, f"ADR-{number}", runs)
            if found:
                return found, notes
    return None, []


def resolve(root, key, runs, state, run):
    """(run record, notes, problems) for a key."""
    by_ref = {r["ref"]: r for r in runs}
    if key in by_ref:
        return by_ref[key], [], []
    if key.startswith(SCALES) or key == "product":
        return None, [], [f"{LABEL}: {key} names no run directory"]
    if ISSUE_KEY.fullmatch(key):
        found, said = resolve_issue(root, int(key[1:]), runs, state, run)
    elif any(t.fullmatch(key) for t in (PRD_TOKEN, ADR_TOKEN, WO_TOKEN)):
        found, said = resolve_id(root, key, runs)
        if not found:
            said = [f"{key} is declared or cited by no run"]
    elif key.startswith("docs/kb/") and key.endswith(".md"):
        found, said = resolve_kb(root, key, runs)
    else:
        return None, [], [f"{LABEL}: {key} is not a run ref, typed id,"
                          " issue number (#N), docs/kb/ page or file git"
                          " knows"]
    if not found:
        return None, [], [f"{LABEL}: {problem}" for problem in said]
    return found, said, []


# --- events -----------------------------------------------------------

def _utc(stamp):
    """An ISO timestamp as a UTC instant `YYYY-MM-DDTHH:MM:SSZ`, the shape
    GitHub reports. git's %aI keeps the author's offset, and comparing
    that text with GitHub's UTC text mis-orders events and mixes local
    and UTC days. A day-only or unparseable value is returned as given."""
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return stamp
    if moment.tzinfo is None:
        return stamp
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def event(sort, date, text, commit=None, ref=None):
    sort = _utc(sort)
    if "T" in sort:
        date = sort[:10]
    return {"sort": sort, "date": date, "text": text, "commit": commit,
            "ref": ref}


def history(root, rel, git):
    """[(short sha, ISO author date, subject)] for one file, oldest
    first, following renames."""
    out = git(["-C", str(root), "log", "--follow",
               "--format=%h%x09%aI%x09%s", "--", rel])
    return [tuple(line.split("\t", 2)) for line in reversed(out.splitlines())
            if line.count("\t") >= 2]


def _is_edge(sha, edges):
    return any(edge.startswith(sha) for edge in edges)


def _changes(events, since, edges):
    """(the day the changes start at, the events from then on). A commit of
    EDGES only marks the day: what it changed cannot be known."""
    start = since or min((e["date"] for e in events), default=None)
    return start, _ordered([e for e in events if (start is None or e["date"] >= start)
                            and not _is_edge(e["commit"], edges)])


def artifact_events(root, run, git, edges=()):
    """{section: events}, plus every commit as a change event. A file that
    a commit of EDGES seems to have added may be older than that."""
    sections = {name: [] for name in SECTIONS}
    changes = []
    for name, section in artifact_sections():
        if name not in run["artifacts"]:
            continue
        rel = (run["path"] / name).relative_to(root).as_posix()
        commits = history(root, rel, git)
        if not commits:
            sections[section].append(
                event("", None, f"{name} not committed", ref=rel))
            continue
        known = [c for c in commits if not _is_edge(c[0], edges)]
        cut = len(known) < len(commits)
        sha, when, _ = commits[0]
        label = (f" ({run['prd']})" if name == "prd.md" and run["prd"]
                 else "") + (" in this commit or an earlier one" if cut else "")
        sections[section].append(event(when, when[:10],
                                       f"{name} created{label}", sha, rel))
        if len(commits) > 1 and known:
            sha, when, _ = known[-1]
            count = f"{len(known)} in this shallow clone" if cut else f"{len(commits)} commits"
            sections[section].append(event(
                when, when[:10], f"{name} changed, {count}", sha, rel))
        changes += [event(when, when[:10], f"{name}: {subject}", sha, rel)
                    for sha, when, subject in commits]
    return sections, changes


def _adr_date(record):
    return next((m.group(1) for pattern in (ADR_DATE, OTHER_DATE)
                 for m in map(pattern.match, record["lines"]) if m), None)


def _adr_head(record, records):
    """An ADR's status, with the date of the ADR that changed it."""
    head = status_head(record["status"]) or sanitize(record["status"]) \
        or "no status"
    later = ADR_TOKEN.search(head)
    if later and f"ADR-{later.group(1)}" in records:
        other = _adr_date(records[f"ADR-{later.group(1)}"])
        head += f" ({other})" if other else ""
    return head


def adr_events(root, run, notes):
    """Each ADR the run cites, at its own date, with its status and the
    date of the ADR that superseded or amended it."""
    found, problems = adr_records(root)
    notes += problems
    records = {f"ADR-{r['number']}": r for r in found}
    events = []
    for key in sorted({i for a in run["artifacts"].values()
                       for i in a["ids"] if i.startswith("ADR-")}):
        record = records.get(key)
        if record is None:
            continue
        head = _adr_head(record, records)
        cited = ", ".join(name for name, a in run["artifacts"].items()
                          if key in a["ids"])
        date = _adr_date(record)
        events.append(event(date or "", date,
                            f"{key} {head}, cited by {cited}", ref=key))
    return events


def _title(lines):
    return next((sanitize(line[2:].strip()) for _, line in unfenced(lines)
                 if line.startswith("# ")), None)


def read_meetings(root, notes):
    """[{rel, path, date, title, text, ids}] for each dated record in
    docs/meetings/, in name order. A file with no dated name is named in
    notes, except a README."""
    found = []
    folder = root / MEETINGS_DIR
    err = refused(folder)
    if err:
        notes.append(f"cannot read {MEETINGS_DIR}: {err}")
    for path in [] if err else sorted(folder.glob("*.md")):
        rel = path.relative_to(root).as_posix()
        match = MEETING_FILE.fullmatch(path.name)
        if not match or not valid_day(match.group(1)):
            if path.name != "README.md":
                notes.append(f"{rel} is not read: its name does not start"
                             " with a YYYY-MM-DD- date")
            continue
        text, problem = read_file(path, rel, str)
        if problem:
            notes.append(problem)
        elif text is not None:
            lines = text.splitlines()
            found.append({"rel": rel, "path": path, "date": match.group(1),
                          "title": _title(lines) or path.stem, "text": text,
                          "ids": _tokens(lines)})
    return found


def read_pages(root, notes):
    """[{rel, path, name, title, summary, sources, text}] for each page of
    docs/kb/, `sources` the files that field names and its text without the frontmatter: what a page is linked to is not what it
    says."""
    found = []
    folder = root / "docs" / "kb"
    err = refused(folder)
    if err:
        notes.append(f"cannot read docs/kb: {err}")
    for path in [] if err else sorted(folder.glob("[!.]*.md")):
        rel = path.relative_to(root).as_posix()
        text, problem = read_file(path, rel, str)
        if problem:
            notes.append(problem)
        elif text is not None:
            lines = text.splitlines()
            body = lines[(frontmatter_end(lines) or -1) + 1:]
            summary = (parse_frontmatter(text) or {}).get("summary")
            summary = summary if isinstance(summary, str) else ""
            title = _title(body) or path.stem
            found.append({"rel": rel, "path": path, "name": path.stem, "title": title, "summary": sanitize(summary) or title,
                          "sources": {source.split("#")[0].strip().removeprefix("./")
                                      for item in frontmatter_list(text, "sources") for source in item.split(",")},
                          "text": "\n".join([summary, *body])})
    return found


def page_dates(root, git, edges):
    """(changed(rel), page_event(page, why)) for the pages of docs/kb/."""
    @cache
    def changed(rel):
        """(when, what to add when a cut-off history cannot say when) of the
        last commit to the page REL."""
        sha, _, when = git(["-C", str(root), "--literal-pathspecs", "-c", "log.showSignature=false",
                            "log", "-1", "--format=%h %aI", "--", rel]).strip().partition(" ")
        return when, ", from this commit or an earlier one" if sha and _is_edge(sha, edges) else ""

    def page_event(page, why):
        when, unsure = changed(page["rel"])
        return event(when, None, f"{sanitize(page['rel'])}: {page['summary']} ({why}){unsure}", ref=page["rel"])
    return changed, page_event


def page_events(root, pages, git, names, named="it names the file", paths=()):
    """The pages whose sources name one of PATHS, then those whose text
    `names` tests for, each saying which; newest first."""
    changed, page_event = page_dates(root, git, shallow_edges(root, git))
    found = []
    for page in pages:
        sourced = not page["sources"].isdisjoint(paths)
        why = ["its sources name the file"] * sourced + [named] * names(page["path"], page["text"])
        if why:
            found.append((sourced, _utc(changed(page["rel"])[0]), page_event(page, "; ".join(why))))
    return [e for *_, e in sorted(found, key=lambda each: each[:2], reverse=True)]


def meeting_events(meetings, ids, refs=(), names=None, named="names it"):
    """The meetings that cite one of `ids` or `refs`, or name the file
    `names` tests for (names_file), each saying which."""
    events = []
    for m in meetings:
        why = sorted(m["ids"] & set(ids)) + [
            ref for ref in refs if cites_ref(ref, m["text"])]
        said = [f"cites {', '.join(why)}"] if why else []
        if names and names(m["path"], m["text"]):
            said.append(named)
        if said:
            events.append(event(m["date"], m["date"],
                                f"{m['title']} ({'; '.join(said)})",
                                ref=m["rel"]))
    return events


def ticket_numbers(run):
    """{issue number: how the run names it}: tracker rows, then Closes."""
    found = {}
    for row in breakdown_rows(run["breakdown"] or []):
        if row["issue"] is not None:
            found.setdefault(row["issue"], f"tracker of {row['wo']}"
                             if row["wo"] else "tracker row")
    for number, name in _closes(run):
        found.setdefault(number, f"Closes line in {name}")
    return dict(sorted(found.items()))


def ticket_events(tickets, state, run):
    """Dated ticket events when issue history is read, else one undated
    event per ticket."""
    issues = {n: view_issue(n, state, run) for n in tickets}
    if state["skipped"]:
        return [event("", None, f"#{n} {via}", ref=f"#{n}")
                for n, via in tickets.items()]
    events = []
    for n, via in tickets.items():
        issue = issues[n]
        events.append(event(issue["created_at"], issue["created_at"][:10],
                            f"#{n} opened ({via}):"
                            f" {sanitize(issue.get('title'))}", ref=f"#{n}"))
        if issue.get("closed_at"):
            events.append(event(issue["closed_at"], issue["closed_at"][:10],
                                f"#{n} closed", ref=f"#{n}"))
    timelines, problems = read_timelines(list(tickets), run, LABEL)
    state["notes"].extend(problems)
    events += [event(ts, ts[:10], f"#{n} {kind} {name}", ref=f"#{n}")
               for n, flips in timelines.items() for ts, kind, name in flips]
    return events


def citing_events(record, tickets, state, run):
    """Issues whose text cites the run ref or its PRD id — feedback the
    citation rule (ADR-0092 clause 7) ties to the run."""
    # The product run's ref is the bare word `product`; searching it lists
    # every issue that merely mentions the word (resolve_issue and
    # resolve_kb exclude it for the same reason).
    terms = [t for t in (record["ref"], record["prd"])
             if t and t != "product"]
    if not terms:
        return []
    repo = _gh(state, ["api", REPO], "gh api repo", run, expect=dict)
    if repo is None:
        return []
    # The search endpoint takes no {owner}/{repo}, so it needs the name.
    found = _gh(state, ["api", "-X", "GET", "search/issues", "-f",
                        f"q=repo:{repo.get('full_name')} is:issue "
                        + " OR ".join(f'"{t}"' for t in terms),
                        "-f", f"per_page={ISSUE_WINDOW}"],
                "gh api search/issues", run, expect=dict)
    if found is None:
        return []
    total, items = found.get("total_count"), found.get("items")
    if not isinstance(total, int) or not isinstance(items, list):
        state["notes"].append("issues citing the run were not read (gh api"
                              " search/issues returned no result list)")
        return []
    if found.get("incomplete_results"):
        state["notes"].append("GitHub's issue search timed out, so issues"
                              " citing the run may be missing")
    items = [i for i in items if _is_issue(i)]
    if total > len(items):
        state["notes"].append(f"{total} issues cite the run; only the first"
                              f" {len(items)} were read")
    return [event(i["created_at"], i["created_at"][:10],
                  f"#{i['number']} cites the run"
                  f" ({str(i.get('state', '')).lower()}):"
                  f" {sanitize(i.get('title'))}", ref=f"#{i['number']}")
            for i in items if i["number"] not in tickets]


def _plain(events):
    return [{k: v for k, v in e.items() if k != "sort"} for e in events]


def _ordered(events):
    return _plain(sorted(events, key=lambda e: e["sort"]))


# --- the file view (ADR-0150) -----------------------------------------

def _knows(root, rel, git):
    """True when REL is a file, or one git remembers."""
    return os.path.isfile(root / rel) or bool(git(
        ["-C", str(root), "--literal-pathspecs", "log", "-1", "--format=%h", "--", rel]).strip())


def _named_file(root, folder, key, git):
    """The path of the file KEY names, from FOLDER or else from ROOT, with
    any line number or code marks around it left out; None when no such file
    is or was here. The name as typed comes first."""
    bare = key.strip().strip("`")
    path = AT_LINE.sub("", bare)
    within = path if REPO_ISSUE.fullmatch(path) else path.partition("#")[0]
    for name in dict.fromkeys((key, bare, path, path.replace("\\", "/"), f"{path}.md", within)):
        for base in dict.fromkeys((folder, root)):
            rel = file_key(root, base / name) if name else None
            if (rel and not os.path.isdir(root / rel) and (name != f"{path}.md" or rel.startswith("docs/kb/"))
                    and _knows(root, rel, git)):
                return rel
    return None


def _only_file(root, key, git):
    """The path of the one file git tracks whose path ends in KEY, a name
    with an extension or the last parts of a path; None for none or more."""
    name = "/" + AT_LINE.sub("", key).partition("#")[0].replace("\\", "/")
    if "." not in name.rpartition("/")[2].strip("."):
        return None
    found = {path for path in git(["-C", str(root), "ls-files", "-z"]).split("\0") if path.endswith(name)}
    return found.pop() if len(found) == 1 else None


def _moves(root, rel, git):
    """([(each path git says the file REL had, the commit that moved it on)],
    the path it has now): REL itself when it is here or was deleted."""
    seen = {}
    while rel not in seen and not os.path.lexists(root / rel):
        seen[rel] = sha = git(["-C", str(root), "--literal-pathspecs", "log", "-1", "--format=%H", "--", rel]).strip()
        if sha:
            parts = git(["-C", str(root), "show", "-M", "--diff-filter=R", "--name-status", "--relative", "-z",
                         "--format=", sha]).split("\0")
            rel = dict(zip(parts[1::3], parts[2::3])).get(rel, rel)  # a score, the old path, the new one
    return [(path, sha) for path, sha in seen.items() if path != rel], rel


def _linked_file(root, rest, git):
    """The path in a link's REST, `<branch or commit>/<path>`; None when the
    checkout cannot tell where the branch's name ends."""
    parts = unquote(rest).split("/")
    refs = set(git(["-C", str(root), "for-each-ref", "--format=%(refname)"]).split())
    for at in range(1, len(parts)):
        ref = "/".join(parts[:at])
        if re.fullmatch("[0-9a-f]{7,40}", ref) or refs & {
                f"refs/heads/{ref}", f"refs/remotes/origin/{ref}", f"refs/tags/{ref}"}:
            return "/".join(parts[at:])
    known = [path for at in range(1, len(parts)) if _knows(root, path := "/".join(parts[at:]), git)]
    return known[0] if len(known) == 1 else None


def read_key(root, folder, typed, runs, git):
    """(the key TYPED in FOLDER stands for, problem). A key the rest reads as
    it is, then a file of that name, here or deleted, comes before any other
    reading; what nothing here knows is returned as typed."""
    if typed.startswith((*SCALES, "#")) or typed == "product" or any(
            token.fullmatch(typed) for token in (PRD_TOKEN, ADR_TOKEN, WO_TOKEN)):
        return typed, None
    named = _named_file(root, folder, typed, git)
    if named:
        return typed if file_key(root, typed) == named and not named.startswith("docs/kb/") else named, None
    key = typed.strip().strip("`")
    link = GITHUB_LINK.fullmatch(key) or REPO_ISSUE.fullmatch(key)
    if link:
        try:
            origin = git(["-C", str(root), "remote", "get-url", "origin"]).strip()
        except CLI_FAILURES:
            origin = ""
        here = re.split(r"[/:]", origin.lower().rstrip("/").removesuffix(".git"))[-2:]
        if here != link[1].lower().split("/"):
            return None, f"{LABEL}: {key} names another repository than origin"
        if link[2]:
            return f"#{link[2]}", None
        path = _linked_file(root, link[3], git)
        return path, None if path else (f"{LABEL}: {key} names a branch this checkout does not have: give the path")
    folders = {root / rel for base in (folder, root) if (rel := file_key(root, base / key))}
    meant = sorted(run["ref"] for run in runs if run["ref"] != "product" and (
        run["path"] in folders or run["ref"].partition(":")[2].lower() == key.lower()))
    if len(meant) > 1:
        return None, f"{LABEL}: {key} names more than one run: {', '.join(meant)}"
    if meant:
        return meant[0], None
    issue, written = WRITTEN_ISSUE.fullmatch(key), WRITTEN_ID.fullmatch(key)
    if issue or written:
        return f"#{issue[1]}" if issue else f"{written[1].upper()}-{int(written[2]):04}", None
    only = _only_file(root, key, git)
    if only:
        return only, None
    rel = file_key(root, folder / typed)
    return rel if folder != root and rel and os.path.isdir(root / rel) else typed, None


def file_key(root, key):
    """The key as a path under root (posix, relative), or None when it
    lies outside. It need not exist: git may know a deleted file."""
    path = Path(os.path.normpath(root / key))
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        return None
    return None if rel == "." else rel


def file_commits(root, rel, git):
    """[{sha, when, parents, subject, message, files}] for one file,
    oldest first, following renames. `files` is every path the commit
    touched. A commit with no parent links nothing, so its message and
    files are empty; its subject is still listed as a change."""
    return read_commits(root, ["--follow", "--", rel], git)


def read_commits(root, chosen, git):
    """file_commits' records for the commits `git log` picks with CHOSEN."""
    base = ["-C", str(root), "--literal-pathspecs", "-c",
            "core.quotePath=false", "-c", "log.showSignature=false",
            "-c", "log.diffMerges=separate"]
    out = git([*base, "log", "--format=%x00%h%x1f%aI%x1f%p%x1f%s%x1f%b", *chosen])
    commits = []
    for chunk in out.split("\0")[1:]:
        sha, when, parents, subject, body = chunk.split("\x1f", 4)
        commits.append({"sha": sha, "when": when, "parents": parents,
                        "subject": subject, "files": [],
                        "message": f"{subject}\n{body}" if parents else ""})
    linked = {c["sha"]: c for c in commits if c["parents"]}
    if linked:
        out = git([*base, "show", "--no-color", "--no-renames",
                   "-m", "--first-parent",  # a merge: what it brought in
                   "--relative", "--name-only", "--format=%x00%h",
                   *linked])
        for chunk in out.split("\0")[1:]:
            sha, *files = chunk.split("\n")
            linked[sha]["files"] = [f for f in files if f]
    return commits[::-1]


def names_file(root, rel, git):
    """names(doc, text): whether `text`, from the file `doc`, names the
    file at `rel`. A link names the file it resolves to from `doc`.
    Prose names it by path, or by bare name when that has an extension
    and no other tracked file shares it (`SKILL.md` names no one
    file)."""
    forms, name = [re.escape(rel)], rel.rsplit("/", 1)[-1]
    tracked = git(["-C", str(root), "-c", "core.quotePath=false",
                   "ls-files"]).splitlines()
    if "." in name[1:] and sum(
            t.rsplit("/", 1)[-1] == name for t in tracked) <= 1:
        forms.append(re.escape(name))
    prose = re.compile(rf"(?<![\w./-])(?:\./)?(?:{'|'.join(forms)})"
                       r"(?![\w-]|\.\w)")
    wanted = os.path.normpath(root / rel)

    def names(doc, text):
        for target in local_link_targets(text):
            path = resolve_link(root, doc, target)
            if path and os.path.normpath(path) == wanted:
                return True
            # Read as a link, so never again as prose.
            text = text.replace(f"]({target}", "](").replace(
                f"](<{target}", "](<")
        return bool(prose.search(text))
    return names


def file_decisions(records, own, cited, names, commits, named="it names the file"):
    """The ADRs linked to a file, strongest evidence first, then newest:
    the ADR itself, one the file cites, one naming the file, one changed
    in the same commit, one a commit message cites."""
    changed, messages = set(), set()
    for c in commits:
        changed |= {f"ADR-{n[1]}" for f in c["files"]
                    if f.startswith("docs/adr/")
                    and (n := adr_file_number(f.rsplit("/", 1)[-1]))}
        messages |= {f"ADR-{n}" for n in
                     ADR_TOKEN.findall(c["message"])}
    ranked = []
    for key, record in records.items():
        text = "\n".join(line for _, line in unfenced(record["lines"]))
        # Strongest first: the first that holds ranks the ADR.
        evidence = (
            (key == own, "this decision"),
            (key in cited, "the file cites it"),
            (own and own in _tokens(record["lines"]),
             "it cites this decision"),
            (names(record["path"], text), named),
            (key in changed, "changed in the same commit"),
            (key in messages, "a commit message cites it"))
        held = [n for n, (holds, _) in enumerate(evidence) if holds]
        if not held:
            continue
        why = [evidence[n][1] for n in (held[:1] if key == own else held)]
        date = _adr_date(record)
        ranked.append((held[0], date or "", key, event(
            date or "", date, f"{key} {_adr_head(record, records)}:"
            f" {sanitize(record['title'])} ({'; '.join(why)})", ref=key)))
    ranked.sort(key=lambda r: r[1:3], reverse=True)
    ranked.sort(key=lambda r: r[0])
    return [r[3] for r in ranked]


def _run_title(run):
    return next((t for a in run["artifacts"].values() if (t := _title(a["lines"]))), None)


def file_runs(root, runs, cited, text, names, commits, citer="the file"):
    """(requirement events, feedback events, refs only mentioning it):
    the runs linked to a file, by changing in the same commit or by the
    file citing them. A linked run's Verify-onward artifact that names
    the file is feedback."""
    sections = dict(artifact_sections())
    wanted, feedback, mentions = [], [], []
    for run in runs:
        rel = run["path"].relative_to(root).as_posix() + "/"
        # The product run's directory is docs/ itself, which holds
        # everything else too: only its own artifacts count.
        own = {rel + name for name in sections}
        hits = [c for c in commits if any(
            f in own if run["ref"] == "product" else f.startswith(rel)
            for f in c["files"])]
        naming = [name for name, a in run["artifacts"].items()
                  if names(run["path"] / name, "\n".join(a["lines"]))]
        why = [said for hit, said in (
            (run["prd"] in cited or cites_ref(run["ref"], text),
             f"{citer} cites it"),
            (hits, "changed in the same commit")) if hit]
        if not why:
            if naming:
                mentions.append(run["ref"])
            continue
        label = run["ref"] + (f" ({run['prd']})" if run["prd"] else "")
        title = _run_title(run)
        when = hits[0]["when"] if hits else ""
        wanted.append(event(
            when, when[:10] or None,
            f"{label}{f': {title}' if title else ''} ({'; '.join(why)})",
            hits[0]["sha"] if hits else None, run["ref"]))
        late = [n for n in naming if sections[n] == "feedback"]
        if late:
            feedback.append(event(when, when[:10] or None,
                                  f"{run['ref']} names it in"
                                  f" {', '.join(late)}", ref=run["ref"]))
    return wanted, feedback, mentions


def file_tickets(commits, by="a commit to this file"):
    """One event per commit that closed an issue, each issue at its
    first such commit only."""
    seen, events = set(), []
    for c in commits:
        new = [n for n in dict.fromkeys(CLOSES_TOKEN.findall(
            c["message"])) if n not in seen]
        seen.update(new)
        if new:
            issues = ", ".join(f"#{n}" for n in new)
            events.append(event(c["when"], c["when"][:10],
                                f"{issues} closed by {by}",
                                c["sha"], f"#{new[0]}"))
    return events


def _absent(path):
    """Whether PATH is surely not there: in a locked folder nobody knows."""
    try:
        path.stat()
    except OSError as err:
        return isinstance(err, (FileNotFoundError, NotADirectoryError))
    return False


def _missing(root, ids, text, runs):
    """[a note] naming the ADRs and PRDs of IDS, and the run refs in TEXT,
    that are not here. What is here but cannot be read is no wrong id, and
    a kind the repo has none of may be kept elsewhere: neither is judged."""
    adrs = {f"ADR-{n}" for n, _ in adr_paths(root)}
    missing = {i for i in ids if ADR_TOKEN.fullmatch(i)} - adrs if adrs else set()
    unlisted = []
    folders = [path for path in run_dirs(root, unlisted) if path != root / "docs"]
    read = {run["path"] for run in runs if "prd.md" in run["artifacts"]}
    if runs and not unlisted and all(path in read or _absent(path / "prd.md") for path in (root / "docs", *folders)):
        missing |= {i for i in ids if PRD_TOKEN.fullmatch(i)} - {run["prd"] for run in runs}
    if folders and not unlisted:  # a compacted run is a folder with no artifact
        missing |= set(RUN_REF.findall(text)) - {run_ref(root, path) for path in folders}
    if not missing:
        return []
    named = sorted(missing)
    shown, more = named[:NAMED_OTHERS], len(named) - NAMED_OTHERS
    last = f"{more} more" if more > 0 else shown.pop()
    return [f"it cites {', '.join(shown)}{' and ' if shown else ''}{last}: not among the ADRs in docs/adr/ and the runs here"]


def _shallow(root, git):
    if git(["-C", str(root), "rev-parse",
            "--is-shallow-repository"]).strip() != "true":
        return []
    return ["the clone is shallow, so older commits are not read"
            " (git fetch --unshallow)"]


def build_file(root, key, rel, runs, notes, since, git, was=()):
    """(view, problems) for one file, from files and git alone. WAS is each
    path it had since the one asked for, with the commit that moved it on.
    Records still name it by those. A later path is read from its move on:
    another file may have had that name before, and of files that were alike
    `--follow` may take another one's past."""
    paths = [path for path, _ in was] + [rel]
    commits = file_commits(root, paths[0], git)
    for (_, sha), path in zip(was, paths[1:]):
        known = {c["sha"] for c in commits}
        commits += [c for c in read_commits(root, [f"{sha}..HEAD", "--", path], git) if c["sha"] not in known]
    path = root / rel
    if os.path.isdir(path):
        return None, [f"{LABEL}: {key} is a directory; name one file"]
    if not commits and not os.path.isfile(path):
        return None, [f"{LABEL}: {sanitize(key)} is not a run ref, typed id,"
                      " issue number (#N), docs/kb/ page or file git"
                      " knows"]
    text, problem = read_file(path, rel, str)
    if problem:
        notes.append(problem)
    elif text is None:
        try:
            path.stat()
        except PermissionError as err:  # read_file says None from Python 3.14
            notes.append(f"cannot read {rel}: {err}")
        except OSError:
            notes.append(f"{rel} is no longer in the tree")
    if not commits:
        notes.append(f"{rel} is not committed")
    notes.extend(_shallow(root, git))
    text = text or ""
    lines = text.splitlines()
    # Only markdown fences quote; in code a ``` is just text.
    cited = _tokens(lines) if rel.endswith(".md") else (
        set(PRD_TOKEN.findall(text)) | {
            f"ADR-{n}" for n in ADR_TOKEN.findall(text)})
    notes.extend(_missing(root, cited, "\n".join(line for _, line in unfenced(lines)) if rel.endswith(".md") else "", runs))
    found, problems = adr_records(root)
    notes.extend(problems)
    own = next((f"ADR-{number}" for number, adr in adr_paths(root) if adr == path), None)
    # Of two files that hold one number, the traced one is the decision.
    records = {f"ADR-{r['number']}": r for r in sorted(found, key=lambda r: r["path"] == path)}
    named = [names_file(root, path, git) for path in paths]

    def names(doc, text):
        return any(one(doc, text) for one in named)

    decisions = file_decisions(records, own, cited, names, commits)
    wanted, feedback, mentions = file_runs(root, runs, cited, text, names,
                                           commits)
    # Runs cite an ADR by its number, not by its path.
    citing = {r["ref"] for r in _citing(runs, own)} - {e["ref"] for e in wanted}
    mentions = [r["ref"] for r in runs if r["ref"] in citing.union(mentions)]
    if mentions:
        more = len(mentions) - NAMED_OTHERS
        notes.append("mentioned, but not changed, by"
                     f" {', '.join(mentions[:NAMED_OTHERS])}"
                     + (f" and {more} more" if more > 0 else ""))
    linked = {e["ref"] for e in decisions}
    refs = [e["ref"] for e in wanted]
    prds = {r["prd"] for r in runs if r["ref"] in refs and r["prd"]}
    meetings = meeting_events(
        [m for m in read_meetings(root, notes) if m["rel"] != rel],
        linked | prds, refs, names)
    pages = page_events(root, [p for p in read_pages(root, notes) if p["rel"] != rel], git, names, paths=paths)
    changes = [event(c["when"], c["when"][:10], sanitize(c["subject"]),
                     c["sha"], rel) for c in commits]
    start, changes = _changes(changes, since, shallow_edges(root, git))
    return {
        "key": key, "run": None, "prd": None,
        "head": git(["-C", str(root), "rev-parse", "--short",
                     "HEAD"]).strip(),
        "since": start,
        "issue_history": "not read (a file view reads git only)",
        "notes": notes,
        "tickets": _ordered(file_tickets(commits)),
        "requirements": _ordered(wanted),
        "meetings": _ordered(meetings),
        "decisions": _plain(decisions),
        "pages": _plain(pages),
        "feedback": _ordered(feedback),
        "changes": changes,
    }, []


def change_commits(root, key, git):
    """(the commits that landed pull request KEY, `#N`, else those that
    closed issue KEY; [(how it bears on them, commit)] for each other that
    cites it), oldest first."""
    cites = _cites_number(key)
    commits = [c for c in read_commits(root, ["--fixed-strings", f"--grep={key}"], git) if cites(None, c["message"])]
    landed = [c for c in commits if c["subject"].endswith(f"({key})")
              or c["subject"].startswith(f"Merge pull request {key} ")]
    closing = [c for c in commits if key[1:] in CLOSES_TOKEN.findall(c["message"])]
    landed = landed or closing
    others = [c for c in commits if landed and c not in landed]
    if not others:
        return landed, []

    # By ancestry: a rebased commit keeps an older date, and one on a
    # parallel branch came neither before nor after.
    def shas(*chosen):
        return set(git(["-C", str(root), "rev-list", "--abbrev-commit", *chosen]).split())
    before = shas(landed[0]["sha"])
    after = shas("--ancestry-path", f"{landed[0]['sha']}..HEAD")
    return landed, [(("earlier " if c["sha"] in before else "later " if c["sha"] in after else "")
                     + f"commit {'closes' if c in closing else 'cites'} it", c) for c in others]


def _cites_number(key):
    """names(doc, text): whether TEXT cites the issue KEY of this repo."""
    cited = _issue(key)
    return lambda doc, text: bool(cited.search(text))


def _issue(*keys):
    """A pattern for a citation of one of KEYS, issues of this repo."""
    return re.compile(rf"(?<![\w/&-])(?:{'|'.join(keys)})(?!\w)")


def build_change(root, key, commits, others, runs, notes, since, git):
    """The view of the change COMMITS made, from files and git alone."""
    names, said = _cites_number(key), f"cites {key}"
    message = "\n".join(c["message"] for c in commits)
    found, problems = adr_records(root)
    notes.extend(problems)
    records = {f"ADR-{r['number']}": r for r in found}
    decisions = file_decisions(records, None, set(), names, commits, f"it {said}")
    wanted, feedback, mentions = file_runs(root, runs, _tokens(message.splitlines()), message, names, commits, "a commit message")
    notes.extend(_shallow(root, git))
    if mentions:
        notes.append(f"cited, but not changed, by {', '.join(mentions[:NAMED_OTHERS])}")
    refs = [e["ref"] for e in wanted]
    ids = {e["ref"] for e in decisions} | {r["prd"] for r in runs if r["ref"] in refs and r["prd"]}
    changes = [event(c["when"], c["when"][:10], sanitize(c["subject"]), c["sha"], key) for c in commits]
    start = since or min(c["date"] for c in changes)
    lines = [line for c in commits for line in c["message"].splitlines()[1:]]
    return {
        "key": key, "run": None, "prd": None,
        "head": git(["-C", str(root), "rev-parse", "--short", "HEAD"]).strip(),
        "since": start,
        "issue_history": "not read (a change view reads git only)",
        "notes": notes,
        "tickets": _ordered(file_tickets(commits, "this change")),
        "requirements": _ordered(wanted),
        "meetings": _ordered(meeting_events(read_meetings(root, notes), ids, refs, names, said)),
        "decisions": _plain(decisions),
        "pages": _plain(page_events(root, read_pages(root, notes), git, names, said)),
        "feedback": _ordered(feedback + [
            event(c["when"], c["when"][:10], f"{how}: {sanitize(c['subject'])}", c["sha"], key)
            for how, c in others]),
        "changes": _ordered([c for c in changes if c["date"] >= start]),
        "message": [said for line in lines if (said := sanitize(line, 1000)) and not TRAILER.fullmatch(said)],
        "files": sorted({sanitize(f, 1000) for c in commits for f in c["files"]}),
    }


# What a question about a decision is made of, whatever it is about.
ASKING = frozenset(
    "a about an and are as at be because been being between by can chose choose chosen could decide decided did do does"
    " doing don for from had has have how i in instead into is isn it its made make me my not of on or our ours pick picked"
    " reason should so than that the their them then there these they this those to us use used uses using was we were what"
    " when where which who whom whose why will with would you your aren couldn didn doesn hadn hasn haven shouldn wasn weren won wouldn".split())


def topic_words(key):
    """{word: its pattern} for the words of KEY, {} when it is written as a
    path or a run. The words a question is made of are left out, unless there
    is no other."""
    bare = AT_LINE.sub("", key.strip("`\"' ,;")).lower()
    if "/" in bare or "\\" in bare or re.search(r"\w\.\w+$", bare) or bare.startswith(SCALES):
        return {}
    said = re.sub(r"['\u2019](?:s|t|re|ve|ll|d|m)(?![^\W_])", "", key.lower()).split()
    parts = {word.strip("`\"'.,;:?!()[]\u201c\u201d\u2018\u2019\u2026"): re.findall(r"[^\W_]+", word) for word in said}
    parts = {word: part for word, part in parts.items() if part}
    asked = {word: part for word, part in parts.items() if word not in ASKING} or parts
    return {word: re.compile(r"(?<![^\W_])" + r"[\W_]+".join([*(
        _forms(each) + (r"[^\W_]*" if len(each) > 3 and each.isalpha() else "") for each in part[:-1]), _forms(part[-1])]), re.IGNORECASE)
            for word, part in asked.items()}


def _forms(word):
    """A pattern for the start of WORD in any of its forms: `retired` finds
    `retire` and `retiring`, and `state` does not find `status`."""
    if not word.isascii() or not word.isalpha():
        return re.escape(word)
    if re.search(r"..(?:[cs]h|x|ss|zz|[^aeo]us)es\Z", word):
        word = word[:-2]
    elif re.search(r"[a-z]{2}[^siu]s\Z", word) and not word.endswith("ies"):
        word = word[:-1]
    stem = re.sub(r"(?:ies|ied|(?<!^.)(?<!^..)y)\Z", "", word)
    if stem != word and len(stem) > 2:
        return stem + "(?:y|ie)"
    stem = re.sub(r"(?:ing|(?<!e)ed|e)\Z", "", word)
    if stem == word or len(stem) < 3 or not re.search("[aeiouy]", stem):
        return word
    # `note` is not `not`, nor `role` `roll`: here the `e` is part of the word.
    if word.endswith("e") or re.fullmatch("[^aeiou]*[aeiouy][^aeiouywx]", stem):
        return stem + "(?:e|ing|ion|al|or)"
    if stem[-1] == stem[-2] and stem[-1] not in "aeioulsz":
        stem = stem[:-1]
    return rf"{stem}{stem[-1]}?(?:e|ing|ion|al|or|s?(?![^\W_]))"


def born(root, git):
    """{path: (short sha, ISO author date)} of the commit that added each
    file in docs/, through its renames, in one read of git."""
    log = git(["-C", str(root), "-c", "log.showSignature=false", "-c", "log.showRoot=true", "log", "-z", "--relative",
               "--encoding=UTF-8", "-M", "--diff-filter=AR", "--name-status", "--format=%x01%h %aI", "--", "docs"])
    found, now, commit = {}, {}, None
    words = iter(log.split("\0"))
    # Newest first. NOW is each older path's name today, "" once an older
    # file of that name can only be another, since deleted.
    for word in words:
        word = word.lstrip("\n")
        if word.startswith("\x01"):
            commit = tuple(word[1:].split())
        elif word.startswith("R"):
            old, new = next(words), next(words)
            now[old] = now.get(new, new)
            now[new] = ""
        elif word == "A":
            path = next(words)
            found.setdefault(now.get(path, path), commit)
    return found


def build_topic(root, key, words, runs, notes, since, git, said=None):
    """(view, problems): the view of what holds every one of WORDS, from
    files and git alone. When nothing does the view is None, and for two
    words or more a problem says which of them are here at all. SAID takes
    the place of the note on how KEY was read."""
    here = set()

    def hold(text):
        here.update(word for word, pattern in asked.items() if word not in here and pattern.search(text))
        times = 0
        for word in words:
            found = len(word.findall(text))
            if not found:
                return 0
            times += found
        return times

    def best(kind, items):
        """The items that hold the words: in the title or name first, newest
        first, then by how often. ITEMS: (title, name, text, date, the event
        for a reason)."""
        held = []
        for title, name, text, date, make in items:
            why = "in its title" if hold(title) else "in its name" if hold(f"{name} {title}") else ""
            times = 0 if why else hold(f"{name} {text}")
            if why or times:
                held.append((bool(why), times, (date() if callable(date) else date) or "", why or "in its text", make))
        held.sort(key=lambda each: each[:3], reverse=True)
        if len(held) > TOPIC_SHOWN:
            notes.append(f"more {kind} that hold it: {len(held) - TOPIC_SHOWN}")
        return [make(why) for *_, why, make in held[:TOPIC_SHOWN]]

    def started(run):
        nonlocal made
        made = born(root, git) if made is None else made
        paths = [(run["path"] / name).relative_to(root).as_posix() for name in run["artifacts"]]
        found = [made[path] for path in paths if path in made]
        return (*min(found, key=lambda each: _utc(each[1]), default=(None, "")),
                any(_is_edge(sha, edges) for sha, _ in found))

    def run_event(run, why):
        title = _run_title(run)
        sha, when, cut = started(run)
        label = run["ref"] + (f" ({run['prd']})" if run["prd"] else "")
        said = f"{label}{f': {title}' if title else ''} ({why})"
        if cut:
            said += ", from this commit or an earlier one"
        return event(when, when[:10] or None, said, sha, run["ref"])
    held = "its words" if len(words) == len(key.split()) else sanitize(", ".join(words))
    asked, words = words, words.values()
    notes.append(said or f"{key} is no key, so these are what holds {held}; open or trace one")
    told = len(notes)
    found, problems = adr_records(root)
    records = {f"ADR-{r['number']}": r for r in found}
    made = None
    edges = shallow_edges(root, git)
    decisions = best("decisions", [
        (r["title"], f"{ref} {r['path'].stem}", "\n".join(r["lines"]), _adr_date(r), lambda why, ref=ref, r=r: event(
            "", _adr_date(r), f"{ref} {_adr_head(r, records)}: {sanitize(r['title'])} ({why})", ref=ref))
        for ref, r in records.items()])
    wanted = best("requirements", [
        (_run_title(run) or "", run["ref"], "\n".join(line for a in run["artifacts"].values() for line in a["lines"]),
         lambda run=run: _utc(started(run)[1]),
         lambda why, run=run: run_event(run, why)) for run in runs if run["artifacts"]])
    meetings = best("meetings", [
        (m["title"], m["path"].stem, m["text"], m["date"],
         lambda why, m=m: event(m["date"], m["date"], f"{m['title']} ({why})", ref=m["rel"]))
        for m in read_meetings(root, notes)])

    changed, page_event = page_dates(root, git, edges)
    pages = best("pages", [
        (p["title"], p["name"], p["text"], lambda p=p: _utc(changed(p["rel"])[0]), lambda why, p=p: page_event(p, why))
        for p in read_pages(root, notes)])
    changes = []
    below = git(["-C", str(root), "rev-parse", "--show-prefix"]).strip()
    log = git(["-C", str(root), "-c", "log.showSignature=false", "log", "-z", "--encoding=UTF-8",
               "--format=%h%x09%aI%x09%s", *(["--", "."] if below else [])])
    for line in filter(None, log.split("\0")):
        sha, when, subject = line.split("\t", 2)
        if hold(subject) and (since is None or _utc(when)[:10] >= since):
            number = re.search(r"\((#[1-9][0-9]*)\)$", subject)
            changes.append(event(when, when[:10], sanitize(subject), sha, number and number[1]))
    if len(changes) > TOPIC_SHOWN:
        notes.append(f"older commits that hold it: {len(changes) - TOPIC_SHOWN}")
    changes = changes[:TOPIC_SHOWN]
    if not (decisions or pages or wanted or meetings or changes):
        if len(asked) < 2:
            return None, []
        there, gone = ([sanitize(word) for word in asked if (word in here) == is_here] for is_here in (True, False))
        return None, [f"{LABEL}: nothing here holds " + (
            _listed(gone, "or") if not there else f"all of {', '.join(map(sanitize, asked))}; " + (
                f"it has {_listed(there, 'and')}, but not {_listed(gone, 'or')}" if gone else "each is here, but not together" + (f" since {since}" if since else ""))),
            *(f"{LABEL}: {note}" for note in notes[told:] + _shallow(root, git))]  # a word may be in what was not read
    return {
        "key": key, "run": None, "prd": None,
        "head": git(["-C", str(root), "rev-parse", "--short", "HEAD"]).strip(),
        "since": since or min((c["date"] for c in changes), default=None),
        "issue_history": "not read (a topic view reads git only)",
        "notes": notes + problems + _shallow(root, git),
        "requirements": _plain(wanted), "meetings": _plain(meetings), "decisions": _plain(decisions),
        "pages": _plain(pages), "changes": _ordered(changes),
    }, []


def _listed(words, last):
    return f" {last} ".join(filter(None, (", ".join(words[:-1]), words[-1])))


def file_for(root, key, runs):
    """The file a key is read as, or None when it names a run: a path of
    no other key kind, the file of an ADR, or a kb page whose sources lead
    to no run."""
    if ADR_TOKEN.fullmatch(key):
        return next(iter(_adr_files(root, key)), None)
    if (key.startswith((*SCALES, "#")) or key == "product"
            or PRD_TOKEN.fullmatch(key) or WO_TOKEN.fullmatch(key)):
        return None
    if key.startswith("docs/kb/") and key.endswith(".md"):
        found, said = resolve_kb(root, key, runs)
        return None if found or said else key
    return file_key(root, key)


def build(root, key, record, notes, state, run, since, git, runs):
    edges = shallow_edges(root, git)
    sections, changes = artifact_events(root, record, git, edges)
    sections["decisions"] += adr_events(root, record, state["notes"])
    state["notes"].extend(_missing(root, {i for a in record["artifacts"].values() for i in a["ids"]}, "", runs))
    tickets = ticket_numbers(record)
    sections["meetings"] = meeting_events(
        read_meetings(root, state["notes"]),
        {i for a in record["artifacts"].values() for i in a["ids"]
         if i.startswith("ADR-")} | {record["prd"]}, [record["ref"]],
        tickets and (lambda doc, text: bool(_issue(*(f"#{n}" for n in tickets)).search(text))), "cites its issue")
    sections["tickets"] = ticket_events(tickets, state, run)
    sections["feedback"] += citing_events(record, tickets, state, run)
    start, changes = _changes(changes, since, edges)
    return {
        "key": key, "run": record["ref"], "prd": record["prd"],
        "head": git(["-C", str(root), "rev-parse", "--short",
                     "HEAD"]).strip(),
        "since": start,
        "issue_history": (f"not read ({state['skipped']})"
                          if state["skipped"] else "read"),
        "notes": notes + ([f"issue history not read ({state['skipped']})"]
                          if state["skipped"] else []) + state["notes"],
        **{name: _ordered(sections[name]) for name in SECTIONS},
        "changes": changes,
    }


# --- rendering --------------------------------------------------------

def _line(e):
    tail = f"  {e['commit']}" if e["commit"] else ""
    return f"  {e['date'] or NO_DATE}  {e['text']}{tail}"


def blocks(view):
    """[(head lines, items, best first)] of the report. A list that is not
    best first is by date, so its end is its newest."""
    prd = f" ({view['prd']})" if view["prd"] else ""
    found = [([f"{view['run'] or view['key']}{prd} as of {view['head']}", *(f"note: {n}" for n in view["notes"])], [], True)]
    for name in SECTIONS if view["run"] else FILE_SECTIONS:
        if name not in view or name in ("meetings", "pages") and not view[name]:
            continue
        # A word search, which has no tickets, ranks every list but the commits.
        best_first = "tickets" not in view or not view["run"] and name in ("decisions", "pages")
        found.append(([name.upper()], [_line(e) for e in view[name]], best_first))
    found.append(([f"CHANGES SINCE {view['since'] or 'the start'}"], [_line(e) for e in view["changes"]], False))
    for name in ("message", "files"):  # a change view's own
        if view.get(name):
            found.append(([name.upper()], [f"  {line}" for line in view[name]], True))
    return found


def render(view):
    return [line for head, items, _ in blocks(view) for line in head + items]


def _size(lines):
    """Bytes of LINES. A name that is not UTF-8 holds surrogates."""
    return sum(len(line.encode("utf-8", "surrogatepass")) + 1 for line in lines)


def cap(lines, budget, cut=False):
    """The lines that fit in `budget` bytes, newline-terminated; when they
    do not all fit, or were CUT before, the last line kept is a marker
    saying so."""
    if not cut and _size(lines) <= budget:
        return "".join(f"{line}\n" for line in lines)
    marker = _marker(budget)
    kept, size = [], _size([marker])
    for line in lines:
        size += _size([line])
        if size > budget:
            break
        kept.append(line)
    return "".join(f"{line}\n" for line in [*kept, marker])


def _marker(budget):
    return f"... cut at {budget} bytes; raise --budget"


def fit(view, budget):
    """The report in at most `budget` bytes. One that does not fit keeps
    SHOWN_AT_LEAST items of each list, the best or the newest; the room
    that is left goes to the lists in order. Each says how many it left
    out, and the last line that the report was cut."""
    lines = render(view)
    if _size(lines) <= budget:
        return cap(lines, budget)
    # What has no date (an artifact not committed yet, a run the file cites)
    # is not known to be old: a cut list keeps it, after the newest.
    parts = [(head, items if best_first else sorted(items, key=lambda line: line.startswith(f"  {NO_DATE}  ")), best_first)
             for head, items, best_first in blocks(view)]

    def left_out(items, best_first, count):
        left = len(items) - count
        return [f"  ... {left} {'more' if best_first else 'earlier'}"] if left else []

    def shown(items, best_first, count):
        told = left_out(items, best_first, count)
        return items[:count] + told if best_first else told + items[len(items) - count:]
    counts = [min(SHOWN_AT_LEAST, len(items)) for _, items, _ in parts]
    room = budget - _size([_marker(budget)]) - sum(
        _size(head + shown(items, best_first, count)) for (head, items, best_first), count in zip(parts, counts))
    for n, (_, items, best_first) in enumerate(parts):
        while counts[n] < len(items):
            count = counts[n]
            following = items[count if best_first else -count - 1]
            more = _size([following, *left_out(items, best_first, count + 1)]) - _size(left_out(items, best_first, count))
            if more > room:
                break
            room -= more
            counts[n] += 1
    return cap([line for (head, items, best_first), count in zip(parts, counts)
                for line in head + shown(items, best_first, count)], budget, True)


def _git(args):
    # A path or message in another encoding must not stop the trace.
    return runner("git", errors="replace")(args).stdout


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python3 tools/trace.py",
        description="One dated view of ticket ->"
        " requirement -> decision -> feedback for a key (ADR-0092).")
    parser.add_argument("key", nargs="+", help="a run ref, an id, an issue number (#N), a file or page, or the words to look for")
    parser.add_argument("--json", action="store_true", help="print the whole view as JSON, never cut")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET, metavar="BYTES", help="where to cut the text (default: %(default)s)")
    parser.add_argument("--since", metavar="YYYY-MM-DD", help="leave out the changes before this day")
    parser.add_argument("--root", metavar="DIR", help="the repo to read (default: the checkout around this folder)")
    return parser.parse_args(argv)


def root_gh(root):
    """The gh port scoped to root: gh resolves its repo from the working
    directory, which must be the checkout being traced (#1875)."""
    run = runner("gh")
    return lambda args: run(args, cwd=root).stdout


def main(argv, run=None, environ=os.environ, git=_git):
    args = parse_args(argv)
    args.key = " ".join(args.key)
    # An argument that is not UTF-8 arrives with surrogates, which no
    # report can print.
    args.key = re.sub("[\ud800-\udfff]", "\ufffd", args.key)
    if args.since is not None and not valid_day(args.since):
        return report(LABEL, [f"{LABEL}: --since takes YYYY-MM-DD, not"
                              f" {args.since!r}"])
    if args.root is None:
        folder = Path.cwd()
        root = checkout() or folder
    else:
        root = folder = Path(args.root).resolve()
    if not root.is_dir():
        return report(LABEL, [f"{LABEL}: --root {args.root!r} is not a"
                              " directory"])
    run = run or root_gh(root)
    state = gh_state(environ)
    runs = read_runs(root, state["notes"])
    unread = [f"{LABEL}: {note}" for note in state["notes"]]
    try:
        args.key, problem = read_key(root, folder, args.key, runs, git)
        if problem:
            return report(LABEL, [problem])
        rel = file_for(root, args.key, runs)
        path = args.key if rel is None and args.key.startswith("docs/kb/") else rel
        was, now = _moves(root, path, git) if path else ([], path)
        if was:
            state["notes"].append(f"{path} is now {now}")
            args.key, rel = now, now if rel else file_for(root, now, runs)  # a file stays one in docs/kb/
        same = rel and ADR_TOKEN.fullmatch(args.key) and _adr_files(root, args.key)[1:]
        if same:
            state["notes"].append(f"this is {rel}; {args.key} is also {' and '.join(same)}")
        if rel:
            view, problems = build_file(root, args.key, rel, runs,
                                        state["notes"], args.since, git, was)
            words = {} if view or os.path.isdir(root / rel) else topic_words(args.key)
            if words:
                view, said = build_topic(root, sanitize(args.key), words, runs, state["notes"], args.since, git)
                problems = said if view else said or problems
        elif ISSUE_KEY.fullmatch(args.key) and not tracked_by(root, int(args.key[1:]), runs)[0] and (
                change := change_commits(root, args.key, git))[0]:
            view, problems = build_change(root, args.key, *change, runs, state["notes"], args.since, git), []
        else:
            record, notes, problems = resolve(root, args.key, runs, state,
                                              run)
            view = None if problems else build(
                root, args.key, record, notes, state, run, args.since, git, runs)
            if problems and ISSUE_KEY.fullmatch(args.key):
                view, _ = build_topic(root, args.key, {args.key: _issue(args.key)}, runs, state["notes"], args.since, git,
                                      f"no run tracks {args.key}, so this is what cites it; open or trace one")
                if view:
                    problems = []
                    view["issue_history"] = "read"
                    if state["skipped"]:
                        view["issue_history"] = f"not read ({state['skipped']})"
                        view["notes"].append(f"issue history {view['issue_history']}")
    except CLI_FAILURES as err:
        denied = isinstance(err, PermissionError) and err.filename != "git"
        return report(LABEL, [f"{LABEL}: {'cannot read' if denied else 'git is unavailable'}:"
                              f" {detail(err)}"])
    if problems:  # the key may be in what could not be read
        return report(LABEL, problems + unread + [f"{LABEL}: {problem}" for problem in read_adrs(root)[1]])
    if args.json:
        print(json.dumps(view, indent=2))
    else:
        sys.stdout.write(fit(view, args.budget))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
