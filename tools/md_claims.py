#!/usr/bin/env python3
"""md-claims: the claims a human-facing doc makes that a lookup can settle.

The audit skill's markdown-claims mode ships this as its deterministic
half (ADR-0062, issue #685); the judgement half — does the behaviour the
prose describes still hold — is the skill's headless pass, which runs
after this one and never re-reports what it found.

Three claim kinds, each checked against the tree and never executed:

  link     a markdown link outside code: the target exists, relative to
           the linking doc (for a leading /, to the root or a folder
           above the doc), or is a label of the Sphinx docs here
  path     an inline-code path (`src/app.py`, `docs/`, `tool.py:12`): it
           exists at the root, beside the doc, or as the tail of a real
           path; a bare filename may exist anywhere in the tree
  command  a line in a sh/bash/shell/zsh/console fence: the script it runs
           exists, every --flag it passes appears in that script's
           source, a make target is defined, an npm/pnpm/yarn `run`
           script is in package.json. Other programs are not judged,
           nor is what the file read cannot settle: the flags of a script
           that names none or hands its arguments on, a script run in
           another workspace, a target an unreadable include may define.
           A `cd` holds for the rest of its block.

A line carrying `<!-- md-claims: ignore -->`, and the line after it, are
skipped; on the line before a fence it skips the whole block.

  python3 tools/md_claims.py check [root] [path ...]    problem strings
  python3 tools/md_claims.py extract [root] [path ...]  every claim, as JSON

Root defaults to the working directory. Paths (docs or directories,
relative to root) replace the default set: README and the other root
*.md except the agent-instruction files, plus docs/**/*.md, minus
records, which say what was true when they were written: date-prefixed
snapshots, changelogs, ADRs, the backlog and pipeline runs. The last line
counts all but the snapshots. A record named as a path, or under one, is read.
"""
import functools
import itertools
import json
import os
import re
import shlex
import sys
from pathlib import Path
from urllib.parse import unquote

import cli
from knowledge_plane import adr_file_number, fenced, local_link_targets, repo_path, resolve_link
from protocol import MAINTENANCE_STAGE_ARTIFACTS, RUN_ARTIFACTS, STAGE_ARTIFACTS, read_frontmatter

LABEL = "md-claims"
USAGE = "usage: python3 tools/md_claims.py check|extract [root] [path ...]"
IGNORE = "<!-- md-claims: ignore -->"
# one-owner: kb.TARGETS (ADR-0061) — independent standalone shipped tool with no shared seam
AGENT_FILES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md")
STAGES = {stage for stage, _ in STAGE_ARTIFACTS + MAINTENANCE_STAGE_ARTIFACTS}
SNAPSHOT = re.compile(r"^\d{4}-\d{2}-\d{2}-")
CHANGELOG = re.compile(r"(?:changelogs?|changes|history|news|release[-_]?notes)(?:\.md)?", re.IGNORECASE)
# `(label)=` in MyST markdown and `.. _label:` in reStructuredText.
SPHINX_LABEL = re.compile(r"^[ \t]*(?:\(([^()\n]+)\)=|\.\. _`?([^:`\n]+)`?:)[ \t]*$", re.M)
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}
SHELL_LANGS = {"sh", "bash", "shell", "zsh"}
PROMPT_LANGS = {"console", "shell-session"}
INTERPRETERS = {"python", "python3", "node", "bash", "sh", "zsh", "ruby",
                "perl"}
NO_SCRIPT = {"-m", "-c", "-e"}
# Interpreter options whose next word is a value, never the script.
INTERPRETER_VALUES = {"-r", "--require", "-W", "-X"}
# make options whose next word is a value, never a target (-C and -f are
# read, not skipped).
MAKE_VALUES = {"-I", "-o", "-W", "-l"}
FD_PREFIX = re.compile(r"(?<!\S)\d+(?=[<>])")
PACKAGE_RUNNERS = {"npm", "pnpm", "yarn"}
# What `tasks` reads: a name that is no file, number, list or placeholder; the make
# options that take no word; and what ends the reader's folder as it was.
TASK_NAME = re.compile(r"(?!\d+$|[A-Z]$|.*[A-Z]{2})\w(?:[\w@+:-]*\w)?")
MAKE_SWITCH = re.compile(r"-[BeikLnqrRsStwd]*(?:j\d*)?")
MOVES = re.compile(r"\b(?:cd|pushd|popd|cmake|meson|configure|autoreconf|autogen\.sh|qmake|extconf\.rb|phpize)\b",
                   re.IGNORECASE)
MAKEFILES = ("GNUmakefile", "makefile", "Makefile")
OPEN, CLOSE = ["("], [")"]
SEPARATORS = {"&&", "||", ";", "|", "&"}
REDIRECTS = {">", ">>", "<", "<<", "<<<", ">&", "<&", "&>"}
INLINE_CODE = re.compile(r"(`+)([^`\n]+?)\1")
PLACEHOLDER = re.compile(r"[<>{}$*?\[\]~|\s]|\.\.\.")
TEMPLATE = re.compile(r"<[A-Za-z][^<>]*>")
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*['\"]?(\w+)['\"]?")
REFERENCE = re.compile(r"^ {0,3}\[(?!\^)[^\]]+\]:\s*(<[^>]+>|\S+)(.*)$")
LINK_TITLE = re.compile(r"\s*(?:\"[^\"]*\"|'[^']*'|\([^)]*\))?\s*$")
SAMPLE_PATH = re.compile(r"(?:^|/)path/to/")
LONG_FLAG = re.compile(r"(?<![\w-])--[A-Za-z]")
# The script's own arguments, in shell; the words that may come before the
# program given them; and the ones that only print, test or read them.
ARGUMENTS = re.compile(r"\$\{?[@*]")
COMMAND_PREFIX = re.compile(r"^(?:if|while|until|then|else|do|!|exec|command"
                            r"|time|env|\w+=\S*)$")
SHELL_FUNCTION = re.compile(
    r"^[ \t]*(?:function[ \t]+([\w-]+)[ \t]*(?:\(\))?|([\w-]+)[ \t]*\(\))"
    r"\s*\{(?:[ \t]*(?:#[^\n]*)?\n(.*?)^[ \t]*\}|([^\n]*)\})", re.M | re.S)
READS_ARGUMENTS = {"echo", "printf", "logger", "for", "set", "getopt", "getopts",
                   "case", "[", "[[", "test"}
SUBSTITUTION = re.compile(r"\$\(\([^()]*\)\)|\$\([^()]*\)|`[^`]*`")
# Options under which the script is another package's, or optional.
ELSEWHERE = re.compile(
    r"^(?:-w|-ws|-r|-F|-C|--(?:workspaces?|recursive|filter|dir|prefix|cwd"
    r"|if-present)(?:=.*)?)$")
MAKE_VARIABLE = re.compile(r"\$(?:\([^()]*\)|\{[^{}]*\}|[^({])")
MAKE_CALL = re.compile(r"^ *\$[({](?:foreach|call|if|shell)\b"
                       r"|^(?!\t).*\$[({]eval\b")
# What make's own rules build a target from, and `x.o` from `x`'s.
BUILT_BY_MAKE = (".c", ".cc", ".cpp", ".C", ".f", ".F", ".p", ".sh", ".o", ".s", ".S")
MAKE_INCLUDE = re.compile(r"^\s*[-s]?include\s+([^#]+)")
MAKE_RULE = re.compile(r"^ *([^\s:=#][^:=#]*?)\s*::?(?!=)")


def doc_set(root, paths=None):
    """(docs as root-relative posix strings, problems) — the default set
    when paths is empty, else every named doc and every *.md under each
    named directory."""
    root = Path(root)
    if paths:
        docs, problems = [], []
        for rel in paths:
            target = root / rel
            if target.is_dir():
                docs += _walk_md(root, target)
            elif target.is_file():
                docs.append(Path(rel).as_posix())
            else:
                problems.append(f"{LABEL}: {rel} does not exist")
        return docs, problems
    docs = [p.name for p in sorted(root.glob("*.md"))
            if p.name not in AGENT_FILES and not p.name.startswith("._")]
    docs = [name for name in docs if not SNAPSHOT.match(name) and not CHANGELOG.fullmatch(name)]
    records = set(_records(root))
    return docs + [doc for doc in _walk_md(root, root / "docs") if doc not in records], []


def _records(root):
    """The changelogs, and the docs under docs/ that record a decision, an
    idea or a pipeline run. A run is a folder, or docs/ itself, with an artifact whose
    frontmatter names one of its stages; all of a run's folder is record, and
    of docs/ only the artifacts."""
    root, runs = Path(root), {}

    def artifact(path):
        if path.name not in RUN_ARTIFACTS:
            return False
        try:
            stage = path.is_file() and (read_frontmatter(path) or {}).get("stage")
            return isinstance(stage, str) and stage in STAGES
        except (OSError, UnicodeDecodeError):
            return False

    def is_record(doc):
        _, *folders, name = Path(doc).parts
        if any(map(CHANGELOG.fullmatch, (*folders, name))):
            return True
        if not folders:
            return name == "backlog.md" or artifact(root / doc)
        if folders == ["adr"]:
            return adr_file_number(name) is not None
        if folders[0] not in ("features", "fixes") or len(folders) < 2:
            return False
        run = root / "docs" / folders[0] / folders[1]
        if run not in runs:
            runs[run] = any(artifact(run / name) for name in RUN_ARTIFACTS)
        return runs[run]

    return [p.name for p in root.glob("*.md") if CHANGELOG.fullmatch(p.name)] + [
        doc for doc in _walk_md(root, root / "docs") if is_record(doc)]


def _walk_md(root, top):
    found = []
    for path in sorted(top.rglob("*.md")):
        if SKIP_DIRS & set(path.relative_to(root).parts):
            continue
        if not SNAPSHOT.match(path.name) and not path.name.startswith("._"):  # macOS metadata
            found.append(path.relative_to(root).as_posix())
    return found


def claims_in(text, unlabelled=""):
    """[(line, kind, text, block)] for one doc's text. A command's claim
    text is the command as one line; the checker re-splits its tokens.
    BLOCK is the line its fence opens on, None in prose. UNLABELLED is the
    language a fence that names none is read as."""
    lines = text.splitlines()
    ignored = {n for n, line in enumerate(lines, 1) if IGNORE in line}
    ignored |= {n + 1 for n in ignored}
    found, inside, block = [], None, []
    for number, line, fence in fenced(lines):
        if fence is not inside:
            found += _fence_claims(inside, ignored, block, unlabelled)
            inside, block = fence, []
        if line is None:  # an unclosed fence's block is never read
            return found
        if fence is not None:
            block.append((number, line))
        elif number not in ignored:
            found += _prose_claims(number, line)
    return found + _fence_claims(inside, ignored, block, unlabelled)


def _fence_claims(fence, ignored, block, unlabelled):
    """The claims in one closed fenced block (none outside a fence)."""
    if fence is None:
        return []
    lang = fence.info.lower().split()[0] if fence.info else unlabelled
    return [(*claim, fence.lineno) for claim in
            _block_claims(lang, fence.lineno in ignored, block)]


def _prose_claims(number, line):
    found = [(number, "path", path, None) for path in
             (_is_path(span) for _, span in INLINE_CODE.findall(line))
             if path]
    bare = INLINE_CODE.sub(lambda m: " " * len(m.group(0)), line)
    reference = REFERENCE.match(bare)
    if reference and _is_definition(*reference.groups()):
        bare = f"[]({reference.group(1)})"
    links = [(number, "link", target, None)
             for target in local_link_targets(bare)]
    return links + found


def _is_definition(target, rest):
    """True when a line `[label]: TARGET REST` defines a link to a file,
    rather than labelling prose or naming a site."""
    named = unquote(re.split("[#?]", target.strip("<>"))[0])
    return bool(LINK_TITLE.match(rest)) and not re.match(
        r"//|www\.|.*[*]", named) and (
        named.startswith(("./", "../"))
        or repo_path(re.sub(r"[^\w.@+/-]", "_", named).lstrip("/"))
        is not None)


def _is_path(span):
    """The repo path an inline-code span names, or None
    (knowledge_plane.repo_path). A bare top-level prefix (`routine/`) is
    not a path here: prose names directories below the top level."""
    return None if SAMPLE_PATH.search(span) else \
        repo_path(span, top_level_dirs=False)


def _block_claims(lang, skipped, block):
    """Commands in one fenced block: `$ ` prompts stripped (and required,
    in a console block or once any line has one), backslash continuations and open quotes joined
    onto the line that started them, comments and heredoc bodies
    skipped."""
    if skipped or lang not in SHELL_LANGS | PROMPT_LANGS:
        return []
    prompted = lang in PROMPT_LANGS or any(
        raw.strip().startswith("$ ") for _, raw in block)
    found, pending, heredoc = [], None, None
    for number, raw in block:
        line = raw.strip()
        if heredoc:
            heredoc = None if line == heredoc else heredoc
            continue
        if pending:
            number, head, joint = pending
            line, pending = f"{head}{joint}{line}", None
        elif prompted:
            if not line.startswith("$ "):
                continue
            line = line[2:].strip()
        if line.endswith("\\"):
            pending = (number, line[:-1].strip(), " ")
            continue
        if not line or line.startswith("#"):
            continue
        if _open_quote(line):
            pending = (number, line, "\n")
            continue
        marker = HEREDOC.search(line)
        heredoc = marker.group(1) if marker else None
        found.append((number, "command", line))
    return found


def _open_quote(line):
    try:
        shlex.split(line, comments=True)
    except ValueError:
        return True
    return False


def extract(root, paths=None):
    """Every claim in the doc set, as {file, line, kind, text} records."""
    root = Path(root)
    docs, _ = doc_set(root, paths)
    return [{"file": doc, "line": line, "kind": kind, "text": text}
            for doc in docs
            for line, kind, text, _ in claims_in(_read(root, doc)[0] or "")]


def _read(root, doc):
    text, problem = cli.read_file(root / doc, doc, str)
    return text, problem and f"{LABEL}: {problem}"


def check(root, paths=None):
    """Every claim in the doc set that the tree contradicts, as problem
    strings."""
    root = Path(root)
    docs, problems = doc_set(root, paths)
    index = _tree_index(root)
    labels = functools.cache(lambda: _sphinx_labels(root, index[0]))
    for doc in docs:
        text, unreadable = _read(root, doc)
        if unreadable:
            problems.append(unreadable)
            continue
        block, cwd = None, root
        for line, kind, claim, fence in claims_in(text or ""):
            if kind == "command":
                if fence != block:
                    block, cwd = fence, root
                if cwd is None:  # moved somewhere the doc does not say
                    continue
                found, after = _verify_command(root, cwd, doc, claim)
                # Prose may run each line from the root all the same.
                if found and cwd != root:
                    found = _verify_command(root, root, doc, claim)[0]
                cwd = _settle(root, after)
            else:
                found = _verify(root, index, doc, kind, claim, labels)
            problems += [f"{LABEL}: {doc}:{line}: {each}" for each in found]
    return problems


def _tree_index(root):
    """(every root-relative path, every basename) in the tree — files and
    directories, minus SKIP_DIRS."""
    rels, names = set(), set()
    for top, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        base = Path(top).relative_to(root)
        for name in dirs + files:
            rels.add((base / name).as_posix())
            names.add(name)
    return rels, names


def _sphinx_labels(root, rels):
    """The labels, in lower case, that a Sphinx doc here may link to by name."""
    return {" ".join((myst or rst).lower().split())
            for rel in rels if rel.endswith((".md", ".rst"))
            for myst, rst in SPHINX_LABEL.findall(_read(root, rel)[0] or "")}


def _verify(root, index, doc, kind, text, labels):
    doc_dir = (root / doc).parent
    if kind == "link":
        # Docs that are a site of their own read a leading `/` from their folder.
        inside = text.startswith("/") and not Path(doc).is_absolute() and ".." not in Path(doc).parts
        bases = [root / folder for folder in Path(doc).parents] if inside else [root]
        resolved = [resolve_link(base, root / doc, text) for base in bases]
        if None in resolved or any(map(os.path.exists, resolved)):
            return []
        target = text.split("#", 1)[0]
        return [] if unquote(target).lower() in labels() else [f"link target {target!r} does not exist"]
    return [] if _path_exists(root, index, doc_dir, text) else [
        f"path {text!r} does not exist"]


def _settle(root, after):
    """Where a block's next line runs, given the directory a line left:
    None when that is unknown or outside ROOT."""
    if after is None:
        return None
    rel = os.path.relpath(after, root)
    return None if rel.split(os.sep)[0] == ".." else root / rel


def _path_exists(root, index, doc_dir, span):
    span = span.rstrip("/")
    rels, names = index
    if os.path.exists(root / span) or os.path.exists(doc_dir / span):
        return True
    if "/" not in span:
        return span in names
    tail = re.sub(r"^(\.\.?/)+", "", span)
    return any(rel == tail or rel.endswith("/" + tail) for rel in rels)


def _tokens(line):
    """The words of a command line, [] when it is a template or no shell."""
    if TEMPLATE.search(line):
        return []
    line = FD_PREFIX.sub("", line)
    while SUBSTITUTION.search(line):  # innermost first
        line = SUBSTITUTION.sub("$_", line)
    try:
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError:
        return []


def tasks(lines):
    """[(index in LINES, program, name)]: each make target and package script
    that LINES, run in turn, name for sure and run in the reader's own
    folder. A line that changes folder or runs a program that writes a
    Makefile is left out with all that follow, and so is a call that names
    another folder or file, or has an option that may take the next word."""
    found = []
    for at, line in enumerate(lines):
        if MOVES.search(line):
            return found
        for segment in _segments(_tokens(line)):
            if segment in (OPEN, CLOSE):
                continue
            program, args = segment[0], segment[1:]
            names = []
            if program == "make" and all(not arg.startswith("-") or MAKE_SWITCH.fullmatch(arg) for arg in args):
                names = args
            elif program in PACKAGE_RUNNERS and args[:1] in (["run"], ["run-script"]):
                args = [arg for arg in _own(args[1:]) if arg not in ("-s", "--silent")]
                if not any(ELSEWHERE.match(arg) or arg.startswith("-w") for arg in args):
                    names = args[:1]
            found += [(at, program, name) for name in names if TASK_NAME.fullmatch(name)]
    return found


def _verify_command(root, cwd, doc, line):
    """(problems, the directory LINE ends in or None), run from CWD."""
    doc_dir = (root / doc).parent
    problems, outer = [], []
    for segment in _segments(_tokens(line)):
        if segment is OPEN:
            outer.append(cwd)
        elif segment is CLOSE:
            cwd = outer.pop()
        elif cwd is None:
            continue
        elif segment[0] == "cd":
            after = _cd(cwd, segment)
            # A directory not in the tree is taken for the clone of this
            # repo, so entering it moves nothing.
            if after is None or os.path.isdir(after):
                cwd = after
            elif _settle(root, after) is None:
                cwd = None
        else:
            problems += _verify_segment(root, cwd, doc_dir, segment)
    return problems, cwd


def _segments(tokens):
    """Each command's words; OPEN and CLOSE around a subshell's."""
    # The lexer runs punctuation together: `);` is two tokens here.
    tokens = [part for token in tokens for part in (
        re.findall(r"[()]|[^()]+", token)
        if re.fullmatch(r"[();&|]+", token) else [token])]
    segment, skip, depth = [], False, 0
    for token in tokens:
        if skip:
            skip = False
        elif token == "(" and not segment or token == ")" and depth:
            depth += 1 if token == "(" else -1
            if segment:
                yield segment
            segment = []
            yield OPEN if token == "(" else CLOSE
        elif token in SEPARATORS:
            if segment:
                yield segment
            segment = []
        elif token in REDIRECTS or token.endswith((">", "<")):
            skip = True
        elif segment or not re.match(r"^\w+=", token):
            segment.append(token)
    if segment:
        yield segment


def _cd(cwd, segment):
    if (len(segment) != 2 or PLACEHOLDER.search(segment[1])
            or segment[1].startswith("/")):
        return None
    return cwd / segment[1]


def _verify_segment(root, cwd, doc_dir, segment):
    program, args = segment[0], segment[1:]
    if PLACEHOLDER.search(program):
        return []
    if program == "make":
        return _verify_make(root, cwd, args)
    if program in PACKAGE_RUNNERS:
        return _verify_package(root, cwd, program, args)
    if program in INTERPRETERS:
        skip = False
        for at, arg in enumerate(args):
            if skip:
                skip = False
            elif arg in NO_SCRIPT:
                return []
            elif arg in INTERPRETER_VALUES:
                skip = True
            elif not arg.startswith("-"):
                return _verify_script(root, cwd, doc_dir, arg, args[at + 1:])
        return []
    if "/" in program:
        return _verify_script(root, cwd, doc_dir, program, args)
    return []


def _verify_script(root, cwd, doc_dir, script, args):
    if (PLACEHOLDER.search(script) or script.startswith("/")
            or SAMPLE_PATH.search(script)):
        return []
    found = next((base / script for base in (cwd, doc_dir)
                  if os.path.isfile(base / script)), None)
    if found is None:
        return [f"command runs {script.removeprefix('./')!r}, which does"
                " not exist"]
    source, _ = cli.read_file(found, script, str)
    if source is None or not LONG_FLAG.search(source) \
            or _passes_on(source):
        return []
    shown = found.relative_to(root).as_posix()
    return [f"flag {flag!r} does not appear in {shown}"
            for flag in _long_flags(args)
            if not _takes(source, flag)]


def _passes_on(source):
    """True when the script hands arguments it did not read to another
    program, whose flags its source need not name."""
    if "parse_known_args" in source:
        return True
    if not ARGUMENTS.search(source):
        return False
    bodies = {match[1] or match[2]: match[3] or match[4] or ""
              for match in SHELL_FUNCTION.finditer(source)}
    return _shell_passes_on(SHELL_FUNCTION.sub("", source), bodies)


def _before_arguments(script):
    """What comes before each `$@` or `$*` on its line, comments left out
    and the text of strings with it: a `;` in one separates nothing."""
    for line in script.replace("\\\n", " ").splitlines():
        for given in itertools.islice(ARGUMENTS.finditer(line), 20):
            before = re.sub(r'"[^"]*(?:"|$)', '"', line[:given.start()])
            if not re.search(r"(?:^|\s)#", before):
                yield before


def _shell_passes_on(script, bodies):
    """True when SCRIPT gives its arguments to a program, keeps them for
    later, or gives them to one of BODIES ({function: its text}) that
    does. A function's `$@` is its own, so it counts only when called."""
    for before in _before_arguments(script):
        words = re.split(r"[;|&]+|(?<!\$)\{", before)[-1].split()
        program = next((word for word in words
                        if not COMMAND_PREFIX.match(word)), "").strip("\"'")
        if program in bodies:
            # Read once: a second call, or one to itself, adds nothing.
            body, bodies[program] = bodies[program], ""
            if _shell_passes_on(body, bodies):
                return True
        elif program not in READS_ARGUMENTS:
            return True
    return False


def _takes(source, flag):
    """True when SOURCE names FLAG, or its parser would supply it."""
    if flag == "--help" or flag == "--version" and "version" in source:
        return True
    return any(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", source)
               for name in {flag, re.sub("^--no-", "--", flag)})


def _own(args):
    """ARGS up to a bare `--`; what follows is for another program."""
    return args[:args.index("--")] if "--" in args else args


def _long_flags(args):
    return [arg.split("=", 1)[0] for arg in _own(args)
            if arg.startswith("--") and not PLACEHOLDER.search(arg.split("=", 1)[0])]


def _verify_make(root, cwd, args):
    targets, at, named = [], 0, None
    args = [part for arg in args for part in _make_option(arg)]
    while at < len(args):
        arg = args[at]
        if arg == "-C" and at + 1 < len(args):
            if re.search(r"[$<{*]", args[at + 1]):
                return []
            cwd, at = cwd / args[at + 1], at + 2
            continue
        if arg == "-f" and at + 1 < len(args):
            named, at = args[at + 1], at + 2
            continue
        if arg in MAKE_VALUES or (arg == "-j" and at + 1 < len(args)
                                  and args[at + 1].isdigit()):
            at += 2
            continue
        if not arg.startswith("-") and "=" not in arg:
            targets.append(arg)
        at += 1
    where = cwd.relative_to(root).as_posix() if cwd.is_relative_to(root) \
        else str(cwd)
    # Listed, not probed: a case-insensitive filesystem answers is_file()
    # for every spelling, and the message names the one on disk.
    present = set(os.listdir(cwd)) if os.path.isdir(cwd) else set()
    makefile = next((cwd / n for n in MAKEFILES if n in present), None)
    if named is not None:
        makefile = cwd / named
        if PLACEHOLDER.search(named) or not os.path.isfile(makefile):
            return []
    if makefile is None:
        return [f"command runs make, but no Makefile exists in {where}"]
    rules = _make_rules(makefile, cwd, set())
    shown = makefile.relative_to(root).as_posix() \
        if makefile.is_relative_to(root) else str(makefile)
    return [f"make target {target!r} is not defined in {shown}"
            for target in targets
            if not PLACEHOLDER.search(target)
            and not any(rule.fullmatch(target) for rule in rules)
            and not _built_in(cwd, target)]


def _built_in(cwd, target):
    """Whether make takes TARGET with no rule: a file that is there, or one
    its own rules build. A folder is not, since make then does nothing."""
    return any(os.path.isfile(cwd / (name + ext))
               for name in {target, target.removesuffix(".o")}
               for ext in ("", *BUILT_BY_MAKE))


def _make_option(arg):
    """ARG with an attached -C or -f value split off, long names short."""
    match = re.match(r"^(-C|-f|--directory|--file|--makefile)(?:=|$)?(.*)$",
                     arg)
    if not match:
        return [arg]
    name = "-C" if match[1] in ("-C", "--directory") else "-f"
    return [name, match[2]] if match[2] else [name]


def _make_rules(makefile, cwd, seen):
    """A pattern for each target MAKEFILE and what it includes define: `%`
    and a variable match anything, as does an include not read here."""
    if makefile in seen:
        return []
    if len(seen) > 100:
        return [re.compile(".*")]
    seen.add(makefile)
    text, _ = cli.read_file(makefile, makefile.name, str)
    if text is None:
        return [re.compile(".*")]
    rules, includes = make_rules(text)
    for name in includes:
        rules += _make_rules(cwd / name, cwd, seen)
    return rules


def make_rules(text):
    """(a pattern for each target the Makefile TEXT defines, the files it
    includes). `%` and a variable or a function match anything, `.DEFAULT`
    takes any target, and a line that is a function or holds an `eval` may
    define any."""
    rules, includes = [], []
    text = text.removeprefix("\ufeff").replace("\\\n", " ").replace("\\:", "\0")
    for line in text.splitlines():
        include = MAKE_INCLUDE.match(line)
        if MAKE_CALL.match(line):
            rules.append(re.compile(".*"))
        nested = not include and not line.startswith("\t") and "$" in line
        while nested:  # innermost first, so no `:` or `)` of one is left
            line, nested = MAKE_VARIABLE.subn("\0", line)
        rule = MAKE_RULE.match(line)
        if include:
            includes += [name for name in include[1].split()
                         if not Path(name).name.startswith(".env")]
        elif rule:
            names = rule[1].removesuffix("&").split()
            if names == [".PHONY"]:  # make takes one that has no rule
                names = line.partition(":")[2].split()
            for name in names:
                rules.append(re.compile(".*" if name == ".DEFAULT" or "$" in name else
                                        re.sub("[%\0]+", ".*", re.escape(name))))
    return rules, includes


def _verify_package(root, cwd, program, args):
    if not args or args[0] not in ("run", "run-script"):
        return []
    args = _own(args)
    if any(ELSEWHERE.match(arg) for arg in args):
        return []
    rest = [arg for arg in args[1:] if not arg.startswith("-")]
    if not rest:
        return []
    name = rest[0]
    if PLACEHOLDER.search(name):
        return []
    package = cwd / "package.json"
    shown = package.relative_to(root).as_posix()
    data, problem = cli.read_file(package, shown, dict)
    if data is None and problem is None:
        where = cwd.relative_to(root).as_posix()
        return [f"command runs {program} {name}, but no package.json exists"
                f" in {where}"]
    if problem:
        return [problem]
    scripts = data.get("scripts")
    if program == "yarn" and {"tsc": "typescript"}.get(name, name) in {
            dep for key in ("dependencies", "devDependencies")
            if isinstance(data.get(key), dict) for dep in data[key]}:
        return []  # yarn runs an installed program too
    if not isinstance(scripts, dict) or name not in scripts:
        return [f"script {name!r} is not defined in {shown}"]
    return []


def main(argv):
    """`python3 tools/md_claims.py <check|extract> [root] [path ...]`."""
    if argv in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    if not argv or argv[0] not in ("check", "extract"):
        print(USAGE)
        return 2
    root = argv[1] if len(argv) > 1 else "."
    paths = argv[2:] or None
    if not Path(root).is_dir():
        print(f"{LABEL}: root {root!r} is not a directory (a doc goes after"
              f" the root, not in its place)\n{USAGE}")
        return 2
    if argv[0] == "extract":
        _, missing = doc_set(root, paths)
        if missing:
            # A mistyped doc path must not read as "no claims".
            return cli.report(LABEL, missing)
        print(json.dumps(extract(root, paths), indent=2))
        return 0
    docs, _ = doc_set(root, paths)
    left_out = 0 if paths else len(_records(root))
    return cli.report(LABEL, check(root, paths), suffix=f" across {len(docs)} doc(s)"
                      + (f", {left_out} record(s) left out" if left_out else ""))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
