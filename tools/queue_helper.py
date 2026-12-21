#!/usr/bin/env python3
"""queue-helper: deterministic helpers for implement-queue profiles, verdicts, CI, and batches.

Covers profile validation (deriving canonical keys/hooks from SKILL.md),
reviewer-comment parsing, update-branch parent checks, CI outcome
classification, and non-overlapping batch planning. Stdlib only, portable.
"""
import json
import re
import sys
from pathlib import Path

import cli
import protocol

LABEL = "queue-helper"
USAGE = """queue-helper: usage:
  python3 tools/queue_helper.py check-profile [path] [--skill-root DIR] [--json]
  python3 tools/queue_helper.py parse-verdict [file|-] [--json]
  python3 tools/queue_helper.py check-update-branch <old-head> <new-head> <origin-main> [root]
  python3 tools/queue_helper.py classify-ci [file|-] [--json]
  python3 tools/queue_helper.py batch-plan [file|-] [--priorities p1,p2] [--max N] [--json]"""

_TABLE_ROW = re.compile(r"^\|\s*`([a-z][a-z0-9_-]*)`\s*\|", re.MULTILINE)
_HOOK_HEADING = re.compile(r"^##\s+([a-z][a-z0-9_-]*)\s*$", re.MULTILINE)
_HEAD_SHA = re.compile(r"^Head:\s*([0-9a-f]{7,40})\b", re.MULTILINE | re.IGNORECASE)
_REV_VERDICT = re.compile(
    r"^reviewer-verdict:\s*(pass|flag|error)(?:\s*\(score\s+([0-9.]+)/10\))?",
    re.MULTILINE | re.IGNORECASE,
)
_SPEC_VERDICT = re.compile(r"^specialist-verdict:\s*(pass|block)\b", re.MULTILINE | re.IGNORECASE)
_DEPENDS_ON = re.compile(r"\bDepends on:\s*(#[0-9]+(?:\s*,\s*#[0-9]+)*)", re.IGNORECASE)
_FILE_PATH_RE = re.compile(r"`([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)`")

_ENV_PATTERNS = re.compile(
    r"\b(?:timed? ?out|rate[- ]limit|HTTP 429|HTTP 5\d\d|502|503|504|"
    r"network|ECONNRESET|ETIMEDOUT|TLS|DNS|registry unavailable|"
    r"runner lost|permission denied|resource not accessible|missing token|"
    r"could not resolve host|service unavailable)\b",
    re.IGNORECASE,
)
_PATCH_PATTERNS = re.compile(
    r"\b(?:AssertionError|FAILED|FAIL:|TypeError|SyntaxError|NameError|"
    r"ImportError|ModuleNotFoundError|lint:\s*[1-9]|drift:\s*[1-9]|"
    r"compile error|type error|expected .+ got|exit code 1)\b",
    re.IGNORECASE,
)


def _canonical_profile_schema(skill_root):
    skill_md = Path(skill_root) / "skills" / "implement-queue" / "SKILL.md"
    text, prob = cli.read_file(skill_md, str(skill_md), str)
    if prob or not text:
        return None, None, [f"{LABEL}: cannot read {skill_md}"]
    keys_sec = text.split("Frontmatter keys (all optional):", 1)[1].split("Hooks (each", 1)[0]
    hooks_sec = text.split("Hooks (each", 1)[1].split("**Cloud sessions.**", 1)[0]
    return _TABLE_ROW.findall(keys_sec), _TABLE_ROW.findall(hooks_sec), []


def check_profile(profile_path, skill_root=None):
    skill_root = Path(skill_root) if skill_root else Path(__file__).resolve().parent.parent
    req_keys, req_hooks, probs = _canonical_profile_schema(skill_root)
    if probs:
        return None, probs
    path = Path(profile_path)
    text, prob = cli.read_file(path, str(path), str)
    if prob or text is None:
        return None, [f"{LABEL}: missing or unreadable profile {path}"]
    fm = protocol.parse_frontmatter(text) or {}
    found_keys = sorted(fm.keys())
    found_hooks = _HOOK_HEADING.findall(text)
    key_set, req_key_set = set(found_keys), set(req_keys)
    hook_set, req_hook_set = set(found_hooks), set(req_hooks)
    problems = []
    for k in sorted(key_set - req_key_set):
        problems.append(f"{LABEL}: unknown frontmatter key {k!r} (ignored)")
    for h in sorted(hook_set - req_hook_set):
        problems.append(f"{LABEL}: unknown hook section '## {h}' (ignored)")
    missing_hooks = [h for h in req_hooks if h not in hook_set]
    for h in missing_hooks:
        problems.append(f"{LABEL}: missing hook section '## {h}'")
    return {
        "path": str(path),
        "keys": found_keys,
        "hooks": found_hooks,
        "missing_hooks": missing_hooks,
        "unknown_keys": sorted(key_set - req_key_set),
        "unknown_hooks": sorted(hook_set - req_hook_set),
    }, problems


def parse_verdict(text):
    head_m = _HEAD_SHA.search(text)
    rev_m = _REV_VERDICT.search(text)
    spec_hits = [m.group(1).lower() for m in _SPEC_VERDICT.finditer(text)]
    issues = []
    in_issues = False
    for line in text.splitlines():
        if re.match(r"^#{1,4}\s+Issues\b", line, re.I):
            in_issues = True
            continue
        if in_issues and line.startswith("#"):
            break
        if in_issues and line.lstrip().startswith(("- ", "* ")):
            issues.append(line.lstrip()[2:].strip())
    return {
        "head": head_m.group(1) if head_m else None,
        "reviewer_verdict": rev_m.group(1).lower() if rev_m else None,
        "score": float(rev_m.group(2)) if (rev_m and rev_m.group(2)) else None,
        "specialist_verdicts": spec_hits,
        "blocked": "block" in spec_hits,
        "issues": issues,
    }


def check_update_branch(old_head, new_head, origin_main, root=".", git=None):
    git = git or cli.runner("git")
    try:
        out = git(["-C", str(root), "rev-list", "--parents", "-n", "1", new_head]).stdout.strip()
    except cli.CLI_FAILURES as err:
        return [f"{LABEL}: git rev-list failed: {cli.detail(err)}"], 2
    parts = out.split()
    if len(parts) != 3:
        return [f"{LABEL}: {new_head} has {max(len(parts) - 1, 0)} parent(s), expected 2 ([old-head, origin-main-commit])"], 1
    _, p1, p2 = parts
    try:
        old_full = git(["-C", str(root), "rev-parse", old_head]).stdout.strip()
    except cli.CLI_FAILURES as err:
        return [f"{LABEL}: git rev-parse {old_head} failed: {cli.detail(err)}"], 2
    if p1 != old_full:
        return [f"{LABEL}: first parent {p1} does not match old-head {old_full}"], 1
    try:
        git(["-C", str(root), "merge-base", "--is-ancestor", p2, origin_main])
    except cli.CLI_FAILURES:
        return [f"{LABEL}: second parent {p2} is not an ancestor of {origin_main}"], 1
    return [], 0


def classify_ci(text):
    env_hit = bool(_ENV_PATTERNS.search(text))
    patch_hit = bool(_PATCH_PATTERNS.search(text))
    if env_hit and not patch_hit:
        return {"classification": "environment", "reason": "matched transient/environment failure signals only"}
    if patch_hit and not env_hit:
        return {"classification": "patch", "reason": "matched test/lint/compile failure signals only"}
    if env_hit and patch_hit:
        return {"classification": "ambiguous", "reason": "matched both environment and patch signals (fail closed)"}
    return {"classification": "ambiguous", "reason": "no decisive failure signal matched (fail closed)"}


def batch_plan(issues, priorities=(), max_items=3):
    open_nums = {i.get("number") for i in issues if isinstance(i.get("number"), int)}
    prio_map = {p.strip().lower(): idx for idx, p in enumerate(priorities) if p.strip()}

    def prio_key(issue):
        labels = [
            (lb.get("name") if isinstance(lb, dict) else str(lb)).lower()
            for lb in issue.get("labels", [])
        ]
        rank = min((prio_map.get(lb, len(prio_map)) for lb in labels), default=len(prio_map))
        return (rank, issue.get("number", 0))

    ordered = sorted(issues, key=prio_key)
    selected = []
    skipped = []
    claimed_files = set()
    for issue in ordered:
        num = issue.get("number")
        body = str(issue.get("body") or "")
        deps = [int(d.strip("#")) for m in _DEPENDS_ON.finditer(body)
                for d in re.split(r"\s*,\s*", m.group(1))]
        open_deps = [d for d in deps if d in open_nums]
        if open_deps:
            skipped.append({"number": num, "reason": f"blocked by open dep(s): {open_deps}"})
            continue
        files = set(_FILE_PATH_RE.findall(body))
        if files & claimed_files:
            skipped.append({"number": num, "reason": f"file overlap: {sorted(files & claimed_files)}"})
            continue
        if len(selected) >= max_items:
            skipped.append({"number": num, "reason": f"batch full (max {max_items})"})
            continue
        selected.append({"number": num, "title": issue.get("title", ""), "files": sorted(files)})
        claimed_files.update(files)
    return {"selected": selected, "skipped": skipped}


def _read_input(arg):
    if not arg or arg == "-":
        return sys.stdin.read(), None
    return cli.read_file(arg, arg, str)


def main(argv):
    """`python3 tools/queue_helper.py <subcommand> ...` — deterministic implement-queue helpers."""
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0 if argv else 2
    cmd, rest = argv[0], list(argv[1:])
    as_json = "--json" in rest
    if as_json:
        rest.remove("--json")

    if cmd == "check-profile":
        skill_root = None
        if "--skill-root" in rest:
            i = rest.index("--skill-root")
            if i + 1 >= len(rest):
                print(USAGE)
                return 2
            skill_root = rest[i + 1]
            del rest[i:i + 2]
        if len(rest) > 1:
            print(USAGE)
            return 2
        profile_path = rest[0] if rest else ".claude/implement-queue.md"
        model, problems = check_profile(profile_path, skill_root=skill_root)
        if as_json and model is not None:
            model["problems"] = problems
            print(json.dumps(model, indent=2))
            return 1 if problems else 0
        return cli.report(LABEL, problems)

    if cmd == "parse-verdict":
        if len(rest) > 1:
            print(USAGE)
            return 2
        text, prob = _read_input(rest[0] if rest else "-")
        if prob or text is None:
            print(f"{LABEL}: {prob or 'no input'}")
            return 2
        result = parse_verdict(text)
        print(json.dumps(result, indent=2))
        return 0

    if cmd == "check-update-branch":
        if len(rest) not in (3, 4):
            print(USAGE)
            return 2
        old_h, new_h, origin_m = rest[0], rest[1], rest[2]
        root = rest[3] if len(rest) == 4 else "."
        problems, code = check_update_branch(old_h, new_h, origin_m, root=root)
        if code == 2:
            for p in problems:
                print(p)
            return 2
        return cli.report(LABEL, problems)

    if cmd == "classify-ci":
        if len(rest) > 1:
            print(USAGE)
            return 2
        text, prob = _read_input(rest[0] if rest else "-")
        if prob or text is None:
            print(f"{LABEL}: {prob or 'no input'}")
            return 2
        result = classify_ci(text)
        if as_json:
            print(json.dumps(result, indent=2))
        else:
            print(f"{LABEL}: {result['classification']} — {result['reason']}")
        return 0

    if cmd == "batch-plan":
        priorities = ()
        max_items = 3
        if "--priorities" in rest:
            i = rest.index("--priorities")
            if i + 1 >= len(rest):
                print(USAGE)
                return 2
            priorities = tuple(rest[i + 1].split(","))
            del rest[i:i + 2]
        if "--max" in rest:
            i = rest.index("--max")
            if i + 1 >= len(rest) or not rest[i + 1].isdigit():
                print(USAGE)
                return 2
            max_items = int(rest[i + 1])
            del rest[i:i + 2]
        if len(rest) > 1:
            print(USAGE)
            return 2
        text, prob = _read_input(rest[0] if rest else "-")
        if prob or text is None:
            print(f"{LABEL}: {prob or 'no input'}")
            return 2
        try:
            issues = json.loads(text)
        except ValueError as err:
            print(f"{LABEL}: invalid JSON input: {err}")
            return 2
        if not isinstance(issues, list):
            print(f"{LABEL}: expected a JSON list of issues")
            return 2
        print(json.dumps(batch_plan(issues, priorities=priorities, max_items=max_items), indent=2))
        return 0

    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
