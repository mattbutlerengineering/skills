#!/usr/bin/env python3
"""automate-scan: read-only multi-CLI recon and automation inertness scanner.

Reports git churn, instruction/hook/agent/skill/plugin/MCP/workflow surfaces
across all 6 supported CLIs (claude, codex, agy, opencode, omp, grok),
configured/installed CLI detection, inert agent files, broken subagent_type
refs, missing hook/MCP binaries and scripts, hook scripts that are not
executable, malformed JSON/JSONC/TOML configs,
Antigravity hooks.json/plugin.json traps, missing pi.skills paths, and
Makefile/README target drift. Stdlib only, portable.
"""
import errno
import fnmatch
import json
import os
import re
import shlex
import shutil
import sys
import tomllib
from collections import Counter
from pathlib import Path

import cli
import protocol
from knowledge_plane import refused

LABEL = "automate-scan"
CHURN_COMMITS = 50
SUPPORTED_CLIS = ("claude", "codex", "agy", "opencode", "omp", "grok")
USAGE = f"{LABEL}: usage: python3 tools/automate_scan.py [root] [--cli <name|all>] [--json]"

_BUILTIN_SUBAGENTS = {"explore", "plan", "general-purpose", "research", "self", "image-generator",
                      "claude", "claude-code-guide", "statusline-setup", "web-fetch"}
_SUBAGENT_RE = re.compile(r"""subagent_type["']?\s*[:=]\s*["']([A-Za-z0-9_:-]+)["']""")
_MAKE_RULE = re.compile(r"^([^\s:=#][^:=#\n]*?)\s*::?(?!=)", re.MULTILINE)
_MAKE_INCLUDE = re.compile(r"^\s*[-s]?include\s", re.MULTILINE)
_MAKE_CALL = re.compile(r"(?:^|&&|\|\||[;|])\s*(?:\$\s+)?make((?:[ \t]+[^\s&;|#`]+)+)")
# one-owner: kb_drift.SPAN (ADR-0061) — independent tool; sharing a one-line code-span regex adds unnecessary coupling
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_PROJECT_DIR = re.compile(r"\$(?:CLAUDE_PROJECT_DIR\b|\{CLAUDE_PROJECT_DIR(?::-[^}]*)?\})/")
# What runs the script named after it, and the options after which the next
# word is code, a module or a value rather than that script.
_INTERPRETERS = re.compile(r"(?:python[\d.]*|node|bash|sh|zsh|ruby|perl|tsx|bun|deno|uv)")
_NEEDS_RUN = {"uv", "deno"}
_SCRIPT = re.compile(r"[^\s;&|<>()*?]*[\w-]\.(?:py|js|mjs|cjs|ts|mts|sh|bash|zsh|rb|pl)")
_NOT_A_SCRIPT_NEXT = re.compile(r"-[A-Za-z]*[cmepr]|--(?:eval|print|require|import|loader)|--(?:directory|project|cwd|chdir)(?:=.*)?")
_SHELL_BUILTINS = {"if", "then", "else", "fi", "for", "do", "done", "case", "esac",
                   "echo", "printf", "test", "true", "false", "cd", "export", "set",
                   "exit", "exec", "command", "sh", "bash", "zsh",
                   "[", "[[", "{", "(", "!", "source", ".", "while", "until",
                   "eval", "trap", "unset", "read", "type"}


def _strip_jsonc_comments(text):
    out = []
    i = 0
    n = len(text)
    in_str = False
    escape = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
        elif ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and nxt == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            if i + 1 >= n:
                raise ValueError("unterminated block comment")
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _strip_jsonc_trailing_commas(text):
    out = []
    i = 0
    n = len(text)
    in_str = False
    escape = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
        elif ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1
                continue
            out.append(ch)
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _parse_jsonc(text):
    no_comments = _strip_jsonc_comments(text)
    cleaned = _strip_jsonc_trailing_commas(no_comments)
    return json.loads(cleaned)


def _read_json(root, rel):
    data, prob = cli.read_file(root / rel, rel, dict)
    if prob:
        return None, f"{LABEL}: {prob}"
    return data, None


def _read_jsonc(root, rel):
    text, prob = cli.read_file(root / rel, rel, str)
    if prob:
        return None, f"{LABEL}: {prob}"
    try:
        data = _parse_jsonc(text)
    except (ValueError, RecursionError) as err:
        return None, f"{LABEL}: {rel} is not valid JSONC: {err}"
    if not isinstance(data, dict):
        return None, f"{LABEL}: {rel} must be a JSON object"
    return data, None


def _read_toml(root, rel):
    text, prob = cli.read_file(root / rel, rel, str)
    if prob:
        return None, f"{LABEL}: {prob}"
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        return None, f"{LABEL}: {rel} is not valid TOML: {err}"
    return data, None


def _peek_json_dict(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _glob_files(root, patterns):
    items = []
    for pat in patterns:
        items.extend(
            p.relative_to(root).as_posix()
            for p in sorted(root.glob(pat))
            if not p.name.startswith("._")  # macOS metadata
            and os.path.isfile(p)  # is_file() raises in a folder that cannot be opened
        )
    return sorted(set(items))


def _edges(root, git):
    return cli.shallow_edges(root, lambda args: git(args).stdout)


def _top_churn(root, git):
    """The files under ROOT that its last commits changed most, of those git
    still tracks: [{"path", "commits"}]. A merge names no file of its own,
    and what the edge of a shallow clone changed cannot be known."""
    edges = [f"^{sha}" for sha in _edges(root, git)]
    log_out = git(["-C", str(root), "log", "--ignore-missing", "-n", str(CHURN_COMMITS), "--no-merges", "--no-show-signature",
                   "--name-only", "--relative", "-z", "--format=", "HEAD", *edges, "--", "."]).stdout
    tracked = set(git(["-C", str(root), "ls-files", "-z"]).stdout.split("\0"))
    counter = Counter(name for name in log_out.split("\0") if name and name in tracked)
    return [{"path": os.fsencode(p).decode("utf-8", "replace"), "commits": c} for p, c in counter.most_common(10)]


def _recon(root, git):
    info = {"root": str(root.resolve()), "head": None, "shallow": False, "top_churn": [], "unclaimed_seeds": 0}
    try:
        info["head"] = git(["-C", str(root), "rev-parse", "--short", "HEAD"]).stdout.strip()
        info["shallow"] = bool(_edges(root, git))
        info["top_churn"] = _top_churn(root, git)
    except cli.CLI_FAILURES:
        pass
    backlog = root / "docs" / "backlog.md"
    text, _ = cli.read_file(backlog, "docs/backlog.md", str)
    if text:
        info["unclaimed_seeds"] = sum(
            1 for e in protocol.parse_backlog(text) if e["claimed"] is None
        )
    return info


_TEAM_FILES = ".claude/agents/*/**/*.md"  # Claude Code reads subfolders too
_FILES = (
    "CLAUDE.md", "AGENTS.md", "GEMINI.md", "CONTEXT.md", "GLOSSARY.md",
    ".mcp.json", "Makefile", ".agents/hooks.json", ".agents/mcp_config.json",
    ".codex/config.toml", ".codex/hooks.json", "opencode.json", "opencode.jsonc",
    ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json",
    ".antigravity-plugin/plugin.json", ".codex-plugin/plugin.json",
    ".agents/plugins/marketplace.json",
)
_GLOBS = (
    ("rules", (".claude/rules/*.md", ".agents/rules/*.md")),
    ("settings", (".claude/settings*.json",)),
    ("agents", (".claude/agents/*.md", ".codex/agents/*", ".opencode/agents/*.md")),
    ("workflows", (".github/workflows/*.yml", ".github/workflows/*.yaml")),
    ("retros", ("docs/**/retro.md",)),
    ("hook_configs", (".claude/settings*.json", ".agents/hooks.json",
                      ".codex/hooks.json", ".codex/config.toml",
                      ".opencode/plugins/*", ".pi/*", ".omp/*")),
    ("skills", ("skills/*/SKILL.md", ".claude/skills/*/SKILL.md",
                ".agents/skills/*/SKILL.md", ".codex/skills/*/SKILL.md",
                ".opencode/skills/*/SKILL.md", ".pi/skills/*/SKILL.md",
                ".omp/skills/*/SKILL.md")),
    ("plugins", (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json",
                 ".antigravity-plugin/plugin.json", ".codex-plugin/plugin.json",
                 ".agents/plugins/marketplace.json", ".opencode/plugins/*")),
)


def _entries(folder):
    """What is in FOLDER, but for its plain files. A link is there even if
    nobody can tell what it points at."""
    if not folder.is_dir():
        return []
    with os.scandir(folder) as entries:
        return [folder / entry.name for entry in entries if not entry.is_file(follow_symlinks=False)]


def _closed(root, patterns):
    """The problem of each folder, and each file that is a link, that a look
    for PATTERNS under ROOT cannot open: it is missing from the scan. A folder is listed only where a
    pattern has a wildcard; a name is looked up without that."""
    found, looks = {}, [(root, pattern.split("/")) for pattern in patterns]
    while looks:
        path, parts = looks.pop()
        part, rest = (parts[0], parts[1:]) if parts else ("", [])
        err = found.get(path) or refused(path, listing="*" in part)
        if err:
            found[path] = err
        elif part == "**":  # goes through no link, as glob() does
            looks += [(path, rest), *((below, parts) for below in _entries(path) if not below.is_symlink())]
        elif "*" in part:  # a file that is no link opens as its folder does
            looks += [(below, rest) for below in _entries(path)
                      if fnmatch.fnmatchcase(below.name, part) and (rest or below.is_symlink())]
        elif part:
            looks.append((path / part, rest))
    return [f"{LABEL}: cannot open {path.relative_to(root).as_posix()}: {err}" for path, err in sorted(found.items())]


def _surfaces(root):
    found = {"files": [name for name in _FILES if os.path.isfile(root / name)]}
    for key, patterns in _GLOBS:
        found[key] = _glob_files(root, patterns)

    mcp_configs = []
    for rel in (".mcp.json", ".agents/mcp_config.json", ".codex/config.toml",
                "opencode.json", "opencode.jsonc"):
        if os.path.isfile(root / rel):
            mcp_configs.append(rel)
    found["mcp_configs"] = sorted(set(mcp_configs))

    pkg = root / "package.json"
    if os.path.isfile(pkg):
        data = _peek_json_dict(pkg)
        pi = data.get("pi") if data else None
        if isinstance(pi, dict) and "skills" in pi:
            found["plugins"] = sorted(set(found["plugins"] + ["package.json"]))
    return found


def _cli_surfaces(surfaces, files_set):
    def pick(seq, prefixes):
        return [x for x in seq if any(x == p or x.startswith(p) for p in prefixes)]

    def existing(paths):
        return [p for p in paths if p in files_set]

    claude_s = {
        "instructions": existing(["CLAUDE.md"]) + pick(surfaces["rules"], (".claude/rules/",)),
        "hooks": list(surfaces["settings"]),
        "agents": pick(surfaces["agents"], (".claude/agents/",)),
        "skills": pick(surfaces["skills"], (".claude/skills/",)),
        "plugins": existing([".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"]),
        "mcp": existing([".mcp.json"]),
    }
    codex_s = {
        "instructions": existing(["AGENTS.md"]),
        "hooks": existing([".codex/hooks.json", ".codex/config.toml"]),
        "agents": pick(surfaces["agents"], (".codex/agents/",)),
        "skills": pick(surfaces["skills"], (".codex/skills/",)),
        "plugins": existing([".codex-plugin/plugin.json", ".agents/plugins/marketplace.json"]),
        "mcp": existing([".codex/config.toml"]),
    }
    agy_s = {
        "instructions": existing(["GEMINI.md"]) + pick(surfaces["rules"], (".agents/rules/",)),
        "hooks": existing([".agents/hooks.json"]),
        "agents": [],
        "skills": pick(surfaces["skills"], (".agents/skills/",)),
        "plugins": existing([".antigravity-plugin/plugin.json"]),
        "mcp": existing([".agents/mcp_config.json"]),
    }
    opencode_s = {
        "instructions": existing(["AGENTS.md"]),
        "hooks": pick(surfaces["hook_configs"], (".opencode/plugins/",)),
        "agents": pick(surfaces["agents"], (".opencode/agents/",)),
        "skills": pick(surfaces["skills"], (".opencode/skills/",)),
        "plugins": pick(surfaces["plugins"], (".opencode/plugins/",)),
        "mcp": existing(["opencode.json", "opencode.jsonc"]),
    }
    omp_s = {
        "instructions": existing(["AGENTS.md"]),
        "hooks": pick(surfaces["hook_configs"], (".pi/", ".omp/")),
        "agents": [],
        "skills": pick(surfaces["skills"], (".pi/skills/", ".omp/skills/")),
        "plugins": [p for p in surfaces["plugins"] if p == "package.json"],
        "mcp": [],
    }
    grok_s = {
        "instructions": existing(["AGENTS.md", "CLAUDE.md"]),
        "hooks": [],
        "agents": [],
        "skills": [],
        "plugins": existing([".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"]),
        "mcp": [],
    }
    # AGENTS.md/CLAUDE.md are shared instruction files; determine "configured"
    # from CLI-specific surfaces for codex/opencode/omp/grok when appropriate.
    all_map = {
        "claude": claude_s,
        "codex": codex_s,
        "agy": agy_s,
        "opencode": opencode_s,
        "omp": omp_s,
        "grok": grok_s,
    }
    return all_map


def _detect_clis(surfaces, which, target_cli):
    files_set = set(surfaces["files"])
    per_cli = _cli_surfaces(surfaces, files_set)
    selected = SUPPORTED_CLIS if target_cli == "all" else (target_cli,)
    out = {}
    for name in selected:
        cs = per_cli[name]
        if name in ("codex", "opencode", "omp"):
            configured = any(bool(cs[k]) for k in ("hooks", "agents", "skills", "plugins", "mcp"))
        elif name == "grok":
            configured = bool(cs["plugins"])
        else:
            configured = any(bool(v) for v in cs.values())
        out[name] = {
            "installed": bool(which(name)),
            "configured": configured,
            "surfaces": cs,
        }
    return out


def _extract_hook_commands(obj):
    cmds = []
    if isinstance(obj, dict):
        if obj.get("type") == "command" and isinstance(obj.get("command"), str):
            args = obj.get("args")  # exec form: no shell splits the command
            cmds.append([obj["command"], *args] if isinstance(args, list) else obj["command"])
        for v in obj.values():
            cmds.extend(_extract_hook_commands(v))
    elif isinstance(obj, list):
        for item in obj:
            cmds.extend(_extract_hook_commands(item))
    return cmds


def _project_path(root, word, base):
    """The file WORD names, or None when only a shell or another machine
    could say. A relative path starts at BASE, where the command runs;
    BASE is None when that place is unknown."""
    in_project = _PROJECT_DIR.match(word)
    if in_project:
        word, base = word[in_project.end():], root
    elif word.startswith("~/"):
        word = str(Path.home() / word[2:])
    if re.search(r"[$`%{\\]", word) or word.startswith("~"):
        return None
    if base is None:
        return Path(word) if word.startswith("/") else None
    return base / word  # an absolute path replaces base


def _is_missing(path):
    """True only when PATH is known to be absent."""
    try:
        os.stat(path)
    except OSError as err:
        return err.errno in (errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP)
    except ValueError:  # a null byte
        return True
    return False


def _lacks_execute_bit(path):
    try:
        return path.is_file() and not os.access(path, os.X_OK)
    except OSError:
        return False


def _script_of(tokens):
    """The script an interpreter command runs (`python3 -u x.py`), or None."""
    words = [t for t in tokens if t != "env" and not t.endswith("/env")]
    while words and re.match(r"\w+=", words[0]):
        words = words[1:]
    if not words:
        return None
    program, rest = words[0].rsplit("/", 1)[-1], words[1:]
    if not _INTERPRETERS.fullmatch(program):
        return None
    if program in _NEEDS_RUN and rest[:1] != ["run"]:
        return None
    if rest[:1] == ["run"]:
        rest = rest[1:]
    for word in rest:
        if _NOT_A_SCRIPT_NEXT.fullmatch(word):
            return None
        if not word.startswith("-"):
            if re.match(r"\w{2,}:", word):  # https:, jsr:, npm:
                return None
            return word if _SCRIPT.fullmatch(word.rsplit("/", 1)[-1]) else None
    return None


def _check_command(root, rel, cmd, which, problems, kind="hook", base=...):
    """Report a command whose program or script is not there. BASE is where
    it runs: ROOT unless given, None when unknown."""
    base = root if base is ... else base
    if isinstance(cmd, list):
        tokens = [str(t) for t in cmd if str(t).strip()]
    elif isinstance(cmd, str):
        try:
            tokens = shlex.split(cmd)
        except ValueError:
            return
    else:
        return
    # shlex drops the backslashes of a Windows path: no script to look up.
    windows = isinstance(cmd, str) and re.search(r"\w\\\w", cmd)
    script = None if windows else _script_of(tokens)
    if script:
        path = _project_path(root, script, base)
        if path and _is_missing(path):
            problems.append(f"{LABEL}: {rel} {kind} command targets missing path '{script}'")
    head = next((t for t in tokens if "=" not in t), None)
    if not head or head in _SHELL_BUILTINS:
        return
    # A bare name is looked up on PATH, wherever the command runs.
    path = _project_path(root, head, base if "/" in head else root)
    if path is None:
        return
    if "/" in head:
        if _is_missing(path):
            problems.append(f"{LABEL}: {rel} {kind} command targets missing path '{head}'")
        elif not head.endswith(".ps1") and _lacks_execute_bit(path):
            problems.append(f"{LABEL}: {rel} {kind} command '{head}' is not executable"
                            " (chmod +x it, or name its interpreter)")
    elif not which(head):
        problems.append(f"{LABEL}: {rel} {kind} command binary '{head}' not found on PATH")


def _check_mcp_servers(root, rel, servers, which, problems):
    if not isinstance(servers, dict):
        return
    for name, cfg in servers.items():
        if not isinstance(cfg, dict):
            continue
        # Claude Code's .mcp.json has no per-server off switch.
        if rel != ".mcp.json" and (cfg.get("disabled") is True
                                   or cfg.get("enabled") is False):
            continue
        cmd = cfg.get("command")
        if not cmd:
            continue
        cwd = cfg.get("cwd")
        base = _project_path(root, cwd, root) if isinstance(cwd, str) and cwd else root
        if isinstance(cmd, list):
            _check_command(root, rel, cmd, which, problems, kind=f"MCP '{name}'", base=base)
        elif isinstance(cmd, str):
            args = cfg.get("args")
            if isinstance(args, list) and " " not in cmd:
                _check_command(root, rel, [cmd] + args, which, problems, kind=f"MCP '{name}'", base=base)
            else:
                _check_command(root, rel, cmd, which, problems, kind=f"MCP '{name}'", base=base)


def _check_agents(root, agent_files, problems):
    declared = set()
    for rel in agent_files:
        text, prob = cli.read_file(root / rel, rel, str)
        if prob:
            problems.append(f"{LABEL}: {prob}")
            continue
        fm = protocol.parse_frontmatter(text or "")
        if not fm or not fm.get("name"):
            problems.append(f"{LABEL}: {rel} lacks frontmatter 'name:' (agent is inert in Claude Code)")
        else:
            declared.add(str(fm["name"]).strip().lower())
    if _closed(root, (_TEAM_FILES,)):  # glob() raises there on Python 3.12
        return declared
    for path in sorted((root / ".claude/agents").glob("*/**/*.md")):  # a file there may be plain notes
        text, _prob = cli.read_file(path, path.name, str)
        fm = protocol.parse_frontmatter(text or "")
        if fm and fm.get("name"):
            declared.add(str(fm["name"]).strip().lower())
    return declared


def _check_subagent_refs(root, declared, problems):
    if not declared or _closed(root, (_TEAM_FILES,)):  # an agent may be in there
        return
    for rel_dir in (".claude", ".agents"):
        d = root / rel_dir
        if not os.path.isdir(d):
            continue
        for path in sorted(d.rglob("*.md")):
            rel = path.relative_to(root).as_posix()
            text, prob = cli.read_file(path, rel, str)
            if prob or not text:
                continue
            for m in _SUBAGENT_RE.finditer(text):
                name = m.group(1)
                low = name.lower()
                if ":" in low:
                    continue  # a plugin's agent
                if low not in declared and low not in _BUILTIN_SUBAGENTS:
                    problems.append(
                        f"{LABEL}: {rel} references unknown subagent_type {name!r}"
                    )


def _rejected_mcp_servers(root, surfaces):
    """The .mcp.json servers that the project's own settings turn off."""
    rejected = set()
    for rel in surfaces["settings"]:
        names = (_peek_json_dict(root / rel) or {}).get("disabledMcpjsonServers")
        if isinstance(names, list):
            rejected.update(name for name in names if isinstance(name, str))
    return rejected


def _check_claude(root, surfaces, which, add_problem):
    claude_agents = [a for a in surfaces["agents"] if a.startswith(".claude/agents/")]
    agent_probs = []
    declared = _check_agents(root, claude_agents, agent_probs)
    for p in agent_probs:
        add_problem(p)
    ref_probs = []
    _check_subagent_refs(root, declared, ref_probs)
    for p in ref_probs:
        add_problem(p)

    for rel in surfaces["settings"]:
        data, prob = _read_json(root, rel)
        if prob:
            add_problem(prob)
            continue
        probs = []
        for cmd in _extract_hook_commands(data):
            _check_command(root, rel, cmd, which, probs, kind="hook")
        if data.get("mcpServers"):
            probs.append(f"{LABEL}: {rel} has 'mcpServers', which Claude Code does"
                         " not read there (move it to .mcp.json)")
        for p in probs:
            add_problem(p)

    if os.path.isfile(root / ".mcp.json"):
        data, prob = _read_json(root, ".mcp.json")
        if prob:
            add_problem(prob)
        else:
            servers = data["mcpServers"] if "mcpServers" in data else data
            rejected = _rejected_mcp_servers(root, surfaces)
            if isinstance(servers, dict):
                servers = {name: cfg for name, cfg in servers.items()
                           if name not in rejected}
            probs = []
            _check_mcp_servers(root, ".mcp.json", servers, which, probs)
            for p in probs:
                add_problem(p)

    for rel in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"):
        if os.path.isfile(root / rel):
            _data, prob = _read_json(root, rel)
            if prob:
                add_problem(prob)


def _check_agy(root, which, add_problem):
    hooks_rel = ".agents/hooks.json"
    if os.path.isfile(root / hooks_rel):
        data, prob = _read_json(root, hooks_rel)
        if prob:
            add_problem(prob)
        else:
            for key, val in data.items():
                if key == "version":
                    add_problem(
                        f"{LABEL}: {hooks_rel} has top-level key 'version' "
                        "(Antigravity treats every top-level key as a hook spec; "
                        "extra 'version' key disables the file)"
                    )
                elif key in ("$schema", "hooks") or not isinstance(val, (dict, list)):
                    add_problem(
                        f"{LABEL}: {hooks_rel} has invalid top-level key '{key}' "
                        "(Antigravity treats every top-level key as a hook spec)"
                    )
                else:
                    if isinstance(val, list) or val.keys() & {"type", "matcher", "hooks", "command"}:
                        add_problem(
                            f"{LABEL}: {hooks_rel} has handlers directly under '{key}' "
                            "(Antigravity reads a hook name there, with its events inside)"
                        )
                    probs = []
                    for cmd in _extract_hook_commands(val):
                        # Antigravity runs a hook from the file's own directory.
                        _check_command(root, hooks_rel, cmd, which, probs, kind="hook",
                                       base=root / ".agents")
                    for p in probs:
                        add_problem(p)

    mcp_rel = ".agents/mcp_config.json"
    if os.path.isfile(root / mcp_rel):
        data, prob = _read_json(root, mcp_rel)
        if prob:
            add_problem(prob)
        else:
            servers = data["mcpServers"] if "mcpServers" in data else data
            probs = []
            _check_mcp_servers(root, mcp_rel, servers, which, probs)
            for p in probs:
                add_problem(p)

    plugin_rel = ".antigravity-plugin/plugin.json"
    if os.path.isfile(root / plugin_rel):
        data, prob = _read_json(root, plugin_rel)
        if prob:
            add_problem(prob)
        elif "experimental" in data:
            add_problem(
                f"{LABEL}: {plugin_rel} contains forbidden 'experimental' key"
            )


def _check_codex(root, surfaces, which, add_problem):
    cfg_rel = ".codex/config.toml"
    if os.path.isfile(root / cfg_rel):
        data, prob = _read_toml(root, cfg_rel)
        if prob:
            add_problem(prob)
        else:
            probs = []
            if "mcp_servers" in data:
                _check_mcp_servers(root, cfg_rel, data["mcp_servers"], which, probs)
            if "hooks" in data:
                for cmd in _extract_hook_commands(data["hooks"]):
                    _check_command(root, cfg_rel, cmd, which, probs, kind="hook")
            if "notify" in data and data["notify"]:
                _check_command(root, cfg_rel, data["notify"], which, probs, kind="notify")
            for p in probs:
                add_problem(p)

    hooks_rel = ".codex/hooks.json"
    if os.path.isfile(root / hooks_rel):
        data, prob = _read_json(root, hooks_rel)
        if prob:
            add_problem(prob)
        else:
            probs = []
            for cmd in _extract_hook_commands(data):
                _check_command(root, hooks_rel, cmd, which, probs, kind="hook")
            for p in probs:
                add_problem(p)

    for rel in surfaces["agents"]:
        if rel.startswith(".codex/agents/") and rel.endswith(".toml"):
            _data, prob = _read_toml(root, rel)
            if prob:
                add_problem(prob)

    for rel in (".codex-plugin/plugin.json", ".agents/plugins/marketplace.json"):
        if os.path.isfile(root / rel):
            _data, prob = _read_json(root, rel)
            if prob:
                add_problem(prob)


def _opencode_servers(data):
    """OpenCode's server tables: V1 names servers under `mcp`, V2 under
    `mcp.servers`, and one file may use both."""
    mcp = data.get("mcp")
    if not isinstance(mcp, dict):
        return []
    nested = mcp.get("servers")
    if not isinstance(nested, dict) or "command" in nested or "url" in nested:
        return [mcp]
    return [{name: cfg for name, cfg in mcp.items() if name != "servers"}, nested]


def _check_opencode(root, surfaces, which, add_problem):
    for rel in ("opencode.json", "opencode.jsonc"):
        if os.path.isfile(root / rel):
            data, prob = _read_jsonc(root, rel)
            if prob:
                add_problem(prob)
            else:
                probs = []
                for servers in _opencode_servers(data):
                    _check_mcp_servers(root, rel, servers, which, probs)
                for p in probs:
                    add_problem(p)

    for rel in surfaces["agents"]:
        if rel.startswith(".opencode/agents/"):
            _text, prob = cli.read_file(root / rel, rel, str)
            if prob:
                add_problem(f"{LABEL}: {prob}")


def _check_omp(root, add_problem):
    pkg = root / "package.json"
    if not os.path.isfile(pkg):
        return
    data, prob = _read_json(root, "package.json")
    if prob:
        add_problem(prob)
        return
    pi = data.get("pi")
    if not isinstance(pi, dict) or "skills" not in pi:
        return
    skills = pi["skills"]
    if not isinstance(skills, list) or not all(isinstance(s, str) for s in skills):
        add_problem(f"{LABEL}: package.json pi.skills must be a list of directory paths")
        return
    for entry in skills:
        if _is_missing(root / entry):
            add_problem(f"{LABEL}: package.json pi.skills entry '{entry}' does not exist")


def _check_grok(root, add_problem):
    for rel in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"):
        if os.path.isfile(root / rel):
            _data, prob = _read_json(root, rel)
            if prob:
                add_problem(prob)


def _check_makefile_readme(root, problems):
    mk = root / "Makefile"
    rm = root / "README.md"
    if not (os.path.isfile(mk) and os.path.isfile(rm)):
        return
    mk_text, p1 = cli.read_file(mk, "Makefile", str)
    rm_text, p2 = cli.read_file(rm, "README.md", str)
    if p1 or p2 or not mk_text or not rm_text:
        return
    targets = {t for rule in _MAKE_RULE.findall(mk_text) for t in rule.split()}
    if _MAKE_INCLUDE.search(mk_text) or any("%" in t or "$" in t for t in targets):
        return  # rules this text does not list
    for tgt in _readme_make_targets(rm_text):
        if tgt not in targets:
            problems.append(f"{LABEL}: README.md names 'make {tgt}' which is not a target in Makefile")


def _readme_make_targets(text):
    """Targets of the `make` commands in README code: a fenced block or an
    inline span. Prose ("make sure") is not a command. A call with -C or -f
    reads another Makefile, so it names nothing here."""
    code, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif fenced:
            code.append(line)
        else:
            code.extend(_CODE_SPAN.findall(line))
    targets = []
    for snippet in code:
        for call in _MAKE_CALL.finditer(snippet):
            args = call.group(1).split()
            if any(a.startswith(("-C", "-f", "--directory", "--file")) for a in args):
                continue
            for prev, arg in zip([""] + args, args):
                if arg.startswith("-") or re.search(r"[=<>{}$*\[\]]|\.\.\.", arg):
                    continue
                if prev in ("-j", "-l") and arg.isdigit():
                    continue
                if arg not in targets:
                    targets.append(arg)
    return targets


COMPANION_CLI_BINS = (
    ("codegraph", "codegraph"),
    ("ripwire", "ripwire"),
    ("markitdown", "markitdown"),
    ("deepsec", "deepsec"),
    ("jscpd", "jscpd"),
    ("ccusage", "ccusage"),
    ("abtop", "abtop"),
    ("codeburn", "codeburn"),
    ("claude-squad", "claude-squad"),
    ("worktrunk", "wt"),
    ("stryker-js", "stryker"),
    ("promptfoo", "promptfoo"),
    ("repomix", "repomix"),
    ("agentlint", "agentlint"),
    ("nono", "nono"),
    ("playwright-cli", "playwright-cli"),
    ("knip", "knip"),
    ("skylos", "skylos"),
    ("hallmark", "hallmark"),
    ("gepa", "gepa"),
    ("fastmcp", "fastmcp"),
    ("ratchet", "ratchet"),
    ("gitingest", "gitingest"),
    ("agent-browser", "agent-browser"),
    ("roundtable", "roundtable"),
    ("herdr-app", "herdr-app"),
    ("hindsight", "hindsight"),
    ("orca", "orca"),
    ("codexbar", "codexbar"),
    ("docling", "docling"),
    ("crit", "crit"),
    ("open-code-review", "ocr"),
    ("strix", "strix"),
    ("code-on-incus", "coi"),
    ("agent-desktop", "agent-desktop"),
    ("herdr", "herdr"),
    ("t3code", "t3"),
    ("xerj", "xerj"),
)
COMPANION_MCP_KEYS = (
    ("context7", ("context7",)),
    ("playwright", ("playwright",)),
    ("serena", ("serena",)),
    ("chrome-devtools-mcp", ("chrome-devtools", "chrome_devtools")),
    ("github-mcp-server", ("github",)),
    ("codegraph", ("codegraph",)),
    ("agentmemory", ("agentmemory",)),
    ("hindsight", ("hindsight",)),
    ("xerj", ("xerj",)),
    ("agent-desktop", ("agent-desktop", "agent_desktop")),
)
COMPANION_SKILL_SLUGS = (
    "resolving-merge-conflicts",
    "documentation-and-adrs",
    "web-quality-skills",
    "last30days-skill",
    "archify",
    "graphify",
    "brooks-lint",
    "i-have-adhd",
    "ghostsecurity",
    "security-audit-skill",
    "modern-web-guidance",
    "hallmark",
    "ui-ux-pro-max",
    "ponytail",
    "elephant-goldfish-model",
    "gstack",
    "emilkowalski-skills",
    "docling",
)
_COMPANION_SKILL_DIRS = (
    ".claude/skills",
    ".agents/skills",
    ".codex/skills",
    ".opencode/skills",
)


def _detect_companion_tools(root, which):
    installed_cli = sorted({name for name, binary in COMPANION_CLI_BINS if which(binary)})
    mcp_keys = set()
    for rel in (".mcp.json", ".agents/mcp_config.json"):
        path = root / rel
        if not os.path.isfile(path):
            continue
        data = _peek_json_dict(path)
        servers = data.get("mcpServers") if data else None
        if isinstance(servers, dict):
            mcp_keys.update(str(k) for k in servers)
    codex_toml = root / ".codex/config.toml"
    if os.path.isfile(codex_toml):
        try:
            data = tomllib.loads(codex_toml.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            data = None
        servers = data.get("mcp_servers") if isinstance(data, dict) else None
        if isinstance(servers, dict):
            mcp_keys.update(str(k) for k in servers)
    for rel in ("opencode.json", "opencode.jsonc"):
        path = root / rel
        if not os.path.isfile(path):
            continue
        try:
            data = _parse_jsonc(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            data = None
        for servers in _opencode_servers(data) if isinstance(data, dict) else ():
            mcp_keys.update(str(k) for k in servers)
    configured_mcp = sorted({
        name for name, tokens in COMPANION_MCP_KEYS
        if any(tok in key.lower() for key in mcp_keys for tok in tokens)
    })
    known_skills = set(COMPANION_SKILL_SLUGS)
    found_skills = set()
    for rel_dir in _COMPANION_SKILL_DIRS:
        skills_dir = root / rel_dir
        if not os.path.isdir(skills_dir) or refused(skills_dir):
            continue
        for entry in skills_dir.iterdir():
            if entry.name in known_skills and os.path.isdir(entry):
                found_skills.add(entry.name)
    return {
        "installed_cli": installed_cli,
        "configured_mcp": configured_mcp,
        "installed_skills": sorted(found_skills),
        "checked_cli_count": len(COMPANION_CLI_BINS),
        "checked_mcp_count": len(COMPANION_MCP_KEYS),
        "checked_skill_count": len(COMPANION_SKILL_SLUGS),
    }


def scan(root, git=None, which=shutil.which, target_cli="all"):
    root = Path(root).resolve()
    git = git or cli.runner("git", errors="surrogateescape")
    recon = _recon(root, git)
    surfaces = _surfaces(root)
    clis = _detect_clis(surfaces, which, target_cli)
    problems = []
    seen = set()

    def add_problem(msg):
        if msg not in seen:
            seen.add(msg)
            problems.append(msg)

    for problem in _closed(root, (*_FILES, *(p for _, patterns in _GLOBS for p in patterns), _TEAM_FILES,
                                  "docs/backlog.md", "package.json", "README.md")):
        add_problem(problem)
    active = SUPPORTED_CLIS if target_cli == "all" else (target_cli,)
    if "claude" in active:
        _check_claude(root, surfaces, which, add_problem)
    if "agy" in active:
        _check_agy(root, which, add_problem)
    if "codex" in active:
        _check_codex(root, surfaces, which, add_problem)
    if "opencode" in active:
        _check_opencode(root, surfaces, which, add_problem)
    if "omp" in active:
        _check_omp(root, add_problem)
    if "grok" in active:
        _check_grok(root, add_problem)
    if target_cli == "all":
        _check_makefile_readme(root, problems)
    companion_tools = _detect_companion_tools(root, which)
    return {
        "cli": target_cli,
        "clis": clis,
        "recon": recon,
        "surfaces": surfaces,
        "companion_tools": companion_tools,
        "problems": problems,
    }, problems


def _parse_args(argv):
    target_cli = None
    as_json = False
    positional = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--json":
            as_json = True
        elif arg == "--cli":
            if target_cli is not None or i + 1 >= len(argv):
                return None
            target_cli = argv[i + 1]
            i += 1
        elif arg.startswith("--cli="):
            if target_cli is not None:
                return None
            target_cli = arg[len("--cli="):]
        elif arg.startswith("-"):
            return None
        else:
            positional.append(arg)
        i += 1
    if len(positional) > 1:
        return None
    if target_cli is None:
        target_cli = "all"
    elif target_cli != "all" and target_cli not in SUPPORTED_CLIS:
        return None
    return (Path(positional[0] if positional else "."), target_cli, as_json)


def main(argv):
    """`python3 tools/automate_scan.py [root] [--cli <name|all>] [--json]` — multi-CLI recon and inertness scanner."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    parsed = _parse_args(argv)
    if parsed is None:
        print(USAGE)
        return 2
    root, target_cli, as_json = parsed
    if not root.is_dir():
        print(f"{LABEL}: {root} is not a directory")
        return 2
    model, problems = scan(root, target_cli=target_cli)
    if as_json:
        print(json.dumps(model, indent=2))
        return 1 if problems else 0
    r = model["recon"]
    s = model["surfaces"]
    configured = [k for k, v in model["clis"].items() if v["configured"]]
    installed = [k for k, v in model["clis"].items() if v["installed"]]
    print(f"{LABEL}: repo={r['root']} head={r['head'] or 'none'} unclaimed_seeds={r['unclaimed_seeds']}")
    print(f"{LABEL}: cli={target_cli} configured=[{', '.join(configured)}] installed=[{', '.join(installed)}]")
    print(f"{LABEL}: files={len(s['files'])} rules={len(s['rules'])} settings={len(s['settings'])} "
          f"hooks={len(s['hook_configs'])} agents={len(s['agents'])} skills={len(s['skills'])} "
          f"plugins={len(s['plugins'])} mcp={len(s['mcp_configs'])} "
          f"workflows={len(s['workflows'])} retros={len(s['retros'])}")
    ct = model["companion_tools"]
    skills_part = f" skills=[{', '.join(ct['installed_skills'])}]" if ct["installed_skills"] else ""
    print(f"{LABEL}: companion_tools installed=[{', '.join(ct['installed_cli'])}] "
          f"mcp=[{', '.join(ct['configured_mcp'])}]{skills_part}")
    if r["top_churn"]:
        print(f"{LABEL}: top churn: " + ", ".join(f"{c['path']} ({c['commits']})" for c in r["top_churn"][:5]))
    if r["shallow"]:
        print(f"{LABEL}: top churn: the clone is shallow, so older commits are not counted (git fetch --unshallow)")
    return cli.report(LABEL, problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
