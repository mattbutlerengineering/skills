#!/usr/bin/env python3
"""queue-helper: deterministic helpers for implement-queue profiles, verdicts, CI, and batches.

Covers profile validation (deriving canonical keys/hooks from SKILL.md),
reviewer-comment parsing, update-branch parent checks, CI outcome
classification, the changed files a human must merge, and non-overlapping batch planning. Stdlib only, portable.
"""
import difflib
import json
import re
import sys
from pathlib import Path

import cli
import knowledge_plane
import protocol

LABEL = "queue-helper"
USAGE = """queue-helper: usage:
  python3 tools/queue_helper.py check-profile [path] [--skill-root DIR] [--json]
  python3 tools/queue_helper.py parse-verdict [file|-] [--json]
  python3 tools/queue_helper.py check-update-branch <old-head> <new-head> <origin-main> [root]
  python3 tools/queue_helper.py classify-ci [file|-] [--json]
  python3 tools/queue_helper.py held-files [file|-] [--profile PATH] [--count N]
  python3 tools/queue_helper.py batch-plan [file|-] [--priorities p1,p2] [--max N] [--json]"""

_TABLE_ROW = re.compile(r"^\|\s*`([a-z][a-z0-9_-]*)`\s*\|", re.MULTILINE)
_SLUG = re.compile(r"[a-z][a-z0-9_-]*")
# SKILL.md's two profile tables, a key's row, and a value its meaning names.
_PROFILE_TABLES = re.compile(r"Frontmatter keys \(all optional\):(.*?)Hooks \(each(.*?)\*\*Cloud sessions\.\*\*", re.S)
_KEY_ROW = re.compile(r"^\|\s*`([a-z][a-z0-9_-]*)`\s*\|\s*([^|]*?)\s*\|(.*)\|\s*$", re.MULTILINE)
# What a gate path may hold beside plain text.
_GLOB = re.compile(r"(\*\*/|\*\*|\*|\?|\{[^{}]*\})")
_COMMENTS = re.compile(r"(?:<!--(?:(?!-->).)*(?:-->|$)\s*)+")
_NAMED_VALUE = re.compile(r"`([\w-]+)`: ")
# The comment's header lines, bare or in the Markdown people add: a bullet,
# bold, code marks.
_MARKS = r"[*_`]{0,6}"
_HEAD_SHA = re.compile(rf"Head{_MARKS}:{_MARKS}\s*{_MARKS}([0-9a-f]{{7,40}})\b", re.IGNORECASE)
_REV_VERDICT = re.compile(
    rf"reviewer[- ]verdict{_MARKS}:{_MARKS}\s*{_MARKS}(pass|flag|error)\b(?!\s*(?:[|/]|or\b))"
    rf"(?:{_MARKS}\s*\(score\s+([0-9]+(?:\.[0-9]+)?)/10\))?", re.IGNORECASE)
_SPEC_VERDICT = re.compile(
    rf"specialist[- ]verdict\s*(?:\([^()]*\))?{_MARKS}:{_MARKS}\s*{_MARKS}(pass|block)(?:ed)?\b", re.IGNORECASE)
_BULLET = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+")
# All that may follow a verdict on a line with a bullet or emphasis, such as
# the reviewer's name; more makes it a finding that quotes the marker.
_VERDICT_END = re.compile(r"(?:ed)?[*_`]*\s*(?:\([\w-]+(?:(?: and | & |, | )[\w-]+)?\)|[\u2014\u2013-] ?[\w-]+(?: [\w-]+)?)?[*_`.]*\s*")
# Where a verdict comment's header lines end: its first heading or finding.
_HEADER_END = re.compile(r"[ \t]*(?:#{1,6}\s|\*\*|[-*+]\s|\d+[.)]\s|```|~~~|>)")
# The sections of a verdict comment, under any heading or none.
_SECTION = re.compile(r"[*_]*(issues|findings|resolutions|deferred)\b[*_:]*\s*(?:\([^()]*\))?[*_:#\s]*", re.IGNORECASE)
_OTHER_SECTION = re.compile(r"[*_]*(?:resolutions|deferred)\b", re.IGNORECASE)
_FENCE = re.compile(r"\s*(?:`{3,}[^`]*|~{3,}.*)")
_LONG = 300  # no heading, nor a verdict with a bullet or bold, is longer
_NO_ISSUES = ("none", "no issues", "no issues found", "n/a", "nothing")
# `Depends on: #1, #2`, and the Markdown people write around it: bold, no
# colon, linked references, "and", a bullet list on the next lines.
_ISSUE_REF = r"\[?#[0-9]+(?:\]\([^)\n]*\))?"
_DEPENDS_ON = re.compile(
    rf"(?<!not )(?<!n't )(?<!longer )\b(?:Depends on|Blocked by)[*_]*:?[*_]*\s*(?:[-*]\s+)?"
    rf"({_ISSUE_REF}(?:(?:[ \t]*\([^()\n]*\))?"
    rf"(?:\s*,?\s*(?:and|&)\s*|\s*,\s*|\s*\n\s*[-*]\s+|[ \t]+){_ISSUE_REF})*)",
    re.IGNORECASE)
_ISSUE_NUMBER = re.compile(r"#([0-9]+)")
# A backticked path, with an optional :line, :line-line or #L suffix. A name
# with no slash counts only when it looks like a file, not `os.path`.
_FILE_PATH_RE = re.compile(
    r"`(?:\./)?("
    r"[\w.@+()\[\]-]+(?:/[\w.@+()\[\]-]+)+/?"
    r"|[\w.@+-]+/"
    r"|[\w.-]+\.(?:md|py|js|mjs|cjs|jsx|ts|tsx|json|ya?ml|toml|lock|cfg|ini|txt|sh"
    r"|html|css|scss|sql|prisma|go|mod|rs|rb|java|kt|swift|cs|php|vue|svelte)"
    r"|Makefile|Dockerfile|Gemfile"
    r")(?::[0-9]+(?:-[0-9]+)?|#L[0-9]+(?:-L[0-9]+)?)?`")

# Not inside a path or a name: `src/network.ts` is no network failure.
_ENV_PATTERNS = re.compile(
    r"(?:(?<![\w/.-])|(?<=SSL/))(?:timed? ?out|rate[- ]limit(?:ed|ing)?|"
    r"(?:HTTP(?:/[\d.]+)?|status(?: code)?|error)[: ]+(?:429|5\d\d)|"
    r"50[234] (?:Bad Gateway|Service|Gateway)|"
    r"network(?:-related)?|ECONNRESET|ETIMEDOUT|TLS|DNS|registry unavailable|"
    r"runner lost|permission denied|resource not accessible|missing token|"
    r"could not resolve host|service unavailable)(?![\w/-]|\.\w)",
    re.IGNORECASE,
)
# An outage by name, which outweighs the words below that end any failed step.
_OUTAGE = re.compile(
    r"(?<![\w/.-])(?:ECONNRESET|ETIMEDOUT|EAI_AGAIN|npm (?:ERR!|error) code ECONNREFUSED|could not resolve host|"
    r"temporary failure in name resolution|connection reset by peer|RPC failed|GnuTLS recv error|TLS handshake timeout|"
    r"dial tcp\b.{0,200}i/o timeout|no space left on device|toomanyrequests|pull rate limit|"
    r"50[234]\s+(?:Bad Gateway|Service|Gateway)|returned error: (?:429|50[234])|"
    r"\[remote rejected\].{0,200}\(Internal Server Error\)|runner has received a shutdown signal|"
    r"runner lost communication|not acquired by Runner)(?![\w/-]|\.\w)", re.IGNORECASE)
# A failure in the code under test, as its tool reports it.
_PATCH_PATTERNS = re.compile(
    r"\b(?:AssertionError|FAIL(?=:)|(?:Type|Syntax|Name|Import|ModuleNotFound|Key|Value|Attribute|Index|Reference|Range)Error|"
    r"FAIL(?=[ \t]+\S*[/.])|test timed out|tests? failed|could not compile|(?<!attempt )[1-9]\d* (?:tests? )?(?:failing|failed|failures?)|"
    r"Failures: *[1-9]\d*|[1-9]\d* problems? \([1-9]|Found [1-9]\d* errors?\b(?! \(\d+ fixed, 0 remaining)|panicked at|panic(?=:)|"
    r"waiting for expect|error\[E\d+|(?<!\d:)(?<!\d)\d+:\d+:? +error|"
    r"compile error|compilation error|type error|error (?:TS|CS)\d+|expected .{1,200} got|"
    r"[1-9]\d* files? would be reformatted|code style issues|module not found|coverage threshold|merge conflict in|cannot find module|Cannot install with|lockfile (?:needs to be updated|had changes|is not up to date))\b"
    r"|\b[1-9]\d* problem\(s\)|\w:\d+: error:|\.\w{1,5}:\d+:\d+: (?!warning|note|info|hint|help|remark)\S|\bFailed: +[1-9]|^[ \t]{0,20}not ok \d|^Failures:[ \t\r]{0,9}\n\s{0,20}1\)",
    re.IGNORECASE | re.MULTILINE)
# What says that the outage on this line, or one of the two above, was tried again.
_RETRIED = re.compile(
    r"\b(?:will retry|retrying|retries left|before retry|trying again|tries remaining|have been ignored|attempt \d+ failed)\b", re.IGNORECASE)
_STEP_END = re.compile(r"##\[error\]|Process completed with exit code \d")
_STEP_START = re.compile(r"##\[group\]Run ")
# The time, after the job and step in what `gh run view --log` prints.
_STAMP = re.compile(r"^(?:[^\t\n]*\t[^\t\n]*\t)?\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?", re.MULTILINE)
_NEAR_END = 20  # lines; an outage that ends a step is among its last
_FAILED = re.compile(r"\bFAILED\b")
# How a failed step ends whatever the cause, so weaker than a named outage.
_ENDED = re.compile(r"\b(?<!\b0 )(?:failed|exit code 1)\b", re.IGNORECASE)


def _canonical_profile_schema(skill_root):
    """({key: (default, the values its row names)}, [hook], problems)"""
    skill_md = Path(skill_root) / "skills" / "implement-queue" / "SKILL.md"
    text, prob = cli.read_file(skill_md, str(skill_md), str)
    if prob or not text:
        return None, None, [f"{LABEL}: cannot read {skill_md}"]
    tables = _PROFILE_TABLES.search(text)
    if not tables:
        return None, None, [f"{LABEL}: cannot find the key and hook tables in {skill_md}"]
    keys = {name: (default, _NAMED_VALUE.findall(meaning))
            for name, default, meaning in _KEY_ROW.findall(tables[1])}
    return keys, _TABLE_ROW.findall(tables[2]), []


def _meant(name, known, likeness=0.88):
    """The one of KNOWN that NAME was meant as, else None."""
    if len(name) > _LONG:
        return None
    slug = re.sub(r"[\W_]+", "-", name.partition("(")[0].lower()).strip("-").removesuffix("-hook")
    slugs = {one.replace("_", "-"): one for one in known}
    near = difflib.get_close_matches(slug, slugs, 1, likeness)
    return slugs[near[0]] if near else None


def _named_keys(text, fields, keys):
    """Those of FIELDS, read from the profile TEXT, that its writer may have
    meant as keys, and of these the ones surely meant: a comment is none, nor
    a list entry unless it is close to one of KEYS; `goal:speed`, with no
    space, may be an entry that lost its indent."""
    spaced = {line.split(":", 1)[0].strip() for line in text.splitlines() if re.match(r"[^:]*:(?:\s|$)", line)}
    named = sorted(key for key in fields if not key.startswith("#")
                   and (not key.startswith("-") or key in spaced and _meant(key, keys)))
    return named, [key for key in named if key in spaced or _meant(key, keys)]


def _setting_problems(text, body, keys):
    """What is wrong with the settings of the profile TEXT, whose BODY is
    the lines after its frontmatter."""
    fields, problems = protocol.parse_frontmatter(text) or {}, []
    named, sure = _named_keys(text, fields, keys)
    for key in (key for key in named if key not in keys):
        meant = _meant(key, keys)
        problems.append(f"unknown frontmatter key {key!r} (ignored{f'; write {meant!r}' if meant else ''})")
    for key in (key for key in protocol.repeated_keys(text) if key in sure):
        problems.append(f"`{key}` is set more than once: keep one")
    for key, (default, values) in keys.items():
        value = fields.get(key)
        if value is None:
            continue
        if values:
            wanted = None if value in values else " or ".join(f"`{one}`" for one in values)
        else:
            wanted = "a whole number above 0" if default.strip("`").isdigit() \
                and not re.fullmatch(r"0*[1-9]\d*", str(value)) else None
        if wanted:
            shown = f"{key}: {value}" if value else f"{key}:"
            problems.append(f"`{shown}` is not {wanted} (default {default} applies)")
    for _, line, fence in knowledge_plane.fenced(body):
        heading = protocol.HEADING.match(line) if fence is None else None
        if heading and len(heading[1]) > 1:
            break  # `# ...` may be a title, or a comment among the settings
        key = line.split(":", 1)[0].rstrip() if fence is None and ":" in line else None
        if key in keys and key not in fields:
            problems.append(f"`{key}` is set outside the frontmatter, so it is ignored: the file must open"
                            " with `---` and the settings must end with `---`")
    return named, problems


def _hook_sections(body):
    """[(level, title, whether anything is under it, the `##` heading it is
    under)] for BODY's headings."""
    found, holding = [], []  # HOLDING: the sections the next line is under
    for _, line, fence in knowledge_plane.fenced(body):
        if line is None:
            break
        heading = protocol.HEADING.match(line) if fence is None else None
        if heading:
            holding = [section for section in holding if section[0] < len(heading[1])]
        shown = line.strip()
        if shown and not _COMMENTS.fullmatch(shown):
            for section in holding:
                section[2] = True
        if heading:
            found.append([len(heading[1]), re.sub(r"(?<!\s)\s+#+\s*$", "", heading[2].rstrip()), False,
                          next((title for level, title, *_ in holding if level == 2), None)])
            holding.append(found[-1])
    return found


def check_profile(profile_path, skill_root=None):
    """(the profile as data, problems). The settings and headings to correct
    come first, then the hooks it lacks, which only keep their default."""
    skill_root = Path(skill_root) if skill_root else Path(__file__).resolve().parent.parent
    keys, hooks, probs = _canonical_profile_schema(skill_root)
    if probs:
        return None, probs
    path = Path(profile_path)
    text, prob = cli.read_file(path, str(path), str)
    if prob or text is None:
        return None, [f"{LABEL}: missing or unreadable profile {path}"]
    lines = text.splitlines()
    end = protocol.frontmatter_end(lines)
    body = protocol.drop_commented_lines(lines[0 if end is None else end + 1:])
    found_keys, problems = _setting_problems(text, body, keys)
    sections = _hook_sections(body)
    found = list(dict.fromkeys(title for level, title, *_ in sections if level == 2 and _SLUG.fullmatch(title)))
    for level, title, _, above in sections:
        apart = above is not None and "hook" not in above.lower()
        meant = None if (level == 2 and title in hooks) or (level > 2 and apart) else _meant(title, hooks, 0.88 if level == 2 else 1)
        if meant and (level == 2 or meant not in found):
            problems.append(f"unknown hook section '{'#' * level} {title}' (ignored; write '## {meant}')")
        elif level == 2 and _SLUG.fullmatch(title) and title not in hooks:
            problems.append(f"unknown hook section '## {title}' (ignored)")
    for hook in (h for h in found if h in hooks):
        filled = [has for level, title, has, _ in sections if (level, title) == (2, hook)]
        if len(filled) > 1:
            problems.append(f"hook section '## {hook}' is written more than once: keep one")
        elif not filled[0]:
            problems.append(f"hook section '## {hook}' is empty")
    missing_hooks = [h for h in hooks if h not in found]
    problems += [f"missing hook section '## {h}'" for h in missing_hooks]
    return {
        "path": str(path),
        "keys": found_keys,
        "hooks": found,
        "missing_hooks": missing_hooks,
        "unknown_keys": sorted(set(found_keys) - keys.keys()),
        "unknown_hooks": sorted(set(found) - set(hooks)),
    }, [f"{LABEL}: {problem}" for problem in problems]


def _glob(pattern):
    """PATTERN as a regex, else None when it uses more than `*`, `**`, `?`
    and `{a,b}`. A name with no `/` matches at any depth and a directory
    all it holds: when in doubt a file is held."""
    text = pattern.removeprefix("./").strip("/")
    wild = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    parts = []
    for part in _GLOB.split(text):
        if part.startswith("{") and part.endswith("}") and "*" not in part:
            parts.append(f"(?:{'|'.join(map(re.escape, part[1:-1].split(',')))})")
        elif part not in wild and re.search(r"[\[\]{}!\\]", part):
            return None
        else:
            parts.append(wild.get(part) or re.escape(part))
    return re.compile(f"{'' if '/' in text else '(?:.*/)?'}{''.join(parts)}(?:/.*)?", re.IGNORECASE) if text else None


def _changed_files(text, count):
    """(every path the list TEXT names, problem). TEXT is a path a line (or NUL), or
    the pages of the REST file list, whose entries must number COUNT."""
    if not text.lstrip().startswith(("[", "{")):
        paths = [line for line in re.split(r"[\0\r\n]+", text) if line.strip()]
        if any(line.startswith('"') for line in paths):
            return None, "git quoted a path: list the files with `-z` or from the REST list"
        return paths, None if paths else "the list of changed files is empty"
    entries, at, text = [], 0, text.strip()
    try:
        while at < len(text):
            page, at = json.JSONDecoder().raw_decode(text, at)
            entries += page if isinstance(page, list) else [page]
            at += len(text[at:]) - len(text[at:].lstrip())
    except ValueError:
        entries = [{"message": ""}]
    if any(not isinstance(entry, dict) or "message" in entry for entry in entries):
        return None, "the list of changed files is not valid JSON"
    if count is None:
        return None, "pass --count with the PR's `changed_files`"
    if len(entries) != count:
        return None, f"the list has {len(entries)} of the PR's {count} changed files"
    paths = []
    for entry in entries:
        name, old = entry.get("filename"), entry.get("previous_filename")
        if not isinstance(name, str):
            return None, "an entry in the list has no `filename`"
        if entry.get("status") == "renamed" and not old:
            return None, f"{name} was renamed, but its old path is not listed"
        paths += [old, name] if old else [name]
    return paths, None if paths else "the list of changed files is empty"


def held_files(text, profile_path, count=None):
    """(what to print, exit code): 0 when no file a PR changes is one the
    profile's `gate_paths`, else the skill's defaults, leave to a human; 1
    naming each that is; 2 when that cannot be told, which holds it too."""
    paths, problem = _changed_files(text, count)
    if problem:
        return [f"{LABEL}: {problem}"], 2
    keys, _, problems = _canonical_profile_schema(Path(__file__).resolve().parent.parent)
    if problems:
        return problems, 2
    profile, unread = cli.read_file(Path(profile_path), str(profile_path), str)
    if unread:
        return [f"{LABEL}: {unread}"], 2
    default = f"---\ngate_paths: {keys['gate_paths'][0].strip('`')}\n---\n"
    patterns = protocol.frontmatter_list(profile or "", "gate_paths")
    if not patterns and re.search(r"""^[ "'{]*gate[_-]?paths?["']?\s*:""", profile or "", re.MULTILINE | re.IGNORECASE):
        return [f"{LABEL}: the profile writes `gate_paths` where it cannot be read, or empty: run check-profile"], 2
    patterns = patterns or protocol.frontmatter_list(default, "gate_paths")
    gates = {pattern: _glob(pattern) for pattern in patterns}
    if None in gates.values():
        bad = next(pattern for pattern, regex in gates.items() if regex is None)
        return [f"{LABEL}: cannot read the gate path {bad!r}: use only `*`, `**`, `?` and `{{a,b}}`"], 2
    held = [(path, pattern) for path in dict.fromkeys(paths)
            for pattern in [next((p for p, regex in gates.items() if regex.fullmatch(path.removeprefix("./"))), None)]
            if pattern]
    if held:
        return [f"gate-paths: human ({path} matches {pattern})" for path, pattern in held], 1
    return [f"gate-paths: clear ({len(paths)} path(s), {len(gates)} pattern(s))"], 0


def _header_matches(text):
    """[(pattern, match)] for the header lines of a verdict comment."""
    def read(line):
        """(the match a line starts with, whether it has a bullet or bold)"""
        bullet = _BULLET.match(line)
        body = line[bullet.end() if bullet else 0:].lstrip(" \t*_`")
        patterns = (_SPEC_VERDICT,) if bullet else (_HEAD_SHA, _REV_VERDICT, _SPEC_VERDICT)
        match = next(((p, m) for p in patterns if (m := p.match(body))), None)
        return match, bullet, body

    found, lines = [], text.splitlines()
    for line, below in zip(lines, [*lines[1:], ""]):
        match, bullet, body = read(line)
        if match and match[0] is not _HEAD_SHA and body != line.lstrip():
            # A finding that quotes the marker says more, or wraps.
            wraps = bullet and below.strip() and not _HEADER_END.match(below) and not read(below)[0]
            if wraps or len(line) > _LONG or not _VERDICT_END.fullmatch(body, match[1].end()):
                match = None
        if match:
            found.append(match)
        elif _HEADER_END.match(line):
            break
    return found


def _issues(text):
    """The findings under a comment's Issues heading, each whole."""
    issues, level, fence, gap = [], 0, False, True
    for line in text.splitlines():
        if fence and line[:1].strip() and not _FENCE.fullmatch(line):
            fence = False  # a line that leaves the item leaves its fence too
        heading = None if fence else protocol.HEADING.match(line)
        depth, title = (len(heading[1]), heading[2]) if heading else (7, line)
        titled = heading or line.startswith(("*", "_")) or line.rstrip().endswith((":", ")")) or gap
        section = _SECTION.fullmatch(title) if titled and not fence and len(line) <= _LONG else None
        other = not fence and _OTHER_SECTION.match(title) and (
            section or heading or re.fullmatch(r"\*\*[^*]+\*\*:?\s*(?:\([^()]*\))?\s*", line))
        if other:
            section, level = True, 0
        elif section or (heading and re.match(r"issues\b", title, re.IGNORECASE)):
            opens = not section or section[1].lower() in ("issues", "findings")
            level = min(level or depth, depth) if opens else 0  # a subheading leaves the outer one in charge
        elif heading and depth <= level:
            level = 0
        if section or heading or not level or (not fence and not line.strip("-*_ \t")):
            gap = True  # a heading, a blank line or a horizontal rule
            continue
        marker = None if fence else _BULLET.match(line)
        if _FENCE.fullmatch(line, marker.end() if marker else 0):
            fence = not fence
        if marker:
            issues.append([line[marker.end():].strip()])
        elif line.strip() and issues and (fence or not gap or line[0].isspace()):
            issues[-1].append(line.strip())
        else:
            gap = True  # a paragraph that is no finding
            continue
        gap = False
    issues = [" ".join(lines) for lines in issues]
    return [] if len(issues) == 1 and issues[0].lower().rstrip(".") in _NO_ISSUES else issues


def parse_verdict(text):
    """A verdict comment as data. Two reviewer verdicts give the worse one,
    so a comment that says both never reads as a pass."""
    found = _header_matches(text)
    head = next((m[1] for p, m in found if p is _HEAD_SHA), None)
    verdicts = [(m[1].lower(), m[2]) for p, m in found if p is _REV_VERDICT]
    verdict, score = max(verdicts, key=lambda v: ("pass", "flag", "error").index(v[0]), default=(None, None))
    specialists = [m[1].lower() for p, m in found if p is _SPEC_VERDICT]
    result = {
        "head": head,
        "reviewer_verdict": verdict,
        "score": float(score) if score else None,
        "specialist_verdicts": specialists,
        "blocked": "block" in specialists,
        "issues": _issues(text),
    }
    if not result["issues"] and (verdict == "flag" or result["blocked"]):
        result["note"] = "it flags or blocks but no list of issues was found: read the comment for them"
    return result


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
    text = _STAMP.sub("", re.sub(r"\x1b\[[0-9;]*m", "", text))  # colours hide word boundaries
    lines = [line for line in text.splitlines() if line.strip()]
    end = max((at for at, line in enumerate(lines) if _STEP_END.search(line)), default=len(lines) - 1)
    lines = lines[max(end - _NEAR_END, 0):end + 1]
    lines = lines[max((at for at, line in enumerate(lines) if _STEP_START.search(line)), default=0):]
    outage = any(_OUTAGE.search(line) and not _RETRIED.search("\n".join(lines[at:at + 3]))
                 for at, line in enumerate(lines))
    env_hit = outage or bool(_ENV_PATTERNS.search(text))
    patch_hit = bool(_PATCH_PATTERNS.search(text) or _FAILED.search(text)
                     or (not outage and _ENDED.search(text)))
    if env_hit and not patch_hit:
        return {"classification": "environment", "reason": "matched transient/environment failure signals only"}
    if patch_hit and not env_hit:
        return {"classification": "patch", "reason": "matched test/lint/compile failure signals only"}
    if env_hit and patch_hit:
        return {"classification": "ambiguous", "reason": "matched both environment and patch signals (fail closed)"}
    return {"classification": "ambiguous", "reason": "no decisive failure signal matched (fail closed)"}


def _path_overlap(files, claimed):
    """The paths in FILES that CLAIMED also touches; `src/pay/` touches
    everything below it."""
    def touches(a, b):
        return a == b or (a.endswith("/") and b.startswith(a)) or (b.endswith("/") and a.startswith(b))
    return sorted(f for f in files if any(touches(f, c) for c in claimed))


def batch_plan(issues, priorities=(), max_items=3):
    open_nums = {i.get("number") for i in issues if isinstance(i.get("number"), int)}
    prio_map = {p.strip().lower(): idx for idx, p in enumerate(priorities) if p.strip()}

    def prio_key(issue):
        labels = [
            str(lb.get("name") if isinstance(lb, dict) else lb).lower()
            for lb in issue.get("labels") or []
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
        deps = [int(d) for m in _DEPENDS_ON.finditer(body)
                for d in _ISSUE_NUMBER.findall(m.group(1))]
        open_deps = [d for d in deps if d in open_nums]
        if open_deps:
            skipped.append({"number": num, "reason": f"blocked by open dep(s): {open_deps}"})
            continue
        files = set(_FILE_PATH_RE.findall(body))
        overlap = _path_overlap(files, claimed_files)
        if overlap:
            skipped.append({"number": num, "reason": f"file overlap: {overlap}"})
            continue
        if len(selected) >= max_items:
            skipped.append({"number": num, "reason": f"batch full (max {max_items})"})
            continue
        selected.append({"number": num, "title": issue.get("title", ""), "files": sorted(files),
                         "unverified_deps": sorted(set(deps))})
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

    if cmd == "held-files":
        options = {"--profile": ".claude/implement-queue.md", "--count": None}
        for name in options:
            if name in rest:
                i = rest.index(name)
                if i + 1 >= len(rest) or (name == "--count" and not rest[i + 1].isdigit()):
                    print(USAGE)
                    return 2
                options[name] = rest[i + 1]
                del rest[i:i + 2]
        if len(rest) > 1:
            print(USAGE)
            return 2
        text, prob = _read_input(rest[0] if rest else "-")
        if prob or text is None:
            print(f"{LABEL}: {prob or 'no input'}")
            return 2
        count = options["--count"]
        lines, code = held_files(text, options["--profile"], None if count is None else int(count))
        print("\n".join(lines))
        return code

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
        if not isinstance(issues, list) or not all(isinstance(i, dict) for i in issues):
            print(f"{LABEL}: expected a JSON list of issues")
            return 2
        print(json.dumps(batch_plan(issues, priorities=priorities, max_items=max_items), indent=2))
        return 0

    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
