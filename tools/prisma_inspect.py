#!/usr/bin/env python3
"""prisma-inspect: read-only Prisma version, layout, and migration hygiene inspector.

Detects Prisma 5-6 vs 7 CLI flags, package manager, schema/migrations paths,
modified committed migrations, naming drift, unsafe CI commands, and hardcoded
database URLs. Zero database connection required. Stdlib only, portable.
"""
import json
import re
import sys
from pathlib import Path

import cli

LABEL = "prisma-inspect"
USAGE = f"{LABEL}: usage: python3 tools/prisma_inspect.py [root] [--diff-base <ref>] [--json]"

_MAJOR_RE = re.compile(r"(\d+)")
# Prisma's guides start a baseline with `0_`, a squash with twelve zeros.
_MIG_DIR_RE = re.compile(r"(?:\d{14}|0+)_[a-z0-9_]+")
_CONFIG_SCHEMA_RE = re.compile(r"""\bschema\s*:\s*["']([^"']{1,200})["']""")
_CONFIG_MIGRATIONS_RE = re.compile(r"""\bmigrations\s*:\s*\{[^{}]*?\bpath\s*:\s*["']([^"']{1,200})["']""")
_UNSAFE_CI_RE = re.compile(
    r"""(?<![\w-])prisma(?:@[^\s"']+["']?)?\s+(?:migrate\s+(?:dev|reset)|db\s+push)\b""")
# The three ways a Prisma connection URL carries a secret: (host, secret).
_SECRET_URL_RES = (
    re.compile(r"""\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|sqlserver)://(?P<secret>[^/\s"'$]+:[^@\s"'$]+)@(?P<host>[^/\s"'?,]*)"""),
    re.compile(r"""\bsqlserver://(?P<host>[^;\s"'$]*)[^\n"']*?;\s*(?:password|pwd)\s*=\s*(?P<secret>[^;\s"'$]+)""", re.IGNORECASE),
    re.compile(r"""\bprisma(?:\+postgres)?://(?!localhost\b|127\.)(?P<host>[^/\s"'?]*)(?=[/?])[^\s"']*?[?&]api_key=(?P<secret>[^&\s"'$]+)"""),
)
_PLACEHOLDER_RE = re.compile(r"(?i:user:pass)|<[^>]*>|(?:^|:)\[?(?:YOUR|MY)?[-_]*(?:PASSWORD|API_KEY)[-_]*\]?$")
# A name without a dot is a service container of the job.
_LOCAL_HOST_RE = re.compile(r"(?:[\w-]+|127(?:\.\d+){3}|0\.0\.0\.0|\[::1\]|host\.docker\.internal)(?::\d+)?")
_SECRET = "possible hardcoded database URL with credentials"
_LOCK_MANAGERS = (
    ("pnpm-lock.yaml", "pnpm"),
    ("yarn.lock", "yarn"),
    ("bun.lockb", "bun"),
    ("bun.lock", "bun"),
    ("package-lock.json", "npm"),
)


def _config(root):
    """(schema, migrations path) as prisma.config.ts names them, else None."""
    text, _problem = cli.read_file(root / "prisma.config.ts", "prisma.config.ts", str)
    text = re.sub(r"/\*.*?\*/|(?:^|(?<=\s))//[^\n]*", "", text or "", flags=re.S | re.M)
    named, placed = _CONFIG_SCHEMA_RE.search(text), _CONFIG_MIGRATIONS_RE.search(text)
    return named and named[1], placed and placed[1]


def _migrations_dir(root, schema):
    """The migrations directory: where prisma.config.ts puts it, else beside
    the schema (a file, or the directory a split schema is in)."""
    named, placed = _config(root)
    schema = named or schema
    candidates = [placed or "prisma/migrations"]
    if schema and not placed:
        beside = Path(schema).parent if schema.endswith(".prisma") else Path(schema)
        candidates.append((beside / "migrations").as_posix())
    return next((Path(c).as_posix() for c in candidates if (root / c).is_dir()), None)


def _schema_files(root, schema):
    """What says which database to use: prisma.config.ts, and the schema it
    or package.json names (a file, or the directory a split schema is in)."""
    config = "prisma.config.ts"
    named = _config(root)[0] or (schema if schema != config else None)
    found = [config] if schema == config else []
    for place in [named] if named else ["prisma/schema.prisma", "schema.prisma"]:
        if (root / place).is_dir():
            return found + sorted((Path(place) / p.relative_to(root / place)).as_posix() for p in (root / place).rglob("*.prisma")
                                  if "node_modules" not in p.relative_to(root / place).parts)
        if (root / place).is_file():
            return found + [Path(place).as_posix()]
    return found


def _detect_prisma(root):
    pkg = root / "package.json"
    version_raw = None
    major = None
    pkg_data = None
    if pkg.is_file():
        pkg_data, prob = cli.read_file(pkg, "package.json", dict)
        if not prob and isinstance(pkg_data, dict):
            for section in ("devDependencies", "dependencies"):
                deps = pkg_data.get(section)
                if isinstance(deps, dict):
                    for name in ("prisma", "@prisma/client"):
                        if isinstance(deps.get(name), str):
                            version_raw = deps[name]
                            m = _MAJOR_RE.search(version_raw)
                            if m:
                                major = int(m.group(1))
                            break
                if version_raw:
                    break
    dialect = "prisma-7" if (major is not None and major >= 7) else (
        "prisma-5-6" if major is not None else "unknown")
    diff_flags = (
        {"from_schema": "--from-schema", "from_db": "--from-config-datasource"}
        if dialect == "prisma-7"
        else {"from_schema": "--from-schema-datamodel", "from_db": "--from-url"}
    )
    pm = next((name for lock, name in _LOCK_MANAGERS if (root / lock).is_file()), "npm")
    schema_path = None
    if (root / "prisma.config.ts").is_file():
        schema_path = "prisma.config.ts"
    elif isinstance(pkg_data, dict) and isinstance(pkg_data.get("prisma"), dict) and pkg_data["prisma"].get("schema"):
        schema_path = str(pkg_data["prisma"]["schema"])
    elif (root / "prisma" / "schema.prisma").is_file():
        schema_path = "prisma/schema.prisma"
    elif (root / "schema.prisma").is_file():
        schema_path = "schema.prisma"
    return {
        "version_spec": version_raw,
        "major": major,
        "dialect": dialect,
        "diff_flags": diff_flags,
        "package_manager": pm,
        "schema_path": schema_path,
        "migrations_dir": _migrations_dir(root, schema_path),
    }


def _read(root, rel, problems):
    text, problem = cli.read_file(root / rel, rel, str)
    if problem:
        problems.append(f"{LABEL}: {problem}")
    return text or ""


def _has_secret(line, in_ci=False):
    """Whether LINE holds a database URL with credentials. In a CI job those
    of a local host or a service container open a throwaway database."""
    return any(not _PLACEHOLDER_RE.search(m["secret"]) and not (in_ci and _LOCAL_HOST_RE.fullmatch(m["host"]))
               for url in _SECRET_URL_RES for m in url.finditer(line))


def _is_migration(rel):
    return Path(rel).name == "migration.sql"


def _runs(line):
    """A workflow LINE without its comment: a `#` inside quotes starts none."""
    for m in re.finditer(r"(?:^|\s)#", line):
        before = line[:m.start()]
        if before.count('"') % 2 == before.count("'") % 2 == 0:
            return before
    return line


def _in_base(git, root, base, rel):
    """False only when git says REL is not in BASE: such a migration is new
    on this branch, so no shared database has applied it."""
    try:
        return bool(git(["-C", str(root), "ls-tree", "--full-tree", "--name-only", base, "--", rel]).stdout)
    except cli.CLI_FAILURES:
        return True


def _scope(git, root, migrations_dir):
    """What git looks at: ROOT, and the migrations directory when the schema
    puts it elsewhere in the same repository."""
    if migrations_dir:
        placed = (root / migrations_dir).resolve()
        if not placed.is_relative_to(root):
            try:
                top = git(["-C", str(root), "rev-parse", "--show-toplevel"]).stdout.strip()
            except cli.CLI_FAILURES:
                return ["."]
            if placed.is_relative_to(Path(top).resolve()):
                return [".", str(placed)]
    return ["."]


def inspect(root, diff_base=None, git=None):
    root = Path(root).resolve()
    git = git or cli.runner("git")
    info = _detect_prisma(root)
    problems = []
    scope = _scope(git, root, info["migrations_dir"])
    try:
        # -uall: a new migration is a new directory, which git otherwise
        # collapses to `dir/`; -z: no quoting of non-ASCII or spaced names.
        status = git(["-C", str(root), "status", "--porcelain", "-z", "-uall",
                      "--no-renames", "--", *scope]).stdout
    except cli.CLI_FAILURES:
        status = ""  # not a git repo: the filesystem checks still apply
    gone = set()
    for entry in status.split("\0"):
        code, rel = entry[:2], entry[3:]
        if _is_migration(rel):
            if code == "??":
                problems.append(f"{LABEL}: untracked migration file {rel}")
            elif code in ("UU", "AA", "AU", "UA"):
                problems.append(f"{LABEL}: migration file {rel} has a merge conflict")
            elif "D" in code and "A" not in code:
                if diff_base and not _in_base(git, root, diff_base, rel):
                    continue
                gone.add(Path(rel).parent.name)
                problems.append(f"{LABEL}: committed migration file {rel} is deleted (restore it; a database may have applied it)")
            elif "M" in code and "A" not in code:
                problems.append(f"{LABEL}: committed migration file {rel} has local modifications (never edit applied migrations)")
    if info["migrations_dir"]:
        for child in sorted((root / info["migrations_dir"]).iterdir()):
            if not child.is_dir():
                continue
            shown = f"{LABEL}: {info['migrations_dir']}/{child.name}"
            if not _MIG_DIR_RE.fullmatch(child.name):
                problems.append(f"{shown}: directory name must match YYYYMMDDHHMMSS_snake_case")
            elif not (child / "migration.sql").exists() and child.name not in gone:
                problems.append(f"{shown}: no migration.sql (Prisma stops with P3015;"
                                " restore the file or remove the directory)")
    if diff_base:
        try:
            mod = git(["-C", str(root), "diff", "--diff-filter=MD", "--no-renames",
                       "--name-status", "-z", f"{diff_base}...HEAD", "--", *scope]).stdout
        except cli.CLI_FAILURES as err:
            mod = ""
            problems.append(f"{LABEL}: cannot compare migrations with {diff_base}: {cli.detail(err)}")
        fields = mod.split("\0")
        for status, rel in zip(fields[::2], fields[1::2]):
            if _is_migration(rel):
                what, advice = (("deleted", "restore it; a database may have applied it") if status == "D"
                                else ("modified", "add a new migration instead"))
                problems.append(f"{LABEL}: committed migration {rel} {what} relative to {diff_base} ({advice})")
    wf_dir = root / ".github" / "workflows"
    if wf_dir.is_dir():
        for wf in sorted(wf_dir.glob("*.y*ml")):
            rel = wf.relative_to(root).as_posix()
            for idx, line in enumerate(_read(root, rel, problems).splitlines(), 1):
                if _UNSAFE_CI_RE.search(_runs(line)):
                    problems.append(f"{LABEL}: {rel}:{idx}: unsafe Prisma command in CI/workflow (use migrate deploy)")
                if _has_secret(line, in_ci=True):
                    problems.append(f"{LABEL}: {rel}:{idx}: {_SECRET}")
    for rel in _schema_files(root, info["schema_path"]):
        problems += [f"{LABEL}: {rel}:{idx}: {_SECRET}" for idx, line
                     in enumerate(_read(root, rel, problems).splitlines(), 1) if _has_secret(line)]
    return {"prisma": info, "problems": problems}, problems


def main(argv):
    """`python3 tools/prisma_inspect.py [root] [--diff-base <ref>] [--json]`."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    args = list(argv)
    as_json = "--json" in args
    if as_json:
        args.remove("--json")
    diff_base = None
    if "--diff-base" in args:
        i = args.index("--diff-base")
        if i + 1 >= len(args):
            print(USAGE)
            return 2
        diff_base = args[i + 1]
        del args[i:i + 2]
    if any(a.startswith("-") for a in args) or len(args) > 1:
        print(USAGE)
        return 2
    root = Path(args[0] if args else ".")
    if not root.is_dir():
        print(f"{LABEL}: {root} is not a directory")
        return 2
    model, problems = inspect(root, diff_base=diff_base)
    if as_json:
        print(json.dumps(model, indent=2))
        return 1 if problems else 0
    p = model["prisma"]
    print(f"{LABEL}: dialect={p['dialect']} pm={p['package_manager']} "
          f"schema={p['schema_path'] or 'none'} migrations={p['migrations_dir'] or 'none'}")
    print(f"{LABEL}: diff flags: {p['diff_flags']['from_schema']} / {p['diff_flags']['from_db']}")
    return cli.report(LABEL, problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
