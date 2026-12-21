#!/usr/bin/env python3
"""lean-markers: harvest and validate `lean:` debt comments across source files.

Walks tracked source files (or filesystem if not a git repo), collects
single-line and multi-line `# lean:`, `// lean:`, and `/* lean:` comments,
and flags markers missing a trigger or upgrade condition. Stdlib only.
"""
import json
import os
import re
import sys
from pathlib import Path

import cli

LABEL = "lean-markers"
USAGE = f"{LABEL}: usage: python3 tools/lean_markers.py [root] [--json]"

_SKIP_DIRS = {".git", "node_modules", "dist", "build", "vendor", "__pycache__", ".venv", ".next"}
_SKIP_EXTS = {".md", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff", ".woff2",
              ".mp4", ".webm", ".pdf", ".zip", ".lock", ".json", ".jsonl", ".html"}
_MARKER_START = re.compile(r"^\s*(?:#|//|/\*)\s*lean:\s*(.*)$", re.IGNORECASE)
_CONT_LINE = re.compile(r"^\s*(?:#|//|\*)\s*(.*?)(?:\*/)?\s*$")
_TRIGGER_WORDS = re.compile(
    r"\b(upgrade|when|if|until|replace|swap|limit|cap|ceiling|revisit|trigger|exceeds|above|more than)\b|>=|>",
    re.IGNORECASE,
)


def _iter_files(root, git=None):
    git = git or cli.runner("git")
    try:
        out = git(["-C", str(root), "ls-files", "-z"]).stdout
        rels = [p for p in out.split("\0") if p]
    except cli.CLI_FAILURES:
        rels = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
            for fname in sorted(filenames):
                rels.append((Path(dirpath) / fname).relative_to(root).as_posix())
    for rel in sorted(rels):
        if any(part in _SKIP_DIRS for part in Path(rel).parts):
            continue
        if Path(rel).suffix.lower() in _SKIP_EXTS:
            continue
        if rel.startswith("tests/fixtures/"):
            continue
        path = root / rel
        if path.is_file():
            yield rel, path


def scan(root, git=None):
    """(markers, problems)."""
    root = Path(root).resolve()
    markers = []
    problems = []
    for rel, path in _iter_files(root, git=git):
        text, prob = cli.read_file(path, rel, str)
        if prob or text is None:
            continue
        lines = text.splitlines()
        idx = 0
        while idx < len(lines):
            m = _MARKER_START.match(lines[idx])
            if not m:
                idx += 1
                continue
            start_line = idx + 1
            parts = [m.group(1).rstrip("*/ ").strip()]
            idx += 1
            while idx < len(lines):
                cm = _CONT_LINE.match(lines[idx])
                if not cm or not cm.group(1).strip():
                    break
                if _MARKER_START.match(lines[idx]):
                    break
                parts.append(cm.group(1).strip())
                if "*/" in lines[idx]:
                    idx += 1
                    break
                idx += 1
            full = " ".join(p for p in parts if p)
            has_trigger = bool(_TRIGGER_WORDS.search(full))
            markers.append({
                "file": rel,
                "line": start_line,
                "text": full,
                "has_trigger": has_trigger,
            })
            if not has_trigger:
                problems.append(f"{LABEL}: {rel}:{start_line}: missing trigger/upgrade condition")
    return markers, problems


def main(argv):
    """`python3 tools/lean_markers.py [root] [--json]` — harvest and validate `lean:` comments."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    args = list(argv)
    as_json = "--json" in args
    if as_json:
        args.remove("--json")
    if any(a.startswith("-") for a in args) or len(args) > 1:
        print(USAGE)
        return 2
    root = Path(args[0] if args else ".")
    if not root.is_dir():
        print(f"{LABEL}: {root} is not a directory")
        return 2
    markers, problems = scan(root)
    if as_json:
        print(json.dumps({"markers": markers, "problems": problems}, indent=2))
        return 1 if problems else 0
    by_file = {}
    for m in markers:
        by_file.setdefault(m["file"], []).append(m)
    for rel in sorted(by_file):
        print(f"{rel}:")
        for m in by_file[rel]:
            flag = "OK" if m["has_trigger"] else "NO-TRIGGER"
            print(f"  L{m['line']} [{flag}]: {m['text']}")
    return cli.report(LABEL, problems, prefix=f"{len(markers)} marker(s), ")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
