#!/usr/bin/env python3
"""review-preflight: deterministic pre-pass for the review skill over a git diff.

Classifies domain passes, checks ADR Decision immutability, filters
docs/standards.json, flags skipped/stale tests, checks lean: markers,
and scans Interface and Migrations diffs. Stdlib only, portable.
"""
import json
import re
import sys
from pathlib import Path

import cli
import fast_path
import knowledge_plane as kp
import lean_markers

LABEL = "review-preflight"
USAGE = (f"{LABEL}: usage: python3 tools/review_preflight.py <base> [head]"
         " [--root DIR] [--run-dir DIR] [--json]")

_PAYMENTS_TOKENS = (
    "payment", "stripe", "checkout", "billing", "invoice", "charge",
    "refund", "deposit", "payout", "subscription", "webhook",
)
_MIGRATION_MARKERS = (
    "migrations/", "migrate/", "alembic/versions/",
    "schema.prisma", "db/schema.rb", "structure.sql",
)
_DEP_NAMES = {
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "bun.lock", "bun.lockb", "pyproject.toml", "poetry.lock", "uv.lock",
    "go.mod", "go.sum", "cargo.toml", "cargo.lock", "gemfile", "gemfile.lock",
    "pom.xml", "build.gradle", "build.gradle.kts", "libs.versions.toml",
    "composer.json", "composer.lock", "packages.lock.json",
}
_UI_EXTS = (
    ".tsx", ".jsx", ".vue", ".svelte", ".astro", ".css", ".scss", ".sass",
    ".less", ".html", ".htm", ".erb", ".hbs", ".ejs", ".njk", ".twig",
    ".liquid", ".jinja", ".jinja2", ".pug", ".cshtml", ".razor",
)
_TEST_FILE = re.compile(r"(?:^|/)(?:test_[^/]+|[^/]+_test\.[^/]+|[^/]+\.(?:test|spec)\.[^/]+)$")
_SKIP_TEST = re.compile(
    r"@unittest\.skip\b|\.skipTest\(|@pytest\.mark\.skip\b|\bit\.skip\(|\btest\.skip\(|\bxit\(|\bxdescribe\(|except\s+AssertionError\b"
)
_LEAN_COMMENT = re.compile(r"(?:#|//|/\*)\s*lean:\s*(.*)", re.IGNORECASE)
_LEAN_TRIGGER = lean_markers._TRIGGER_WORDS
_INTERFACE_DROPPED = (
    "aria-label", "alt=", ":focus-visible", "outline", "tabindex",
    "prefers-reduced-motion", "margin-inline", "padding-inline",
    "inset-inline", "border-inline", "lang=", "dir=", "var(--",
)
_INTERFACE_ADDED_BAD = re.compile(r"outline\s*:\s*(?:none|0)\b|tabindex\s*=\s*[\"'][1-9]", re.IGNORECASE)
_MIGRATION_BAD = (
    (re.compile(r"\bDROP\s+TABLE\b", re.IGNORECASE), "destructive DROP TABLE"),
    (re.compile(r"\bDROP\s+COLUMN\b", re.IGNORECASE), "destructive DROP COLUMN"),
    (re.compile(r"\bTRUNCATE\b", re.IGNORECASE), "destructive TRUNCATE"),
    (re.compile(r"\bON\s+DELETE\s+CASCADE\b", re.IGNORECASE), "ON DELETE CASCADE"),
    (re.compile(r"\bCREATE\s+INDEX\b(?!.*\bCONCURRENTLY\b)", re.IGNORECASE), "CREATE INDEX without CONCURRENTLY"),
)
_ADD_NOT_NULL = re.compile(r"\bADD\s+COLUMN\b.*\bNOT\s+NULL\b(?!.*\bDEFAULT\b)", re.IGNORECASE)
_DELETE_NO_WHERE = re.compile(r"\bDELETE\s+FROM\b(?!.*\bWHERE\b)", re.IGNORECASE)
_HUNK_HEADER = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")


def classify_domains(paths):
    """Return {pass_name: [matching paths]} for Payments, Migrations, Dependencies, Interface."""
    found = {"Payments": [], "Migrations": [], "Dependencies": [], "Interface": []}
    for path in paths:
        low = path.lower()
        name = low.rsplit("/", 1)[-1]
        if any(tok in low for tok in _PAYMENTS_TOKENS):
            found["Payments"].append(path)
        if (any(m in low for m in _MIGRATION_MARKERS) or low.endswith(".sql")
                or "liquibase" in low):
            found["Migrations"].append(path)
        if (name in _DEP_NAMES or name.startswith(("requirements", "pipfile"))
                or low.endswith(".csproj")):
            found["Dependencies"].append(path)
        if low.endswith(_UI_EXTS) and not low.endswith((".min.css", ".min.html")):
            found["Interface"].append(path)
    return {k: v for k, v in found.items() if v}


def _check_adr_rewrites(root, base, head, paths, git):
    problems = []
    modified_adrs = []
    try:
        out = git(["-C", str(root), "diff", "--name-only", "-z", "--diff-filter=M",
                   f"{base}...{head}", "--", "docs/adr/"]).stdout
        modified_adrs = [p for p in out.split("\0") if p and kp.adr_file_number(Path(p).name)]
    except cli.CLI_FAILURES:
        return problems
    for rel in modified_adrs:
        try:
            old_text = git(["-C", str(root), "show", f"{base}:{rel}"]).stdout
            diff_text = git(["-C", str(root), "diff", "-U0", f"{base}...{head}", "--", rel]).stdout
        except cli.CLI_FAILURES:
            continue
        lines = old_text.splitlines()
        in_dec = False
        dec_range = set()
        for idx, line in enumerate(lines, 1):
            if line.startswith("## "):
                in_dec = line[3:].strip().lower().startswith("decision")
                continue
            if in_dec:
                dec_range.add(idx)
        for dline in diff_text.splitlines():
            m = _HUNK_HEADER.match(dline)
            if not m:
                continue
            start, count = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            touched = set(range(start, start + max(count, 1)))
            if touched & dec_range:
                problems.append(
                    f"{LABEL}: {rel} modifies existing ## Decision section (ADRs are never rewritten — supersede instead)"
                )
                break
    return problems


def _load_standards(root, paths):
    std_path = Path(root) / "docs" / "standards.json"
    if not std_path.is_file():
        return []
    data, problem = cli.read_file(std_path, "docs/standards.json", list)
    if problem or data is None:
        raw, p2 = cli.read_file(std_path, "docs/standards.json", dict)
        if p2 or not isinstance(raw, dict):
            return []
        data = raw.get("standards", [])
    if not isinstance(data, list):
        return []
    domains = {"all"}
    for p in paths:
        if p.startswith(("skills/", "docs/pipeline-protocol.md")):
            domains.update(("pipeline", "docs"))
        if p.startswith("evals/"):
            domains.add("eval")
    selected = []
    for item in data:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status", "")).lower()
        if status not in ("enforced", "advisory"):
            continue
        dom = str(item.get("domain", "all")).lower()
        if dom in domains or "all" in dom or not item.get("domain"):
            selected.append({
                "id": item.get("id") or item.get("slug"),
                "status": status,
                "domain": dom,
                "statement": item.get("statement") or item.get("text", ""),
            })
    return selected


def _scan_added_lines(diff_text):
    """Yield (current_file, added_line_text)."""
    cur = None
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:]
        elif line.startswith("+") and not line.startswith(("+++ b/", "+++ /dev/null")):
            yield cur, line[1:]


def _scan_removed_lines(diff_text):
    """Yield (current_file, removed_line_text)."""
    cur = None
    for line in diff_text.splitlines():
        if line.startswith("--- a/"):
            cur = line[6:]
        elif line.startswith("-") and not line.startswith(("--- a/", "--- /dev/null")):
            yield cur, line[1:]


def _check_stale_verification(root, run_dir, base, head, git):
    if not run_dir:
        return []
    ver_path = Path(run_dir) / "verification.md"
    if not ver_path.is_file():
        return []
    rel_ver = ver_path.resolve().relative_to(Path(root).resolve()).as_posix()
    try:
        log_out = git(["-C", str(root), "log", "--format=%H", "-n", "1", "--", rel_ver]).stdout.strip()
        if not log_out:
            return []
        later = git(["-C", str(root), "diff", "--name-only", f"{log_out}..{head}"]).stdout
    except cli.CLI_FAILURES:
        return []
    code_changes = [p for p in later.splitlines() if p.strip() and not p.startswith("docs/")]
    if code_changes:
        return [
            f"{LABEL}: stale-verification gap: {len(code_changes)} non-doc file(s) changed since {rel_ver} was last committed"
        ]
    return []


def run(base, head="HEAD", root=".", run_dir=None, git=None):
    """(model, problems, exit_code)."""
    root = Path(root).resolve()
    git = git or cli.runner("git")
    paths, prob = fast_path.changed_paths(lambda args: git(["-C", str(root), *args]), base, head)
    if prob:
        return None, [prob.replace("fast-path:", f"{LABEL}:", 1)], 2
    domains = classify_domains(paths)
    standards = _load_standards(root, paths)
    problems = []
    problems.extend(_check_adr_rewrites(root, base, head, paths, git))
    problems.extend(_check_stale_verification(root, run_dir, base, head, git))
    try:
        full_diff = git(["-C", str(root), "diff", "-U0", "-M", f"{base}...{head}"]).stdout
    except cli.CLI_FAILURES as err:
        return None, [f"{LABEL}: git diff failed: {cli.detail(err)}"], 2
    for fpath, text in _scan_added_lines(full_diff):
        if fpath and _TEST_FILE.search(fpath) and _SKIP_TEST.search(text):
            problems.append(f"{LABEL}: broken-verification gap in {fpath}: {text.strip()[:80]}")
        lm = _LEAN_COMMENT.search(text)
        if lm and fpath and not fpath.endswith(".md"):
            if not _LEAN_TRIGGER.search(lm.group(1)):
                problems.append(f"{LABEL}: lean: marker in {fpath} lacks trigger/upgrade clause: {lm.group(1).strip()[:80]}")
    if "Interface" in domains:
        try:
            ui_diff = git(["-C", str(root), "diff", "-U0", "-M", f"{base}...{head}", "--", *domains["Interface"]]).stdout
            for fpath, text in _scan_removed_lines(ui_diff):
                low = text.lower()
                for sig in _INTERFACE_DROPPED:
                    if sig in low:
                        problems.append(f"{LABEL}: interface signal removed in {fpath}: '{sig}'")
                        break
            for fpath, text in _scan_added_lines(ui_diff):
                if _INTERFACE_ADDED_BAD.search(text):
                    problems.append(f"{LABEL}: interface anti-pattern added in {fpath}: {text.strip()[:80]}")
        except cli.CLI_FAILURES:
            pass
    if "Migrations" in domains:
        try:
            mig_diff = git(["-C", str(root), "diff", "-U0", f"{base}...{head}", "--", *domains["Migrations"]]).stdout
            for fpath, text in _scan_added_lines(mig_diff):
                for pat, label in _MIGRATION_BAD:
                    if pat.search(text):
                        problems.append(f"{LABEL}: migration hazard in {fpath}: {label}")
                if _ADD_NOT_NULL.search(text):
                    problems.append(f"{LABEL}: migration hazard in {fpath}: ADD COLUMN NOT NULL without DEFAULT")
                if _DELETE_NO_WHERE.search(text):
                    problems.append(f"{LABEL}: migration hazard in {fpath}: DELETE FROM without WHERE")
        except cli.CLI_FAILURES:
            pass
    model = {
        "base": base,
        "head": head,
        "changed_files": len(paths),
        "domains": domains,
        "standards": standards,
        "problems": problems,
    }
    return model, problems, (1 if problems else 0)


def main(argv):
    """`python3 tools/review_preflight.py <base> [head] [--root DIR] [--run-dir DIR] [--json]`."""
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0 if argv else 2
    args = list(argv)
    as_json = "--json" in args
    if as_json:
        args.remove("--json")
    root = "."
    if "--root" in args:
        i = args.index("--root")
        if i + 1 >= len(args):
            print(USAGE)
            return 2
        root = args[i + 1]
        del args[i:i + 2]
    run_dir = None
    if "--run-dir" in args:
        i = args.index("--run-dir")
        if i + 1 >= len(args):
            print(USAGE)
            return 2
        run_dir = args[i + 1]
        del args[i:i + 2]
    if len(args) not in (1, 2):
        print(USAGE)
        return 2
    base = args[0]
    head = args[1] if len(args) == 2 else "HEAD"
    model, problems, code = run(base, head, root=root, run_dir=run_dir)
    if code == 2:
        for p in problems:
            print(p)
        return 2
    if as_json:
        print(json.dumps(model, indent=2))
        return code
    print(f"{LABEL}: {model['changed_files']} file(s) changed ({base}...{head})")
    if model["domains"]:
        print(f"{LABEL}: domain passes: {', '.join(f'{k} ({len(v)})' for k, v in model['domains'].items())}")
    else:
        print(f"{LABEL}: domain passes: none")
    if model["standards"]:
        print(f"{LABEL}: active standards: {len(model['standards'])}")
        for s in model["standards"]:
            print(f"  [{s['status']}] {s['id']}: {s['statement']}")
    return cli.report(LABEL, problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
