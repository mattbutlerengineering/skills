#!/usr/bin/env python3
"""prisma-inspect: read-only Prisma version, layout, and migration hygiene inspector.

Detects Prisma 5-6 vs 7 CLI flags, package manager, schema/migrations paths,
modified committed migrations, naming drift, unsafe CI commands, and hardcoded
database URLs. Zero database connection required. Stdlib only, portable.
"""
import json
import os
import re
import sys
from pathlib import Path

import cli

LABEL = "prisma-inspect"
USAGE = f"{LABEL}: usage: python3 tools/prisma_inspect.py [root] [--diff-base <ref>] [--json]"

# One comparator of an npm version range: operator, major, minor, patch.
_COMPARATOR_RE = re.compile(r"(<=|>=|<|>|\^|~>?|)[=v]*(\d+)(?:\.(\d+|[xX*])(?:\.(\d+|[xX*]))?)?(?:[-+][\w.+-]*)?")
_NO_END = (float("inf"), 0, 0)
_FLAGS = {
    "prisma-5-6": {"from_schema": "--from-schema-datamodel", "from_db": "--from-url"},
    "prisma-7": {"from_schema": "--from-schema", "from_db": "--from-config-datasource"},
}
# Prisma's guides start a baseline with `0_`, a squash with twelve zeros.
_MIG_DIR_RE = re.compile(r"(?:\d{14}|0+)_[a-z0-9_]+")
_EXTENSIONS = ("ts", "js", "mjs", "cjs", "mts", "cts")
_CONFIGS = [f"{name}.{ext}" for name in (
    "prisma7.config", "prisma.config", ".config/prisma7", ".config/prisma", ".config/prisma.config") for ext in _EXTENSIONS]
# A path in the config: a string, or strings put together by path.join, which
# may start from the folder of the config.
_PATH = r"""\s*:\s*(["'][^"']{1,200}["']|(?:path\.)?(?:join|resolve)\([^()]{1,200}\))"""
_KEY = r"""(?:\bschema|["']schema["'])"""
_CONFIG_SCHEMA_RE = re.compile(rf"{_KEY}{_PATH}")
# The key, alone or with a value, whether or not its value can be read.
_CONFIG_NAMES_SCHEMA_RE = re.compile(_KEY + r"\s*:|[{,]\s*schema\s*[,}]")
# A comment, or a string or a regular expression that may hold what looks like
# one. Each may lack its end, so that no part of the text is read twice; a
# comment that does is none, but the mark of one in what was not understood.
_COMMENT_RE = re.compile(
    r"""(?P<kept>"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?|`(?:\\.|[^`\\])*`?|\\."""
    r"""|(?<=[(,=:!?&|>;{}+\[])\s*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n]){0,200}\]|[^/\\\n\[]){1,500}/)"""
    r"""|/\*.*?(?:\*/|(?P<open>\Z))|//[^\n]*""", re.S)
_CONFIG_MIGRATIONS_RE = re.compile(r"\bmigrations\s*:\s*\{[^{}]*?\bpath" + _PATH)
_UNSAFE_CI_RE = re.compile(
    r"""(?<![\w-])prisma(?:@(?:\$\{\{[^{}]*\}\}|(?!\$\{\{)[^\s"']){1,80}["']?)?\s+(?:migrate\s+(?:dev|reset)|db\s+push)\b""")
# The three ways a Prisma connection URL carries a secret. A host list ends
# where the next URL starts; SQL Server takes a value in braces.
_HOSTS = r"""(?P<hosts>(?:(?!,[\w+]+://)[^/\s"'?])*)"""
_SECRET_URL_RES = (
    re.compile(r"""\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?)://(?P<user>[^/\s"'$]{1,500}):(?P<secret>[^@\s"'$]{1,1000})@""" + _HOSTS),
    re.compile(r"""\bsqlserver://(?P<user>)(?P<hosts>[^;\n"']{0,1000});(?:[^\n"']{0,1000}?;)?\s*(?:password|pwd)\s*=\s*"""
               r"""(?:\{(?!\$\{)(?P<braced>[^}\n]+)|(?P<secret>[^;\s"'${][^;\s"'$]*))""", re.IGNORECASE),
    re.compile(r"""\bprisma(?:\+postgres)?://(?!localhost\b|127\.)(?P<user>)""" + _HOSTS
               + r"""(?=[/?])[^\s"']{0,1000}?[?&]api_key=(?P<secret><[^>]{0,1000}>|[\w.~%+/=-]+)"""),
)
_PLACEHOLDER_RE = re.compile(r"<[^>]*>|[\[{]?(?:(?:YOUR|MY)?[-_]*(?:PASSWORD|API_KEY)|(?:your|my)[-_](?:password|api_key))[-_]*[\]}]?|")
# A host of the CI job itself: this machine, or a name without a dot, which is
# a service container.
_LOCAL_HOST_RE = re.compile(
    r"(?:(?:localhost|127(?:\.\d+){3}|0\.0\.0\.0|\[::1\]|host\.docker\.internal)(?:\\{1,2}\w+)?|[\w-]+)(?::.*)?")
_SHOWN = 10  # Prisma projects below a root that holds none, named one by one
_SECRET = "possible hardcoded database URL with credentials"
_LOCK_MANAGERS = (
    ("pnpm-lock.yaml", "pnpm"),
    ("yarn.lock", "yarn"),
    ("bun.lockb", "bun"),
    ("bun.lock", "bun"),
    ("package-lock.json", "npm"),
)


def _node_path(source, folder):
    """The path a string, path.join(...) or path.resolve(...) in a config in
    FOLDER stands for, from the project root. None when a part is unknown."""
    call, _, inner = source.rpartition("(") if source.endswith(")") else ("", "", source)
    parts = [part.strip() for part in inner.removesuffix(")").split(",")]
    parts = parts[:-1] if len(parts) > 1 and not parts[-1] else parts
    here = parts[0] in ("__dirname", "import.meta.dirname")
    parts = parts[here:]
    if not all(re.fullmatch(r"""(["'])[^"']+\1""", part) for part in parts):
        return None
    parts = [part[1:-1] for part in parts]
    if call.endswith("resolve"):  # an absolute part starts anew; else from where Prisma is run
        path = (folder if here else Path()).joinpath(*parts)
    else:
        path = folder / re.sub("/+", "/", "/".join(["."] * here + parts))
    return Path(os.path.normpath(path)).as_posix()


def _config(root):
    """(file, schema, migrations path, whether it names a schema) of the
    project's Prisma config. A path that it does not say, or not in a way
    that is read here, is None; one in it starts from the folder it is in."""
    name = next((name for name in _CONFIGS if (root / name).is_file()), None)
    if not name:
        return None, None, None, False
    text, _problem = cli.read_file(root / name, name, str)
    text = _COMMENT_RE.sub(lambda m: "" if m["kept"] is m["open"] is None else m[0], text or "")
    folder = Path(name).parent

    def path(found):
        return _node_path(found[1], folder) if found else None
    return (name, path(_CONFIG_SCHEMA_RE.search(text)), path(_CONFIG_MIGRATIONS_RE.search(text)),
            bool(_CONFIG_NAMES_SCHEMA_RE.search(text)))


def _migrations_dir(root, schema):
    """The migrations directory: where the config puts it, else beside
    the schema (a file, or the directory a split schema is in)."""
    _file, named, placed, _says = _config(root)
    schema = named or schema
    candidates = [placed or "prisma/migrations"]
    if schema and not placed:
        beside = Path(schema).parent if schema.endswith(".prisma") else Path(schema)
        candidates.append((beside / "migrations").as_posix())
    return next((Path(c).as_posix() for c in candidates if (root / c).is_dir()), None)


def _schema_files(root, schema):
    """What says which database to use: the config, and the schema it
    or package.json names (a file, or the directory a split schema is in)."""
    config, named, _placed, _says = _config(root)
    named = named or schema
    found = [config] if config else []
    for place in [named] if named else ["prisma/schema.prisma", "schema.prisma"]:
        if (root / place).is_dir():
            return found + sorted((Path(place) / p.relative_to(root / place)).as_posix() for p in (root / place).rglob("*.prisma")
                                  if "node_modules" not in p.relative_to(root / place).parts
                                  and not p.name.startswith("._"))  # macOS metadata
        if (root / place).is_file():
            return found + [Path(place).as_posix()]
    return found


def _above(root):
    """ROOT and the folders above it, up to the top of its repository."""
    for at, folder in enumerate([root, *root.parents]):
        if (folder / ".git").exists():
            return [root, *root.parents][:at + 1]
    return [root]


def _bounds(op, version):
    """The versions a comparator allows: from the first up to the second."""
    known = []
    for part in version:
        if not (part or "").isdigit():
            break  # 6.x.1 is any 6
        known.append(int(part))
    low = tuple(known + [0] * (3 - len(known)))
    # The first version past all that VERSION stands for: 6.1 is any 6.1.x.
    past = (*known[:-1], known[-1] + 1, 0, 0)[:3]
    if op == "^":
        return low, (known[0] + 1, 0, 0)
    if op.startswith("~"):
        return low, (*known[:2][:-1], known[:2][-1] + 1, 0, 0)[:3]
    return {"<": ((0, 0, 0), low), "<=": ((0, 0, 0), past), ">=": (low, _NO_END),
            ">": (past, _NO_END), "": (low, past)}[op]


def _major(spec):
    """The major version an npm version range stands for. None when it is no
    range, or allows both the commands of Prisma 5-6 and those of 7."""
    if len(spec) > 200:
        return None
    spec = re.sub(r"^(?:npm:.*@|workspace:)", "", spec.strip())
    spec = re.sub(r"([<>=~^])\s+", r"\1", spec)
    allowed = []
    for part in spec.split("||"):
        part = re.sub(r"(\S+)\s+-\s+(\S+)", r">=\1 <=\2", part)
        found = [_COMPARATOR_RE.fullmatch(word) for word in part.split()]
        if not found or not all(found):
            return None
        bounds = [_bounds(m[1], m.groups()[1:]) for m in found]
        low, end = max(low for low, _ in bounds), min(end for _, end in bounds)
        if low < end:
            allowed.append((low, end))
    if allowed and all(end <= (7, 0, 0) for _, end in allowed):
        major, *rest = max(end for _, end in allowed)
        return major if any(rest) else major - 1
    if allowed and all(low >= (7, 0, 0) for low, _ in allowed):
        return min(low for low, _ in allowed)[0]
    return None


def _catalog(folders, spec, name):
    """What pnpm-workspace.yaml puts for NAME in the catalog SPEC names."""
    wanted = spec.removeprefix("catalog:").strip() or "default"
    text = next(filter(None, (cli.read_file(f / "pnpm-workspace.yaml", "", str)[0] for f in folders)), "")
    top = block = depth = None
    for line in text.splitlines():
        m = re.match(r"""(\s*)["']?([^\s"'#:]+)["']?\s*:\s*["']?([^"'#]*)""", line)
        if not m:
            continue
        indent, key, value = len(m[1]), m[2], m[3].strip()
        if not indent:
            top, block, depth = key, "default" if key == "catalog" else None, None
        elif top == "catalogs" and indent == (depth := depth or indent):
            block = key
        elif top in ("catalog", "catalogs") and block == wanted and key == name:
            return value
    return ""


def _version(root, package):
    """(what package.json asks for, the major version that is)."""
    folders = _above(root)
    spec = major = None
    for name in ("prisma", "@prisma/client"):
        asked = [package[section][name] for section in ("devDependencies", "dependencies")
                 if isinstance(package.get(section), dict) and isinstance(package[section].get(name), str)]
        if asked:
            spec = asked[0]
            major = _major(_catalog(folders, spec, name) if spec.startswith("catalog:") else spec)
            break
    for folder in folders if major is None else ():
        for name in ("prisma", "@prisma/client"):
            installed, _problem = cli.read_file(folder / "node_modules" / name / "package.json", "", dict)
            found = _major(str((installed or {}).get("version")))
            if found is not None:
                return spec, found
    return spec, major


def _package_manager(root):
    """The one the nearest folder names, in package.json or by its lock file."""
    for folder in _above(root):
        package, _problem = cli.read_file(folder / "package.json", "", dict)
        named = re.match(r"(npm|pnpm|yarn|bun)@", str((package or {}).get("packageManager")))
        locked = next((name for lock, name in _LOCK_MANAGERS if (folder / lock).is_file()), None)
        if named or locked:
            return named[1] if named else locked
    return "npm"


def _detect_prisma(root, problems):
    package, problem = cli.read_file(root / "package.json", "package.json", dict)
    if problem:
        problems.append(f"{LABEL}: {problem}")
    package = package or {}
    version_raw, major = _version(root, package)
    dialect = "unknown" if major is None else "prisma-7" if major >= 7 else "prisma-5-6"
    schema_path = None
    config, named, _placed, says = _config(root)
    if says:
        schema_path = named
    # Prisma 7 reads the schema from no package.json; 6 does if its config names none.
    elif not (config and dialect == "prisma-7") and isinstance(package.get("prisma"), dict) and package["prisma"].get("schema"):
        schema_path = str(package["prisma"]["schema"])
    elif (root / "prisma" / "schema.prisma").is_file():
        schema_path = "prisma/schema.prisma"
    elif (root / "schema.prisma").is_file():
        schema_path = "schema.prisma"
    return {
        "version_spec": version_raw,
        "major": major,
        "dialect": dialect,
        "diff_flags": _FLAGS.get(dialect),
        "package_manager": _package_manager(root),
        "config_path": config,
        "schema_path": schema_path,
        "schema_unread": says and not named,
        "migrations_dir": _migrations_dir(root, schema_path),
    }


def _read(root, rel, problems):
    text, problem = cli.read_file(root / rel, rel, str)
    if problem:
        problems.append(f"{LABEL}: {problem}")
    return text or ""


def _is_placeholder(user, secret):
    """Whether a URL only shows where the secret goes: `<password>`,
    `YOUR_PASSWORD`, `...`, or `pass` or `password` of `user` or `<user>`."""
    return bool(_PLACEHOLDER_RE.fullmatch(secret.strip("`),.}"))
                or re.search(r"(?:user(?:name)?|>)$", user, re.IGNORECASE) and secret.lower().startswith("pass"))


def _has_secret(line, in_ci=False):
    """Whether LINE holds a database URL with credentials. In a CI job those
    of a local host or a service container open a throwaway database."""
    for m in (m for url in _SECRET_URL_RES for m in url.finditer(line)):
        found = m.groupdict()
        local = all(_LOCAL_HOST_RE.fullmatch(host) for host in m["hosts"].rstrip(",}`)").split(","))
        if not _is_placeholder(m["user"], found.get("braced") or m["secret"]) and not (in_ci and local):
            return True
    return False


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


def _schemas_below(root, git):
    """The .prisma files below ROOT that git tracks or would add: a copy that
    a generator made is mostly ignored. Without git, all but installed ones."""
    try:
        found = git(["-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.prisma"]).stdout.split("\0")
    except cli.CLI_FAILURES:
        found = []
        for folder, below, files in os.walk(root):
            below[:] = [name for name in below if name != "node_modules" and not name.startswith(".")]
            found += [(Path(folder) / name).relative_to(root).as_posix() for name in files if name.endswith(".prisma")]
    return sorted({rel for rel in found if "node_modules" not in Path(rel).parts
                   and not Path(rel).name.startswith("._") and os.path.isfile(root / rel)})


def _unchecked(root, git):
    """A problem for each Prisma project below ROOT, which holds none itself."""
    projects = []
    for rel in _schemas_below(root, git):
        above = [folder for folder in Path(rel).parents if folder != Path()]
        near = next((f for f in above if any((root / f / name).is_file() for name in ("package.json", *_CONFIGS))), None)
        beside = Path(rel).parent.parent if Path(rel).parent.name == "prisma" else Path(rel).parent
        folder = (near or beside).as_posix()
        projects.append(f"{rel} was not checked: no config or package.json names it as the schema" if folder == "." else
                        f"no Prisma schema here, and the one in {folder} was not checked: run this on {folder} too")
    projects = list(dict.fromkeys(projects))
    more = len(projects) - _SHOWN
    return [f"{LABEL}: {text}" for text in projects[:_SHOWN]] + (
        [f"{LABEL}: and {more} more Prisma project{'s were' if more > 1 else ' was'} not checked"] if more > 0 else [])


def inspect(root, diff_base=None, git=None):
    root = Path(root).resolve()
    git = git or cli.runner("git")
    problems = []
    info = _detect_prisma(root, problems)
    if not (info["schema_path"] or info["schema_unread"]):
        problems += _unchecked(root, git)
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
            if wf.name.startswith("._"):  # macOS metadata
                continue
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
          f"schema={p['schema_path'] or ('unknown' if p['schema_unread'] else 'none')} "
          + (f"config={p['config_path']} " if p["config_path"] else "") +
          f"migrations={p['migrations_dir'] or 'none'}")
    shown = {dialect: " / ".join(flags.values()) for dialect, flags in _FLAGS.items()}
    print(f"{LABEL}: diff flags: " + (shown.get(p["dialect"]) or (
        f"Prisma version unknown ({p['version_spec'] or 'not in package.json'}); "
        + "; ".join(f"{dialect.removeprefix('prisma-')}: {flags}" for dialect, flags in shown.items()))))
    return cli.report(LABEL, problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
