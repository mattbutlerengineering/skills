#!/usr/bin/env python3
"""pipeline: executable CLI over the pipeline protocol's orientation, gates, and checks.

Thin caller over protocol.py, knowledge_plane.py, decompose_grade.py,
reap_worktrees.py, and cli.py. Never writes files except `backlog append`
and `backlog claim`. Stdlib only, portable across any target repo.
"""
import datetime
import itertools
import json
import os
import re
import sys
from pathlib import Path

import cli
import decompose_grade
import knowledge_plane as kp
import protocol
import reap_worktrees

LABEL = "pipeline"
USAGE = """pipeline: usage:
  python3 tools/pipeline.py orient [root] [--run <dir>] [--awaiting-retro] [--json]
  python3 tools/pipeline.py gate <run-dir> <stage> [--json]
  python3 tools/pipeline.py boundary <run-dir> <stage> [--json]
  python3 tools/pipeline.py backlog list [root] [--json]
  python3 tools/pipeline.py backlog check [root]
  python3 tools/pipeline.py backlog append [root] --from <run-ref> [--dedupe] <text>
  python3 tools/pipeline.py backlog claim [root] --line <N> --by <run-ref>
  python3 tools/pipeline.py in-flight [root] [--base <ref>] [--json]
  python3 tools/pipeline.py next-item <run-dir> [--json]
  python3 tools/pipeline.py check-artifact <path> [--json]
  python3 tools/pipeline.py criteria <run-dir> [--json]
  python3 tools/pipeline.py assumptions <run-dir> [--json]
  python3 tools/pipeline.py compact-plan <run-dir> [--json]"""

_NEEDS_CLAR = re.compile(r"\[NEEDS CLARIFICATION[^\]]*\]", re.IGNORECASE)
# A slot someone wrote by hand: `<name>`. Not a type (`List<User>`) or a link.
_SLOT = re.compile(r"(?<!\w)<(?!https?://)[A-Za-z][A-Za-z0-9 _/:.,|()-]*>")
_ANY_SLOT = re.compile(r"<[^<>]+>")
_VOID_TAG = re.compile(r"<(?:br|hr|wbr)\s*/?>", re.IGNORECASE)
_CODE_SPAN = decompose_grade._CODE_SPAN
_AS_A_ACTOR = re.compile(r"\bAs\s+(?:an?|the)\s+([^,\n.;:]+)", re.IGNORECASE)
_VERDICT = r"(PASS|FAIL|NOT RUN)\b"
_RESULT_LINE = re.compile(r"\bResult:\s*" + _VERDICT, re.IGNORECASE)
# The same as a line of its own, set in marks: `- **Result:** FAIL`.
_MARKED_VERDICT = r"(?:[^\w\s|~]{1,3}\s?)?[*_`]{0,3}(PASS|FAIL|NOT[ -]RUN)(?:ED)?\b"
_MARKED_RESULT = re.compile(r"\s*(?:[-*+]\s+)?[*_]{0,3}Result[*_]{0,3}:[*_]{0,3}\s*" + _MARKED_VERDICT, re.IGNORECASE)
_RESULT_CELL = re.compile(r"\s*" + _MARKED_VERDICT + r"\W{0,8}", re.IGNORECASE)
_TABLE_RULE = re.compile(r"(?=[^-]*-)[\s|:-]+")
_CRITERION_HEADS = {f"{kind}{word}" for kind in ("", "success ", "acceptance ") for word in ("criterion", "criteria")}
_RESULT_HEADS = ("result", "verdict", "status", "outcome")
# A `Result:` that says something else of its criterion, alone or before its
# reason; `Result: partial output below` is prose.
_RESULT_ITEM = re.compile(r"\s*(?:[-*+]\s+)?[*_]{0,3}Result[*_]{0,3}:[*_]{0,3}(.*)$", re.IGNORECASE)
_END_OF_STATE = r"(?=\W*$|[*_`]{0,3}\s{0,3}[(:;,.\u2013\u2014]|\s-\s)"
_OTHER_STATE = re.compile(
    r"[^\w~]{0,8}(?:(?:skip(?:ped)?|blocked|partial(?:ly)?(?:[ ]pass(?:ed)?)?|pending|todo|tbd|n/a|inconclusive|deferred|un(?:verified|tested)"
    r"|not[ -](?:tested|verified|checked|done|applicable))" + _END_OF_STATE + r"|PASS[*_`]{0,3}\s{0,3}\|\s{0,3}FAIL\b(?!-))", re.IGNORECASE)
# A verdict in the list item below an empty `Result:`; "Failed logins are
# refused" and "Fail-first run" there are none.
_VERDICT_BELOW = re.compile(r"\s*[-*+]\s+" + _MARKED_VERDICT + r"(?!-)(?:(?-i:(?<=[A-Z]))|" + _END_OF_STATE + ")", re.IGNORECASE)
_UNKNOWN_STATE = re.compile(r"[^\w~]{0,8}unknown" + _END_OF_STATE, re.IGNORECASE)
# A summary phrase that denies failures; "fail" left after removing these is
# a disclosure.
_NO_FAILURES = re.compile(r"(?<![\d.])(?:0|no|zero|without(?: any)?|nothing|none)\s+(?:\w+\s+)?fail\w*", re.IGNORECASE)
_ZERO_NOT_RUN = re.compile(r"(?<!\d)0 not run\b", re.IGNORECASE)
# `### Critical: x`; and, where a `:` or the like shows that it is the severity,
# one level lower, set in marks or behind a number or a finding's name.
_CRITICAL_HEADING = re.compile(
    r"^(?:###\s+Critical\b|#{3,6}\s+(?:(?:finding\s+)?[*\[(]{0,3}[A-Z]{0,2}\d{1,4}[*\])]{0,3}\s?[.:)\u2013\u2014-]\s*|severity:\s*)?"
    r"[*_`\[(]{0,3}Critical\b(?=\W*$|[\])*_`]|\s*[:(\u2013\u2014]|\s+-\s))(.*)$", re.IGNORECASE)
_SEVERITY_CRITICAL = re.compile(
    r"^\s*(?:[-*+]\s+)?[*_]{0,2}Severity[*_]{0,2}:[*_]{0,2}\s*[*_`]{0,2}Critical\b(?=\W*$|[*_`]{0,2}\s*[(\u2013\u2014;.])", re.IGNORECASE)
_NO_CRITICAL = re.compile(r"^\W*(?:none(?: (?:found|identified|remaining))?|0|n/a|no critical(?: \w+){0,2})\W*$", re.IGNORECASE)
# A critical finding written in another way: as a heading of another level or
# with an emoji, as a list item, and as a cell of a table's severity column.
_CRITICAL_ELSEWHERE = re.compile(
    r"^(?:#{2,6}|[-*+]|\d{1,4}[.)])\s+(?:\[ \]\s+)?[*_]{0,3}(?:[A-Z]{0,2}\d{1,4}[.:)]?\s)?[*_\[(]{0,3}(?:[^\w\s*_\[(]{1,2}\s?[*_\[(]{0,3})?"
    r"Critical\b(?=\W*$|\s(?:findings?|issues?)\b|[*_\])]{1,4}|\s?[:(\u2013\u2014]|\s-\s)", re.IGNORECASE)
_CRITICAL_CELL = re.compile(r"[*_]{0,3}(?:[^\w\s*_]{1,2}\s?[*_]{0,3})?Critical\b[*_]{0,3}\s?(?:\(.*)?", re.IGNORECASE)
_SEVERITY_COLUMN = re.compile(r"\W*(?:severity|rank|priority|level)\W*", re.IGNORECASE)
_DECISION_COLUMN = re.compile(r"\W*(?:decision|status|state|resolution|outcome|disposition)\W*", re.IGNORECASE)
_FINDING_FIELD = re.compile(r"[-*+]\s+\W{0,3}(?:Scenario|Standard|Decision)\b", re.IGNORECASE)
_OPEN_DECISION = re.compile(
    r"[*_ ]{0,4}(?:(?:still )?(?:open|deferred|unfixed|unresolved|pending|won.?t fix|not (?:yet )?(?:fixed|resolved|addressed))"
    r"|(?:must|to|should) be (?:fixed|resolved|addressed))\b(?!-)", re.IGNORECASE)
_DEALT_WITH = re.compile(r"(?<!not )(?<!yet )(?<!be )\b(?:fixed|resolved|addressed|closed|done|merged)\b", re.IGNORECASE)
# "(fixed)", "— resolved in abc123": a status, not "must be fixed".
_RESOLVED_STATUS = re.compile(r"[(\[;,\u2013\u2014-]\s*(?:fixed|resolved|addressed)\b(?!-)", re.IGNORECASE)
_DECISION_LINE = re.compile(r"^\s*(?:[-*+]\s+\**Decision:?\**:?|\**Decision(?::\**|\**:))\s*(.*)$", re.IGNORECASE)
_SIGNAL_STRENGTH = re.compile(r"\bSignal strength:\s*(strong|moderate|weak|unobserved)\b", re.IGNORECASE)
# One of the two: `one-way or two-way` is no choice.
_DOOR_LINE = re.compile(r"(?<![A-Za-z0-9])Door[*_]{0,2}:[*_]{0,2}\s*[*_]{0,2}(?:one|two)-way\b"
                        r"(?![ \t*_]*(?:\\?\||/|or\b)[ \t*_]*(?:one|two)-way\b)", re.IGNORECASE)
_BLAST_RADIUS = re.compile(r"blast radius[*_]{0,2}:", re.IGNORECASE)
_OPEN_BOX = re.compile(r"\s*[-*+]\s+\[ \]\s+(.*)")
_SETTLED = re.compile(r"\baccepted\s{1,3}by\b[\s:\"'\u201c\u2018\[(@]{0,8}\w|\bn/a\b", re.IGNORECASE)
# Where a line sets stop-after: at its start, behind any list, heading or quote
# marker and emphasis; after punctuation; or as the first cell of a table.
_STOP_AFTER = re.compile(
    r"(?:^\s*(?:(?:[-*+>\u2022]|\d+[.)]|#{1,6}|\[[ xX]\])\s+)*[*_`]*stop[-_ ]after[*_`]*\s*:"
    r"|(?P<inline>[;,.:(\u2013\u2014][*_]{0,3}\s{0,4})[*_`]{0,4}stop[-_]after[*_`]*\s*:"
    r"|^\s*\|\s*[*_`]*stop[-_ ]after[*_`:]*\s*\|)", re.IGNORECASE)
# "`stop-after:` is unset.", "`operate:`, `stop-after:`, and ..." and
# "a `stop-after: <stage>` line" name the setting; they do not set it.
_STOP_AFTER_MENTION = re.compile(
    r"`[*_]*(?:[,.;)]|\s+(?:[(\u2013\u2014]"
    r"|(?:is|was|isn't|are|has|had|may|can|must|should|lines?|settings?|handling)\b))"
    r"|\s*<[^<>`]*>`",
    re.IGNORECASE)
_OPERATE_LINE = re.compile(r"^[ \t]*operate:", re.MULTILINE | re.IGNORECASE)
_OPERATE_END = re.compile(r"\n(?=[ \t]*(?:#{1,6}[ \t]|(?:[-*+][ \t]+)?[*_`]*stop-after\b))", re.IGNORECASE)
_OPERATE_VALUE = re.compile(r"(skip(?![\w-])|(?:wait|minimum)[ \t](?!signal:))|(?:wait|minimum[- ]signal):", re.IGNORECASE)
_OPERATE_SETTING = re.compile(r"\b(?:wait|minimum[- ]signal):", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\s*<(?!https?:)[^<>\n]*>\s*")
_BACKLOG_HEADER = (
    "Seed inbox — advisory only, never orientation state; grammar and read"
    " moments in `docs/pipeline-protocol.md` (\"Seed backlog (optional)\","
    " ADR-0029).\n\n"
)
_REVIEW_LENSES = (
    "spec-conformance",
    "correctness",
    "verification-gaps",
    "design",
    "complexity",
    "security",
    "adr-compliance",
)
_STAGE_FILE = dict(protocol.STAGE_ARTIFACTS)
_MAINT_FILE = dict(protocol.MAINTENANCE_STAGE_ARTIFACTS)
_FILE_STAGE = {v: k for k, v in protocol.STAGE_ARTIFACTS if k != "implement"}
_FILE_STAGE["defect.md"] = "capture"
_FILE_STAGE["autorun-brief.md"] = "autorun"
# Where the evidence of one criterion starts in a verification.md.
_CRITERION_START = re.compile(r"#{1,6}\s|(?:(?:[-*+]|\d{1,3}[.)])\s{1,4}|\|\s{0,20}(?:\d{1,3}\s{0,20}\|\s{0,20})?)[*_`]{0,3}AC-\d")
_AC_ID = re.compile(r"\bAC-\d+(?:\.\d+)*")
# Any word on how a check ended, for a criterion that has no `Result:` line.
_OUTCOME = re.compile(
    r"(?<![^\W_])(?:pass(?:e[ds]|ing)?|fail(?:s|ed|ing|ures?)?|succeed(?:s|ed)|works|(?<!\b200 )ok(?:ay)?|yes|done|confirmed|satisfied|(?:un|not )?verified|(?:un|not )?met"
    r"|not[ -](?:run|tested|executed|checked)|untested|skipped|blocked|deferred|partial(?:ly)?|unknown|n/a|green|red)(?![^\W_])"
    r"|[\u2705\u274c\u2713\u2717\u2714\u2716\u2718\u2611\U0001f7e2\U0001f534\U0001f7e1]|\[x\]"
    r"|(?<![^\W_])(?:Result|Verdict|Outcome|Status)[*_]{0,3}:[*_]{0,3}[^\S\n]*[`\"'(]?\w", re.IGNORECASE)
# A line is about the first AC-n in it and those joined to that one; a later
# one is only mentioned.
_FIRST_ACS = re.compile(_AC_ID.pattern + r"(?:[*_`]{0,3}(?:\s?[,/&+]\s?|\sand\s)[*_`]{0,3}AC-\d+(?:\.\d+)*)*")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(.*)$")


def _find_repo_root(path):
    """Walk upward from PATH to find the directory containing docs/."""
    p = Path(path).resolve()
    cur = p if p.is_dir() else p.parent
    for candidate in (cur, *cur.parents):
        if (candidate / "docs").is_dir():
            return candidate
    return cur


def _strip_code(text):
    """Text outside fenced code blocks and inline code spans."""
    out = []
    for _, line in kp.unfenced(text.splitlines()):
        out.append(_CODE_SPAN.sub(" ", line))
    return "\n".join(out)


# Before the name of a section: its number, and "What was" ("NOT verified").
_HEADING_LEAD = re.compile(
    r"^(?:\d{1,3}(?:\.\d{1,3}){0,3}[.)]?\s+)?(?:what(?:\s+(?:is|was)|['\u2019]s)\s+(?=not\b))?", re.IGNORECASE)


def _section_text(text, heading_prefix):
    """Lines under the first `## <heading_prefix>...` up to the next `## `. The
    heading may be numbered, set in marks, or begin with "What was"."""
    lines = text.splitlines()
    target = heading_prefix.lower()
    in_sec = False
    collected = []
    for line in lines:
        if line.startswith(("## ", "##\t")):
            if in_sec:
                break
            if _HEADING_LEAD.sub("", re.sub(r"[*_`]", "", line[3:]).strip()).lower().startswith(target):
                in_sec = True
            continue
        if in_sec:
            collected.append(line)
    return "\n".join(collected) if in_sec else None


def _run_artifact_name(run_dir, stage):
    if stage == "implement":
        return protocol.breakdown_path(run_dir).name
    if protocol.is_maintenance_run(run_dir):
        return _MAINT_FILE.get(stage)
    return _STAGE_FILE.get(stage)


def _unreadable(run_dir, shown):
    """A problem naming each artifact in RUN_DIR that cannot be read."""
    found = [cli.read_file(Path(run_dir) / name, f"{shown}/{name}", str)[1]
             for name in protocol.RUN_ARTIFACTS]
    return [f"{LABEL}: {problem}" for problem in found if problem]


def _unreadable_near(args):
    """_unreadable for each folder ARGS name: a folder, a file's folder, or
    one argument inside another (`orient <root> --run docs/fixes/x`)."""
    folders = {}
    for arg in [*args, *(os.path.join(a, b) for a in args for b in args)]:
        folder = os.path.dirname(arg) or "." if os.path.isfile(arg) else arg
        if os.path.isdir(folder):
            folders.setdefault(os.path.realpath(folder), folder.rstrip("/"))
    return [problem for real, shown in folders.items() for problem in _unreadable(real, shown)]


def open_not_read(run_dir, stage):
    """The open checkboxes that RUN_DIR's work item count left out, when
    STAGE, its next one, takes the items for done."""
    if stage not in ("verify", "review", "ship"):  # at Implement, next-item names them
        return []
    path = protocol.breakdown_path(run_dir)
    text = cli.read_file(path, path.name, str)[0]
    return [{"file": path.name, "line": n, "text": line} for n, line, open_ in _unread_boxes(text or "") if open_]


def open_not_read_line(item):
    return (f"{item['file']}:{item['line']}: an open checkbox not read as a work item,"
            f" so Implement is not finished (write `- [ ] …`): {item['text']}")


def _orient_one(root, run_dir):
    run_dir = Path(run_dir).resolve()
    root = Path(root).resolve()
    ref = protocol.run_ref(root, run_dir)
    kind = "product" if ref == "product" else ref.split(":", 1)[0]
    nxt = protocol.next_stage(run_dir)
    states = [{"stage": s, "state": st} for s, st in protocol.stage_states(run_dir)]
    bpath = protocol.breakdown_path(run_dir)
    done, total = protocol.checkbox_progress(bpath)
    release = run_dir / "release.md"
    release_info = None
    if release.is_file():
        fm = protocol.read_frontmatter(release) or {}
        release_info = {
            "outcome": fm.get("outcome"),
            "pending_merge": fm.get("pending-merge"),
        }
    return {
        "ref": ref,
        "kind": kind,
        "dir": run_dir.relative_to(root).as_posix() if run_dir != root else ".",
        "next_stage": nxt,
        "complete": nxt == "complete",
        "retro_pending": protocol.retro_pending(run_dir),
        "compacted": protocol._compacted(run_dir) and not (run_dir / "retro.md").is_file(),
        "stages": states,
        "progress": {"done": done, "total": total, "file": bpath.name} if total else None,
        "open_not_read": open_not_read(run_dir, nxt),
        "unmarked": protocol.unmarked_artifacts(run_dir),
        "release": release_info,
    }


def _unclaimed_backlog(root):
    """(seeds nobody claimed, what of the backlog was not read as a seed)."""
    path = Path(root) / "docs" / "backlog.md"
    text, problem = cli.read_file(path, "docs/backlog.md", str)
    if text is None:
        return [], [problem] if problem else []
    return ([e for e in protocol.parse_backlog(text) if e["claimed"] is None],
            [p.removeprefix("backlog: ") for p in protocol.check_backlog(text)])


def _print_seeds_not_read(lines):
    if lines:
        print(f"{LABEL}: docs/backlog.md is not read as seeds here:")
        for line in lines[:10]:
            print(f"  {line}")
        if len(lines) > 10:
            print(f"  and {len(lines) - 10} more: `backlog check` shows them all")


def orient(root, run_arg=None, awaiting_retro=False):
    """(model, problems) for orient."""
    root = Path(root).resolve()
    if run_arg is not None:
        rdir = Path(run_arg)
        if not rdir.is_absolute():
            rdir = (root / rdir).resolve()
        if not rdir.is_dir():
            return None, [f"{LABEL}: run directory {run_arg} does not exist"]
        repo_root = _find_repo_root(rdir)
        entry = _orient_one(repo_root, rdir)
        awaiting = [entry] if (entry["complete"] and entry["retro_pending"]) else []
        model = {
            "repo": repo_root.name,
            "runs": [entry],
            "complete_skipped": 0,
            "awaiting_retro_count": len(awaiting),
            "unclaimed_seeds": [],
            "seeds_not_read": [],
        }
        if awaiting_retro:
            model["awaiting_retro"] = awaiting
        if entry["complete"]:
            model["unclaimed_seeds"], model["seeds_not_read"] = _unclaimed_backlog(repo_root)
        return model, []
    if not (root / "docs").is_dir():
        return None, [f"{LABEL}: {root} has no docs/ tree"]
    active = []
    awaiting = []
    complete_count = 0
    closed, own, completed_by = [], [], []
    folders = kp.run_dirs(root, closed)
    closed += [(rdir, err) for rdir in folders if (err := kp.refused(rdir, listing=False))]
    problems = [f"{LABEL}: cannot open {folder.relative_to(root).as_posix()}: {err}" for folder, err in closed]
    for rdir in folders:
        if any(folder == rdir for folder, _ in closed):
            continue
        try:
            if not protocol.holds_run(rdir) and not protocol._compacted(rdir):
                own += protocol.own_documents(rdir)
                continue
            entry = _orient_one(root, rdir)
        except (OSError, UnicodeDecodeError, ValueError) as err:
            shown = rdir.relative_to(root).as_posix()
            problems += _unreadable(rdir, shown) or [f"{LABEL}: {shown}: {err}"]
            continue
        if entry["complete"]:
            complete_count += 1
            completed_by += protocol.completed_by_unmarked(rdir)
            if entry["retro_pending"]:
                awaiting.append(entry)
        else:
            active.append(entry)
    seeds, not_read = ([], []) if active else _unclaimed_backlog(root)
    model = {
        "repo": root.name,
        "runs": active,
        "complete_skipped": complete_count,
        "awaiting_retro_count": len(awaiting),
        "unclaimed_seeds": seeds,
        "seeds_not_read": not_read,
        "own_documents": [f"docs/{name}" for name in own],
        "completed_by_unmarked": [f"docs/{name}" for name in completed_by],
    }
    if awaiting_retro:
        model["awaiting_retro"] = awaiting
    return model, problems


def _print_orient(model):
    runs = model["runs"]
    if not runs and model.get("problems"):
        print(f"{LABEL}: no readable active run — fix the file(s) named below first")
    elif not runs:
        retro_note = ""
        count = model.get("awaiting_retro_count", 0)
        if count:
            retro_note = f", {count} awaiting retro"
        print(f"{LABEL}: no active run(s) ({model['complete_skipped']} complete{retro_note}) — next stage is idea")
    for r in runs:
        prog = ""
        if r["progress"]:
            prog = f" [{r['progress']['done']}/{r['progress']['total']} in {r['progress']['file']}]"
        rel = ""
        if r["release"] and r["release"].get("outcome") == "prepared":
            pm = r["release"].get("pending_merge") or "(no URL)"
            rel = f" (prepared, pending-merge: {pm})"
        print(f"{LABEL}: {r['ref']} ({r['dir']}) -> {r['next_stage']}{prog}{rel}")
        for item in r["open_not_read"]:
            print(f"  {open_not_read_line(item)}")
        for name in r["unmarked"]:
            print(f"  {r['dir']}/{name} {protocol.UNMARKED}")
    for r in model.get("awaiting_retro", []):
        print(f"{LABEL}: awaiting-retro: {r['ref']} ({r['dir']})")
    for path in model.get("own_documents", []):
        print(f"{LABEL}: {path} {protocol.OWN_DOCUMENT}")
    for path in model.get("completed_by_unmarked", []):
        print(f"{LABEL}: {path} {protocol.UNMARKED}")
    seeds = model["unclaimed_seeds"]
    if seeds:
        print(f"{LABEL}: {len(seeds)} unclaimed backlog seed(s):")
        for s in seeds[:10]:
            print(f"  L{s['line']}: {s['text']} (from: {s['origin']})")
        if len(seeds) > 10:
            print(f"  and {len(seeds) - 10} more: `backlog list` shows them all")
    _print_seeds_not_read(model["seeds_not_read"])


def _re_entry_problems(run_dir):
    """defect.md's `re-entry:` when it is set to neither known depth. The
    ladder reads any such value as implement, which would skip Architect."""
    defect = run_dir / "defect.md"
    if not protocol.is_maintenance_run(run_dir) or not defect.is_file():
        return []
    value = (protocol.read_frontmatter(defect) or {}).get("re-entry")
    if value in (None, "implement", "architect"):
        return []
    return [f"{LABEL}: defect.md re-entry: {value!r} is neither"
            " 'implement' nor 'architect'"]


def gate(run_dir, stage):
    """(model, problems): soft-gate predecessor check for STAGE in RUN_DIR."""
    rdir = Path(run_dir).resolve()
    if not rdir.is_dir():
        return None, [f"{LABEL}: run directory {run_dir} does not exist"]
    states = protocol.stage_states(rdir)
    names = [s for s, _ in states]
    if stage not in names:
        return None, [f"{LABEL}: stage {stage!r} is not on this run's ladder ({', '.join(names)})"]
    problems = [] if stage == "capture" else _re_entry_problems(rdir)
    if stage == "ux-design" and protocol._ux_skipped(rdir):
        problems.append(f"{LABEL}: ux-design is skipped (ux: not-applicable) — route to architect")
        return {"run_dir": str(rdir), "stage": stage, "ok": False, "missing": []}, problems
    if stage == "operate":
        release = rdir / "release.md"
        if release.is_file():
            fm = protocol.read_frontmatter(release) or {}
            if fm.get("outcome") == "prepared":
                pm = fm.get("pending-merge") or "(missing pending-merge)"
                problems.append(f"{LABEL}: release.md is prepared (pending-merge: {pm}) — resolve before operate")
    missing = []
    for s, st in states:
        if s == stage:
            break
        art = _run_artifact_name(rdir, s) or s
        if s == "implement" and (rdir / art).is_file():
            problems += _open_unread(rdir / art, art)
        if st not in ("done", "skipped"):
            missing.append({"stage": s, "artifact": art, "state": st})
            problems.append(f"{LABEL}: missing predecessor {s} ({art}) for {stage}")
            continue
        text, problem = cli.read_file(rdir / art, art, str)
        if problem:
            problems.append(f"{LABEL}: {problem}")
        elif s in ("prd", "architect"):
            clar = _NEEDS_CLAR.findall(_strip_code(text or ""))
            if clar:
                problems.append(
                    f"{LABEL}: predecessor {s} ({art}) has {len(clar)} unresolved "
                    "[NEEDS CLARIFICATION] marker(s)"
                )
        elif s == "verify" and stage in ("review", "ship"):
            failed = _failed_criteria(text or "")
            if failed:
                problems.append(f"{LABEL}: predecessor {s} ({art}) records FAIL for: {'; '.join(failed)} "
                                "— back to implement")
    return {"run_dir": str(rdir), "stage": stage, "ok": not problems, "missing": missing}, problems


def _git_clean_artifact(repo_root, rel_artifact, git=None):
    """(ok, problems) using the protocol's exact tracked + porcelain check."""
    git = git or cli.runner("git")
    try:
        git(["-C", str(repo_root), "ls-files", "--error-unmatch", "--", rel_artifact])
    except cli.CLI_FAILURES:
        return False, [f"{LABEL}: {rel_artifact} is not tracked in git (commit at the stage boundary)"]
    try:
        status = git(["-C", str(repo_root), "status", "--porcelain",
                      "--untracked-files=all", "--ignored", "--", rel_artifact]).stdout.strip()
    except cli.CLI_FAILURES as err:
        return False, [f"{LABEL}: git status failed for {rel_artifact}: {cli.detail(err)}"]
    if status:
        return False, [f"{LABEL}: {rel_artifact} has uncommitted changes ({status})"]
    return True, []


def boundary(run_dir, stage, git=None):
    """(model, problems): stage-boundary completion, the artifact's own
    check (check_artifact) and git commit verification."""
    rdir = Path(run_dir).resolve()
    if not rdir.is_dir():
        return None, [f"{LABEL}: run directory {run_dir} does not exist"]
    repo_root = _find_repo_root(rdir)
    art = _run_artifact_name(rdir, stage)
    if art is None:
        return None, [f"{LABEL}: stage {stage!r} is not on this run's ladder"]
    art_path = rdir / art
    rel_art = art_path.relative_to(repo_root).as_posix()
    states = dict(protocol.stage_states(rdir))
    st = states.get(stage)
    problems = []
    status_word = st
    if not art_path.is_file():
        problems.append(f"{LABEL}: {rel_art} does not exist")
        return {"stage": stage, "artifact": rel_art, "status": "missing", "ok": False}, problems
    if stage == "capture":
        problems.extend(_re_entry_problems(rdir))
    if stage == "ship":
        fm = protocol.read_frontmatter(art_path) or {}
        if fm.get("outcome") == "prepared":
            if fm.get("pending-merge"):  # check_artifact asks for one
                status_word = "prepared"
        elif st not in ("done", "skipped"):
            problems.append(f"{LABEL}: {rel_art} is not complete (state: {st})")
    elif st not in ("done", "skipped"):
        problems.append(f"{LABEL}: {rel_art} is not complete (state: {st})")
    if stage == "implement":  # its artifact is the code; Decompose wrote this one
        problems += _open_unread(art_path, rel_art)
    else:
        problems += [p.replace(art_path.as_posix(), rel_art, 1) for p in check_artifact(art_path)[0]]
    ok_git, git_probs = _git_clean_artifact(repo_root, rel_art, git=git)
    if not ok_git:
        problems.extend(git_probs)
    return {
        "stage": stage,
        "artifact": rel_art,
        "status": status_word,
        "ok": not problems,
    }, problems


def _backlog_list(root):
    seeds, not_read = _unclaimed_backlog(root)
    return {"seeds": seeds, "not_read": not_read}, []


def _backlog_check(root):
    path = Path(root) / "docs" / "backlog.md"
    if not path.is_file():
        return []
    text, problem = cli.read_file(path, "docs/backlog.md", str)
    if problem:
        return [f"{LABEL}: {problem}"]
    return [f"{LABEL}: {p}" for p in protocol.check_backlog(text)]


def _read_backlog(path):
    """(text, problem), line endings and a byte order mark kept, so a write
    changes no other line."""
    _text, problem = cli.read_file(path, "docs/backlog.md", str)
    return (None, problem) if problem else (path.read_bytes().decode("utf-8"), None)


def _backlog_append(root, origin, text, dedupe=False):
    root = Path(root)
    if not protocol._BACKLOG_RUN_REF.fullmatch(origin):
        return [f"{LABEL}: invalid --from run-ref {origin!r}"]
    clean = " ".join(text.split())
    if not clean:
        return [f"{LABEL}: seed text is empty"]
    if "(" in clean or ")" in clean:
        return [f"{LABEL}: seed text must not contain parentheses"]
    if kp.PRD_TOKEN.search(clean) or kp.ADR_TOKEN.search(clean) or kp.WO_TOKEN.search(clean):
        return [f"{LABEL}: seed text must not contain typed IDs (PRD/ADR/WO-####)"]
    entry = f"- {clean} (from: {origin})"
    check_probs = protocol.check_backlog(entry)
    if check_probs:
        return [f"{LABEL}: {p}" for p in check_probs]
    path = root / "docs" / "backlog.md"
    if path.is_file():
        existing, problem = _read_backlog(path)
        if problem:
            return [f"{LABEL}: {problem}"]
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = _BACKLOG_HEADER
    # Every line counts here: a commented-out seed was dropped on purpose.
    if dedupe and any(line == entry or line.startswith(f"{entry} (claimed: ")
                      for line in existing.removeprefix("\ufeff").splitlines()):
        return []
    eol = (re.findall(r"\r?\n", existing) or ["\n"])[-1]
    sep = "" if (not existing or existing.endswith("\n")) else eol
    updated = existing + sep + entry + eol
    if len(protocol.parse_backlog(updated)) != len(protocol.parse_backlog(existing)) + 1:
        return [f"{LABEL}: docs/backlog.md has a comment that is never closed, and '-->' in"
                " the seed would close it and hide seeds — close the comment first"]
    path.write_bytes(updated.encode("utf-8"))
    return []


def _backlog_claim(root, line_no, by_ref):
    root = Path(root)
    if not protocol._BACKLOG_RUN_REF.fullmatch(by_ref):
        return [f"{LABEL}: invalid --by run-ref {by_ref!r}"]
    path = root / "docs" / "backlog.md"
    if not path.is_file():
        return [f"{LABEL}: missing docs/backlog.md"]
    text, problem = _read_backlog(path)
    if problem:
        return [f"{LABEL}: {problem}"]
    entries = {e["line"]: e for e in protocol.parse_backlog(text.removeprefix("\ufeff"))}
    entry = entries.get(line_no)
    if entry is None:
        return [f"{LABEL}: line {line_no} is not a valid backlog entry"]
    if entry["claimed"] is not None:
        return [f"{LABEL}: line {line_no} is already claimed by {entry['claimed']}"]
    lines = text.splitlines(keepends=True)
    # The entry parsed and by_ref is a run-ref, so the claimed line is valid;
    # another line's problem is `backlog check`'s to report, not a reason to stop.
    raw = lines[line_no - 1]
    bare = raw.splitlines()[0]
    lines[line_no - 1] = f"{bare} (claimed: {by_ref}){raw[len(bare):]}"
    path.write_bytes("".join(lines).encode("utf-8"))
    return []


_PR_PAGE = 100
_RUN_DIRS = ("docs/features", "docs/fixes")


def _branch_run_paths(git, root, base, branch):
    """Run-artifact paths BRANCH changes since it left BASE. A shallow clone
    or unrelated history has no merge base, so `...` fails there: compare
    the two tips instead, which can over-report but never hides a run, not
    even one that git takes for a run of BASE under a new name."""
    args = ["-C", str(root), "diff", "--name-only", "-z"]
    try:
        out = git([*args, f"{base}...{branch}", "--", *_RUN_DIRS]).stdout
    except cli.CLI_FAILURES:
        out = git([*args, "--no-renames", "--diff-filter=AM", base, branch, "--", *_RUN_DIRS]).stdout
    return [p for p in out.split("\0") if p]


def _worktree_runs(git, path, base):
    """Run directories (`docs/features/<slug>`) that the project at PATH in a
    worktree has uncommitted work in, or commits BASE lacks: every worktree
    also holds the merged runs, which are not in flight."""
    status = git(["-C", str(path), "status", "--porcelain", "-z", "-uall",
                  "--no-renames", "--", *_RUN_DIRS]).stdout
    paths = [entry[3:] for entry in status.split("\0") if entry]
    if base is not None:
        paths += _branch_run_paths(git, path, base, "HEAD")
    place = cli.place(path, git)
    paths = [p.removeprefix(place) for p in paths]
    return sorted({"/".join(p.split("/")[:3]) for p in paths if p.count("/") >= 3})


def _open_prs(gh):
    """Every open PR. REST rather than `gh pr list`, whose GraphQL call is
    refused where only REST is served (Claude Code cloud sessions); gh
    fills {owner}/{repo} from the repo it runs in."""
    prs, page = [], 1
    while True:
        batch = json.loads(gh(["api", "repos/{owner}/{repo}/pulls?state=open"
                               f"&per_page={_PR_PAGE}&page={page}"]).stdout)
        if not isinstance(batch, list):
            raise ValueError("gh api pulls did not return a list")
        prs += [{"number": p["number"], "title": p["title"],
                 "headRefName": p["head"]["ref"], "url": p["html_url"]}
                for p in batch]
        if len(batch) < _PR_PAGE:
            return prs
        page += 1


def in_flight(root, base=None, git=None, gh=None):
    """Check unmerged branches, linked worktrees, and open PRs for run artifacts."""
    root = Path(root).resolve()
    git = git or cli.runner("git")
    gh = gh or (lambda args: cli.runner("gh")(args, cwd=root))
    result = {
        "base": None,
        "branches": [],
        "worktrees": [],
        "prs": [],
        "prs_status": "not-run",
        "branches_status": "ok",
        "worktrees_status": "ok",
        "status": "nothing-matched",
    }
    if base is None:
        for candidate in ("origin/main", "main"):
            try:
                git(["-C", str(root), "rev-parse", "--verify", candidate])
                base = candidate
                break
            except cli.CLI_FAILURES:
                continue
    result["base"] = base
    if base is None:
        result["branches_status"] = "unavailable: no base ref found (origin/main or main)"
    else:
        try:
            br_out = git(["-C", str(root), "branch", "-a", "--no-merged", base,
                          "--format=%(refname:short)"]).stdout
            for br in (b.strip() for b in br_out.splitlines() if b.strip()):
                if br == "HEAD" or br.endswith("/HEAD"):
                    continue
                try:
                    paths = _branch_run_paths(git, root, base, br)
                except cli.CLI_FAILURES as err:
                    result["branches_status"] = f"unavailable: {br}: {cli.detail(err)}"
                    continue
                if paths:
                    result["branches"].append({"branch": br, "paths": paths})
        except cli.CLI_FAILURES as err:
            result["branches_status"] = f"unavailable: {cli.detail(err)}"
    try:
        place = cli.place(root, git)
        wt_out = git(["-C", str(root), "worktree", "list", "--porcelain", "-z"]).stdout
        for wt in reap_worktrees.parse_worktrees(wt_out):
            wt_path = Path(wt["path"])
            project = wt_path / place
            if project.resolve() == root or wt["head"] is None or not project.is_dir():
                continue  # this checkout, a bare repo, a prunable leftover, or one without this project
            try:
                runs = _worktree_runs(git, project, base)
            except cli.CLI_FAILURES as err:
                result["worktrees_status"] = f"unavailable: {wt_path}: {cli.detail(err)}"
                continue
            if runs:
                result["worktrees"].append({
                    "path": str(wt_path),
                    "branch": wt["branch"],
                    "runs": runs,
                })
    except cli.CLI_FAILURES as err:
        result["worktrees_status"] = f"unavailable: {cli.detail(err)}"
    try:
        result["prs"] = _open_prs(gh)
        result["prs_status"] = "ok"
    except (*cli.CLI_FAILURES, ValueError) as err:
        result["prs_status"] = f"unavailable: {cli.detail(err)}"
    has_matches = bool(result["branches"] or result["worktrees"] or result["prs"])
    incomplete = any(result[key] != "ok" for key in
                     ("branches_status", "worktrees_status", "prs_status"))
    if has_matches:
        result["status"] = "matches-found"
    elif incomplete:
        result["status"] = "check-incomplete"
    else:
        result["status"] = "nothing-matched"
    return result


_CHECKBOX = re.compile(r"^\s*[-*+]\s+\[.\]\s*")
_BLOCKED_BEFORE = re.compile(
    r"[(\[,;*\u2014\u2013-]\s*(?:blocked[ -]by|depends on)\b|\bblocked[ -]by\**\s*:", re.IGNORECASE)
_ALSO = re.compile(r"[\s*_\"'\]]*(?:\b(?:and also|and|or|then|plus|as well as)\b|&|\+|\s/\s"
                   r"|(?<=\d)/(?=[a-z]+-?\d))[\s*]*")
_LEAD_IN = re.compile(r"[\s*]*(?:(?:both|all of|items?)\s+)+")
_ITEM_ID = re.compile(r"[A-Z]{1,4}-?\d+[a-z]?\b")
# What follows these is what comes after the item, not what blocks it.
_NEXT = re.compile(r"\b(?:(?:un)?blocks?|enables?|allows?|lets|before|so|not|needed by|used by)\b")
_AFTER_ID = re.compile(rf"{_ITEM_ID.pattern}\s*[\u2014\u2013:.-]?\s*(\w.*)")
_ID = re.compile(r"\b[a-z]{1,4}-?\d+[a-z]?\b")
_ID_RANGE = re.compile(r"\b([a-z]{1,4}-?)(\d+)[\s*]*(?:[-\u2013\u2014\u2192]|\.{2,3}|\u2026|(?:up to|to|until|thru|through)\b)"
                       r"[\s*]*(?:\1)?(\d+)\b")


def _range_done(match, keys, own):
    """Whether both ends of a range such as `i1–i3`, and each item between
    them, are done."""
    head, low, high = match.groups()
    ends = [f"{head}{n.zfill(len(low))}" for n in (low, high)]
    first, last = sorted((int(low), int(high)))
    return all(keys.get(k) or k in own for k in ends) and all(
        keys.get(k, True) or k in own
        for k in (f"{head}{str(n).zfill(len(low))}" for n in range(first, last)))


def _blocker_done(blocker, keys, own=()):
    """Whether the item BLOCKER names is done, or None when it names none.
    KEYS maps an item's lowercased label, title or ID to its done state; OWN
    is the keys of the item that waits. `A and B` needs both, but `A and its
    tests` only A. The ID of an item counts wherever it stands, but for what
    A unblocks, and `I1–I3` is all three."""
    text = blocker.replace("`", "").strip(" .*").lower()
    if text not in keys:
        for match in _ID_RANGE.finditer(text):
            if match[0] not in keys and f"{match[1]}{match[2]}" in keys and not _range_done(match, keys, own):
                return False
        text = _ID_RANGE.sub(lambda m: m[0] if m[0] in keys else m[1] + m[2], text)
    done = None
    while text:
        found, rest = _first_item(text, keys)
        if found is None:
            if done and _ITEM_ID.match(text.lstrip(" *").upper()):
                return False  # an ID no item has
            rest = text
        elif not found:
            return False
        also = _ALSO.match(rest) if found else None
        if not also:
            before, *after = _NEXT.split(rest, maxsplit=1)
            named = [i for i in _ID.findall(before) if i in keys]
            if not all(keys[i] or i in own for i in named):
                return False
            beside = not before.strip(" *-\u2013\u2014") and any(i in keys for i in _ID.findall("".join(after)))
            return True if found or named or beside else done
        done, text = True, rest[also.end():]
        if not text.strip():
            return False  # `A and`, then nothing this can read
    return done


def _first_item(text, keys):
    """(done, rest): the state of the item TEXT starts with, None when it
    names none, and the text after its name. An exact name wins, then the
    longest key TEXT starts with, so `Item 10` is never read as `Item 1` nor
    `API routes` as `API`; a shortened name needs every item it fits done."""
    text = text.strip(" .*")
    bare = _ALSO.sub("", text, count=1) if _ALSO.match(text) else text
    for name in dict.fromkeys((text, bare, bare.strip("_\"'[]"), _LEAD_IN.sub("", bare, count=1))):
        if name in keys:
            return keys[name], ""
        named = [k for k in keys if decompose_grade._resolves(name, k)]
        if named:
            first = max(named, key=len)
            return keys[first], name[len(first):]
        also = _ALSO.search(name)
        for part, rest in ((name, ""), (name[:also.start()], name[also.start():]) if also else ("", "")):
            fits = [k for k in keys if part and decompose_grade._resolves(k, part)]
            if fits:
                return all(keys[k] for k in fits), rest
    return None, ""


def _item_names(title, label):
    """Every way another item may name this one: its bold label or title,
    whole, up to its dash, or as a Blocked by clause reads it, and an ID at
    its start, alone or left out."""
    names = [n for name in (title, label) for n in (name, name.split(" — ")[0])]
    names += [found[0] for found in map(_ITEM_ID.match, (label, title.lstrip("*"))) if found]
    names += [rest[1] for rest in map(_AFTER_ID.match, (label, title)) if rest]
    return dict.fromkeys(n for name in names for n in (
        name, name.strip(" .*"), decompose_grade.clause_text(name)) if n)


# A box of a work item that protocol's grammar does not count: another marker
# or none, no space beside it, or none or two within it. `[]` that begins a
# line, or that has text right after it, is code or output, and `[ ] =` a legend.
_BOX = re.compile(r"[ \t]*(?!\[\])(?:(?:[-*+]|\d{1,9}[.)]|#{1,6})[ \t]*){0,3}\*{0,2}\[\s{0,3}([xX]?)\s{0,3}\]"
                  r"(?![(\[:]|\s*=)(?:(?<!\[\])|(?!\S))")


def _unread_boxes(text):
    """(line number, line, open) of each checkbox in TEXT that is not
    counted as a work item, though it looks like one."""
    out = []
    for lineno, line in kp.unfenced(kp.drop_commented_lines(text.splitlines())):
        box = _BOX.match(line)
        if box and not protocol.checkboxes(line + "\n"):
            out.append((lineno, line.strip(), not box[1]))
    return out


def _open_unread(path, shown):
    text = cli.read_file(path, shown, str)[0]
    return [f"{LABEL}: {shown}:{lineno}: an open checkbox not read as a work item (write `- [ ] …`): {line}"
            for lineno, line, open_ in _unread_boxes(text or "") if open_]


def _check_boxes(rel, text, problems):
    for lineno, line, open_ in _unread_boxes(text):
        box = "[ ]" if open_ else "[x]"
        problems.append(f"{LABEL}: {rel}:{lineno}: a checkbox not read as a work item (write `- {box} …`): {line}")


def next_item(run_dir):
    """(model, problems): checked/total and ready unblocked work items."""
    rdir = Path(run_dir).resolve()
    bpath = protocol.breakdown_path(rdir)
    if not bpath.is_file():
        return None, [f"{LABEL}: missing {bpath.name} in {run_dir}"]
    text, problem = cli.read_file(bpath, bpath.name, str)
    if problem:
        return None, [f"{LABEL}: {problem}"]
    lines = text.splitlines()
    rows = kp.breakdown_rows(lines)
    items = []
    all_keys = {}
    names, own_ids = [], []
    for row in rows:
        head = own = row["block"].splitlines()[0]
        cut = _BLOCKED_BEFORE.search(head)
        if cut and "**" not in head[:cut.start()].rstrip("*"):
            # Bold names and IDs after the cut are the blockers'.
            own = head[:cut.start()].rstrip(" (*—–-")
        title = kp.row_title(own) or _CHECKBOX.sub("", own).strip()
        label = decompose_grade._label({"block": own})
        wo = kp.row_work_order(own)
        if wo and cut and head.find(wo) > cut.start():
            wo = None
        is_done = kp.row_done(head)
        tracker = kp.row_tracker_issue(head)
        entry = {
            "line": row["lineno"],
            "title": title,
            "label": label or title,
            "wo": wo,
            "done": is_done,
            "tracker": f"#{tracker}" if tracker else None,
        }
        items.append(entry)
        names += _item_names(title, label)
        own_ids.append({n.lower() for n in (*_item_names(title, label), wo) if n and _ITEM_ID.fullmatch(n)})
        for key in (*_item_names(title, label), wo, entry["tracker"]):
            key = (key or "").replace("`", "").strip().lower()
            if key:
                all_keys[key] = is_done and all_keys.get(key, True)
    comma_names = {name for name in names if "," in name or ";" in name}
    for item, row in zip(items, rows):
        block = "\n".join(text for _, text in kp.unfenced(row["block"].splitlines()))
        item["blockers"] = decompose_grade.blockers(
            block, comma_names, lambda name: _blocker_done(name, all_keys) is not None)
    ready = []
    for item, own in zip(items, own_ids):
        if item["done"]:
            continue
        unmet = [b for b in item["blockers"] if not _blocker_done(b, all_keys, own)]
        if not unmet:
            ready.append(item)
        item["unmet_blockers"] = unmet
    done_count, total_count = protocol.checkbox_progress(bpath)
    unread = _unread_boxes(text)
    return {
        "file": bpath.name,
        "done": done_count,
        "total": total_count,
        "complete": total_count > 0 and done_count == total_count and not any(open_ for *_, open_ in unread),
        "not_read": [{"line": lineno, "text": line, "done": not open_} for lineno, line, open_ in unread],
        "ready": ready,
        "open": [i for i in items if not i["done"]],
    }, []


def _results(text):
    """PASS, FAIL or NOT RUN of each `Result:` line, and of each table row that
    names an AC-n: its last cell that holds no more than that."""
    found = [match[1] for match in _RESULT_LINE.finditer(_strip_code(text))]
    lines = protocol.drop_commented_lines(text.splitlines())
    for lineno, line in kp.unfenced(lines):
        item = _RESULT_ITEM.match(line)
        if item and not item[1].strip():
            below = next((ln for ln in lines[lineno:lineno + 2] if ln.strip()), "")
            found += [match[1] for match in [_VERDICT_BELOW.match(below)] if match]
        marked = _MARKED_RESULT.match(line)
        if marked and not _RESULT_LINE.search(_strip_code(line)):
            found.append(marked[1])
        # In another table FAIL may be what was wanted, as of a planted defect.
        if line.lstrip().startswith("|") and re.search(r"\bAC-\d", line):
            found += [match[1] for match in map(_RESULT_CELL.fullmatch, line.split("|")) if match][-1:]
    return [result.upper().replace("-", " ") for result in found]


def _criterion_rows(text):
    """(criterion, PASS, FAIL or NOT RUN) of each table row that names no
    AC-n, where the table's head has a Criterion column and Result columns
    after it: the last of these that holds a verdict counts."""
    out, before, columns = [], None, None
    for _, line in kp.unfenced(protocol.drop_commented_lines(text.splitlines())):
        if "|" not in line:
            before = columns = None
            continue
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().removeprefix("|"))]
        if _TABLE_RULE.fullmatch(line):
            heads = [cell.strip("*_` ").lower() for cell in before or []]
            about = [n for n, head in enumerate(heads) if head in _CRITERION_HEADS]
            # `Result | Criteria` counts, and a mutant's FAIL is what was wanted.
            result = [n for n, head in enumerate(heads) if about and n > about[0] and head.startswith(_RESULT_HEADS)]
            mutants = any(re.search(r"\bmuta(?:nt|tion)", head) for head in heads)
            columns = (about[0], result) if result and not mutants else None
        elif columns and not re.search(r"\bAC-\d", line):
            verdicts = [match[1] for match in map(_RESULT_CELL.fullmatch, (cells[n] for n in columns[1] if n < len(cells))) if match]
            if verdicts:
                out.append((cells[columns[0]].strip("*_ "), verdicts[-1].upper().replace("-", " ")))
        before = cells
    return out


def _failed_criteria(text):
    """The name of each criterion of TEXT with a FAIL and no PASS elsewhere
    in it, as a second verification would leave. A criterion is known by its
    AC-n, else by its heading, below an AC-n's together with that one."""
    lines = _uncomment(text).splitlines()
    starts = [(lineno - 1, line) for lineno, line in kp.unfenced(lines) if _CRITERION_START.match(line)]
    named, parent, depth, failed, passed = "Summary", "", 0, {}, set()
    for (at, line), (end, _) in zip([(0, "")] + starts, starts + [(len(lines), "")]):
        first = _FIRST_ACS.search(line)
        own = _AC_ID.findall(first[0]) if first else []
        if own or line.startswith("#"):
            named = re.sub(r"^\d+\s*\|\s*", "", line.strip("#-*+|_ ")).split(" | ")[0].strip("*_` ")
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            if own:
                parent, depth = named, level
            elif parent and level > depth:
                named = f"{parent}, {named}"
            else:
                parent = ""
        ids = frozenset(own or [named])
        results = _results("\n".join(lines[at:end]))
        if "FAIL" in results:
            failed.setdefault(ids, named)
        elif "PASS" in results:
            passed |= ids
    for name, result in _criterion_rows(text):
        if result == "FAIL":
            failed.setdefault(frozenset([name]), name)
        elif result == "PASS":
            passed.add(name)
    return [name for ids, name in failed.items() if not ids <= passed]


def _other_results(text):
    """(line number, line) of each `Result:` that is empty or names a state
    other than PASS, FAIL and NOT RUN; and how many say unknown."""
    lines, other, unknown = text.splitlines(), [], 0
    for lineno, line in kp.unfenced(protocol.drop_commented_lines(lines)):
        item = _RESULT_ITEM.match(line)
        if not item:
            continue
        empty = not item[1].strip()
        # The verdict may stand on the next line, or be quoted there.
        below = next((n for n in range(lineno, len(lines)) if lines[n].strip()), None) if empty else None
        if _OTHER_STATE.match(item[1]) or empty and (below is None or re.match(
                r"#{1,6}\s|[-*+]\s(?!\s*" + _MARKED_VERDICT + ")", lines[below], re.IGNORECASE)):
            other.append((lineno, line.strip()))
        unknown += bool(_UNKNOWN_STATE.match(item[1]))
    return other, unknown


def _check_verification(rel, text, problems):
    body, results = _strip_code(text), _results(text) + [result for _, result in _criterion_rows(text)]
    other, unknown = _other_results(text)
    problems += [f"{LABEL}: {rel}:{lineno}: a result is PASS, FAIL or NOT RUN: {line}" for lineno, line in other]
    not_run = results.count("NOT RUN")
    fails = results.count("FAIL")
    not_ver_sec = _section_text(body, "Not verified") or ""
    extra_not_ver = sum(1 for ln in not_ver_sec.splitlines()
                        if _BULLET.match(ln) and ln.strip().lower() not in ("- none", "- none."))
    summary = _section_text(body, "Summary")
    if summary is None:
        problems.append(f"{LABEL}: {rel}: missing '## Summary' section")
        return
    sum_low = summary.lower()
    if not_run or extra_not_ver or unknown:
        if (not_run or extra_not_ver) and _ZERO_NOT_RUN.search(summary):
            problems.append(f"{LABEL}: {rel}: ## Summary claims '0 NOT RUN' but {not_run} Result: NOT RUN and {extra_not_ver} Not verified item(s) exist")
        # Beside an unknown, "0 NOT RUN" discloses nothing.
        said = _ZERO_NOT_RUN.sub("", sum_low) if unknown else sum_low
        if "not run" not in said and "not verified" not in said and "unknown" not in said:
            problems.append(f"{LABEL}: {rel}: ## Summary must disclose NOT RUN / unverified items ({not_run} NOT RUN, {extra_not_ver} Not verified{f', {unknown} UNKNOWN' if unknown else ''})")
    if fails > 0 and "fail" not in _NO_FAILURES.sub("", sum_low):
        problems.append(f"{LABEL}: {rel}: ## Summary does not disclose {fails} Result: FAIL item(s)")


def _check_prd(rel, fm, text, problems):
    ux = fm.get("ux")
    if ux not in ("required", "not-applicable"):
        problems.append(f"{LABEL}: {rel}: frontmatter ux: must be 'required' or 'not-applicable' (got {ux!r})")
    if ux == "not-applicable" and not fm.get("ux-reason"):
        problems.append(f"{LABEL}: {rel}: ux: not-applicable requires ux-reason:")
    body = _strip_code(text)
    clar = _NEEDS_CLAR.findall(body)
    if clar:
        problems.append(f"{LABEL}: {rel}: {len(clar)} unresolved [NEEDS CLARIFICATION] marker(s)")
    _check_criteria_format(rel, text, problems)
    actors_sec = _section_text(body, "Actors")
    stories_sec = _section_text(body, "User stories")
    if actors_sec is not None and stories_sec is not None:
        actors_low = actors_sec.lower()
        for m in _AS_A_ACTOR.finditer(stories_sec):
            actor = m.group(1).strip().lower()
            first_word = actor.split()[0] if actor else ""
            if actor and actor not in actors_low and first_word not in actors_low:
                problems.append(f"{LABEL}: {rel}: user story actor {m.group(1).strip()!r} not listed in ## Actors")


def _check_defect(rel, fm, text, problems):
    re_entry = fm.get("re-entry")
    if re_entry not in ("implement", "architect"):
        problems.append(f"{LABEL}: {rel}: frontmatter re-entry: must be 'implement' or 'architect' (got {re_entry!r})")
        return
    work_sec = _section_text(text, "Work items")
    if re_entry == "implement" and not protocol.checkboxes(text):
        problems.append(f"{LABEL}: {rel}: re-entry: implement requires at least one unfenced checkbox")
    if re_entry == "architect" and work_sec is not None:
        if protocol.checkboxes(work_sec):
            problems.append(f"{LABEL}: {rel}: re-entry: architect must not keep inline checkboxes in ## Work items")


def _unresolved_criticals(body):
    """The headings of critical findings, called so there or by a `Severity:`
    line below, that are not recorded as fixed: by a status in the heading,
    or by the template's `- Decision:` line(s). `### Critical` with `None.`
    below it is no finding."""
    lines = body.splitlines()
    levels = [len(match[0]) if (match := re.match(r"#{1,6}(?=\s)", line)) else 0 for line in lines]
    unresolved, following = [], len(lines)
    ends = {}  # by level, where the section of a heading there ends
    for at in range(len(lines) - 1, -1, -1):
        level = levels[at]
        if not level:
            continue
        end = min((ends[n] for n in range(1, level + 1) if n in ends), default=len(lines))
        own, following, ends[level] = lines[at + 1:following], at, at
        match = _CRITICAL_HEADING.match(lines[at])
        if level < 3 or not (match or any(_SEVERITY_CRITICAL.match(line) and not _RESOLVED_STATUS.search(line) for line in own)):
            continue
        title = match[1] if match else lines[at]
        said = [line for line in lines[at + 1:end] if line.strip()]
        if _RESOLVED_STATUS.search(title) or (
                match and re.fullmatch(r"\W*(?:(?:findings?|issues?)\W*)?", title, re.I) and len(said) == 1 and _NO_CRITICAL.match(said[0])):
            continue
        decisions = [found[1].strip(" *").lower() for found in map(_DECISION_LINE.match, lines[at + 1:end]) if found]
        if not decisions or not all(re.match(r"(?:fixed|resolved|addressed)\b", d) for d in decisions):
            unresolved.append(lines[at].strip())
    return unresolved[::-1]


def _open_criticals(lines):
    """Each critical finding of LINES that _unresolved_criticals does not
    read, and whose decision says that it is open: a table row, a list item
    or a heading of another form. Only the decision is read: "open" in the
    text may be the defect, and there are too many ways to record a fix."""
    def is_open(said):
        return _OPEN_DECISION.match(said) and not _DEALT_WITH.search(said)

    header, found = None, []
    for at, line in enumerate(lines):
        if line.lstrip().startswith("|"):
            cells = [cell.strip() for cell in _CELL_SEPARATOR.split(line.strip().strip("|"))]
            if header is None:
                header = cells
            named = list(zip(header, cells))
            decisions = [cell for name, cell in named if cell and _DECISION_COLUMN.fullmatch(name)]
            if (any(_SEVERITY_COLUMN.fullmatch(name) and _CRITICAL_CELL.fullmatch(cell) for name, cell in named)
                    and decisions and is_open(decisions[-1]) and not _DEALT_WITH.search(line)):
                found.append(line.strip())
            continue
        header = None
        if not _CRITICAL_ELSEWHERE.match(line) or _CRITICAL_HEADING.match(line):
            continue
        end, own = at + 1, line.startswith("#")
        while end < len(lines) and not re.match(r"#{1,6}\s", lines[end]) and (
                own or not lines[end].strip() or lines[end][0].isspace() or _FINDING_FIELD.match(lines[end])):
            end += 1
        decisions = [said[1] for said in map(_DECISION_LINE.match, lines[at + 1:end]) if said]
        if decisions and is_open(decisions[-1]) and not _RESOLVED_STATUS.search(line):
            found.append(line.strip())
    return found


def _check_review(rel, fm, text, problems):
    raw_lenses = fm.get("lenses-ran", "")
    lenses_str = str(raw_lenses).lower()
    if not raw_lenses:
        problems.append(f"{LABEL}: {rel}: frontmatter missing lenses-ran:")
    else:
        for lens in _REVIEW_LENSES:
            if lens not in lenses_str:
                problems.append(f"{LABEL}: {rel}: lenses-ran missing {lens!r}")
    body = _strip_code(text)
    if _section_text(body, "Verdict") is None:
        problems.append(f"{LABEL}: {rel}: missing '## Verdict' section")
    for heading in _unresolved_criticals(body):
        problems.append(f"{LABEL}: {rel}: unresolved critical finding heading: {heading}")
    problems += [f"{LABEL}: {rel}: open critical finding: {line}"
                 for line in _open_criticals(body.splitlines())]


def _settled(item):
    """True when ITEM says who accepted it as it is, or that it is n/a."""
    return bool(_SETTLED.search(re.sub(r"[*_`]", "", item)))


def _open_items(section):
    """The text of each `- [ ]` item, its wrapped lines joined."""
    items, open_item = [], False
    for _, line in kp.unfenced(section.splitlines()):
        box = _OPEN_BOX.match(line)
        if box:
            items.append([box[1].strip()])
        elif open_item and line.strip() and not re.match(r"\s*(?:[-*+]|\d+[.)]|#{1,6})\s", line):
            items[-1].append(line.strip())
            continue
        open_item = bool(box)
    return [" ".join(item) for item in items]


def _check_release(path, rel, fm, text, problems):
    outcome = fm.get("outcome")
    if outcome is not None and outcome not in protocol.SHIP_OUTCOMES:
        problems.append(f"{LABEL}: {rel}: invalid outcome: {outcome!r} (expected {', '.join(protocol.SHIP_OUTCOMES)})")
    if outcome == "prepared" and not fm.get("pending-merge"):
        problems.append(f"{LABEL}: {rel}: outcome: prepared requires pending-merge:")
    body = _strip_code(text)
    if not _DOOR_LINE.search(body):
        problems.append(f"{LABEL}: {rel}: missing 'Door: one-way | two-way'")
    if not _BLAST_RADIUS.search(body):
        problems.append(f"{LABEL}: {rel}: missing 'Blast radius:'")
    if outcome == "released":
        for item in _open_items(_section_text(_uncomment(text), "Pre-flight") or ""):
            if not _settled(item):
                problems.append(f"{LABEL}: {rel}: released with a pre-flight item not ticked "
                                f"(tick it, or write `accepted by <who>` or `n/a` in it): {item}")
        verified = path.with_name("verification.md")
        found, problem = cli.read_file(verified, verified.as_posix(), str)
        if problem:
            problems.append(f"{LABEL}: {problem}")
        failed = _failed_criteria(found or "")
        if failed:
            problems.append(f"{LABEL}: {rel}: released though verification.md records FAIL for: {'; '.join(failed)} "
                            "(nobody accepts a red verification: back to implement)")


def _is_iso_date(val):
    if not isinstance(val, str) or len(val) != 10:
        return False
    try:
        datetime.date.fromisoformat(val)
        return True
    except ValueError:
        return False


def _check_retro(rel, fm, text, problems):
    count = fm.get("users-observed")
    if not protocol._retro_populated(Path(rel).parent):
        problems.append(
            f"{LABEL}: {rel}: retro.md population line incomplete or invalid"
            " (need non-negative integer users-observed: and non-placeholder signal-source:)"
        )
    if count == "0":
        body = _strip_code(text)
        for m in _SIGNAL_STRENGTH.finditer(body):
            if m.group(1).lower() != "unobserved":
                problems.append(f"{LABEL}: {rel}: users-observed: 0 requires Signal strength: unobserved (got {m.group(1)!r})")


def _stop_after_stages(text):
    """The stage each stop-after line of a brief names, lowercased; "" for
    a line that names none. A run that misses its stop goes on to Ship, so
    every way of writing the line is read, not only the bare one."""
    for _, line in kp.unfenced(protocol.drop_commented_lines(text.splitlines())):
        for match in _STOP_AFTER.finditer(line):
            rest = line[match.end():match.end() + 200]
            if _STOP_AFTER_MENTION.match(rest):
                continue
            word = re.split(r"[\s|\u2013\u2014]", rest.strip("*_`| \t"))[0]
            stage = "" if word.startswith("#") else word.strip("*_`\"'.,;)").lower()
            if stage or not match["inline"]:
                yield stage


def _operate_value(text):
    """What follows the brief's `operate:`, up to a heading or stop-after."""
    text = "\n".join(line for _, line in kp.unfenced(protocol.drop_commented_lines(text.splitlines())))
    match = _OPERATE_LINE.search(text)
    return _OPERATE_END.split(text[match.end():].strip(), maxsplit=1)[0] if match else None


def _settles_operate(value):
    """Whether VALUE opens with skip, or with a wait or minimum signal; not
    when each `wait:` and `minimum-signal:` is empty or its placeholder."""
    plain = re.sub(r"[*_`]", "", value).lstrip("-+ \t")
    setting = _OPERATE_VALUE.match(plain)
    if setting is None or setting[1]:
        return setting is not None
    said = _OPERATE_SETTING.split(plain)[1:]
    return any(part.strip(" \t\n-+") and not _PLACEHOLDER.fullmatch(part.split("\n", 1)[0])
               for part in said)


def _check_autorun_brief(path, rel, fm, text, problems):
    rdir = Path(path).parent
    ladder = [s for s, _ in protocol.stage_states(rdir)]
    stops = set(_stop_after_stages(text))
    if "" in stops:
        problems.append(f"{LABEL}: {rel}: stop-after: names no stage")
    for stop_after in sorted(stops - {"", *ladder}):
        problems.append(f"{LABEL}: {rel}: stop-after: {stop_after!r} is not on this run's ladder ({', '.join(ladder)})")
    if len(stops & set(ladder)) > 1:
        problems.append(f"{LABEL}: {rel}: stop-after: names more than one stage"
                        f" ({', '.join(sorted(stops & set(ladder)))})")
    op_val = fm.get("operate") if fm else None
    if op_val is None:
        op_val = _operate_value(text)
    if isinstance(op_val, str) and op_val and not _settles_operate(op_val):
        problems.append(f"{LABEL}: {rel}: operate: must be 'skip', 'wait: <N days>', or 'minimum-signal: <what>' (got {op_val.splitlines()[0]!r})")


_ARCH_SECTIONS = ("Approach", "Existing system", "Components",
                  "Decisions & alternatives", "Assumptions", "Acceptance criteria")
# Sections that are either a fully filled table or the single word "none".
_FILLED_TABLES = {"Assumptions": 2}
_LINE_CITATION = re.compile(r":(\d+)(?:-(\d+))?$")
_MIN_QUOTE = 8
_ARCH_WORD_BUDGET = 1500
_CELL_SEPARATOR = re.compile(r"(?<!\\)\|")
_NEW_REPOSITORY = "none: new repository"
_EVIDENCE_SPAN = re.compile(r"`([^`]+)`")
_CRITERION_ID = re.compile(r"^\*\*(AC-\d+):?\*\*:?\s*(.*)$")
_WHEN_THEN = re.compile(r"\bWHEN\b.+\bTHEN\b", re.IGNORECASE)
_SPAN_OR_COMMENT = re.compile(r"`[^`\n]*`|<!--")


def _uncomment(text, keep_rows=False):
    """TEXT without its HTML comments. A `<!--` quoted in a code span or a
    fenced block opens none, nor does one that is never closed. KEEP_ROWS
    leaves a table row alone, whose quote may hold a comment."""
    out, pos, fence, last = [], 0, None, text.rfind("-->")
    while pos < len(text):
        stop = text.find("\n", pos) + 1 or len(text)
        begin = None
        if not pos or text[pos - 1] == "\n":
            line = text[pos:stop].rstrip("\r\n")
            if fence is not None:
                quoted = True
                fence = None if kp._fence_closes(line, fence) else fence
            else:
                fence = kp._fence_open(line, 0)
                quoted = fence is not None or (keep_rows and line.startswith("|"))
        if not quoted:
            begin = next((m.start() for m in _SPAN_OR_COMMENT.finditer(text, pos, stop)
                          if m[0] == "<!--" and m.end() <= last), None)
        if begin is None:
            out.append(text[pos:stop])
            pos = stop
        else:
            out.append(text[pos:begin])
            pos = text.index("-->", begin + 4) + 3
    return "".join(out)
_CITED_TOKEN = re.compile(r"^(\S+?):\d+(?:-\d+)?$")


def _criteria_items(text):
    return _read_criteria(text)[0]


def _read_criteria(text):
    """(items, rest) of `## Success criteria`: its list items, wrapped lines
    joined and checkbox dropped; and the other lines there that say
    something, headings aside."""
    items, rest = [], []
    section = _section_text(_uncomment(text), "Success criteria") or ""
    open_item = False
    for _, line, fence in kp.fenced(section.splitlines()):
        if line is None:  # the end of a fence that is never closed
            continue
        match = _LIST_ITEM.match(line)
        if fence is not None:
            if line.strip() and not line.strip().startswith(("```", "~~~")):
                rest.append(line.strip())
        elif match and not line[:1].isspace():
            items.append(re.sub(r"^\[[ xX]\]\s*", "", match.group(1)).strip())
            open_item = True
        elif open_item and line.strip() and not match and not line.startswith("#"):
            items[-1] = f"{items[-1]} {line.strip()}"
        else:
            open_item = False
            if line.strip("|-:*_= \t") and not re.match(r"#{1,6}(?:\s|$)", line):
                rest.append(line.strip())
    return items, rest


def _check_criteria_format(rel, text, problems):
    seen = set()
    items = _criteria_items(text)
    if not items:
        problems.append(f"{LABEL}: {rel}: no AC-n success criteria under '## Success criteria'")
    for item in items:
        match = _CRITERION_ID.match(item)
        if not match:
            problems.append(f"{LABEL}: {rel}: success criterion {item[:60]!r} has no AC-n ID")
            continue
        cid, body = match.groups()
        if cid in seen:
            problems.append(f"{LABEL}: {rel}: {cid} is used twice")
        seen.add(cid)
        if not _WHEN_THEN.search(body):
            problems.append(f"{LABEL}: {rel}: {cid} is not written as WHEN ... THEN")


def _table_rows(section):
    """Cell lists of a markdown table's lines, header first, separator dropped."""
    rows = []
    for line in section.splitlines():
        line = line.strip()
        if not line.startswith("|") or not line.strip("|-: "):
            continue
        rows.append([c.strip() for c in _CELL_SEPARATOR.split(line.strip("|"))])
    return rows


def _repo_root(path):
    for parent in path.resolve().parents:
        if (parent / ".git").exists():
            return parent
    return None


def _unwrap(cell):
    """CELL without the code-span backticks around it; its own backticks stay."""
    cell = cell.strip()
    fence = len(cell) - len(cell.lstrip("`"))
    if fence and cell.endswith("`" * fence) and len(cell) > 2 * fence:
        return cell[fence:-fence]
    return cell


def _cited_file(token):
    """The path TOKEN claims to cite (`path:line`, or a bare repo path), else None."""
    match = _CITED_TOKEN.match(token)
    if match and "://" not in token and ("/" in token or "." in match.group(1)
                                          or match.group(1)[:1].isupper()):
        return match.group(1)
    return kp.repo_path(token)


def _inside(root, target):
    return target.resolve().is_relative_to(root.resolve())


def _check_citation(root, rel, token, quote, problems):
    """A cited repo path must exist; a cited file needs a line and that line's text."""
    relative = _cited_file(token)
    if relative is None:
        return
    unresolved = f"{LABEL}: {rel}: evidence {token!r} does not resolve from the repo root"
    cited = _LINE_CITATION.search(token)
    target = None if root is None else root / relative
    if target is not None and not (target.exists() and _inside(root, target)):
        problems.append(unresolved)
        return
    if relative.endswith("/"):
        return
    if not cited:
        problems.append(f"{LABEL}: {rel}: evidence {token!r} needs a :line (use a command to claim only existence)")
        return
    wanted = " ".join(_unwrap(quote).replace("\\|", "|").split())
    if not wanted:
        problems.append(f"{LABEL}: {rel}: quote for {token!r} is empty")
        return
    if target is None:
        return
    text, problem = cli.read_file(target, relative, str) if target.is_file() else (None, None)
    lines = [] if problem or text is None else text.splitlines()
    first, last = int(cited.group(1)), int(cited.group(2) or cited.group(1))
    if not 1 <= first <= last <= len(lines):
        problems.append(unresolved)
        return
    actual = " ".join(" ".join(lines[first - 1:last]).split())
    if wanted not in actual or (len(wanted) < _MIN_QUOTE and wanted != actual):
        problems.append(f"{LABEL}: {rel}: quote for {token!r} is not on that line")


def _check_evidence(path, rel, section, problems):
    if section.strip().strip("`").rstrip(".").lower() == _NEW_REPOSITORY:
        return
    rows = _table_rows(section)
    if len(rows) < 2:
        problems.append(f"{LABEL}: {rel}: Existing system has no evidence table (or '{_NEW_REPOSITORY}')")
        return
    header = [c.lower() for c in rows[0]]
    root = _repo_root(path)

    def cell(row, name):
        at = header.index(name) if name in header else len(row)
        return row[at] if at < len(row) else ""

    for row in rows[1:]:
        tokens = _EVIDENCE_SPAN.findall(cell(row, "evidence"))
        if not tokens:
            problems.append(f"{LABEL}: {rel}: Existing system row {row[0]!r} has no evidence")
        for token in tokens:
            _check_citation(root, rel, token, cell(row, "quote"), problems)


def _check_filled_table(rel, name, width, section, problems):
    if re.fullmatch(r"(?:-\s*)?none\b(?:\s*[.—–:-][^\n|]*)?", section.strip(), re.IGNORECASE):
        return
    rows = _table_rows(section)
    if len(rows) < 2:
        problems.append(f"{LABEL}: {rel}: {name} needs a table or 'none'")
    for row in rows[1:]:
        if len(row) < width or not all(row[:width]):
            problems.append(f"{LABEL}: {rel}: {name} row {row[0]!r} has an empty cell")


def _names(text, component):
    plain = component.replace("`", "").lower()
    return bool(re.search(rf"(?<!\w){re.escape(plain)}(?!\w)", text.replace("`", "").lower()))


def _check_interface_tables(rel, section, problems):
    for block in re.split(r"^###[ \t]+", section, flags=re.MULTILINE)[1:]:
        name, _, body = block.partition("\n")
        if len(_table_rows(body)) < 2:
            problems.append(f"{LABEL}: {rel}: interface {name.strip()!r} has no condition table")


def _criterion_ids(path):
    """The AC-n IDs of the sibling prd.md, in order; empty when it numbers none."""
    prd = path.parent / "prd.md"
    if not prd.is_file():
        return []
    text, problem = cli.read_file(prd, prd.name, str)
    if problem or text is None:
        return []
    return [m.group(1) for m in map(_CRITERION_ID.match, _criteria_items(text)) if m]


def _check_traced(path, rel, text, gap, problems):
    """Report each PRD criterion TEXT never names; GAP says what that means."""
    for cid in _criterion_ids(path):
        if not re.search(rf"\b{cid}\b", text):
            problems.append(f"{LABEL}: {rel}: {cid} {gap}")


def _without_result(text, ids):
    """Those of IDS that TEXT names, but in no section that says how any check
    ended. A section holds its subsections; a code block says nothing."""
    lines = [line for _, line in kp.unfenced(_uncomment(text).splitlines())]
    outcomes = list(itertools.accumulate((bool(_OUTCOME.search(line)) for line in lines), initial=0))
    ends, end_of, settled, named = {}, [0] * len(lines), set(), set()
    for at in range(len(lines) - 1, -1, -1):
        level = len(lines[at]) - len(lines[at].lstrip("#")) if re.match(r"#{1,6}\s", lines[at]) else 7
        end_of[at] = min((ends[n] for n in ends if n <= level), default=len(lines))
        if level < 7:
            ends = {**{n: end for n, end in ends.items() if n < level}, level: at}
    start = 0
    for at, line in enumerate(lines):
        if re.match(r"#{1,6}\s", line):
            start = at
        here = set(_AC_ID.findall(line))
        named |= here
        if outcomes[end_of[start]] > outcomes[start]:
            settled |= here
    return [cid for cid in ids if cid in named - settled]


def _check_design_criteria(path, rel, section, components, problems):
    """Every AC-n of the sibling prd.md (or defect.md) has a faithful, filled row."""
    source = next((s for s in (path.parent / "prd.md", path.parent / "defect.md") if s.is_file()), None)
    if source is None:
        return
    text, problem = cli.read_file(source, source.name, str)
    if problem or text is None:
        problems.append(f"{LABEL}: {problem or f'missing {source.name}'}")
        return
    wanted = [m.groups() for m in map(_CRITERION_ID.match, _criteria_items(text)) if m]
    if not wanted:
        return
    rows = _table_rows(section)
    header = [c.lower() for c in rows[0]] if rows else []
    columns = ("id", "component", "check")
    if any(c not in header for c in columns):
        problems.append(f"{LABEL}: {rel}: Acceptance criteria table needs ID, Component and Check columns")
        return
    at = [header.index(c) for c in columns]
    found = {}
    known = {cid for cid, _ in wanted}
    declared = [b.partition("\n")[0].strip()
                for b in re.split(r"^###[ \t]+", components, flags=re.MULTILINE)[1:]]
    for row in rows[1:]:
        cells = [row[i] if i < len(row) else "" for i in at]
        cid = cells[0].strip("*`: ")
        if cid not in known:
            problems.append(f"{LABEL}: {rel}: {cid} is not in {source.name}")
        elif cid in found:
            problems.append(f"{LABEL}: {rel}: {cid} has more than one row")
        elif cells[1] and not any(_names(cells[1], name) for name in declared):
            problems.append(f"{LABEL}: {rel}: {cid} names no component of this design")
        found[cid] = cells[1:]
    for cid, _ in wanted:
        if cid not in found:
            problems.append(f"{LABEL}: {rel}: {cid} has no row in '## Acceptance criteria'")
        elif not all(found[cid]):
            problems.append(f"{LABEL}: {rel}: {cid} has an empty Component or Check")


def _check_component_files(rel, section, problems):
    blocks = re.split(r"^###[ \t]+", section, flags=re.MULTILINE)[1:]
    if not blocks:
        problems.append(f"{LABEL}: {rel}: '## Components' names no '### <component>'")
    for block in blocks:
        name, _, body = block.partition("\n")
        if not re.search(r"^\s*-\s*\**Files:\**[ \t]*(?:\S|\n\s+-\s*\S)", body, re.MULTILINE):
            problems.append(f"{LABEL}: {rel}: component {name.strip()!r} has no 'Files:' line")


def _check_architecture(path, rel, fm, text, problems):
    clar = _NEEDS_CLAR.findall(_strip_code(text))
    if clar:
        problems.append(f"{LABEL}: {rel}: {len(clar)} unresolved [NEEDS CLARIFICATION] marker(s)")
    sib_prd = path.parent / "prd.md"
    if sib_prd.is_file() and (protocol.read_frontmatter(sib_prd) or {}).get("ux") == "not-applicable":
        if not fm.get("ux"):
            problems.append(f"{LABEL}: {rel}: sibling prd.md has ux: not-applicable — echo rationale in ux: frontmatter")
    # Fenced blocks are dropped; code spans stay, since a cell may be only `path:line`.
    lines = text.splitlines()
    end = protocol.frontmatter_end(lines)
    if end is not None:
        lines = lines[end + 1:]
    body = "\n".join(line for _, line in kp.unfenced(lines))
    # Comments go, except inside table rows, where a quote may contain one.
    body = _uncomment(body, keep_rows=True)
    sections = {name: _section_text(body, name) for name in _ARCH_SECTIONS}
    for name, section in sections.items():
        if section is None:
            problems.append(f"{LABEL}: {rel}: architecture.md missing '## {name}' section")
    if sections["Existing system"] is not None:
        _check_evidence(path, rel, sections["Existing system"], problems)
    if sections["Components"] is not None:
        _check_component_files(rel, sections["Components"], problems)
    if sections["Acceptance criteria"] is not None:
        _check_design_criteria(path, rel, sections["Acceptance criteria"],
                               sections["Components"] or "", problems)
    for name, width in _FILLED_TABLES.items():
        if sections[name] is not None:
            _check_filled_table(rel, name, width, sections[name], problems)
    _check_interface_tables(rel, _section_text(body, "Interfaces & contracts") or "", problems)
    words = sum(1 for line in body.splitlines() if not line.lstrip().startswith("|")
                for token in line.split() if any(ch.isalnum() for ch in token))
    if words > _ARCH_WORD_BUDGET and not fm.get("over-budget"):
        problems.append(
            f"{LABEL}: {rel}: {words} words is over the {_ARCH_WORD_BUDGET}-word budget — "
            "cut it, or add over-budget: <reason> to the frontmatter")


def _template_slots(stage, root=Path(__file__).resolve().parent.parent):
    """Every `<slot>` in the stage's TEMPLATE.md, on one line each. An npx
    install keeps the skills beside the runtime folder, not inside it."""
    for folder in (root / "skills", root.parent):
        text, _problem = cli.read_file(folder / stage / "TEMPLATE.md", "TEMPLATE.md", str)
        if text is not None:
            return {" ".join(slot.split())
                    for slot in _ANY_SLOT.findall(_strip_code(_uncomment(text)))}
    return set()


def _unfilled_slots(name, text):
    """The template's own slots still in TEXT, and any other `<slot>` that is
    not HTML: a tag is void (`<br>`) or has its closing tag in TEXT. A
    template slot needs as many closing tags as openings."""
    lines = text.splitlines()
    end = protocol.frontmatter_end(lines) or 0
    lines[:end] = ["" if line.lstrip().startswith("#") else line for line in lines[:end]]
    body = _strip_code(_uncomment("\n".join(lines)))
    known = _template_slots(_FILE_STAGE[name]) if name in _FILE_STAGE else set()
    found = []
    for match in _ANY_SLOT.finditer(body):
        slot = " ".join(match[0].split())
        tag = re.match(r"<(\w+)", slot)
        closed = body.count(f"</{tag[1]}>") if tag else 0
        if _VOID_TAG.fullmatch(slot) or (closed and (
                slot not in known or closed >= body.count(match[0]))):
            continue
        if slot in known or _SLOT.match(body, match.start()):
            found.append(slot)
    return found


def check_artifact(path):
    """(problems, exit_code) validating a single stage artifact or autorun-brief.md."""
    p = Path(path)
    rel = p.as_posix()
    text, problem = cli.read_file(p, rel, str)
    if problem:
        return [f"{LABEL}: {problem}"], 2
    if text is None:
        return [f"{LABEL}: missing {rel}"], 2
    name = p.name
    problems = []
    fm = protocol.parse_frontmatter(text)
    if name == "autorun-brief.md":
        _check_autorun_brief(p, rel, fm, text, problems)
        return problems, (1 if problems else 0)
    if fm is None:
        return [f"{LABEL}: {rel}: missing frontmatter block"], 1
    for key in protocol.repeated_keys(text):
        problems.append(f"{LABEL}: {rel}: frontmatter repeats key {key!r}")
    for key in ("stage", "run", "date"):
        val = fm.get(key)
        if not val:
            problems.append(f"{LABEL}: {rel}: frontmatter missing {key}:")
    if fm.get("date") and isinstance(fm["date"], str) and not _is_iso_date(fm["date"]):
        problems.append(f"{LABEL}: {rel}: frontmatter date: must be YYYY-MM-DD (got {fm['date']!r})")
    if name in _FILE_STAGE and fm.get("stage") and fm["stage"] != _FILE_STAGE[name]:
        problems.append(f"{LABEL}: {rel}: frontmatter stage: is {fm['stage']!r}, expected {_FILE_STAGE[name]!r}")
    if fm.get("run") and isinstance(fm["run"], str) and not protocol._BACKLOG_RUN_REF.fullmatch(fm["run"]):
        problems.append(f"{LABEL}: {rel}: frontmatter run: {fm['run']!r} is not product | feature:<slug> | maintenance:<slug>")
    slots = _unfilled_slots(name, text)
    if slots:
        problems.append(f"{LABEL}: {rel}: {len(slots)} unfilled template placeholder(s) (first: {slots[0]})")
    if name == "prd.md":
        _check_prd(rel, fm, text, problems)
    elif name == "defect.md":
        _check_defect(rel, fm, text, problems)
        if fm.get("re-entry") == "implement":
            _check_boxes(rel, text, problems)
    elif name == "architecture.md":
        _check_architecture(p, rel, fm, text, problems)
    elif name == "verification.md":
        _check_verification(rel, text, problems)
        _check_traced(p, rel, _uncomment(text), "has no evidence", problems)
        problems += [f"{LABEL}: {rel}: {cid} has no result (PASS, FAIL or NOT RUN)"
                     for cid in _without_result(text, _criterion_ids(p))]
    elif name == "breakdown.md":
        accepts = " ".join(decompose_grade.accept_text(row["block"]) or ""
                           for row in kp.breakdown_rows(text.splitlines()))
        _check_traced(p, rel, accepts, "is on no Accept line", problems)
        _check_boxes(rel, text, problems)
    elif name == "review.md":
        _check_review(rel, fm, text, problems)
    elif name == "release.md":
        _check_release(p, rel, fm, text, problems)
    elif name == "retro.md":
        _check_retro(rel, fm, text, problems)
    return problems, (1 if problems else 0)


def criteria(run_dir):
    """(model, problems): extract verification criteria from prd/defect + breakdown."""
    rdir = Path(run_dir).resolve()
    if not rdir.is_dir():
        return None, [f"{LABEL}: run directory {run_dir} does not exist"]
    problems = []

    def read(path):
        text, problem = cli.read_file(path, path.name, str)
        if problem:
            problems.append(f"{LABEL}: {problem}")
        return text

    prd_criteria, not_read = [], []
    ux_required = False
    prd = rdir / "prd.md"
    defect = rdir / "defect.md"
    if prd.is_file():
        text = read(prd)
        if text:
            fm = protocol.parse_frontmatter(text) or {}
            ux_required = fm.get("ux") == "required"
            prd_criteria, not_read = _read_criteria(text)
    elif defect.is_file():
        text = read(defect)
        if text:
            sec = _section_text(text, "Reproduction") or ""
            for _, ln in kp.unfenced(sec.splitlines()):
                m = _LIST_ITEM.match(ln)
                if m:
                    prd_criteria.append(m.group(1).strip())
    accept_items = []
    bpath = protocol.breakdown_path(rdir)
    if bpath.is_file():
        text = read(bpath)
        if text:
            for row in kp.breakdown_rows(text.splitlines()):
                acc = decompose_grade.accept_text(row["block"])
                if acc:
                    head = row["block"].splitlines()[0]
                    title = kp.row_title(head) or _CHECKBOX.sub("", head).strip()
                    accept_items.append({"item": title, "accept": acc})
    if problems:
        return None, list(dict.fromkeys(problems))
    return {
        "run_dir": str(rdir),
        "ux_required": ux_required,
        "success_criteria": prd_criteria,
        "not_read": not_read,
        "accept_criteria": accept_items,
    }, []


def assumptions(run_dir):
    """(model, problems): aggregate frontmatter assumptions + provisional ADRs."""
    rdir = Path(run_dir).resolve()
    if not rdir.is_dir():
        return None, [f"{LABEL}: run directory {run_dir} does not exist"]
    entries = []
    for name in protocol.RUN_ARTIFACTS:
        p = rdir / name
        if not p.is_file():
            continue
        items = protocol.frontmatter_list(p.read_text(encoding="utf-8"), "assumptions")
        if items:
            entries.append({"artifact": name, "assumptions": items})
    repo_root = _find_repo_root(rdir)
    records, unread = kp.adr_records(repo_root)
    prov_adrs = [
        {"id": f"ADR-{rec['number']}", "file": rec["path"].relative_to(repo_root).as_posix(),
         "title": rec["title"]}
        for rec in sorted(records, key=lambda r: int(r["number"]))
        if rec["standing"] == "provisional"
    ]
    return {"run_dir": str(rdir), "assumptions": entries, "provisional_adrs": prov_adrs,
            **({"unread_adrs": unread} if unread else {})}, []


def compact_plan(run_dir, git=None):
    """(model, problems): plan compaction for a finished feature/fix run."""
    rdir = Path(run_dir).resolve()
    if not rdir.is_dir():
        return None, [f"{LABEL}: run directory {run_dir} does not exist"]
    repo_root = _find_repo_root(rdir)
    rel_dir = rdir.relative_to(repo_root).as_posix()
    if rel_dir == "docs":
        return None, [f"{LABEL}: refusing to compact product run (docs/)"]
    retro = rdir / "retro.md"
    if not retro.is_file():
        return None, [f"{LABEL}: {rel_dir}/retro.md does not exist — run must be complete before compacting"]
    ok_git, git_probs = _git_clean_artifact(repo_root, f"{rel_dir}/retro.md", git=git)
    if not ok_git:
        return None, git_probs
    nxt = protocol.next_stage(rdir)
    if nxt != "complete":
        return None, [f"{LABEL}: {rel_dir} is not complete (next stage: {nxt}) — finish it before compacting"]
    keep = {protocol.COMPACTED_SUMMARY}
    prd = rdir / "prd.md"
    if prd.is_file() and (protocol.read_frontmatter(prd) or {}).get("id"):
        keep.add("prd.md")
    bd = rdir / "breakdown.md"
    if bd.is_file():
        text, problem = cli.read_file(bd, f"{rel_dir}/breakdown.md", str)
        if problem:
            return None, [f"{LABEL}: {problem}"]
        if text and any(kp.row_work_order(row["block"].splitlines()[0])
                        for row in kp.breakdown_rows(text.splitlines())):
            keep.add("breakdown.md")
    # `git rm` leaves a file git ignores (.DS_Store), so it blocks nothing.
    # A folder that is ignored whole comes back once, as `name/`.
    try:
        listed = (git or cli.runner("git"))(["-C", str(rdir), "ls-files", "-z", "--others", "--ignored",
                                             "--exclude-standard", "--directory"]).stdout
    except cli.CLI_FAILURES as err:
        return None, [f"{LABEL}: git ls-files failed for {rel_dir}: {cli.detail(err)}"]
    ignored = []
    for name in sorted(filter(None, listed.split("\0"))):  # `shots/` sorts before what is in it
        if not any(outer.endswith("/") and name.startswith(outer) for outer in ignored[-1:]):
            ignored.append(name)
    present = sorted(p.relative_to(rdir).as_posix() for p in rdir.rglob("*") if p.is_file())
    remove = [name for name in present if name not in keep and not any(
        name == left or left.endswith("/") and name.startswith(left) for left in ignored)]
    # Deleting is safe only because git history restores the file.
    unsaved = [p for name in remove if name != "retro.md"
               for p in _git_clean_artifact(repo_root, f"{rel_dir}/{name}", git=git)[1]]
    if unsaved:
        return None, unsaved
    inbound = []
    for doc in sorted(repo_root.rglob("*.md")):
        if ".git" in doc.parts or rdir in doc.parents and doc.relative_to(rdir).as_posix() not in keep:
            continue
        doc_rel = doc.relative_to(repo_root).as_posix()
        text, prob = cli.read_file(doc, doc_rel, str)
        if prob or not text:
            continue
        for target in kp.local_link_targets(text):
            resolved = kp.resolve_link(repo_root, doc, target)
            if resolved is None:
                continue
            # `..` is how a page in another folder names the run.
            name = os.path.relpath(resolved, rdir).replace(os.sep, "/")
            if name in remove or any(gone.startswith(f"{name}/") for gone in remove):
                inbound.append({"from": doc_rel, "target": target, "file": name})
    return {
        "run_dir": rel_dir,
        "keep": sorted(keep),
        "remove": remove,
        "ignored": ignored,
        "inbound_links": inbound,
    }, []


def _emit(model, as_json, printer):
    if as_json:
        print(json.dumps(model, indent=2))
    else:
        printer(model)


def main(argv):
    """`python3 tools/pipeline.py <subcommand> ...` — executable pipeline protocol helper."""
    try:
        return _run(argv)
    except (OSError, UnicodeDecodeError) as err:
        # `backlog` takes free text and reads no run folder.
        problems = [] if argv[0] == "backlog" else _unreadable_near(argv[1:])
        return cli.report(LABEL, problems or [f"{LABEL}: {err}"])


def _run(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0 if argv else 2
    cmd, rest = argv[0], list(argv[1:])
    as_json = "--json" in rest
    if as_json:
        rest.remove("--json")

    if cmd == "orient":
        run_arg = None
        awaiting_retro = "--awaiting-retro" in rest
        if awaiting_retro:
            rest.remove("--awaiting-retro")
        if "--run" in rest:
            idx = rest.index("--run")
            if idx + 1 >= len(rest):
                print(USAGE)
                return 2
            run_arg = rest[idx + 1]
            del rest[idx:idx + 2]
        if len(rest) > 1:
            print(USAGE)
            return 2
        # A --run that is a folder from here is that run; else it is the root's.
        here = not rest and run_arg is not None and os.path.isdir(run_arg)
        root = rest[0] if rest else "." if here else cli.project_root("docs")
        model, problems = orient(root, run_arg=run_arg, awaiting_retro=awaiting_retro)
        if model is None:
            return cli.report(LABEL, problems)
        model["problems"] = problems
        _emit(model, as_json, _print_orient)
        if problems and not as_json:
            return cli.report(LABEL, problems)
        return 1 if problems else 0

    if cmd == "gate":
        if len(rest) != 2:
            print(USAGE)
            return 2
        model, problems = gate(rest[0], rest[1])
        if as_json and model is not None:
            model["problems"] = problems
            print(json.dumps(model, indent=2))
            return 0 if not problems else 1
        if not problems:
            print(f"{LABEL}: gate ok for {rest[1]}")
        return cli.report(LABEL, problems)

    if cmd == "boundary":
        if len(rest) != 2:
            print(USAGE)
            return 2
        model, problems = boundary(rest[0], rest[1])
        if as_json and model is not None:
            model["problems"] = problems
            print(json.dumps(model, indent=2))
            return 0 if not problems else 1
        if not problems and model:
            print(f"{LABEL}: {rest[1]} {model['status']} ({model['artifact']})")
        return cli.report(LABEL, problems)

    if cmd == "backlog":
        if not rest:
            print(USAGE)
            return 2
        sub, args = rest[0], rest[1:]
        if sub == "list":
            root = args[0] if args else cli.project_root("docs")
            model, _ = _backlog_list(root)
            _emit(model, as_json, lambda m: ([
                print(f"L{s['line']}: {s['text']} (from: {s['origin']})")
                for s in m["seeds"]
            ] or print(f"{LABEL}: no unclaimed seeds"), _print_seeds_not_read(m["not_read"])))
            return 0
        if sub == "check":
            root = args[0] if args else cli.project_root("docs")
            return cli.report(LABEL, _backlog_check(root))
        if sub == "append":
            origin, dedupe = None, False
            if "--dedupe" in args:
                dedupe = True
                args.remove("--dedupe")
            if "--from" in args:
                i = args.index("--from")
                if i + 1 >= len(args):
                    print(USAGE)
                    return 2
                origin = args[i + 1]
                del args[i:i + 2]
            if not origin or len(args) not in (1, 2):
                print(USAGE)
                return 2
            root, text = (cli.project_root("docs"), args[0]) if len(args) == 1 else (args[0], args[1])
            return cli.report(LABEL, _backlog_append(root, origin, text, dedupe=dedupe))
        if sub == "claim":
            line_no, by_ref = None, None
            if "--line" in args:
                i = args.index("--line")
                if i + 1 >= len(args) or not args[i + 1].isdigit():
                    print(USAGE)
                    return 2
                line_no = int(args[i + 1])
                del args[i:i + 2]
            if "--by" in args:
                i = args.index("--by")
                if i + 1 >= len(args):
                    print(USAGE)
                    return 2
                by_ref = args[i + 1]
                del args[i:i + 2]
            if not line_no or not by_ref or len(args) > 1:
                print(USAGE)
                return 2
            root = args[0] if args else cli.project_root("docs")
            return cli.report(LABEL, _backlog_claim(root, line_no, by_ref))
        print(USAGE)
        return 2

    if cmd == "in-flight":
        base = None
        if "--base" in rest:
            i = rest.index("--base")
            if i + 1 >= len(rest):
                print(USAGE)
                return 2
            base = rest[i + 1]
            del rest[i:i + 2]
        if len(rest) > 1:
            print(USAGE)
            return 2
        root = rest[0] if rest else cli.project_root("docs")
        model = in_flight(root, base=base)
        _emit(model, as_json, lambda m: (
            print(f"{LABEL}: in-flight {m['status']} (branches: {len(m['branches'])} [{m['branches_status']}], "
                  f"worktrees: {len(m['worktrees'])} [{m['worktrees_status']}], prs: {len(m['prs'])} [{m['prs_status']}])"),
            [print(f"  branch {b['branch']}: {', '.join(b['paths'])}") for b in m["branches"]],
            [print(f"  worktree {w['path']} ({w['branch']}): {', '.join(w['runs'])}") for w in m["worktrees"]],
            [print(f"  pr #{p.get('number')}: {p.get('title')}") for p in m["prs"]],
        ))
        return 0 if model["status"] == "nothing-matched" else 1

    if cmd == "next-item":
        if len(rest) != 1:
            print(USAGE)
            return 2
        model, problems = next_item(rest[0])
        if problems:
            return cli.report(LABEL, problems)
        _emit(model, as_json, lambda m: (
            print(f"{LABEL}: {m['file']}: {m['done']}/{m['total']} checked"
                  + (" (complete)" if m["complete"] else "")),
            [print(f"  READY L{i['line']}: {i['title']}"
                   + (f" (tracker: {i['tracker']})" if i["tracker"] else ""))
             for i in m["ready"]],
            [print(f"  not read as a work item L{i['line']}: {i['text']}") for i in m["not_read"]],
        ))
        return 0

    if cmd == "check-artifact":
        if len(rest) != 1:
            print(USAGE)
            return 2
        problems, code = check_artifact(rest[0])
        if as_json:
            print(json.dumps({"path": rest[0], "ok": code == 0, "problems": problems}, indent=2))
            return code
        if code == 2:
            for p in problems:
                print(p)
            return 2
        return cli.report(LABEL, problems)

    if cmd == "criteria":
        if len(rest) != 1:
            print(USAGE)
            return 2
        model, problems = criteria(rest[0])
        if problems:
            return cli.report(LABEL, problems)
        _emit(model, as_json, lambda m: (
            print(f"{LABEL}: ux_required={m['ux_required']}"),
            [print(f"  success: {c}") for c in m["success_criteria"]],
            [print(f"  not read as a criterion: {line}") for line in m["not_read"]],
            m["success_criteria"] or m["not_read"] or not (Path(rest[0]) / "prd.md").is_file()
            or print("  no success criterion found under `## Success criteria` in prd.md"),
            [print(f"  accept [{a['item']}]: {a['accept']}") for a in m["accept_criteria"]],
        ))
        return 0

    if cmd == "assumptions":
        if len(rest) != 1:
            print(USAGE)
            return 2
        model, problems = assumptions(rest[0])
        if problems:
            return cli.report(LABEL, problems)
        _emit(model, as_json, lambda m: (
            [print(f"  {a['artifact']}: {item}") for a in m["assumptions"] for item in a["assumptions"]]
            or print(f"{LABEL}: no assumptions logged"),
            [print(f"  provisional {p['id']}: {p['title']} ({p['file']})") for p in m["provisional_adrs"]],
            [print(f"  note: {p}, so provisional ADRs may be missing here") for p in m.get("unread_adrs", [])],
        ))
        return 0

    if cmd == "compact-plan":
        if len(rest) != 1:
            print(USAGE)
            return 2
        model, problems = compact_plan(rest[0])
        if problems:
            return cli.report(LABEL, problems)
        _emit(model, as_json, lambda m: (
            print(f"{LABEL}: compact-plan {m['run_dir']}"),
            print(f"  keep: {', '.join(m['keep'])}"),
            print(f"  remove: {', '.join(m['remove'])}"),
            m["ignored"] and print(f"  left, git ignores it: {', '.join(m['ignored'])}"),
            [print(f"  inbound: {lnk['from']} -> {lnk['target']} ({lnk['file']})") for lnk in m["inbound_links"]],
        ))
        return 0

    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
