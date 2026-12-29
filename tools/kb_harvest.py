#!/usr/bin/env python3
"""kb_harvest: mine Claude Code session transcripts for knowledge-base
candidates (issue #681). The deterministic half of the knowledge-base
skill's transcript-harvest ingest; the judgement half — which candidate
is a non-inferable fact, and where it goes — stays in the skill.

Three shapes are mined:

- **arcs**: a check (a Bash command) fails, files are edited, and the
  same check later passes in the same session. A failure followed by a
  pass with no edit between is a flake or a retry, never an arc. Another
  Bash command that writes a file (`sed -i`, `cat > file`, a script) is
  an edit too, as far as `shell_edits` can tell, and one command may
  hold both: `sed -i ... && make check` is a run of `make check`.
- **recurring errors**: the same tool error, digits and shas
  normalized, seen two or more times across the scanned transcripts.
- **human turns**: in a top-level transcript, a human turn that
  corrects the agent turn before it (its opening words), or answers an
  agent question (a text turn ending in `?`), under its own
  `human_turns` key. An answer through the question tool goes under
  `question_answers` instead, in the same shape: those answers are
  many and would bury the corrections (#2319). Approvals, plain
  instructions, harness-injected turns and subagent transcripts yield
  none.

A worktree's name (`agent-<hex>`) reads `agent-<sha>` in an arc's
`check` and a recurring error's `example`, as in its normalized
`error`, so one check run from many worktrees is one row. `--summary`
prints a ranked plain-text digest instead of the JSON: the recurring
errors by count, the checks by failed attempts, the human-turn counts,
and the project directories as a count.

On `--memory` it also lists the harness's auto-memory entries for the
repo (`memory/` beside the main checkout's transcripts), each paired by
file-name tokens with the page it may duplicate. An entry typed `user`
is counted and nothing else about it is kept; an entry whose type
cannot be read, and a symlinked entry, is counted as skipped, never
listed or followed. The two new sources
adapt practices from anthropics/knowledge-work-plugins (Apache-2.0).

The tool only reads. It prints candidates as JSON for the skill to turn
into proposals a human promotes; nothing is written anywhere. Transcript
text is untrusted data, and the excerpts it prints are capped. A key of
a known form, and a password in its usual place, is printed as its kind.

Transcripts live in `<projects dir>/<slug>/`, where the projects dir is
`$CLAUDE_CONFIG_DIR/projects` or `~/.claude/projects`, and the slug is
the repo's absolute path with every non-alphanumeric character turned
into `-` (older harnesses kept dots; paths past 200 characters are cut
and given a hash suffix). Claude Code worktrees of the repo
(`.claude/worktrees/*`) get their own slug beside it and are scanned too.
Run from a linked worktree, the root resolves to the main checkout (the
parent of git's common dir) first, so the same transcripts are found.

  python3 tools/kb.py harvest [root] [--days N] [--session ID]
                        [--projects-dir DIR] [--memory] [--summary]

No flag scans the newest top-level session; --days N scans every
transcript, subagents included, modified in the last N days.
"""
import functools
import itertools
import json
import os
import re
import time
from pathlib import Path

import cli
import protocol
import review_preflight

LABEL = "harvest"
SLUG_LIMIT = 200
EXCERPT = 160
RECURRING = 2
# What of a line is searched for secrets; the longest is far shorter.
SEARCHED = 5000
# A secret without a form of its own, after what names it: the password of a
# URL or of curl's `-u`, a header, a variable, an option or a field. It holds a
# digit, or it may be a word; `$NAME` and `read(...)` are no secrets.
_NAMED = (r"""(?:(?:password|passwd|secret|token|(?:api|access|secret)[_-]?key)\\?["']?(?:=|:[ ]?)"""
          r"""|--(?:[a-z]{1,20}-){0,3}(?:password|secret|token|key)[ ]|\bBearer[ ])""")
_NO_CODE = r"(?![\w.]{1,80}[(\[])"
# One pass each, the names first: what one pattern keeps, another may hide.
NAMED_SECRETS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"""({_NAMED}\\?["'])(?=[^"'\n]{{0,60}}\d)[^\s"'$,)][^"'\n]{{5,}}""",
    rf"""({_NAMED}){_NO_CODE}(?=[^\s&]{{0,60}}\d)[^\s"'`$&\\][^\s"'&]{{5,}}""",
    r"""(?<=://)([^\s:/@'"]{0,80}:)[^\s/@'"]{1,200}(?=@)""",
    r"""(\bAuthorization["']?:[ ]?["']?(?:Basic|Bearer|Token|ApiKey)[ ])(?!token=)[^\s"'$][^\s"']{5,}""",
    r"""(\bcurl\b[^\n]{0,200}?[ ](?:-[a-z]{0,5}u[ ]?|--user[ =])["']?[^\s:"']{1,80}:)[^\s"'$][^\s"']*"""))
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
EXIT_LINE = re.compile(r"^Exit code (\d+)$")
FAIL_LINE = re.compile(r"error|fail|traceback|problem\(s\)|not found|"
                       r"denied|refus|stale|drift|out of sync", re.I)
NOT_ERRORS = ("The user doesn't want to proceed", "[Request interrupted",
              "Permission for this action was denied",
              "Permission for this command was denied")
QUESTION_TOOL = "AskUserQuestion"
# A human turn whose opening words push back on what the agent just did.
CORRECTION = re.compile(
    r"^(?:please\W+)?"
    r"(no|nope|don'?t|do not|stop|wait|actually|wrong|that'?s (not|wrong)"
    r"|not that|instead|undo|revert|why did you"
    r"|you (should|shouldn'?t|didn'?t|forgot)|never|double[- ]check)\b")
# Replies that only say "carry on": an answer to nothing worth keeping.
APPROVALS = frozenset((
    "yes", "y", "ok", "okay", "go ahead", "sure", "do it", "continue",
    "proceed", "lgtm", "sounds good", "yep", "please do"))
# Says neither no nor yes; what follows it may.
NO_PROBLEM = re.compile(r"\bno (?:problem|worries)\b\W*")
# A reply made only of these words is an approval too ("yes, go ahead").
APPROVAL_WORDS = frozenset(word for phrase in APPROVALS
                           for word in phrase.split()) | frozenset((
                               "please", "thanks", "thank", "you"))
# Where the harness appends its own context to a human's words.
REMINDER = "<system-reminder>"
PUNCT = re.compile(r"[^\w\s']")
MEMORY_DIR = "memory"
MEMORY_INDEX = "MEMORY.md"
LISTED_TYPES = ("feedback", "project", "reference")
TYPE_LINE = re.compile(r"^\s*type:\s*(.*?)\s*$")
# A user scope anywhere in the block, even where TYPE_LINE cannot see it
# (a list item, a flow mapping).
USER_TYPE = re.compile(r"\btype\s*:\s*['\"]?user\b")
FIELD_LINE = re.compile(r"^(name|description):\s*(.*?)\s*$")
# A memory file pairs with a page sharing at least this many file-name
# tokens; a miss is cheap, since ingest's dedupe step still greps.
PAIR_MIN = 2
STOPWORDS = frozenset(("a", "an", "and", "the", "of", "to", "in", "on",
                       "for", "is", "by", "with", "no", "not", "only"))
TOKEN_SPLIT = re.compile(r"[^A-Za-z0-9]+")
SEGMENT = re.compile(r"&&|\|\||;|\|")
# What may stand before a command: separators, a comment line, and
# assignments, whose value may hold blanks in quotes or in $(...).
SUBSTITUTION = r"\$\((?:[^()]|\([^()]*\))*\)|\$(?!\()"
LEAD = re.compile(rf"""[\s;&|]+|\#[^\n]*|[A-Za-z_]\w*=
    (?:"(?:{SUBSTITUTION}|[^"$])*"|'[^']*'|{SUBSTITUTION}|[^\s;&|"'$])*
    (?=[\s;&|]|\Z)""", re.VERBOSE)
# A command that carries its own code, which its first words do not show. A
# text argument (`-m "$(cat <<E`) is not code.
CARRIES_CODE = re.compile(
    r"(?:for|while|until|if|case)\b|[^\n]*?(?:(?<!\$\(cat )<<|\b(?:python[\d.]*|node|perl"
    r"|ruby|(?:ba|z)?sh)(?:\s+-[^\s'\"]+){0,8}?\s+-[a-z]*[ce]\s+['\"])")
ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")
SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
DIGITS = re.compile(r"\d+")
# A Claude Code worktree's name, the part of a path that differs per run.
WORKTREE = re.compile(r"\bagent-[0-9a-f]{7,40}\b")
SUMMARY_TOP = 10
HEREDOC_NUMBER = re.compile(r"<<\x00(\d{1,9})")
HEREDOC = re.compile(r"(?<!<)<<(-?)[ \t]{0,9}(?:\\|(['\"]))?([A-Za-z_][\w.-]{0,40})(?(2)\2)")
# A redirection, an end of a simple command, or a word with its quotes.
SHELL_TOKEN = re.compile(r"""[ \t\r]+|(?P<redirect>\d?(?:<<<|<<|<[&>]?|>>|>[&|]?)|&>>?)|(?P<end>[;&|()\n])
    |(?P<word>(?:[^\s;&|()<>"'\\]|\\.|'[^']*'|"(?:[^"\\]|\\.)*")+)""", re.VERBOSE | re.DOTALL)
QUOTED = re.compile(r"""'([^']*)'|"((?:[^"\\]|\\.)*)"|\\(.)""", re.DOTALL)
# What may stand before the program of a simple command.
BEFORE_PROGRAM = frozenset(("do", "then", "else", "{", "!", "sudo", "time", "command"))
# What says nothing of a command when it also edits a file.
NO_CHECK = frozenset(("cd", "echo", "printf", "set", "export", "true", "}"))
# Not `perl -Mstrict`.
IN_PLACE = re.compile(r"-(?![MI])[A-Za-z0-9]{0,9}i|--in-place\b")
SCRIPT_OPTION = re.compile(r"(-[A-Za-z0-9]{0,9}e|--expression|-f|--file)(?:$|=)|-[ef]")
MAC_IN_PLACE = re.compile(r"-[A-Za-z0-9]{0,9}i")
MAC_SUFFIX = re.compile(r"(?:\.\w{1,8})?")
SCRIPT_RUNNER = re.compile(r"(?:python[\d.]*|node|ruby)$")
SCRIPT_WRITES = re.compile(r"\bwrite_(?:text|bytes)\(|\b(?:write|append)FileSync\(|\bFile\.write\("
                           r"|\bopen\((?:[^()\n]{0,200},[ ]?)?(?:mode=)?['\"][wax]b?\+?['\"]")
# A path that a script gives to a name or a call, not one it looks for.
SCRIPT_PATH = re.compile(r"(?:=[ ]?|\b(?:open|Path|(?:write|append)FileSync|File\.write)\()['\"]([\w./-]{1,200}\.[A-Za-z]\w{0,7})['\"]")
NOT_KEPT = ("/dev/", "/tmp/", "/var/", "/private/")


def slug(path):
    """The harness's project-directory name for an absolute path."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def legacy_slug(path):
    """The name older harnesses gave it: separators only."""
    return re.sub(r"[/\\:]", "-", str(path))


def projects_dir():
    base = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    return Path(base) / "projects"


def project_dirs(root, projects):
    """The repo's transcript directory, then its worktrees', sorted."""
    projects, root = Path(projects), str(Path(root).absolute())
    if not projects.is_dir():
        return []
    names = {entry.name for entry in projects.iterdir() if entry.is_dir()}
    candidates = (slug(root), legacy_slug(root))

    def worktrees(name):
        return sorted(n for n in names
                      if n.startswith((name + "--claude-worktrees-",
                                       name + "-.claude-worktrees-")))

    for name in candidates:
        if len(name) > SLUG_LIMIT:
            found = sorted(n for n in names
                           if n.startswith(name[:SLUG_LIMIT] + "-"))
            if found:
                return [projects / n for n in found]
    # A main directory under either slug wins (an old harness filed the
    # interactive sessions under the legacy one), with its worktrees.
    for name in candidates:
        if len(name) <= SLUG_LIMIT and name in names:
            return [projects / n for n in [name] + worktrees(name)]
    # A repo worked only through worktrees (agents, routines) has no
    # main directory at all: scan its worktrees'.
    for name in candidates:
        found = worktrees(name) if len(name) <= SLUG_LIMIT else []
        if found:
            return [projects / n for n in found]
    return []


def select(dirs, days, session, now):
    """The transcripts to scan: one named session, every one modified in
    the last `days`, or the newest top-level session — the main
    directory's (dirs[0]), or, when project_dirs found worktree
    directories only, the newest across all of them."""
    if session is not None and Path(session).is_file():
        # A path names one file: emitting it once per directory scanned
        # it N times and invented "recurring" errors.
        return [Path(session)]
    if session is not None:
        return [path for d in dirs
                for path in [Path(session) if Path(session).is_file()
                             else d / f"{session}.jsonl"] if path.is_file()]
    if days is not None:
        cutoff = now - days * 86400
        return sorted(path for d in dirs for path in d.rglob("*.jsonl")
                      if path.stat().st_mtime >= cutoff)
    heads = (dirs if all("claude-worktrees-" in d.name for d in dirs)
             else dirs[:1])
    top = [path for d in heads for path in d.glob("*.jsonl")
           if not path.name.startswith("agent-")]
    return sorted(top, key=lambda p: p.stat().st_mtime)[-1:]


def cut(text, limit=EXCERPT):
    """The first LIMIT characters of a line, no secret among them."""
    text = text[:SEARCHED]
    for pattern in NAMED_SECRETS:
        text = pattern.sub(r"\1[secret]", text)
    return review_preflight.shown(text, limit)


def _command_words(command):
    """(words, code) of command's first segment that is not a `cd`: its
    words without env assignments, and, when the segment opens code of
    its own, all of command from there on, else ""; (None, "") when every
    segment is one. A segment that only writes a file is passed over, unless
    nothing comes after it."""
    command = _edits(command, "")[2]
    at = 0
    while at < len(command):
        lead = LEAD.match(command, at)
        if lead:
            at = lead.end()
            continue
        line = command.find("\n", at)
        line = line if line >= 0 else len(command)
        cut = SEGMENT.search(command, at, line)
        code = CARRIES_CODE.match(command, at, cut.start() if cut else line)
        if code and not cut:
            line, cut = len(command), SEGMENT.search(command, at)
        end = cut.start() if cut else line
        words = [w for w in command[at:end].split() if not ENV_ASSIGN.match(w)]
        if words and words[0] not in ("cd", "export", "set", "source", "pwd"):
            return words, command[at:] if code else ""
        at = end
    return None, ""


def unworktree(text):
    """text with every worktree name read as `agent-<sha>`."""
    return WORKTREE.sub("agent-<sha>", text)


def check_key(command):
    """A command's identity across retries: its first segment that is
    not a `cd` or an edit before it, without env assignments, cut to
    three words, its worktree name normalized."""
    words, _ = _command_words(command)
    if words is None:
        return cut(unworktree(command.strip()))
    return cut(unworktree(" ".join(words[:3])), SEARCHED)


def same_check(command):
    """What two runs of one check share: check_key, or the whole command
    past its set-up when it carries its own code (`python3 - <<'E'`,
    `node -e`, a loop), since any other script would open alike."""
    _, code = _command_words(command)
    return unworktree(code) if code else check_key(command)


def example(command):
    """What a recurring error shows of its command: the whole first
    segment check_key picks, capped, so the failing argument shows."""
    words, _ = _command_words(command)
    text = " ".join(words) if words else " ".join(command.split())
    return cut(unworktree(text))


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(item.get("text", "") for item in content
                         if isinstance(item, dict))
    return ""


def _failed(item, text):
    first = text.strip().splitlines()[0] if text.strip() else ""
    exit_line = EXIT_LINE.match(first)
    return (item.get("is_error") is True
            or bool(exit_line and exit_line.group(1) != "0"))


def excerpt(text):
    """The line that says what failed: the first matching FAIL_LINE,
    else the first non-empty line that is not the exit code."""
    lines = [line.strip() for line in text.splitlines()
             if line.strip() and not EXIT_LINE.match(line.strip())]
    pick = next((line for line in lines if FAIL_LINE.search(line)),
                lines[0] if lines else "")
    return cut(pick)


def _relative(path, cwd):
    try:
        return Path(path).relative_to(cwd).as_posix()
    except ValueError:
        return str(path)


def _without_heredocs(command):
    """(command with the number of its body in place of each heredoc's name,
    [(the heredoc's name as it was, the lines of its body)])."""
    kept, bodies, open_ = [], [], []

    def number(found):
        open_.append((len(bodies), found[1], found[3]))
        bodies.append((found[0], []))
        return f"<<\x00{len(bodies) - 1}"
    at = 0
    for line in command.split("\n"):
        if at < len(open_):
            body, tabs, end = open_[at]
            bodies[body][1].append(line)
            at += (line.lstrip("\t") if tabs else line) == end
            continue
        kept.append(HEREDOC.sub(number, line))
    return "\n".join(kept), bodies


def _with_heredocs(command, bodies):
    """What _without_heredocs took from COMMAND put back."""
    out = []
    for line in command.split("\n"):
        numbers = dict.fromkeys(int(n) for n in HEREDOC_NUMBER.findall(line) if int(n) < len(bodies))
        out.append(HEREDOC_NUMBER.sub(lambda m: bodies[int(m[1])][0] if int(m[1]) in numbers else m[0], line))
        out += [one for n in numbers for one in bodies[n][1]]
    return "\n".join(out)


def _unquoted(word):
    return QUOTED.sub(lambda m: m[1] or (m[2] or "").replace('\\"', '"') or m[3] or "", word)


def _commands(command):
    """(words, [(redirection, target)], ends, at) for each simple command: ends
    is the character after it, at where that ends. None when a quote is left
    open."""
    found, words, redirects, redirect, at = [], [], [], None, 0
    while at < len(command):
        token = SHELL_TOKEN.match(command, at)
        if command[at] == "#" and (at == 0 or command[at - 1] in " \t\n;&|()"):
            line = command.find("\n", at)
            at = line if line >= 0 else len(command)
            continue
        if not token:
            return None
        at = token.end()
        if token["redirect"]:
            redirect = token["redirect"]
        elif token["word"]:
            word = _unquoted(token["word"])
            if redirect:
                redirects.append((redirect, word))
            else:
                words.append(word)
            redirect = None
        elif token["end"]:
            found.append((words, redirects, token["end"], at))
            words, redirects, redirect = [], [], None
    return [*found, (words, redirects, "", at)]


def _in_place_files(args):
    """The files among the arguments of a `sed` or `perl` that edits them."""
    files, script, skip = [], False, False
    for n, arg in enumerate(args):
        option = SCRIPT_OPTION.match(arg)
        if skip:
            skip = False
        elif option:
            script, skip = True, option[1] == arg
        elif n and n + 1 < len(args) and MAC_IN_PLACE.fullmatch(args[n - 1]) and MAC_SUFFIX.fullmatch(arg):
            continue
        elif not arg.startswith("-"):
            files.append(arg)
    return files if script else files[1:]


def _written(words, redirects, bodies):
    """The files that one simple command writes."""
    if not words:
        return []
    program, args = words[0].rsplit("/", 1)[-1], words[1:]
    if program in ("sed", "perl") and any(IN_PLACE.match(arg) for arg in args):
        return _in_place_files(args)
    if program == "tee":
        return [arg for arg in args if not arg.startswith("-")]
    if program in ("cat", "echo", "printf"):
        return [target for redirect, target in redirects if redirect.lstrip("1&") in (">", ">>", ">|")]
    if SCRIPT_RUNNER.match(program):
        numbers = [int(target[1:]) for redirect, target in redirects if redirect == "<<" and re.fullmatch(r"\x00\d{1,9}", target)]
        codes = ["\n".join(bodies[n][1]) for n in numbers if n < len(bodies)]
        return [path for code in (*codes, *args) if SCRIPT_WRITES.search(code) for path in SCRIPT_PATH.findall(code)]
    return []


@functools.lru_cache(maxsize=4)  # one command is asked about several times
def _edits(command, cwd):
    """(files, before, rest): the files that a Bash command writes, those it
    writes before it goes on to something else, and that rest of it, which is
    all of COMMAND when it does nothing else, or nothing before."""
    command = command.replace("\\\n", " ")
    kept, bodies = _without_heredocs(command)
    found, folder, outer, seen, before, rest = {}, cwd, [], set(), [], 0
    leading, start = True, 0
    for words, redirects, end, at in _commands(kept) or ():
        words = list(itertools.dropwhile(lambda word: word in BEFORE_PROGRAM or ENV_ASSIGN.match(word), words))
        if words[:1] == ["cd"]:
            to = words[1] if len(words) > 1 else "-"
            known = folder is not None and len(folder) < 400 and not re.match(r"[-~]|.*[$`*?{]", to)
            folder = os.path.join(folder, to) if known else None
        written = dict.fromkeys(_written(words, redirects, bodies))
        if leading and words and words[0] not in NO_CHECK and not written:
            leading, before, rest = False, list(found), start if rest else 0
        for path in written:
            if not path or (folder, path) in seen or re.search(r"[$`*?{\n]|^~", path) or folder is None and not path.startswith("/"):
                continue
            seen.add((folder, path))
            path = _relative(os.path.normpath(os.path.join(folder or "", path)), cwd)
            if not path.startswith(NOT_KEPT) and cut(path, SEARCHED) == path:
                found[path] = True
        if leading and written:
            rest = at
        start = at
        if end == "(":  # a `cd` in a subshell ends with it
            outer.append(folder)
        elif end == ")" and outer:
            folder = outer.pop()
    if leading or not rest:
        return list(found), [], command
    return list(found), before, _with_heredocs(kept[rest:], bodies)


def shell_edits(command, cwd):
    """The files that a Bash command writes, as far as its text shows them:
    not through a variable, `cp`, `patch` or a tool it calls, and none in a
    scratch folder, unless the repository is there."""
    return list(_edits(command, cwd)[0])


def events(records):
    """(kind, detail) per tool call in transcript order: ("bash", dict)
    with check, same, failed, command, cwd, failure, at, session; ("edit", path);
    ("error", dict) with tool, error, example, session."""
    uses = {}
    for record in records:
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "tool_use":
                uses[item.get("id")] = (item.get("name", ""),
                                        item.get("input") or {}, record)
                if item.get("name") in EDIT_TOOLS:
                    inputs = item.get("input") or {}
                    path = inputs.get("file_path") or inputs.get(
                        "notebook_path")
                    if path:
                        yield "edit", _relative(path, record.get("cwd", ""))
            elif item.get("type") == "tool_result":
                yield from _result(uses.get(item.get("tool_use_id")), item,
                                   record)


def _result(use, item, record):
    if use is None:
        return
    name, inputs, call = use
    text = _text(item.get("content"))
    failed = _failed(item, text) and not text.startswith(NOT_ERRORS)
    session = record.get("sessionId", "")
    command = inputs.get("command", "") if name == "Bash" else ""
    if failed:
        yield "error", {"tool": name, "error": excerpt(text),
                        "example": example(command) if command else name,
                        "session": session}
    if command:
        yield "bash", {"check": check_key(command),
                       "same": same_check(command), "failed": failed,
                       "command": command, "cwd": call.get("cwd", ""),
                       "failure": excerpt(text) if failed else "",
                       "at": record.get("timestamp", ""),
                       "session": session}


def arcs(stream):
    """Failed -> edited -> passed arcs, one per check that recovered."""
    found, open_, failed = [], {}, {}
    for kind, detail in stream:
        # What the command writes before the check; a command that failed and
        # is run again is a retry.
        if kind == "bash" and detail["same"] in open_ and detail["command"] not in failed[detail["same"]]:
            pending = open_[detail["same"]]
            for path in _edits(detail["command"], detail["cwd"])[1]:
                if path not in pending["fixed_by"]:
                    pending["fixed_by"].append(path)
        if kind == "edit":
            for pending in open_.values():
                if detail not in pending["fixed_by"]:
                    pending["fixed_by"].append(detail)
        elif kind == "bash" and detail["failed"]:
            pending = open_.setdefault(detail["same"], {
                "check": detail["check"], "failure": detail["failure"],
                "fixed_by": [], "attempts": 0,
                "session": detail["session"], "failed_at": detail["at"]})
            pending["attempts"] += 1
            failed.setdefault(detail["same"], set()).add(detail["command"])
        elif kind == "bash" and detail["same"] in open_:
            pending = open_.pop(detail["same"])
            del failed[detail["same"]]
            if pending["fixed_by"]:
                found.append({**pending, "fixed_by": sorted(
                    pending["fixed_by"]), "passed_at": detail["at"]})
        # What a check writes itself did not fix it.
        others = [pending for same, pending in open_.items()
                  if kind == "bash" and same != detail["same"]]
        for path in shell_edits(detail["command"], detail["cwd"]) if others else ():
            for pending in others:
                if path not in pending["fixed_by"]:
                    pending["fixed_by"].append(path)
    return found


def normalize(error):
    return " ".join(DIGITS.sub("N", SHA.sub("<sha>", error)).split())


def recurring(errors):
    """Error classes seen RECURRING or more times, most frequent first."""
    groups = {}
    for err in errors:
        key = (err["tool"], normalize(err["error"]))
        if not key[1]:
            continue
        group = groups.setdefault(key, {"tool": key[0], "error": key[1],
                                        "count": 0, "sessions": set(),
                                        "example": err["example"]})
        group["count"] += 1
        group["sessions"].add(err["session"])
    return sorted(({**g, "sessions": len(g["sessions"])}
                   for g in groups.values() if g["count"] >= RECURRING),
                  key=lambda g: (-g["count"], g["tool"], g["error"]))


def _line(text):
    """text's last non-empty line, whitespace collapsed."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines[-1].split()) if lines else ""


def _clip(text):
    return cut(" ".join(text.split()))


def _action(item, cwd):
    """`<tool>: <what it acted on>` for an agent tool_use."""
    name, inputs = item.get("name"), item.get("input") or {}
    if name == "Bash" and inputs.get("command"):
        what = check_key(inputs["command"])
    elif inputs.get("file_path") or inputs.get("notebook_path"):
        what = _relative(inputs.get("file_path")
                         or inputs.get("notebook_path"), cwd)
    else:
        questions = inputs.get("questions")
        first = questions[0] if isinstance(questions, list) and questions \
            else {}
        what = first.get("question", "") if isinstance(first, dict) else ""
    return _clip(f"{name}: {what}" if what else str(name))


def _human_kind(text, agent):
    """(kind, signal) for a human text turn after the agent turn, or
    None when it is neither a correction nor an answer."""
    # Phones and macOS type a curly apostrophe.
    lowered = re.sub("[\u2019\u02bc]", "'", text.strip().lower())
    lowered = NO_PROBLEM.sub("", lowered)
    if CORRECTION.match(lowered):
        return "correction", "correction-wording"
    reply = " ".join(PUNCT.sub("", lowered).split())
    if agent["question"] and not set(reply.split()) <= APPROVAL_WORDS:
        return "answer", "after-agent-question"
    return None


def _words(items):
    """A human turn's own words: its text items that open with no
    harness tag, cut before a system reminder appended to them."""
    text = "\n".join(item.get("text", "") for item in items
                     if item.get("type") == "text"
                     and not item.get("text", "").lstrip().startswith("<"))
    return text.split(REMINDER, 1)[0].strip()


def human_turns(records):
    """Corrections and answered questions in one top-level transcript,
    question-tool answers among them (`signal: question-tool`; mine
    files those apart). A human turn counts only after an agent turn,
    which it consumes, so two human turns in a row yield at most one
    candidate."""
    found, agent, asked = [], None, {}

    def turn(kind, signal, human, said, record):
        found.append({"kind": kind, "signal": signal, "human": _clip(human),
                      "agent": said, "session": record.get("sessionId", ""),
                      "at": record.get("timestamp", "")})

    for record in records:
        message = record.get("message")
        if record.get("type") == "system" \
                and record.get("subtype") == "compact_boundary":
            agent = None
            continue
        if record.get("isSidechain") or record.get("isMeta") \
                or record.get("isCompactSummary") \
                or not isinstance(message, dict):
            continue
        content = message.get("content")
        items = content if isinstance(content, list) else [
            {"type": "text", "text": content}] if isinstance(
                content, str) else []
        items = [item for item in items if isinstance(item, dict)]
        if record.get("type") == "assistant":
            for item in items:
                if item.get("type") == "text" and _line(item.get("text", "")):
                    said = _line(item["text"])
                    agent = {"excerpt": cut(said),
                             "question": said.endswith("?")}
                elif item.get("type") == "tool_use":
                    said = _action(item, record.get("cwd", ""))
                    agent = {"excerpt": said, "question": False}
                    if item.get("name") == QUESTION_TOOL:
                        asked[item.get("id")] = said
            continue
        if record.get("type") != "user":
            continue
        results = [item for item in items
                   if item.get("type") == "tool_result"]
        for item in results:
            said = asked.pop(item.get("tool_use_id"), None)
            text = _text(item.get("content"))
            if said is not None and not _failed(item, text) \
                    and not text.startswith(NOT_ERRORS):
                turn("answer", "question-tool",
                     text.split('"="', 1)[-1], said, record)
        if results:
            continue
        text = _text(items).strip()
        if not text or text.startswith("<") or text.startswith(NOT_ERRORS):
            if text.startswith("<"):
                agent = None
            continue
        text = _words(items)
        if agent is not None and text:
            kind = _human_kind(text, agent)
            if kind:
                turn(*kind, text, agent["excerpt"], record)
        agent = None
    return found


def _typed(record):
    """record without the fields read here that have another type than
    they should, so that one odd record does not end the harvest."""
    def keep(holder, kind, *fields):
        for field in fields:
            if not isinstance(holder.get(field, kind()), kind):
                del holder[field]

    def items(holder):
        content = holder.get("content")
        return [item for item in content if isinstance(item, dict)] if isinstance(content, list) else []

    keep(record, str, "sessionId", "cwd", "timestamp")
    keep(record, dict, "message")
    for item in items(record.get("message", {})):
        keep(item, str, "id", "tool_use_id", "name", "text")
        keep(item, dict, "input")
        keep(item.get("input", {}), str, "command", "file_path", "notebook_path")
        for part in items(item):
            keep(part, str, "text")
    return record


def _records(text):
    records, skipped = [], 0
    for _, record, err in cli.json_lines(text):
        if err is not None:
            skipped += 1
            continue
        if isinstance(record, dict):
            records.append(_typed(record))
        else:
            skipped += 1
    return records, skipped


def mine(paths):
    """(result, problems) for the transcripts at paths."""
    found, errors, problems, skipped, turns = [], [], [], 0, []
    for path in paths:
        text, problem = cli.read_file(path, str(path), str)
        if problem:
            problems.append(f"{LABEL}: {problem}")
            continue
        records, bad = _records(text or "")
        skipped += bad
        stream = list(events(records))
        found += arcs(stream)
        errors += [detail for kind, detail in stream if kind == "error"]
        if not Path(path).name.startswith("agent-"):
            turns += human_turns(records)
    asked = [t for t in turns if t["signal"] == "question-tool"]
    return {"scanned": {"transcripts": len(paths) - len(problems),
                        "skipped_lines": skipped},
            "arcs": found, "recurring_errors": recurring(errors),
            "human_turns": [t for t in turns
                            if t["signal"] != "question-tool"],
            "question_answers": asked}, problems


def _block(text):
    """The lines of text's leading frontmatter block, or None: the block
    protocol.frontmatter_end bounds (ADR-0118, ADR-0126)."""
    lines = text.splitlines()
    end = protocol.frontmatter_end(lines)
    return None if end is None else lines[1:end]


def memory_type(text):
    """One of LISTED_TYPES, "user", or None (skip): exactly one distinct
    `type:` value, at any indentation, inside the frontmatter block."""
    block = _block(text)
    if block is None:
        return None
    values = {match.group(1).strip("'\"") for line in block
              if (match := TYPE_LINE.match(line))}
    if len(values) != 1:
        return None
    value = values.pop()
    if value != "user" and any(USER_TYPE.search(line) for line in block):
        return None
    return value if value == "user" or value in LISTED_TYPES else None


def _tokens(name):
    words = [w.lower() for w in TOKEN_SPLIT.split(name) if w]
    # A plural's one trailing s is cut; a double ss (cross) is a stem.
    return [w[:-1] if len(w) > 3 and w.endswith("s")
            and not w.endswith("ss") else w
            for w in words if w not in STOPWORDS]


def pair(stem, slugs):
    """(slug, shared tokens in the slug's order) for the page sharing the
    most file-name tokens with stem, at least PAIR_MIN; ties go to the
    first slug in sorted order. (None, []) below that."""
    mine, best = set(_tokens(stem)), (None, [])
    for slug in sorted(slugs):
        shared = [t for t in dict.fromkeys(_tokens(slug)) if t in mine]
        if len(shared) >= PAIR_MIN and len(shared) > len(best[1]):
            best = (slug, shared)
    return best


def memory_candidates(memory_dir, pages):
    """The memory object: every *.md directly in memory_dir except the
    index, typed by memory_type and paired against pages, a mapping of
    page slug to its repo-relative path. User-scoped entries are only
    counted; unreadable, untyped or symlinked ones are counted as
    skipped."""
    memory_dir = Path(memory_dir)
    result = {"dir": str(memory_dir), "listed": 0, "user_scoped": 0,
              "skipped": 0, "candidates": []}
    for path in sorted(memory_dir.glob("*.md")):
        if path.name == MEMORY_INDEX:
            continue
        if path.is_symlink():
            # Never followed: it could name the index or a file outside.
            result["skipped"] += 1
            continue
        if not path.is_file():
            continue
        text, problem = cli.read_file(path, path.name, str)
        kind = None if problem or text is None else memory_type(text)
        if kind is None:
            result["skipped"] += 1
            continue
        if kind == "user":
            result["user_scoped"] += 1
            continue
        fields = dict(match.groups() for line in _block(text)
                      if (match := FIELD_LINE.match(line)))
        slug, shared = pair(path.stem, pages)
        result["listed"] += 1
        result["candidates"].append({
            "file": path.name, "name": fields.get("name") or path.stem,
            "type": kind,
            "description": _clip(fields.get("description", "")),
            "page": pages[slug] if slug else None, "shared": shared})
    return result


def main_checkout(root):
    """root's main checkout: the parent of git's common dir, so a linked
    worktree finds the transcripts filed under the main checkout's slug
    (#710). root itself when git cannot say (not a repo, no git), when
    it already is the main checkout, and in a submodule, whose git dir
    is its common dir (#1862)."""
    root = Path(root).absolute()
    try:
        out = cli.runner("git")(["-C", str(root), "rev-parse",
                                 "--path-format=absolute",
                                 "--git-dir", "--git-common-dir"]).stdout
    except cli.CLI_FAILURES:
        return root
    lines = out.splitlines()
    if len(lines) != 2 or lines[0] == lines[1]:
        return root
    main = Path(lines[1].strip()).parent
    return root if main == root.resolve() else main


def _pages(root, kb_dir):
    """Page slug -> repo-relative path for the pages under kb_dir; empty
    when there is no kb_dir or no directory there."""
    if kb_dir is None:
        return {}
    folder = Path(root) / kb_dir
    return {path.stem: (Path(kb_dir) / path.name).as_posix()
            for path in sorted(folder.glob("*.md"))} if folder.is_dir() \
        else {}


def harvest(root, projects=None, days=None, session=None, now=None,
            memory=False, kb_dir=None):
    """(result, problems): the candidates in root's transcripts and, with
    memory, its auto-memory entries paired with the pages in kb_dir."""
    projects = Path(projects) if projects else projects_dir()
    checkout = main_checkout(root)
    dirs = project_dirs(checkout, projects)
    if not dirs:
        return None, [f"{LABEL}: no Claude Code transcripts for {root}"
                      f" under {projects} (looked for {slug(checkout)})"]
    main_dir = next((d for d in dirs if d.name in (slug(checkout),
                                                   legacy_slug(checkout))),
                    projects / slug(checkout))
    memory_dir = main_dir / MEMORY_DIR
    if memory and not memory_dir.is_dir():
        return None, [f"{LABEL}: no memory directory at {memory_dir}"]
    paths = select(dirs, days, session, time.time() if now is None else now)
    if session is not None and not paths:
        return None, [f"{LABEL}: no session transcript {session!r} in"
                      f" {dirs[0]}"]
    result, problems = mine(paths)
    result["scanned"]["dirs"] = [str(d) for d in dirs]
    if memory:
        result["memory"] = memory_candidates(memory_dir,
                                             _pages(root, kb_dir))
    return result, problems


USAGE = ("usage: python3 tools/kb.py harvest [root] [--days N]"
         " [--session ID] [--projects-dir DIR] [--memory] [--summary]")


def _checks(found):
    """[(check, attempts, arcs)] over the arcs, most attempts first."""
    groups = {}
    for arc in found:
        attempts, count = groups.get(arc["check"], (0, 0))
        groups[arc["check"]] = (attempts + arc["attempts"], count + 1)
    return sorted(((check, a, n) for check, (a, n) in groups.items()),
                  key=lambda row: (-row[1], -row[2], row[0]))


def summary(result, top=SUMMARY_TOP):
    """The plain-text digest of a harvest result, as lines: the
    recurring errors by count and the checks by failed attempts, top
    `top` of each, the human-turn counts, and the project directories
    as a count rather than a list."""
    scanned = result["scanned"]
    lines = [f"{LABEL}: {scanned['transcripts']} transcript(s) in"
             f" {len(scanned.get('dirs', []))} project dir(s),"
             f" {scanned['skipped_lines']} skipped line(s)",
             "recurring errors, most frequent first:"]
    lines += [f"  {g['count']} in {g['sessions']} session(s):"
              f" {g['tool']}: {g['error']} (e.g. {g['example']})"
              for g in result["recurring_errors"][:top]] or ["  none"]
    lines.append("checks with the most failed attempts before a pass:")
    lines += [f"  {attempts} attempt(s) over {count} arc(s): {check}"
              for check, attempts, count in _checks(result["arcs"])[:top]] \
        or ["  none"]
    kinds = [t["kind"] for t in result["human_turns"]]
    lines.append(f"human turns: {kinds.count('correction')} correction(s),"
                 f" {kinds.count('answer')} free-text answer(s);"
                 f" {len(result['question_answers'])} question-tool"
                 " answer(s), listed apart")
    return lines


def _options(argv):
    """(root, options, problems) from harvest's own arguments."""
    root, options, problems, rest = None, {}, [], list(argv)
    flags = {"--days": "days", "--session": "session",
             "--projects-dir": "projects"}
    while rest:
        arg = rest.pop(0)
        if arg == "--memory":
            options["memory"] = True
        elif arg == "--summary":
            options["summary"] = True
        elif arg in flags and rest:
            options[flags[arg]] = rest.pop(0)
        elif arg.startswith("-"):
            return None, None, [USAGE]
        elif root is not None:
            return None, None, [USAGE]
        else:
            root = arg
    root = "." if root is None else root
    days = options.get("days")
    if days is not None:
        if not (days.isascii() and days.isdigit() and int(days) > 0):
            problems.append(f"{LABEL}: --days must be a positive whole"
                            f" number, got {days!r}")
        else:
            options["days"] = int(days)
    return root, options, problems


def main(argv, kb_dir=None):
    """`kb.py harvest ...`: candidates as JSON (on --summary, the
    plain-text digest and the problem count), or problem strings.
    kb_dir is the page directory kb.py owns, for memory pairing."""
    if argv in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    root, options, problems = _options(argv)
    if root is None:
        print(problems[0])
        return 2
    if problems:
        return cli.report(LABEL, problems)
    brief = options.pop("summary", False)
    result, problems = harvest(root, kb_dir=kb_dir, **options)
    if problems and result is None:
        return cli.report(LABEL, problems)
    if brief:
        for line in summary(result):
            print(line)
        return cli.report(LABEL, problems)
    if problems:
        # One unreadable transcript (often the session still being
        # written) no longer hides what the others found: the JSON
        # carries its problems, and the exit says some were not read.
        print(json.dumps({**result, "problems": problems}, indent=2))
        return 1
    print(json.dumps(result, indent=2))
    return 0
