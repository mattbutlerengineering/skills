#!/usr/bin/env python3
"""lean-markers: harvest and validate `lean:` debt comments across source files.

Walks the source files git does not ignore (or the filesystem if not a git
repo), collects `lean:` comments opened by `#`, `//`, `/*`, `--` or `<!--`,
on a line of their own or after code, and flags markers missing a trigger
or upgrade condition. Stdlib only.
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
              ".mp4", ".webm", ".pdf", ".zip", ".lock", ".json", ".jsonl"}
_MARKER = re.compile(r"(#+|(?<![a-z]:)//+|/\*+|--+|<!--)\s*lean:\s*(.*)$",
                     re.IGNORECASE)
# A string closed on its line. An apostrophe inside a word is no quote; a
# triple quote, or a backtick before `;`, may close a string opened above.
_STRING = re.compile(r'''"{3}|"(?:\\.|[^"\\])*"|`(?![;,)])(?:\\.|[^`\\])*`'''
                     r"""|'{3}|(?<!\w)'(?:\\.|[^'\\]|(?<=\w)'(?=\w))*'(?!\w)""")
_BLOCK_END = {"/*": "*/", "<!--": "-->"}
_BLANK = " \t\x0c\ufeff"
_TRIGGER_WORDS = re.compile(
    r"\b(upgrade|when|once|if|until|replace|swap|limit|cap|ceiling|revisit"
    r"|trigger|exceeds|above|more than)\b|(?<![-=])>",
    re.IGNORECASE,
)


def _iter_files(root, git=None):
    git = git or cli.runner("git", errors="replace")
    try:
        out = git(["-C", str(root), "ls-files", "-z", "--cached", "--others",
                   "--exclude-standard"]).stdout
        rels = {p for p in out.split("\0") if p}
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


def markers_in(text):
    """[(line number, text, has_trigger)] for each `lean:` comment in TEXT.
    A block comment runs to its end. A line comment runs on through the
    comment lines below it, at the same column when it follows code."""
    lines = text.split("\n")
    found = []
    offset = 0
    for idx, line in enumerate(lines):
        start, offset = offset, offset + len(line) + 1
        if "lean:" not in line.lower():
            continue
        match = _MARKER.search(
            _STRING.sub(lambda string: "\0" * len(string[0]), line))
        if not match:
            continue
        opener, column, body = match[1], match.start(), match.start(2)
        end = _BLOCK_END.get(opener[:2] if opener[0] == "/" else opener)
        if end:
            close = text.find(end, start + body)
            parts = [part.strip().lstrip("*") for part in
                     text[start + body:close].split("\n")] \
                if close != -1 else [line[body:]]
        else:
            parts = [line[body:]]
            after_code = line[:column].strip(_BLANK)
            for more in lines[idx + 1:]:
                if after_code and more[:column].strip(_BLANK):
                    break
                more = more[column:] if after_code else more.lstrip(_BLANK)
                if _MARKER.match(more) or not more.startswith(opener) \
                        or not more[len(opener):].strip():
                    break
                parts.append(more[len(opener):])
        full = " ".join(filter(None, (part.strip() for part in parts)))
        found.append((idx + 1, full, bool(_TRIGGER_WORDS.search(full))))
    return found


def scan(root, git=None):
    """(markers, problems)."""
    root = Path(root).resolve()
    markers = []
    problems = []
    for rel, path in _iter_files(root, git=git):
        text, prob = cli.read_file(path, rel, str)
        if prob or text is None:
            continue
        for line, full, has_trigger in markers_in(text):
            markers.append({"file": rel, "line": line, "text": full,
                            "has_trigger": has_trigger})
            if not has_trigger:
                problems.append(f"{LABEL}: {rel}:{line}: missing trigger/upgrade condition")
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
