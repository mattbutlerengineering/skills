#!/usr/bin/env python3
"""lean-markers: harvest and validate `lean:` debt comments across source files.

Walks the source files git does not ignore (or the filesystem if not a git
repo), collects `lean:` comments opened by `#`, `//`, `/*`, `--` or `<!--`,
on a line of their own or after code, or on a line of their own inside a
block comment, and flags markers missing a trigger or upgrade condition. A
file or folder that cannot be opened is a problem. Stdlib only.
"""
import codecs
import itertools
import json
import os
import re
import stat
import sys
from pathlib import Path

import cli

LABEL = "lean-markers"
USAGE = f"{LABEL}: usage: python3 tools/lean_markers.py [root] [--json]"

# The folder `npx skills add` puts this plugin's tools in; npx_bundle builds it.
OWN_COPY = "idea-to-prod-runtime"
_SKIP_DIRS = {".git", "node_modules", "dist", "build", "vendor", "__pycache__", ".venv", ".next", OWN_COPY}
_SKIP_EXTS = {".md", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff", ".woff2",
              ".mp4", ".webm", ".pdf", ".zip", ".lock", ".json", ".jsonl"}
_MARKER = re.compile(r"(#+|(?<![a-z]:)//+|/\*+|--+|<!--)\s*lean:\s*(.*)$",
                     re.IGNORECASE)
# A string closed on its line. An apostrophe inside a word is no quote; a
# triple quote, or a backtick before `;`, may close a string opened above.
_STRING = re.compile(r'''"{3}|"(?:\\.|[^"\\])*"|`(?![;,)])(?:\\.|[^`\\])*`'''
                     r"""|'{3}|(?<!\w)'(?:\\.|[^'\\]|(?<=\w)'(?=\w))*'(?!\w)""")
# UTF-32 first: its mark can begin with the one of UTF-16.
_WIDE = (("utf-32", (codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)),
         ("utf-16", (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)))
_BLOCK_END = {"/*": "*/", "<!--": "-->"}
_BLANK = " \t\x0c\ufeff"
# A block comment that opens its line, and a marker on a later line of it.
_OPENS = re.compile(r"[ \t\x0c\ufeff{]*(/\*|<!--)")
_INSIDE = re.compile(r"[ \t]*(?:\*+[ \t]*)?lean:\s*(.*)$", re.IGNORECASE)
_TRIGGER_WORDS = re.compile(
    r"\b(upgrade|when|once|if|until|replace|swap|limit|cap|ceiling|revisit"
    r"|trigger|exceeds|above|more than|as soon as)\b|(?<![-=])>"
    r"|\b(?:after|past|beyond|over|below|under) ~?\d",
    re.IGNORECASE,
)


def _iter_files(root, problems, git=None):
    git = git or cli.runner("git", errors="replace")
    try:
        out = git(["-C", str(root), "ls-files", "-z", "--cached", "--others",
                   "--exclude-standard"]).stdout
        rels = {p for p in out.split("\0") if p}
    except cli.CLI_FAILURES:
        def locked(err):
            problems.append(_unread(Path(err.filename).relative_to(root).as_posix(), err))

        rels = []
        for dirpath, dirnames, filenames in os.walk(root, onerror=locked):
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
        yield rel, root / rel


def _unread(rel, err):
    return f"{LABEL}: cannot read {rel}: {err}"


def _text_of(path):
    """The text of a source file: UTF-8, UTF-16 or -32 with a byte order mark,
    else with U+FFFD for each byte that is not UTF-8, as a marker is still a
    marker beside it. "" for a binary file and for no file at all."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return ""
        data = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return ""
    wide = next((encoding for encoding, marks in _WIDE if data.startswith(marks)), None)
    try:
        text = data.decode(wide or "utf-8")
    except UnicodeDecodeError:
        if not wide and b"\0" in data:
            return ""
        text = data.decode(wide or "utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _inside_parts(lines, idx, body, left):
    """The words of the marker on line IDX of a block comment, from BODY to a
    blank line, a `@tag`, the next marker, or LEFT characters on, the end."""
    parts = [lines[idx][body:left]]
    while left > len(lines[idx]):
        left -= len(lines[idx]) + 1
        idx += 1
        words = lines[idx][:left].strip(_BLANK).lstrip("*").strip()
        if not words or words[0] == "@" or _INSIDE.match(lines[idx]):
            break
        parts.append(words)
    return parts


def markers_in(text):
    """[(line number, text, has_trigger)] for each `lean:` comment in TEXT.
    A block comment that opens with one runs to its end, or to the next marker
    in it. A marker further down runs to the end of its paragraph. A line
    comment runs on through the comment lines below it, at the same column
    when it follows code."""
    lines = text.split("\n")
    found = []
    offset = 0
    block_end = 0  # where the block comment around this line ends
    unclosed = set()
    for idx, line in enumerate(lines):
        start, offset = offset, offset + len(line) + 1
        opens = _OPENS.match(line) if start >= block_end else None
        if opens and opens[1] not in unclosed:
            block_end = text.find(_BLOCK_END[opens[1]], start + opens.end())
            if block_end == -1:
                unclosed.add(opens[1])
        if "lean:" not in line.lower():
            continue
        inside = _INSIDE.match(line) if start < block_end else None
        if inside:
            parts = _inside_parts(lines, idx, inside.start(1), block_end - start)
            full = " ".join(filter(None, (part.strip() for part in parts)))
            found.append((idx + 1, full, bool(_TRIGGER_WORDS.search(full))))
            continue
        match = _MARKER.search(
            _STRING.sub(lambda string: "\0" * len(string[0]), line))
        if not match:
            continue
        opener, column, body = match[1], match.start(), match.start(2)
        end = _BLOCK_END.get(opener[:2] if opener[0] == "/" else opener)
        if end:
            close = text.find(end, start + body)
            first, *more = text[start + body:close].split("\n") if close != -1 else [line[body:]]
            parts = [part.strip().lstrip("*") for part in
                     [first, *itertools.takewhile(lambda part: not _INSIDE.match(part), more)]]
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
    for rel, path in _iter_files(root, problems, git=git):
        try:
            text = _text_of(path)
        except OSError as err:
            problems.append(_unread(rel, err))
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
