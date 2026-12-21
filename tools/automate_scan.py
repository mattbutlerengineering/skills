#!/usr/bin/env python3
"""automate-scan: read-only recon and automation-surface inertness scanner.

Reports git churn, instruction/hook/agent/workflow surfaces, inert
.claude/agents/*.md files, broken subagent_type refs, missing hook
binaries, and Makefile/README target drift. Stdlib only, portable.
"""
import json
import re
import shlex
import shutil
import sys
from collections import Counter
from pathlib import Path

import cli
import protocol

LABEL = "automate-scan"
USAGE = f"{LABEL}: usage: python3 tools/automate_scan.py [root] [--json]"

_BUILTIN_SUBAGENTS = {"explore", "plan", "general-purpose", "research", "self", "image-generator"}
_SUBAGENT_RE = re.compile(r"""subagent_type["']?\s*[:=]\s*["']([A-Za-z0-9_:-]+)["']""")
_MAKE_TARGET_DEF = re.compile(r"^([A-Za-z0-9_.-]+)\s*:(?!=)", re.MULTILINE)
_MAKE_CALL = re.compile(r"\bmake\s+([A-Za-z0-9_.-]+)")
_SHELL_BUILTINS = {"if", "then", "else", "fi", "for", "do", "done", "case", "esac",
                   "echo", "printf", "test", "true", "false", "cd", "export", "set",
                   "exit", "exec", "command", "sh", "bash", "zsh"}


def _recon(root, git):
    info = {"root": str(root.resolve()), "head": None, "top_churn": [], "unclaimed_seeds": 0}
    try:
        info["head"] = git(["-C", str(root), "rev-parse", "--short", "HEAD"]).stdout.strip()
        log_out = git(["-C", str(root), "log", "-n", "50", "--name-only", "--pretty=format:"]).stdout
        counter = Counter(ln.strip() for ln in log_out.splitlines() if ln.strip())
        info["top_churn"] = [{"path": p, "commits": c} for p, c in counter.most_common(10)]
    except cli.CLI_FAILURES:
        pass
    backlog = root / "docs" / "backlog.md"
    if backlog.is_file():
        text, prob = cli.read_file(backlog, "docs/backlog.md", str)
        if not prob and text:
            info["unclaimed_seeds"] = sum(
                1 for e in protocol.parse_backlog(text) if e["claimed"] is None
            )
    return info


def _surfaces(root):
    found = {}
    singles = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", ".mcp.json", "Makefile",
               ".agents/hooks.json", ".codex/config.toml")
    found["files"] = [s for s in singles if (root / s).is_file()]
    globs = (
        ("rules", (".claude/rules/*.md", ".agents/rules/*.md")),
        ("settings", (".claude/settings*.json",)),
        ("agents", (".claude/agents/*.md",)),
        ("workflows", (".github/workflows/*.yml", ".github/workflows/*.yaml")),
        ("retros", ("docs/**/retro.md",)),
    )
    for key, patterns in globs:
        items = []
        for pat in patterns:
            items.extend(p.relative_to(root).as_posix() for p in sorted(root.glob(pat)) if p.is_file())
        found[key] = sorted(set(items))
    return found


def _extract_hook_commands(obj):
    cmds = []
    if isinstance(obj, dict):
        if obj.get("type") == "command" and isinstance(obj.get("command"), str):
            cmds.append(obj["command"])
        for v in obj.values():
            cmds.extend(_extract_hook_commands(v))
    elif isinstance(obj, list):
        for item in obj:
            cmds.extend(_extract_hook_commands(item))
    return cmds


def _check_agents(root, agent_files, problems):
    declared = set()
    for rel in agent_files:
        p = root / rel
        fm = protocol.read_frontmatter(p)
        if not fm or not fm.get("name"):
            problems.append(f"{LABEL}: {rel} lacks frontmatter 'name:' (agent is inert in Claude Code)")
        else:
            declared.add(str(fm["name"]).strip().lower())
    return declared


def _check_subagent_refs(root, declared, problems):
    if not declared:
        return
    for rel_dir in (".claude", ".agents"):
        d = root / rel_dir
        if not d.is_dir():
            continue
        for path in sorted(d.rglob("*.md")):
            rel = path.relative_to(root).as_posix()
            text, prob = cli.read_file(path, rel, str)
            if prob or not text:
                continue
            for m in _SUBAGENT_RE.finditer(text):
                name = m.group(1)
                low = name.lower()
                if low not in declared and low not in _BUILTIN_SUBAGENTS:
                    problems.append(
                        f"{LABEL}: {rel} references unknown subagent_type {name!r}"
                    )


def _check_hooks(root, hook_files, which, problems):
    for rel in hook_files:
        p = root / rel
        if not p.is_file():
            continue
        data, prob = cli.read_file(p, rel, dict)
        if prob or not data:
            continue
        for cmd in _extract_hook_commands(data):
            try:
                tokens = shlex.split(cmd)
            except ValueError:
                continue
            head = next((t for t in tokens if "=" not in t), None)
            if not head or head in _SHELL_BUILTINS or head.startswith("$"):
                continue
            if "/" in head:
                candidate = Path(head) if Path(head).is_absolute() else (root / head)
                if not candidate.exists():
                    problems.append(f"{LABEL}: {rel} hook command targets missing path '{head}'")
            elif not which(head):
                problems.append(f"{LABEL}: {rel} hook command binary '{head}' not found on PATH")


def _check_makefile_readme(root, problems):
    mk = root / "Makefile"
    rm = root / "README.md"
    if not (mk.is_file() and rm.is_file()):
        return
    mk_text, p1 = cli.read_file(mk, "Makefile", str)
    rm_text, p2 = cli.read_file(rm, "README.md", str)
    if p1 or p2 or not mk_text or not rm_text:
        return
    targets = {t for t in _MAKE_TARGET_DEF.findall(mk_text) if not t.startswith(".")}
    for m in _MAKE_CALL.finditer(rm_text):
        tgt = m.group(1)
        if tgt not in targets and tgt not in ("-C", "-f", "-j"):
            problems.append(f"{LABEL}: README.md names 'make {tgt}' which is not a target in Makefile")


def scan(root, git=None, which=shutil.which):
    root = Path(root).resolve()
    git = git or cli.runner("git")
    recon = _recon(root, git)
    surfaces = _surfaces(root)
    problems = []
    declared = _check_agents(root, surfaces["agents"], problems)
    _check_subagent_refs(root, declared, problems)
    hook_files = list(surfaces["settings"])
    if (root / ".agents" / "hooks.json").is_file():
        hook_files.append(".agents/hooks.json")
    _check_hooks(root, hook_files, which, problems)
    _check_makefile_readme(root, problems)
    return {"recon": recon, "surfaces": surfaces, "problems": problems}, problems


def main(argv):
    """`python3 tools/automate_scan.py [root] [--json]` — recon and automation inertness scanner."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    args = list(argv)
    as_json = "--json" in args
    if as_json:
        args.remove("--json")
    if any(a.startswith("-") for a in args) or len(args) > 1:
        print(USAGE)
        return 2
    root = Path(args[0] if args else ".")
    if not root.is_dir():
        print(f"{LABEL}: {root} is not a directory")
        return 2
    model, problems = scan(root)
    if as_json:
        print(json.dumps(model, indent=2))
        return 1 if problems else 0
    r = model["recon"]
    s = model["surfaces"]
    print(f"{LABEL}: repo={r['root']} head={r['head'] or 'none'} unclaimed_seeds={r['unclaimed_seeds']}")
    print(f"{LABEL}: files={len(s['files'])} rules={len(s['rules'])} settings={len(s['settings'])} "
          f"agents={len(s['agents'])} workflows={len(s['workflows'])} retros={len(s['retros'])}")
    if r["top_churn"]:
        print(f"{LABEL}: top churn: " + ", ".join(f"{c['path']} ({c['commits']})" for c in r["top_churn"][:5]))
    return cli.report(LABEL, problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
