#!/usr/bin/env python3
"""release_due: is a plugin release owed, and to which version (ADR-0143).

Installed plugin caches refresh only when `.claude-plugin/plugin.json`'s
version moves (ADR-0095), so shipped changes that land without a bump
never reach an install. This tool answers "is a bump owed?" from git
alone: the baseline is the newest commit that changed the version line,
whoever made it (a release PR or a Conductor merge), and a release is
owed when a commit since then touched a shipped path.

  release_due.py            print `due: A -> B (N commit(s))` or
                            `release: not due`; exit 0 either way
  release_due.py --apply    when due, write the new version into
                            the plugin manifests

A minor bump when any counted commit is a `feat`, else a patch; never an
automatic major. Problems print as label-prefixed strings and exit 1;
any other argument prints the usage and exits 2.
Root-only: no payload tool imports it.
"""
import json
import re
import subprocess
import sys
from pathlib import Path


# one-owner: trigger_eval.ROOT (ADR-0061) — independent root-only CLI entrypoint resolving its own repo root
ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ".claude-plugin/plugin.json"
PLUGIN_MIRRORS = (".antigravity-plugin/plugin.json",
                  ".codex-plugin/plugin.json")
# What an install receives. docs/, tests/, evals/ and the ledgers are not
# in the plugin payload, so a change there owes no release.
SHIPPED_PREFIXES = ("skills/", "tools/", "output-styles/",
                    "vendor/", ".claude-plugin/", ".antigravity-plugin/",
                    ".codex-plugin/", ".agents/")
SHIPPED_FILES = ("docs/pipeline-protocol.md", "CONTEXT.md", "package.json")
USAGE = "release: usage: python3 tools/release_due.py [--apply]"
RECORD = "\x1e"
VERSION = re.compile(r'("version"\s*:\s*")([^"]*)(")')
SEMVER = re.compile(r"(\d+)\.(\d+)\.(\d+)")
FEAT = re.compile(r"feat(\([^)]*\))?!?:")
# one-owner: cli.CLI_FAILURES (ADR-0091) — release_due is root-only and avoids importing mirrored cli.py
FAILURES = (subprocess.CalledProcessError, subprocess.TimeoutExpired,
            OSError, UnicodeDecodeError)


def git_runner(args):
    """git, raising FAILURES. Local rather than cli.runner so this
    root-only tool stays off the ADR-0091 root-to-mirrored import pin."""
    return subprocess.run(["git", *args], check=True, capture_output=True,
                          text=True, encoding="utf-8", timeout=120)


def _detail(err):
    lines = [l.strip() for l in (getattr(err, "stderr", "") or "").splitlines()
             if l.strip()]
    return lines[-1] if lines else str(err)


def at_version(text, version):
    """`text` with its first "version" value replaced."""
    return VERSION.sub(lambda m: m.group(1) + version + m.group(3), text,
                       count=1)


def _commits(git, base):
    """[(subject, [files])] for the commits after `base`."""
    out = git(["log", "--format=" + RECORD + "%s", "--name-only",
               f"{base}..HEAD"]).stdout
    commits = []
    for record in out.split(RECORD)[1:]:
        subject, _, rest = record.partition("\n")
        commits.append((subject.strip(),
                        [f for f in rest.splitlines() if f.strip()]))
    return commits


def plan(git):
    """(result, problems): result is None when no release is owed, else
    {current, new, commits}. `git` is a git runner's shape."""
    try:
        base = git(["log", "-1", "--format=%H", "-G", r'"version"\s*:',
                    "HEAD", "--", PLUGIN]).stdout.strip()
        if not base:
            return None, [f"release: no commit ever changed the plugin"
                          f" version in {PLUGIN}"]
        raw = git(["show", f"HEAD:{PLUGIN}"]).stdout
        shipped = [subject for subject, files in _commits(git, base)
                   if any(f.startswith(SHIPPED_PREFIXES) or f in SHIPPED_FILES
                          for f in files)]
    except FAILURES as err:
        return None, [f"release: git failed: {_detail(err)}"]
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as err:
        return None, [f"release: {PLUGIN} is not valid JSON: {err}"]
    if not isinstance(data, dict):
        return None, [f"release: {PLUGIN} is not a JSON object"]
    current = data.get("version")
    parts = SEMVER.fullmatch(current) if isinstance(current, str) else None
    if parts is None:
        return None, [f"release: plugin version {current!r} is not"
                      " MAJOR.MINOR.PATCH"]
    if not shipped:
        return None, []
    major, minor, patch = map(int, parts.groups())
    if any(FEAT.match(subject) for subject in shipped):
        new = f"{major}.{minor + 1}.0"
    else:
        new = f"{major}.{minor}.{patch + 1}"
    return {"current": current, "new": new, "commits": len(shipped)}, []


def apply(result, root=ROOT):
    """Write the new version to every plugin manifest."""
    for rel in (PLUGIN, *PLUGIN_MIRRORS):
        path = root / rel
        if rel == PLUGIN or path.is_file():
            path.write_text(at_version(path.read_text(encoding="utf-8"),
                                       result["new"]), encoding="utf-8")


def _report(problems):
    for problem in problems:
        print(problem)
    print(f"release: {len(problems)} problem(s)")
    return 1


def main(argv):
    if argv not in ([], ["--apply"]):
        print(USAGE)
        return 0 if argv in (["-h"], ["--help"]) else 2
    result, problems = plan(git_runner)
    if problems:
        return _report(problems)
    if result is None:
        print("release: not due")
        return 0
    print(f"due: {result['current']} -> {result['new']}"
          f" ({result['commits']} commit(s))")
    if argv:
        try:
            apply(result)
        except FAILURES as err:
            return _report([f"release: applying {result['new']} failed:"
                            f" {_detail(err)}"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
