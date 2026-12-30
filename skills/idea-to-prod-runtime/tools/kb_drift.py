#!/usr/bin/env python3
"""kb_drift: instruction-file drift (issue #682). The claims a repo's
always-loaded instruction files make — CLAUDE.md, AGENTS.md, GEMINI.md,
.claude/CLAUDE.md, .claude/rules/**/*.md and .agents/rules/**/*.md —
checked against what is on disk, as label-prefixed problem strings.
Read-only: the knowledge-base skill turns each into a proposed fix a
human promotes.

Six checks, each kept conservative so a finding is a claim that is
false, never a matter of style:

- **dangling paths** — a backticked path, a markdown link target, or
  the script after an interpreter (`python3 x.py`, `bash x.sh`, in
  spans and fenced blocks alike) that does not exist. A token counts
  as a path only when it ends in a known file extension or, holding a
  slash, ends in `/`; placeholders, globs, URLs, `~` and absolute paths
  are skipped, a bare filename resolves anywhere in the repo, and a
  path the root .gitignore covers is generated output, not drift. In a
  section, a path after a `cd` to a folder of the repo may be in it.
- **imports** — an `@path` outside code whose file does not exist beside
  the importing file: Claude Code skips it without a word. A name with
  no known extension may be a handle or an alias, and is not judged.
- **tasks** — a make target or an npm, pnpm or yarn `run` script, in a
  span or a shell fence, that no Makefile or package.json in the repo
  defines. One elsewhere in the repo counts, since prose may say where to
  run it. Not judged, since it may work: what follows a `cd` in its
  section, with those under it (a title's ends at the next heading), a call with `-C`, `-f` or a long option, a target that
  is a file, npm's own `env`, `start` and `restart`, a yarn script with no `:` (perhaps an installed program), a
  make call in a fence that names no language, and any task whose kind of
  file the repo lacks, cannot be read, or is written by CMake or automake.
- **table drift** — a markdown table whose first header cell says
  "skill" or "agent": a listed name not on disk, and, once such a table
  exists, an on-disk entry no table of that kind lists. A skill that only
  .agents/skills or another harness's folder holds need not be listed. Agents are
  named by their frontmatter `name:` — the harness registry's key.
- **slash commands** — a backticked `/name` or `/plugin:name` that no
  in-repo skill (of any harness) or command, no Claude Code built-in, and (for a
  plugin-qualified one) no plugin enabled in .claude/settings.json
  resolves. A user-level install does not count: a checked-in file is
  read by cloud sessions and worktree agents that do not have it. One
  the text calls an endpoint, route or URL is not a command.
- **undocumented surfaces** — .claude/agents, .claude/commands,
  .claude/skills, .claude/hooks or plugins holding two or more entries
  while no instruction file names the directory or any entry in it.

A file excuses a token it means to name with `<!-- drift-ignore: a b -->`
(the token as written, whitespace separated).

  python3 tools/kb.py drift [root]
"""
import fnmatch
import os
import re
from pathlib import Path

import cli
import md_claims
from knowledge_plane import (PATH_EXTENSIONS, fenced, local_link_targets,
                             repo_path, resolve_link)
from protocol import parse_frontmatter

LABEL = "drift"
INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", ".claude/CLAUDE.md")
RULES_DIR = Path(".claude") / "rules"
RULES_DIRS = (RULES_DIR, Path(".agents") / "rules")
SURFACES = (".claude/agents", ".claude/commands", ".claude/skills",
            ".claude/hooks", "plugins")
SURFACE_MIN = 2
# Claude Code's commands, bundled skills and aliases, from
# code.claude.com/docs/en/commands (read 2026-12-27); retired ones stay.
BUILTINS = frozenset("""
    access add-dir advisor agents allowed-tools android app
    artifact-capabilities artifact-diagramming artifacts auto-mode-setup
    autocompact autofix-pr background batch bg big-bets branch btw buddy bug
    cd changelog checkpoint checkup chrome claude-api claude-approvals
    claude-in-chrome clear code-review color compact config context continue
    copy cost dataviz debug deep-research design design-sync desktop diff
    doctor effort eval-builder exit export fast feedback
    fewer-permission-prompts focus fork goal heapdump help hooks ide import
    init insights install-github-app install-slack-app ios keybindings
    list-agents login logout loop mcp memory mobile model new notifications
    output-style passes permissions plan plugin plugin-authoring plugins
    powerup pr-comments privacy-settings proactive project quit radio
    rate-limit-options rc recap release-notes reload-plugins reload-skills
    remote-control remote-env rename reset restart resume review rewind
    routines run run-skill-generator sandbox schedule scroll-speed
    security-review settings setup-bedrock setup-vertex share ship simplify
    skill-doctor skills slides stats status statusline steward stickers stop
    subtask tags tasks team-onboarding teleport terminal-setup theme todos tui
    ultraplan ultrareview undo update update-config upgrade usage
    usage-credits verify vim voice web-setup whiteboard workflow-authoring
    workflows
""".split())
# A bare span naming a filesystem root (`/tmp`) is a path, not a command.
FS_ROOTS = frozenset(("tmp", "usr", "etc", "var", "dev", "opt", "home",
                      "bin", "private", "Users"))
SKIP_DIRS = frozenset((".git", "node_modules", ".venv", "venv",
                       "__pycache__", "dist", "build"))
# For tasks: the only folders whose Makefile or package.json is not the
# repo's own; the files read, and those a tool writes Makefiles from; and
# what npm runs with no script.
NOT_OURS = frozenset((".git", "node_modules", ".venv", "venv"))
GENERATES_MAKEFILES = frozenset(("CMakeLists.txt", "Makefile.am", "Makefile.in", "configure", "configure.ac",
                                 "Makefile.PL", "meson.build"))
TASK_FILE = re.compile(r"package\.json|(?:GNU)?[Mm]akefile(?:\..+)?|.+\.mk|CMakeLists\.txt|configure(?:\.ac)?|meson\.build")
RUN_WITHOUT_SCRIPT = frozenset(("env", "start", "restart"))
KEPT_HIDDEN = frozenset((".claude", ".github", ".claude-plugin",
                         ".antigravity-plugin", ".codex-plugin", ".agents"))
# `@path`, its spaces escaped by a backslash; and what an import is not
# read from: a comment, or a code span, which may wrap within a paragraph.
IMPORT = re.compile(r"(?:^|(?<=\s))@((?:\\ |[^\s`])+)")
NOT_READ = re.compile(r"<!--.*?-->|(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n).)*?"
                      r"(?<!`)\1(?!`)", re.S)
# Files written to be read. Of any other kind, `@a/b.js` may be a package,
# so it is judged only when its first directory is here.
IMPORT_DOCS = frozenset(("md", "mdx", "mdc", "txt"))
IMPORT_DATA = frozenset(("json", "yaml", "yml", "toml"))
# A span the text itself calls a URL path: "GET `/a`", "routes: `/a`, `/b`",
# "the `/a` and `/b` endpoints".
ROUTE_BEFORE = re.compile(
    r"\b(?:(?i:endpoints?|routes?|urls?)|GET|POST|PUT|PATCH|DELETE|HEAD):?\s+"
    r"(?:`[^`]*`(?:,|\s|and\b|or\b)+)*$")
ROUTE_AFTER = re.compile(
    r"(?:(?:,|\s|and\b|or\b)+`[^`]*`)*\s+(?:endpoints?|route|url)\b", re.I)
# one-owner: automate_scan._CODE_SPAN (ADR-0061) — independent tool; sharing a one-line code-span regex adds unnecessary coupling
SPAN = re.compile(r"`([^`\n]+)`")
COMMAND = re.compile(r"(?:^|\s)(?:python3?|node|bash|sh|zsh|bun|deno|"
                     r"ruby|tsx)\s+(\S+)")
HEADING = re.compile(r" {0,3}#{1,6}(?:\s|$)")
CD = re.compile(r"""(?:^|[\s;&|(])(?:cd|pushd)\s+(["']?)([\w.@+/-]+)\1(?=[\s;&|)]|$)""")
# Where the harnesses other than Claude Code read a repo's skills.
OTHER_SKILLS = (".agents", ".codex", ".opencode", ".pi", ".omp")
SLASH = re.compile(r"^/([a-z][a-z0-9_-]*)(?::([a-z][a-z0-9_-]*))?(?:\s|$)")
IGNORE = re.compile(r"<!--\s*drift-ignore:\s*(.*?)\s*-->")
TABLE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
SEPARATOR = re.compile(r"^\|?[\s:|-]+\|?$")


def instruction_files(root):
    """The instruction files present, a symlinked twin once."""
    rules = [path for rel in RULES_DIRS if (root / rel).is_dir()
             for path in sorted((root / rel).rglob("*.md"))
             if not path.name.startswith("._")]  # macOS metadata
    seen, found = set(), []
    for path in [root / name for name in INSTRUCTION_FILES] + rules:
        if path.is_file() and path.resolve() not in seen:
            seen.add(path.resolve())
            found.append(path)
    return found


def path_token(token):
    """The repo path a token names, or None when it is not one: the one
    rule knowledge_plane.repo_path owns, top-level directories included.
    `path/to/` is a placeholder."""
    named = repo_path(token)
    return None if named and "path/to/" in named else named


def _walk(root, skipped=SKIP_DIRS, hidden=KEPT_HIDDEN, onerror=None):
    """(folder, its folders' names, its files' names) through the repo,
    pruning vendored, build and hidden trees (.claude and .github excepted)
    and Claude Code worktrees, which are whole second checkouts."""
    for current, dirs, files in os.walk(root, onerror=onerror):
        here = Path(current)
        dirs[:] = [d for d in dirs if d not in skipped
                   and (hidden is None or not d.startswith(".") or d in hidden)
                   and (here / d).relative_to(root).as_posix()
                   != ".claude/worktrees"]
        yield here, dirs, files


def _basenames(root):
    """Every file and directory name in the repo."""
    names = set()
    for _, dirs, files in _walk(root):
        names.update(dirs)
        names.update(files)
    return names


def _ignore_rules(text):
    """(negated, anchored, pattern) per rule line of a .gitignore."""
    rules = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        pattern = line.lstrip("!")
        rules.append((negated, "/" in pattern.rstrip("/"),
                      pattern.strip("/")))
    return rules


def gitignored(rules, token):
    """Whether the root .gitignore covers a token: generated output an
    instruction file rightly names, never drift. The last matching rule
    wins, as in git; a slashless rule matches any path component."""
    parts = token.strip("/").split("/")
    prefixes = ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]
    verdict = False
    for negated, anchored, pattern in rules:
        if pattern.startswith("**/"):
            # Any depth, the top level included: the remainder may
            # start at any component and end at any later one.
            rest = pattern[3:]
            hit = any(fnmatch.fnmatchcase("/".join(parts[i:j]), rest)
                      for i in range(len(parts))
                      for j in range(i + 1, len(parts) + 1))
        else:
            hit = (any(fnmatch.fnmatchcase(p, pattern) for p in prefixes)
                   if anchored else
                   any(fnmatch.fnmatchcase(p, pattern) for p in parts))
        if hit:
            verdict = not negated
    return verdict


class Disk:
    """What is on disk that instruction files make claims about."""

    def __init__(self, root):
        self.root = root
        self._names = self._tasks = None
        text, problem = cli.read_file(root / ".gitignore", ".gitignore", str)
        self.problems = [f"{LABEL}: {problem}"] if problem else []
        self.ignore = _ignore_rules(text or "")
        self.skills = self._skills()
        self.skill_names = set(self.skills) | {
            skill.parent.name for base in OTHER_SKILLS for skill in (root / base).glob("skills/*/SKILL.md")}
        self.agents = self._agents()
        self.plugins = self._plugins()

    def names(self):
        if self._names is None:
            self._names = _basenames(self.root)
        return self._names

    def tasks(self):
        """(names of the package scripts, patterns of the make targets) in
        the repo, None for a kind that cannot be told."""
        if self._tasks is None:
            unlisted = []
            files = [here / name for here, _, names in _walk(self.root, NOT_OURS, None, unlisted.append)
                     for name in names if TASK_FILE.fullmatch(name)]
            self._tasks = (None, None) if unlisted else (_scripts(files), _make_targets(files))
        return self._tasks

    def defines(self, program, name):
        scripts, rules = self.tasks()
        if program != "make":
            return (scripts is None or name in scripts or name in RUN_WITHOUT_SCRIPT
                    or program == "yarn" and ":" not in name)
        return (rules is None or any(rule.fullmatch(name) for rule in rules)
                or any(name + ext in self.names() for ext in ("", *md_claims.BUILT_BY_MAKE)))

    def folder(self, base, name):
        """The folder of the repo that `cd NAME` leads to from BASE, in the root when
        that is relative, or None."""
        root = os.path.abspath(self.root)
        path = os.path.normpath(os.path.join(root, base, name))
        inside = path == root or path.startswith(root + os.sep)
        return Path(path) if inside and os.path.isdir(path) else None

    def exists(self, token, base, *others):
        """Whether TOKEN is in the repo's root, in BASE or in one of OTHERS."""
        if gitignored(self.ignore, token):
            return True
        if any(os.path.exists(other / token) for other in others):
            return True
        if "/" not in token.rstrip("/"):
            return os.path.exists(self.root / token) or token.rstrip(
                "/") in self.names()
        return os.path.exists(self.root / token) \
            or os.path.exists(base / token)

    def _manifest_name(self, plugin_root):
        for rel in (".claude-plugin/plugin.json",
                    ".antigravity-plugin/plugin.json",
                    ".codex-plugin/plugin.json"):
            manifest = plugin_root / rel
            if manifest.is_file():
                data, problem = cli.read_file(manifest, "plugin.json", dict)
                if problem:
                    # Reported, then the directory name stands in (the caller's
                    # fallback), so one bad manifest doesn't stop the drift run.
                    self.problems.append(f"{LABEL}: {problem}")
                return (data or {}).get("name")
        return None

    def _plugin_roots(self):
        roots = []
        if any((self.root / rel).is_file() for rel in (
                ".claude-plugin/plugin.json",
                ".antigravity-plugin/plugin.json",
                ".codex-plugin/plugin.json")):
            roots.append(self.root)
        plugins = self.root / "plugins"
        if plugins.is_dir():
            roots += sorted(p for p in plugins.iterdir() if p.is_dir())
        return roots

    def _skills(self):
        found = {}
        for base in [self.root / ".claude"] + self._plugin_roots():
            for skill in sorted(base.glob("skills/*/SKILL.md")):
                found.setdefault(skill.parent.name, skill.parent.relative_to(
                    self.root).as_posix() + "/")
        return found

    def _agents(self):
        found = {}
        for base in [self.root / ".claude"] + self._plugin_roots():
            for path in sorted(base.glob("agents/**/*.md")):
                if path.name.startswith("._"):  # macOS metadata
                    continue
                rel = path.relative_to(self.root).as_posix()
                text, problem = cli.read_file(path, rel, str)
                if problem:
                    self.problems.append(f"{LABEL}: {problem}")
                if text is None:  # unreadable, or a directory the glob hit
                    continue
                fields = parse_frontmatter(text) or {}
                raw_name = fields.get("name")
                name = (raw_name if isinstance(raw_name, str) and raw_name
                        else path.stem)
                found.setdefault(name,
                                 path.relative_to(self.root).as_posix())
        return found

    def _plugins(self):
        """{plugin name: set of its skill and command names}."""
        found = {}
        for plugin in self._plugin_roots():
            name = self._manifest_name(plugin) or plugin.name
            found[name] = ({p.parent.name for p in
                            plugin.glob("skills/*/SKILL.md")}
                           | {p.stem for p in plugin.glob("commands/**/*.md")})
        return found

    def commands(self):
        return {p.stem for p in (self.root / ".claude").glob(
            "commands/**/*.md")}


def _candidates(line, in_fence):
    """Every path-like token on a line, as written: spans and commands in
    line order. Links are _link_problems' to read."""
    found = [(m.start(1), m.group(1)) for m in COMMAND.finditer(line)] \
        if in_fence else []
    if not in_fence:
        for span in SPAN.finditer(line):
            text = span.group(1).strip()
            if path_token(text):
                found.append((span.start(1), text))
            found += [(span.start(1) + m.start(1), m.group(1))
                      for m in COMMAND.finditer(text)]
    return [token for _, token in sorted(found)]


def _link_problems(disk, rel, number, line, doc, ignored):
    """A line's local links, resolved by knowledge_plane.resolve_link
    (issue #773) — so a fragment, query or leading slash is read the way
    every other caller reads it — then judged, and reported, as the
    repo-root path they name."""
    problems = []
    for written in local_link_targets(line):
        named = resolve_link(disk.root, doc, written)
        token = named and path_token(named.relative_to(disk.root).as_posix())
        if token and written not in ignored and token not in ignored \
                and not disk.exists(token, disk.root):
            problems.append(f"{LABEL}: {rel}:{number} names path {token!r},"
                            " which does not exist")
    return problems


def _import_problems(disk, doc, lines, ignored):
    """Each `@path` import in LINES (a fenced one given as "") of a file
    that is not there. The harness resolves one against the importing file
    alone and skips a missing one in silence. A path outside the repo is
    the reader's own."""
    rel, problems = doc.relative_to(disk.root).as_posix(), []
    text = NOT_READ.sub(lambda m: "`" + "\n" * m[0].count("\n"),
                        "\n".join(lines))
    for number, line in enumerate(text.split("\n"), 1):
        for match in IMPORT.finditer(line):
            written = match[1].split("#")[0].rstrip(".,;:!?)").replace(
                "\\ ", " ")
            token = Path(os.path.relpath(doc.parent / written,
                                         disk.root)).as_posix()
            if (not _names_a_file(written, doc.parent)
                    or token.startswith("../")
                    or ignored & {written, "@" + written, token}
                    or gitignored(disk.ignore, token)
                    or os.path.exists(disk.root / token)):
                continue
            problems.append(f"{LABEL}: {rel}:{number} imports {token!r},"
                            " which does not exist, so nothing loads")
    return problems


def _names_a_file(written, folder):
    """True when `@WRITTEN` is an import rather than a package, a handle or
    a path alias."""
    if written.startswith(("/", "~")) or "path/to/" in written:
        return False
    first, slash, _ = written.partition("/")
    stem, _, ext = written.rpartition(".")
    if not stem.rsplit("/", 1)[-1]:
        return False
    return ext in IMPORT_DOCS or (
        ext in IMPORT_DATA and not slash
        or bool(slash) and ext in PATH_EXTENSIONS
        and os.path.isdir(folder / first))


class _Folders:
    """The folders that the commands of a section went to."""

    def __init__(self, disk):
        self.disk, self.found = disk, []
        self.now = ""
        self.level = self.moved = 0

    def read(self, line, in_fence):
        """Go where LINE goes; at a heading, back when the section ends."""
        heading = not in_fence and HEADING.match(line)
        if heading:
            self.level = len(line.split()[0])
            if self.moved < 2 or self.level <= self.moved:
                self.found, self.now = [], ""
        for text in [line] if in_fence else SPAN.findall(line):
            for _, name in CD.findall(text):
                if not self.found:
                    self.moved = self.level
                folder = self.disk.folder(self.now, name) or self.disk.folder("", name)
                if folder:
                    self.now = folder
                    if folder not in self.found:
                        self.found.append(folder)


def _path_problems(disk, rel, number, line, in_fence, doc, ignored, folders):
    problems = []
    for written in _candidates(line, in_fence):
        token = path_token(written)
        if token and written not in ignored and token not in ignored \
                and not disk.exists(token, doc.parent, *folders.found):
            problems.append(f"{LABEL}: {rel}:{number} names path {token!r},"
                            " which does not exist")
    return problems + ([] if in_fence else _link_problems(
        disk, rel, number, line, doc, ignored))


def _scripts(files):
    """The scripts of every package.json in FILES, None when it cannot be told."""
    packages = [cli.read_file(path, path.name, dict)[0] for path in files if path.name == "package.json"]
    scripts = [package and package.get("scripts", {}) for package in packages]
    if not scripts or not all(isinstance(each, dict) for each in scripts):
        return None
    return {name for each in scripts for name in each}


def _make_targets(files):
    """A pattern for each target of the makefiles in FILES, None when there is
    no Makefile, one is written by a tool, or one includes a file not here."""
    names = {path.name for path in files}
    if names & GENERATES_MAKEFILES or not names & set(md_claims.MAKEFILES):
        return None
    rules = []
    for path in files:
        if path.name == "package.json":
            continue
        text = cli.read_file(path, path.name, str)[0]
        if text is None:
            return None
        found, includes = md_claims.make_rules(text)
        if any("$" in name or not fnmatch.filter(names, Path(name).name) for name in includes):
            return None
        rules += found
    return rules


def _task_problems(disk, rel, text, prose, ignored):
    """Each make target and package script the file runs, in a span of PROSE
    ({line number: line}) or a shell fence, that nothing in the repo defines."""
    lines, problems = text.splitlines(), []
    commands = [(number, span, True) for number, line in prose.items() for span in SPAN.findall(line)]
    commands += [(number, command, re.search(r"\w", lines[fence - 1]))
                 for number, kind, command, fence in md_claims.claims_in(text, unlabelled="sh") if kind == "command"]
    commands.sort(key=lambda each: each[0])
    headings = [(number, len(line.split()[0])) for number, line in prose.items() if HEADING.match(line)]
    away = None  # the level of the section that changed folder
    for (start, level), (end, _) in zip([(0, 0), *headings], [*headings, (len(lines) + 1, 0)]):
        if away and level > away:
            continue
        section = [each for each in commands if start <= each[0] < end]
        away = level if level > 1 and any(md_claims.MOVES.search(command) for _, command, _ in section) else None
        for at, program, name in md_claims.tasks([command for _, command, _ in section]):
            number, _, labelled = section[at]
            if name not in ignored and (labelled or program != "make") and not disk.defines(program, name):
                what = (f"make target {name!r}, which no Makefile defines" if program == "make"
                        else f"{program} script {name!r}, which no package.json defines")
                problems.append(f"{LABEL}: {rel}:{number} runs {what}")
    return problems


def _slash_problems(disk, settings, rel, number, line, ignored):
    problems = []
    for span in SPAN.finditer(line):
        match = SLASH.match(span.group(1).strip())
        if not match or span.group(1).strip().split()[0] in ignored:
            continue
        plugin, name = match.groups() if match.group(2) else (None,
                                                              match.group(1))
        ref = f"/{plugin}:{name}" if plugin else f"/{name}"
        if plugin is None and (
                name in FS_ROOTS
                or ROUTE_BEFORE.search(
                    line[max(0, span.start() - 200):span.start()])
                or ROUTE_AFTER.match(line, span.end(), span.end() + 200)):
            continue
        if plugin is None:
            every = disk.skill_names | disk.commands() | BUILTINS
            if not any(name in names for names in disk.plugins.values()) \
                    and name not in every:
                problems.append(f"{LABEL}: {rel}:{number} references {ref},"
                                " which resolves to no skill or command in"
                                " this repo")
        elif plugin in disk.plugins:
            if name not in disk.plugins[plugin]:
                problems.append(f"{LABEL}: {rel}:{number} references {ref},"
                                f" but plugin {plugin!r} has no skill or"
                                f" command {name!r}")
        elif plugin not in settings:
            problems.append(f"{LABEL}: {rel}:{number} references {ref}, but"
                            f" plugin {plugin!r} is neither in this repo nor"
                            " enabled in .claude/settings.json")
    return problems


def _cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table_rows(lines):
    """(kind, line number, name) for each named row of a skill or agent
    table; kind is "skill" or "agent"."""
    rows, kind = [], None
    for index, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            kind = None
            continue
        if kind is None:
            if index + 1 < len(lines) and SEPARATOR.match(
                    lines[index + 1].strip()):
                head = _cells(line)[0].lower()
                kind = ("skill" if "skill" in head else
                        "agent" if "agent" in head else "")
            continue
        if not kind or SEPARATOR.match(line.strip()):
            continue
        name = _cells(line)[0].strip("`*_ ").lstrip("/")
        if TABLE_NAME.match(name):
            rows.append((kind, index + 1, name))
    return rows


def _table_problems(disk, tables):
    """Listed-but-absent per row, then on-disk-but-unlisted per kind."""
    on_disk = {"skill": disk.skills, "agent": disk.agents}
    there = {"skill": disk.skill_names, "agent": disk.agents}
    problems = [f"{LABEL}: {rel}:{number} lists {kind} {name!r}, which is"
                " not on disk" for rel, kind, number, name in tables
                if name not in there[kind]]
    for kind in ("skill", "agent"):
        listed = {name for _, k, _, name in tables if k == kind}
        if not listed:
            continue
        problems += [f"{LABEL}: {kind} {name!r} is on disk ({where}) but no"
                     f" {kind} table in an instruction file lists it"
                     for name, where in sorted(on_disk[kind].items())
                     if name not in listed]
    return problems


def _surface_problems(root, texts):
    corpus = "\n".join(texts)
    problems = []
    for surface in SURFACES:
        directory = root / surface
        if not directory.is_dir():
            continue
        entries = sorted(p for p in directory.iterdir()
                         if not p.name.startswith("."))
        if len(entries) < SURFACE_MIN or surface in corpus:
            continue
        named = any(re.search(rf"(?<![\w-]){re.escape(p.stem)}(?![\w-])",
                              corpus) for p in entries)
        if not named:
            problems.append(f"{LABEL}: {surface}/ holds {len(entries)}"
                            " entries but no instruction file mentions it"
                            " or any of them")
    return problems


def _enabled_plugins(root):
    data, problem = cli.read_file(root / ".claude" / "settings.json",
                                  ".claude/settings.json", dict)
    if problem:
        return set(), [f"{LABEL}: {problem}"]
    enabled = (data or {}).get("enabledPlugins") or {}
    if not isinstance(enabled, dict):
        return set(), []
    return {key.split("@")[0] for key, on in enabled.items() if on}, []


def _file_problems(disk, settings, path, text):
    rel = path.relative_to(disk.root).as_posix()
    ignored = {token for match in IGNORE.finditer(text)
               for token in match.group(1).split()}
    lines, problems, prose = text.splitlines(), [], {}
    folders = _Folders(disk)
    for number, line, fence in fenced(lines):
        if line is None:  # the unclosed event; its lines were read above
            continue
        in_fence = fence is not None
        if not in_fence:
            prose[number] = line
        folders.read(line, in_fence)
        problems += _path_problems(disk, rel, number, line, in_fence,
                                   path, ignored, folders)
        if not in_fence:
            problems += _slash_problems(disk, settings, rel, number, line,
                                        ignored)
    problems += _task_problems(disk, rel, text, prose, ignored)
    problems += _import_problems(disk, path, [
        prose.get(n, "") for n in range(1, len(lines) + 1)], ignored)
    tables = [(rel, kind, number, name)
              for kind, number, name in _table_rows(lines)
              if name not in ignored]
    return problems, tables


def drift(root):
    """Every instruction-file drift problem under root."""
    root = Path(root)
    files = instruction_files(root)
    if not files:
        return [f"{LABEL}: no instruction file ({', '.join(INSTRUCTION_FILES)},"
                " .claude/rules/**/*.md) to audit"]
    settings, problems = _enabled_plugins(root)
    disk, tables, texts = Disk(root), [], []
    problems += disk.problems
    for path in files:
        text, problem = cli.read_file(path, path.relative_to(
            root).as_posix(), str)
        if problem:
            problems.append(f"{LABEL}: {problem}")
            continue
        texts.append(text)
        found, rows = _file_problems(disk, settings, path, text)
        problems += found
        tables += rows
    return (problems + _table_problems(disk, tables)
            + _surface_problems(root, texts))


USAGE = "usage: python3 tools/kb.py drift [root]"


def main(argv):
    """`kb.py drift [root]`: -h/--help is usage, exit 0; any other flag or
    a second argument is usage, exit 2 — never read as the root."""
    if argv in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    if len(argv) > 1 or (argv and argv[0].startswith("-")):
        print(USAGE)
        return 2
    root = argv[0] if argv else cli.project_root(*INSTRUCTION_FILES, *RULES_DIRS)
    if not Path(root).is_dir():
        return cli.report(LABEL, [f"{LABEL}: {root} is not a directory"])
    return cli.report(LABEL, drift(root))
