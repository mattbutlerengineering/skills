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
_MIG_DIR_RE = re.compile(r"^\d{14}_[a-z0-9_]+$")
_UNSAFE_CI_RE = re.compile(r"\bprisma\s+(?:migrate\s+(?:dev|reset)|db\s+push)\b")
_SECRET_URL_RE = re.compile(r"(?:postgres(?:ql)?|mysql|sqlserver)://[^/\s\"'$]+:[^@\s\"'$]+@")
_LOCK_MANAGERS = (
    ("pnpm-lock.yaml", "pnpm"),
    ("yarn.lock", "yarn"),
    ("bun.lockb", "bun"),
    ("bun.lock", "bun"),
    ("package-lock.json", "npm"),
)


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
    migrations_dir = None
    if (root / "prisma" / "migrations").is_dir():
        migrations_dir = "prisma/migrations"
    elif schema_path and schema_path.endswith(".prisma"):
        cand = Path(schema_path).parent / "migrations"
        if (root / cand).is_dir():
            migrations_dir = cand.as_posix()
    return {
        "version_spec": version_raw,
        "major": major,
        "dialect": dialect,
        "diff_flags": diff_flags,
        "package_manager": pm,
        "schema_path": schema_path,
        "migrations_dir": migrations_dir,
    }


def _check_secrets(path, rel, problems):
    text, prob = cli.read_file(path, rel, str)
    if prob or not text:
        return
    for idx, line in enumerate(text.splitlines(), 1):
        if _SECRET_URL_RE.search(line) and "USER:PASSWORD" not in line and "user:pass" not in line.lower():
            problems.append(f"{LABEL}: {rel}:{idx}: possible hardcoded database URL with credentials")


def inspect(root, diff_base=None, git=None):
    root = Path(root).resolve()
    git = git or cli.runner("git")
    info = _detect_prisma(root)
    problems = []
    if info["migrations_dir"]:
        mdir = root / info["migrations_dir"]
        for child in sorted(mdir.iterdir()):
            if child.is_dir() and not _MIG_DIR_RE.fullmatch(child.name):
                problems.append(
                    f"{LABEL}: {info['migrations_dir']}/{child.name}: directory name must match YYYYMMDDHHMMSS_snake_case"
                )
    try:
        # -uall: a new migration is a new directory, which git otherwise
        # collapses to `dir/`; -z: no quoting of non-ASCII or spaced names.
        status = git(["-C", str(root), "status", "--porcelain", "-z", "-uall",
                      "--no-renames"]).stdout
    except cli.CLI_FAILURES:
        status = ""  # not a git repo: the filesystem checks still apply
    for entry in status.split("\0"):
        code, rel = entry[:2], entry[3:]
        if rel.endswith("migration.sql"):
            if code == "??":
                problems.append(f"{LABEL}: untracked migration file {rel}")
            elif "M" in code:
                problems.append(f"{LABEL}: committed migration file {rel} has local modifications (never edit applied migrations)")
    if diff_base:
        try:
            mod = git(["-C", str(root), "diff", "--diff-filter=M", "--name-only", "-z",
                       f"{diff_base}...HEAD"]).stdout
        except cli.CLI_FAILURES as err:
            mod = ""
            problems.append(f"{LABEL}: cannot compare migrations with {diff_base}: {cli.detail(err)}")
        for rel in mod.split("\0"):
            if rel.endswith("migration.sql"):
                problems.append(
                    f"{LABEL}: committed migration {rel} modified relative to {diff_base} (add a new migration instead)"
                )
    wf_dir = root / ".github" / "workflows"
    if wf_dir.is_dir():
        for wf in sorted(wf_dir.glob("*.y*ml")):
            rel = wf.relative_to(root).as_posix()
            text, prob = cli.read_file(wf, rel, str)
            if not prob and text:
                for idx, line in enumerate(text.splitlines(), 1):
                    if _UNSAFE_CI_RE.search(line):
                        problems.append(f"{LABEL}: {rel}:{idx}: unsafe Prisma command in CI/workflow (use migrate deploy)")
                _check_secrets(wf, rel, problems)
    if info["schema_path"] and (root / info["schema_path"]).is_file():
        _check_secrets(root / info["schema_path"], info["schema_path"], problems)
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
