#!/usr/bin/env python3
"""spec-lint: validate lightweight living product specs under docs/spec/.

Checks the shape, naming, section structure, requirement-to-test links,
and UTF-8 byte budget defined by ADR-0146. Strictly opt-in: a repo with
no docs/spec/ directory reports zero problems and exits 0.

  python3 tools/spec_lint.py [root]
"""
import re
import sys
from pathlib import Path

import cli
from knowledge_plane import unfenced

LABEL = "spec-lint"
BYTE_BUDGET = 16384
REQUIRED_SECTIONS = ("Current shipped behavior", "Invariants", "Requirements")

KEBAB_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SECTION_HEADING = re.compile(r"^##\s+(.+?)\s*#*\s*$")
REQ_LINE = re.compile(
    r"^(?:[-*+]\s+|#{3,6}\s+)(?:\*\*)?(REQ-[A-Za-z0-9_-]*)(?:\*\*)?(?=$|[\s:.,;—–-])"
)
VALID_REQ_ID = re.compile(r"^REQ-(?:[A-Z][A-Z0-9]*-)*\d+$")
CODE_OR_LINK = re.compile(r"`([^`\n]+)`|\[[^\]]*\]\(([^)\s]+)\)")
TEST_PATH = re.compile(
    r"(?:^|/)(?:tests?|__tests__)/[^/\s]+"
    r"|(?:\.(?:test|spec)\.[A-Za-z0-9]+$)"
    r"|(?:_test\.[A-Za-z0-9]+$)"
    r"|(?:^|/)test_[^/\s]+\.[A-Za-z0-9]+$"
)
USAGE = "spec-lint: usage: python3 tools/spec_lint.py [root]"


def _links_automated_test(entry_text):
    """True when ENTRY_TEXT cites a safe repo-relative automated test path."""
    for code, link in CODE_OR_LINK.findall(entry_text):
        raw = (code or link).strip()
        target = raw.split("#", 1)[0].split("?", 1)[0].split("::", 1)[0]
        if not target or target.startswith("/") or ".." in Path(target).parts:
            continue
        if TEST_PATH.search(target):
            return True
    return False


def _validate_content(rel, text):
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

    req_lines = section_lines.get("requirements", [])
    entries = []
    active = None
    for lineno, line in req_lines:
        match = REQ_LINE.match(line)
        if match:
            if active is not None:
                entries.append(active)
            active = [lineno, match.group(1), line]
            continue
        if active is not None:
            if line.strip() and (line.startswith(" ") or line.startswith("\t")):
                active[2] += " " + line.strip()
            else:
                entries.append(active)
                active = None
    if active is not None:
        entries.append(active)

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
        if not _links_automated_test(entry_text):
            problems.append(
                f"{LABEL}: {rel}:{lineno}: requirement {req_id} "
                "links no automated test path"
            )
    return problems


def _check_spec_file(path, rel):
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
    problems.extend(_validate_content(rel, text))
    return problems


def check_specs(root):
    """Problem strings for docs/spec/ under ROOT (empty when absent)."""
    root = Path(root)
    if not root.is_dir():
        return [f"{LABEL}: {root} is not a directory"]
    spec_dir = root / "docs" / "spec"
    if not spec_dir.exists():
        return []
    if not spec_dir.is_dir():
        return [f"{LABEL}: docs/spec is not a directory"]

    problems = []
    for path in sorted(spec_dir.rglob("*")):
        rel_spec = path.relative_to(spec_dir)
        parts = rel_spec.parts
        rel = f"docs/spec/{rel_spec.as_posix()}"
        if path.is_dir():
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
        problems.extend(_check_spec_file(path, rel))
    return problems


def main(argv):
    """CLI entry: validate docs/spec/ under [root] (default '.')."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    if len(argv) > 1 or (argv and argv[0].startswith("-")):
        print(USAGE)
        return 2
    root = argv[0] if argv else "."
    return cli.report(LABEL, check_specs(root))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
