#!/usr/bin/env python3
"""goal_metrics: ADR-0135's four goal metrics over merged pull requests.

    python3 tools/goal_metrics.py [--days N] [--owner LOGIN] [--markdown]
                                  [--append docs/factory/goal-metrics.jsonl]
                                  [--register docs/process-register.md]

Prints one JSON row (or, with --markdown, a table for the weekly cost
report issue), then the `goal: N problem(s)` summary; --append also adds
the JSON row to the JSON-lines ledger. Nothing is written when a gh read
fails or comes back truncated, so a ledger row is always a whole window.

- product PR: a merged PR touching a shipped path (SHIPPED_PREFIXES,
  SHIPPED_FILES); every other merged PR is overhead.
- overhead_ratio: overhead PRs / all PRs merged in the window.
- lead_time_hours_median: per product PR merged in the window, merge time
  minus the earlier of its creation and its earliest closing issue's.
- unattended_share: product PRs merged in the window with no Owner
  commit, review or comment before the merge. Agent commits carry no
  GitHub login, so a commit bearing the Owner's login is a real touch.
- escape_rate: product PRs merged in the window and at least HINDSIGHT
  days ago that a later merged PR names within HINDSIGHT days — a revert
  mentioning #N, or a `Fixes-PR: #N` line — or, when that fix names no
  PR at all, a `fix` PR touching one of the same shipped files.
- sunset_flags: process-register rows whose "Last real catch" cell holds
  no date, or one older than SUNSET_DAYS (ADR-0135's sunset rule). An
  absent register flags nothing.
"""
import argparse
import json
import re
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cli import CLI_FAILURES, append_line, detail, gh_read, gh_runner, report

LABEL = "goal"
WINDOW = 1000
HINDSIGHT = 14
SUNSET_DAYS = 60
# one-owner: trace.DAY (ADR-0061) — independent tool; sharing a one-line date regex adds unnecessary coupling
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
SHIPPED_PREFIXES = ("skills/", ".claude-plugin/", ".antigravity-plugin/",
                    ".codex-plugin/", ".agents/",
                    "output-styles/", "vendor/")
SHIPPED_FILES = ("docs/pipeline-protocol.md",)
# No `commits`: gh nests commit authors under each page of 100 PRs, past
# GraphQL's 500,000-node ceiling, so commit logins are a REST read per
# product PR (read_commits) instead.
PR_FIELDS = ("number,title,body,createdAt,mergedAt,files,"
             "closingIssuesReferences,reviews,comments")
COMMIT_READERS = 8
FIXES_PR = re.compile(r"^Fixes-PR:\s*#(\d+)", re.MULTILINE)
FIXES_NONE = re.compile(r"^Fixes-PR:\s*none\b", re.MULTILINE | re.IGNORECASE)
FIX_TITLE = re.compile(r"^fix(\([^)]*\))?!?:")


def is_shipped(path):
    return path.startswith(SHIPPED_PREFIXES) or path in SHIPPED_FILES


def parse_time(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def shipped_files(record):
    return {f["path"] for f in record.get("files") or []
            if is_shipped(f["path"])}


def lead_hours(record, issue_created):
    starts = [parse_time(record["createdAt"])]
    starts += [parse_time(issue_created[ref["number"]])
               for ref in record.get("closingIssuesReferences") or []
               if ref["number"] in issue_created]
    return (parse_time(record["mergedAt"]) - min(starts)).total_seconds() / 3600


def touched_by(record, owner):
    merged = parse_time(record["mergedAt"])
    if any(author.get("login") == owner
           for commit in record.get("commits") or []
           for author in commit.get("authors") or []):
        return True
    events = [(r.get("author") or {}, r.get("submittedAt"))
              for r in record.get("reviews") or []]
    events += [(c.get("author") or {}, c.get("createdAt"))
               for c in record.get("comments") or []]
    return any(author.get("login") == owner and stamp
               and parse_time(stamp) < merged for author, stamp in events)


def names(fix, number):
    """Whether merged PR `fix` names PR `number` as the one it repairs."""
    title = fix.get("title") or ""
    body = fix.get("body") or ""
    text = f"{title}\n{body}"
    # `#12` must not match inside `#123`: the reference ends at a non-digit.
    if title.startswith("Revert") and re.search(
            rf"#{number}(?!\d)", text):
        return True
    return str(number) in FIXES_PR.findall(body)


def escaped(record, later):
    merged = parse_time(record["mergedAt"])
    deadline = merged + timedelta(days=HINDSIGHT)
    files = shipped_files(record)
    for fix in later:
        moment = parse_time(fix["mergedAt"])
        if not merged < moment <= deadline:
            continue
        if names(fix, record["number"]):
            return True
        title = fix.get("title") or ""
        body = fix.get("body") or ""
        if (FIX_TITLE.match(title)
                and not FIXES_PR.search(body)
                and not FIXES_NONE.search(body)
                and files & shipped_files(fix)):
            return True
    return False


def share(part, whole):
    return None if not whole else round(len(part) / len(whole), 4)


def compute(prs, issue_created, owner, now, days):
    """The metrics row for the `days` window ending at `now`. `prs` are
    merged PR records (gh pr list --json PR_FIELDS), which may reach back
    before the window; `issue_created` maps issue number to createdAt."""
    start = now - timedelta(days=days)
    in_window = [p for p in prs if parse_time(p["mergedAt"]) >= start]
    product = [p for p in in_window if shipped_files(p)]
    judged = [p for p in product if parse_time(p["mergedAt"])
              <= now - timedelta(days=HINDSIGHT)]
    escapes = sorted(p["number"] for p in judged if escaped(p, in_window))
    leads = [lead_hours(p, issue_created) for p in product]
    unattended = [p for p in product if not touched_by(p, owner)]
    return {
        "date": now.strftime("%Y-%m-%d"),
        "window_days": days,
        "owner": owner,
        "merged_prs": len(in_window),
        "product_prs": len(product),
        "overhead_ratio": share([p for p in in_window
                                 if not shipped_files(p)], in_window),
        "lead_time_hours_median": (round(statistics.median(leads), 1)
                                   if leads else None),
        "unattended_share": share(unattended, product),
        "escape_rate": share(escapes, judged),
        "escaped": escapes,
    }


def sunset_flags(text, now):
    """Process names in the register table whose last real catch is
    missing or before now - SUNSET_DAYS, in table order. A table it
    cannot read (no Process column, a row short of a cell) raises
    ValueError naming what is missing."""
    cutoff = (now - timedelta(days=SUNSET_DAYS)).strftime("%Y-%m-%d")
    columns, flags = None, []
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not line.lstrip().startswith("|"):
            columns = None
        elif columns is None:
            columns = cells if "Last real catch" in cells else None
            if columns and "Process" not in columns:
                raise ValueError("the register table has no Process column")
        elif not set(line.strip()) <= set("|-: "):
            catch = cell(cells, columns, "Last real catch", line)
            found = DATE.search(catch)
            if (catch.startswith("none found") or not found
                    or found.group() < cutoff):
                flags.append(cell(cells, columns, "Process", line))
    return flags


def cell(cells, columns, name, line):
    index = columns.index(name)
    if index >= len(cells):
        raise ValueError(f"row '{line.strip()}' has no {name} cell")
    return cells[index]


def read_flags(path, now):
    """(flags, problems); an absent register flags nothing."""
    try:
        return sunset_flags(path.read_text(encoding="utf-8"), now), []
    except FileNotFoundError:
        return [], []
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        reason = exc if isinstance(exc, ValueError) else detail(exc)
        return [], [f"{LABEL}: cannot read {path}: {reason}"]


def percent(value):
    return "n/a" if value is None else f"{value * 100:.1f}%"


def markdown(row):
    """The row as the table the weekly cost report issue carries."""
    lead = row["lead_time_hours_median"]
    escaped = ", ".join(f"#{n}" for n in row["escaped"]) or "none"
    return "\n".join([
        f"## Goal metrics (ADR-0135), {row['window_days']} days to"
        f" {row['date']}",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        "| Lead time, median (product PRs) | "
        + ("n/a" if lead is None else f"{lead} h") + " |",
        f"| Escape rate | {percent(row['escape_rate'])} |",
        f"| Unattended share | {percent(row['unattended_share'])} |",
        f"| Overhead ratio | {percent(row['overhead_ratio'])}"
        f" ({row['merged_prs'] - row['product_prs']} of"
        f" {row['merged_prs']} merged PRs) |",
        "",
        f"Escaped product PRs: {escaped}.",
        "",
        "Sunset candidates (no real catch in 60 days): "
        + (", ".join(row.get("sunset_flags") or []) or "none") + ".",
    ])


def read_owner(run):
    read = gh_read(["repo", "view", "--json", "owner"], "gh repo view",
                   LABEL, run=run, expect=dict)
    if read.value is None:
        return None, read.problems
    owner = read.value.get("owner")
    login = owner.get("login") if isinstance(owner, dict) else None
    if not isinstance(login, str) or not login:
        return None, [f"{LABEL}: gh repo view returned no owner login"]
    return login, []


def read_commits(run, number):
    """(commits, problems) for PR `number`, shaped as gh pr list's
    `commits` so compute() reads either; agent commits answer ""."""
    try:
        out = run(["api", f"repos/{{owner}}/{{repo}}/pulls/{number}/commits",
                   "--paginate", "--jq", '.[].author.login // ""'])
    except CLI_FAILURES as err:
        return None, [f"{LABEL}: gh api commits for #{number} failed:"
                      f" {detail(err)}"]
    return [{"authors": [{"login": login}]}
            for login in out.split("\n")], []


def with_commits(run, prs, start):
    """`prs` with each in-window product PR's commits filled in."""
    wanted = [p for p in prs
              if parse_time(p["mergedAt"]) >= start and shipped_files(p)]
    with ThreadPoolExecutor(COMMIT_READERS) as pool:
        reads = list(pool.map(lambda p: read_commits(run, p["number"]),
                              wanted))
    problems = [problem for _, found in reads for problem in found]
    commits = {p["number"]: found for p, (found, _) in zip(wanted, reads)}
    return [{**p, "commits": commits.get(p["number"], [])} for p in prs], \
        problems


def read_window(run, pr_since, issue_since=None):
    issue_since = issue_since or pr_since
    prs = gh_read(["pr", "list", "--state", "merged", "--search",
                   f"merged:>={pr_since}", "--json", PR_FIELDS],
                  "gh pr list", LABEL, run=run, window=WINDOW)
    issues = gh_read(["issue", "list", "--state", "all", "--search",
                      f"closed:>={issue_since}", "--json", "number,createdAt"],
                     "gh issue list", LABEL, run=run, window=WINDOW)
    problems = prs.problems + issues.problems
    if problems:
        return None, None, problems
    created = {i["number"]: i["createdAt"] for i in issues.value}
    return prs.value, created, []


def main(argv=None, run=gh_runner, now=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=28)
    parser.add_argument("--owner")
    parser.add_argument("--append", type=Path)
    parser.add_argument("--markdown", action="store_true")
    parser.add_argument("--register", type=Path,
                        default=Path("docs/process-register.md"))
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    owner, problems = ((args.owner, []) if args.owner
                       else read_owner(run))
    if problems:
        return report(LABEL, problems)
    pr_since = (now - timedelta(days=args.days)).strftime("%Y-%m-%d")
    issue_since = (now - timedelta(days=args.days + HINDSIGHT)).strftime(
        "%Y-%m-%d")
    prs, created, problems = read_window(run, pr_since, issue_since)
    if not problems:
        prs, problems = with_commits(run, prs,
                                     now - timedelta(days=args.days))
    if problems:
        return report(LABEL, problems)
    flags, problems = read_flags(args.register, now)
    if problems:
        return report(LABEL, problems)
    metrics = {**compute(prs, created, owner, now, args.days),
               "sunset_flags": flags}
    row = json.dumps(metrics, sort_keys=True)
    print(markdown(metrics) if args.markdown else row)
    if args.append:
        try:
            append_line(args.append, row)
        except OSError as err:
            return report(LABEL, [f"{LABEL}: cannot append to {args.append}:"
                                  f" {detail(err)}"])
    return report(LABEL, [])


if __name__ == "__main__":
    sys.exit(main())
