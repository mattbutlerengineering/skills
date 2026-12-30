#!/usr/bin/env python3
"""spec-lint: validate lightweight living product specs under docs/spec/.

Checks the shape, naming, section structure, requirement-to-test links
(at least one cited test must exist), and UTF-8 byte budget defined by ADR-0146. Strictly opt-in: a repo with
no docs/spec/ directory reports zero problems and exits 0.

  python3 tools/spec_lint.py [root]
"""
import re
import sys
from pathlib import Path
from urllib.parse import unquote

import cli
from knowledge_plane import link_target_problem, refused, unfenced

LABEL = "spec-lint"
BYTE_BUDGET = 16384
REQUIRED_SECTIONS = ("Current shipped behavior", "Invariants", "Requirements")

# What a system or an editor leaves beside a file: .DS_Store, ._a.md,
# .a.md.swp, a.md~, #a.md#. Hidden folders are no products either.
LEFTOVER = re.compile(r"\.|.*~$|#.*#$")
KEBAB_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SECTION_HEADING = re.compile(r"^##\s+(.+?)\s*#*\s*$")
# A list item of any marker, depth or checkbox, a ### heading, or a table
# row, that opens with a REQ- id, which may be a link, but not to a heading
# of the same file (`(#req-001)`), as in an index. An item this misses would
# go unchecked in silence.
REQ_LINE = re.compile(
    r"^(?:(?P<indent>\s*)(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?|(?P<heading>#{3,6})\s+|(?P<row>\|)\s*)"
    r"(?![*_`]*\[[^\]]*\]\(#)[*_`\[]*(?P<id>REQ-(?:[A-Za-z0-9-]|_(?!_))*)[*_`]*(?:\](?:\([^)\s]*\))?[*_`]*)?(?=$|[\s:.,;|—–-])"
)
# A nested bullet defines a requirement when a colon follows its id, past
# any markup and a parenthesis; otherwise it refers to one.
DEFINES = re.compile(r"[*_`\]]*\s*(?:\([^)]*\)[*_`\s]*)?:")
VALID_REQ_ID = re.compile(r"^REQ-(?:[A-Z][A-Z0-9]*-)*\d+$")
CODE_OR_LINK = re.compile(r"`([^`\n]+)`|\[[^\]]*\]\(([^)\s]+)\)")
TEST_PATH = re.compile(
    r"(?:^|/)(?:tests?|__tests__)/[^/\s]+"
    r"|(?:\.(?:test|spec)\.[A-Za-z0-9]+$)"
    r"|(?:_(?:test|spec)\.[A-Za-z0-9]+$)"
    r"|(?:^|/)test_[^/\s]+\.[A-Za-z0-9]+$"
)
# The names other runners go by. A test plan, a CI workflow or a report may
# carry one too (`docs/test-plan.md`), so these need a code file.
CODE = (r"(?=.*\.(?:py|rb|php|go|rs|java|kts?|groovy|scala|swift|cs|fs|vb|hs|mm?"
        r"|c|cc|cpp|dart|exs?|lua|sh|[cm]?[jt]sx?)$)")
CODE_TEST_PATH = re.compile(
    rf"^{CODE}(?:.*/)?(?:(?:[^/\s]+[-_.])?[Tt]ests?|[^/\s]*[A-Za-z0-9]Tests?|__(?:tests|specs)__|e2e)/"
    rf"|^{CODE}(?:.*/)?tests?(?:[-_][^/\s]+)?\.\w+$"
    rf"|^{CODE}.*(?:-test|-spec|\.cy|\.e2e|\.test-d|[A-Za-z0-9](?:Tests?|Spec))\.\w+$"
    r"|[a-z0-9]IT\.(?:java|kt|groovy|scala)$"
    r"|^(?=.*\.rb$)(?:.*/)?spec/|^(?=.*\.t$)(?:.*/)?t/|/[^/\s]*\.(?:feature|bats)$"
)
# What separates the words of a quoted command or a list of paths; a brace
# list (`{web,api}`) is part of its word.
WORD_BREAK = re.compile(r"[\s,;'\"=]+(?![^{}]*\})")
WILDCARD = re.compile(r"[*?\[{]")
HEADING = re.compile(r"^(#{1,6})\s")
USAGE = "spec-lint: usage: python3 tools/spec_lint.py [root]"


def _test_path(cited):
    """The safe repo-relative test path CITED names, without its anchor,
    line number or test id, or None. No test path holds a colon, so a URL
    is cut to its scheme and is none."""
    target = cited.split("#", 1)[0].split(":", 1)[0]
    if not target or target.startswith("/") \
            or ".." in Path(target).parts or not (
                TEST_PATH.search(target) or CODE_TEST_PATH.search(target)):
        return None
    return target


def _is_dir(path):
    try:
        return path.is_dir()
    except OSError:  # a word too long to be a file name
        return False


def _exists(root, target):
    """True when TARGET names something under ROOT, case included. A
    pattern is judged by the directory before its first wildcard, since
    runners disagree on what one matches; brackets in a folder that is
    there (`app/[id]/`) are its name, not a pattern."""
    path = root / target
    try:
        if link_target_problem(root, path) is None and path.exists():
            return True
    except OSError:
        return False
    wildcard = WILDCARD.search(target)
    if not wildcard or (_is_dir(path.parent)
                        and not WILDCARD.search(path.name)):
        return False
    return _is_dir(root / target[:wildcard.start()].rpartition("/")[0])


def _in_a_package(root, target):
    """True when TARGET exists one or two directories down: a workspace
    command (`pnpm --filter web test ...`) names its package, not the
    package's directory."""
    return any(_exists(package, target)
               for down in ("*/", "*/*/") for package in root.glob(down)
               if "node_modules" not in package.parts and _is_dir(package))


def _word(text):
    """TEXT without the parentheses of a subshell around it; balanced ones
    (`app/(shop)/`) are part of a path."""
    while text.endswith(")") and text.count(")") > text.count("("):
        text = text[:-1]
    while text.startswith("(") and text.count("(") > text.count(")"):
        text = text[1:]
    return text


def _cited_tests(root, entry_text):
    """(cited, found): the test paths ENTRY_TEXT cites, and whether any
    exists. A span is read whole, since a path may hold spaces, then word
    by word, as a command; a command's paths may also be relative to a
    directory it names (`cd packages/web && ...`)."""
    cited = []
    for code, link in CODE_OR_LINK.findall(entry_text):
        span = code or unquote(link)
        whole = _test_path(span)
        if whole and _exists(root, whole):
            return [whole], True
        words = [word for word in map(_word, WORD_BREAK.split(span))
                 if word]
        bases = [root] + [
            root / word for word in words if not word.startswith("/")
            and ".." not in Path(word).parts and _is_dir(root / word)]
        for target in filter(None, map(_test_path, words)):
            if any(_exists(base, target) for base in bases) or (
                    len(words) > 1 and _in_a_package(root, target)):
                return [target], True
            cited.append(target)
    return list(dict.fromkeys(cited)), False


def _entries(lines):
    """[[lineno, id, text]] for each requirement. A list item runs on
    through blank and indented lines; a heading runs to the next heading
    of its level or requirement. A nested bullet that refers to a
    requirement, or repeats the id of one listed at the top level, stays
    in the entry around it. So is a table row of one that is listed, or
    below a heading that is one."""
    found = [match for _, line in lines if (match := REQ_LINE.match(line))]
    top = {match["id"] for match in found if not match["indent"] and not match["row"]}
    listed = {match["id"] for match in found if not match["row"]}
    entries, active, level = [], None, 0
    for lineno, line in lines:
        match = REQ_LINE.match(line)
        if match and match["row"] and (match["id"] in listed or active and level):
            match = None
        if match and (not match["indent"] or (
                match["id"] not in top
                and DEFINES.match(line, match.end("id")))):
            active, level = [lineno, match["id"], line], len(
                match["heading"] or "")
            entries.append(active)
            continue
        if active is None or not line.strip():
            continue
        heading = HEADING.match(line)
        if (not heading or len(heading[1]) > level) if level \
                else line[0] in " \t":
            active[2] += " " + line.strip()
        else:
            active = None
    return entries


def _validate_content(root, rel, text):
    """Problem strings for one decoded capability spec."""
    problems = []
    headings = {}
    section_lines = {}
    current = None
    for lineno, line in unfenced(text.splitlines()):
        match = SECTION_HEADING.match(line)
        if match:
            name = " ".join(match.group(1).split())
            key = name.lower()
            headings.setdefault(key, name)
            current = key
            section_lines.setdefault(current, [])
            continue
        if current is not None:
            section_lines[current].append((lineno, line))

    for required in REQUIRED_SECTIONS:
        if required.lower() not in headings:
            problems.append(
                f"{LABEL}: {rel}: missing required section '## {required}'"
            )

    if "requirements" not in headings:
        return problems

    entries = _entries(section_lines["requirements"])
    if not entries:
        problems.append(
            f"{LABEL}: {rel}: '## Requirements' lists no REQ- entries"
        )
        return problems

    seen_ids = set()
    for lineno, req_id, entry_text in entries:
        if not VALID_REQ_ID.match(req_id):
            problems.append(
                f"{LABEL}: {rel}:{lineno}: invalid requirement ID {req_id!r} "
                "(expected e.g. REQ-001 or REQ-AREA-001)"
            )
            continue
        if req_id in seen_ids:
            problems.append(
                f"{LABEL}: {rel}:{lineno}: duplicate requirement ID {req_id!r}"
            )
        seen_ids.add(req_id)
        cited, found = _cited_tests(root, entry_text)
        if not cited:
            problems.append(
                f"{LABEL}: {rel}:{lineno}: requirement {req_id} "
                "links no automated test path"
            )
        elif not found:
            problems.append(
                f"{LABEL}: {rel}:{lineno}: requirement {req_id} cites no "
                f"test that exists: {', '.join(cited)}"
            )
    return problems


def _check_spec_file(root, path, rel):
    """Size, UTF-8 decoding, and content problems for one capability spec."""
    try:
        raw = path.read_bytes()
    except OSError as err:
        return [f"{LABEL}: cannot read {rel}: {err}"]
    problems = []
    if len(raw) > BYTE_BUDGET:
        problems.append(
            f"{LABEL}: {rel}: {len(raw)} bytes, over the "
            f"{BYTE_BUDGET}-byte UTF-8 budget"
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as err:
        return [f"{LABEL}: cannot read {rel}: {err}"]
    problems.extend(_validate_content(root, rel, text))
    return problems


def check_specs(root):
    """Problem strings for docs/spec/ under ROOT (empty when absent)."""
    root = Path(root)
    if not root.is_dir():
        return [f"{LABEL}: {root} is not a directory"]
    spec_dir = root / "docs" / "spec"
    for folder in (spec_dir.parent, spec_dir):
        err = refused(folder, listing=folder == spec_dir)
        if err:
            return [f"{LABEL}: cannot open {folder.relative_to(root).as_posix()}: {err}"]
    if not spec_dir.exists():
        return []
    if not spec_dir.is_dir():
        return [f"{LABEL}: docs/spec is not a directory"]

    problems, closed = [], set()
    for path in sorted(spec_dir.rglob("*")):
        if closed.intersection(path.parents):
            continue
        rel_spec = path.relative_to(spec_dir)
        parts = rel_spec.parts
        if any(map(LEFTOVER.match, parts)):
            continue
        rel = f"docs/spec/{rel_spec.as_posix()}"
        if path.is_dir():
            err = refused(path)
            if err:
                closed.add(path)
                problems.append(f"{LABEL}: cannot open {rel}: {err}")
            if len(parts) > 1:
                problems.append(
                    f"{LABEL}: {rel}: invalid nesting depth "
                    "(expected docs/spec/<product>/<capability>.md)"
                )
            elif not KEBAB_NAME.match(parts[0]):
                problems.append(
                    f"{LABEL}: {rel}: invalid product name {parts[0]!r} "
                    "(expected lowercase kebab-case)"
                )
            continue
        if len(parts) != 2:
            problems.append(
                f"{LABEL}: {rel}: expected docs/spec/<product>/<capability>.md"
            )
            continue
        product, filename = parts
        if not KEBAB_NAME.match(product):
            problems.append(
                f"{LABEL}: {rel}: invalid product name {product!r} "
                "(expected lowercase kebab-case)"
            )
        if not filename.endswith(".md"):
            problems.append(
                f"{LABEL}: {rel}: expected .md capability spec"
            )
            continue
        stem = filename[:-3]
        if not KEBAB_NAME.match(stem):
            problems.append(
                f"{LABEL}: {rel}: invalid capability filename {filename!r} "
                "(expected lowercase kebab-case .md)"
            )
            continue
        problems.extend(_check_spec_file(root, path, rel))
    return problems


def main(argv):
    """CLI entry: validate docs/spec/ under [root] (default: the project around the working directory)."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    if len(argv) > 1 or (argv and argv[0].startswith("-")):
        print(USAGE)
        return 2
    root = argv[0] if argv else cli.project_root("docs/spec")
    return cli.report(LABEL, check_specs(root))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
