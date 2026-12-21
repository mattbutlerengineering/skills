#!/usr/bin/env python3
"""doctor: read-only Tier 0 health check for plugin install, artifacts, backlog, and worktree hooks.

Reuses protocol.py, knowledge_plane.py, reap_worktrees.py, and cli.py.
Never writes a file, commits, or opens an issue. Stdlib only, portable.
"""
import json
import sys
from pathlib import Path

import cli
import knowledge_plane as kp
import pipeline
import protocol
import reap_worktrees

LABEL = "doctor"
USAGE = "doctor: usage: python3 tools/doctor.py [repo-root] [--plugin-root DIR] [--all-runs]"


def _skill_root_for(plugin_root, slug):
    """Find skills/<slug>/SKILL.md under plugin checkout or npx runtime sibling."""
    direct = plugin_root / "skills" / slug / "SKILL.md"
    if direct.is_file():
        return plugin_root
    if plugin_root.name == "idea-to-prod-runtime":
        sibling_root = plugin_root.parent.parent
        if (sibling_root / "skills" / slug / "SKILL.md").is_file():
            return sibling_root
    return plugin_root


def _check_plugin(plugin_root, problems):
    """(version_str, problems_added)."""
    proto_path = plugin_root / "docs" / "pipeline-protocol.md"
    if not proto_path.is_file():
        problems.append(
            f"DOCTOR [tier 0]: missing {proto_path} — reinstall the idea-to-prod plugin"
        )
    version = "unknown"
    manifest = plugin_root / ".claude-plugin" / "plugin.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version"):
                version = str(data["version"])
        except (OSError, ValueError) as err:
            problems.append(
                f"DOCTOR [tier 0]: cannot parse {manifest}: {err} — reinstall the plugin"
            )
    else:
        problems.append(
            f"DOCTOR [tier 0]: missing {manifest} — reinstall the idea-to-prod plugin"
        )
    for slug in protocol.ALL_SKILLS:
        sroot = _skill_root_for(plugin_root, slug)
        if sroot == plugin_root:
            probs = protocol.skill_frontmatter_problems(plugin_root, slug)
        else:
            # npx runtime layout: skills sit beside idea-to-prod-runtime
            probs = protocol.skill_frontmatter_problems(sroot, slug)
        for p in probs:
            problems.append(f"DOCTOR [tier 0]: {p} — reinstall the idea-to-prod plugin")
    return version


def _check_artifact_frontmatter(path, rel, problems):
    fm = protocol.read_frontmatter(path)
    if fm is None:
        problems.append(
            f"DOCTOR [tier 0]: {rel} has no frontmatter block — add protocol frontmatter"
        )
        return
    expected_stage = pipeline._FILE_STAGE.get(path.name)
    if expected_stage and fm.get("stage") != expected_stage:
        problems.append(
            f"DOCTOR [tier 0]: {rel} has stage: {fm.get('stage')!r}, expected {expected_stage!r} — fix frontmatter"
        )
    run_val = fm.get("run")
    if not run_val or not (isinstance(run_val, str) and protocol._BACKLOG_RUN_REF.fullmatch(run_val)):
        problems.append(
            f"DOCTOR [tier 0]: {rel} has invalid or missing run: {run_val!r} — set product, feature:<slug>, or maintenance:<slug>"
        )
    if not fm.get("date"):
        problems.append(
            f"DOCTOR [tier 0]: {rel} has no date: field — add YYYY-MM-DD date"
        )
    if path.name == "prd.md":
        ux = fm.get("ux")
        if ux not in ("required", "not-applicable"):
            problems.append(
                f"DOCTOR [tier 0]: {rel} has no ux: field — add `ux: required` or `ux: not-applicable` with `ux-reason:`"
            )
        elif ux == "not-applicable" and not fm.get("ux-reason"):
            problems.append(
                f"DOCTOR [tier 0]: {rel} has ux: not-applicable with no ux-reason: — add a one-line rationale"
            )
    if path.name == "defect.md":
        re_entry = fm.get("re-entry")
        if re_entry not in ("implement", "architect"):
            problems.append(
                f"DOCTOR [tier 0]: {rel} has no valid re-entry: field — add `re-entry: implement` or `re-entry: architect`"
            )


def _check_runs(repo_root, all_runs, problems):
    """(orient_lines, skipped_complete)."""
    if not (repo_root / "docs").is_dir():
        return ["orient: greenfield repo (no docs/) -> idea"], 0
    rdirs = kp.run_dirs(repo_root)
    if not rdirs:
        return ["orient: greenfield repo (no active runs) -> idea"], 0
    orient_lines = []
    skipped = 0
    for rdir in rdirs:
        has_artifact = any((rdir / name).is_file() for name in protocol.RUN_ARTIFACTS)
        if not has_artifact and not protocol._compacted(rdir):
            continue
        try:
            nxt = protocol.next_stage(rdir)
        except (OSError, UnicodeDecodeError) as err:
            rel = rdir.relative_to(repo_root).as_posix()
            problems.append(f"DOCTOR [tier 0]: cannot orient {rel}: {err} — fix unreadable artifact")
            continue
        if nxt == "complete" and not all_runs:
            skipped += 1
            continue
        rel = rdir.relative_to(repo_root).as_posix()
        orient_lines.append(f"orient: {rel} -> {nxt}")
        for name in protocol.RUN_ARTIFACTS:
            art = rdir / name
            if art.is_file():
                try:
                    _check_artifact_frontmatter(art, f"{rel}/{name}", problems)
                except (OSError, UnicodeDecodeError) as err:
                    problems.append(f"DOCTOR [tier 0]: cannot read {rel}/{name}: {err} — fix file encoding")
    if not orient_lines:
        orient_lines.append("orient: no active runs -> idea")
    return orient_lines, skipped


def _check_backlog(repo_root, problems):
    path = repo_root / "docs" / "backlog.md"
    if not path.is_file():
        return
    text, problem = cli.read_file(path, "docs/backlog.md", str)
    if problem:
        problems.append(f"DOCTOR [tier 0]: {problem} — fix docs/backlog.md")
        return
    for p in protocol.check_backlog(text):
        problems.append(f"DOCTOR [tier 0]: {p} — match '- <seed text> (from: <run-ref>)'")


def _check_worktree_hooks(repo_root, problems, git=None):
    """Flag linked worktrees whose core.hooksPath is absolute and outside the worktree."""
    git = git or cli.runner("git")
    try:
        wt_out = git(["-C", str(repo_root), "worktree", "list", "--porcelain"]).stdout
    except cli.CLI_FAILURES:
        return  # not a git repo or no worktree support
    worktrees = reap_worktrees.parse_worktrees(wt_out)
    if len(worktrees) <= 1:
        return
    main_path = Path(worktrees[0]["path"]).resolve()
    for wt in worktrees[1:]:
        wt_path = Path(wt["path"]).resolve()
        if wt_path == main_path:
            continue
        try:
            hooks_path = git(["-C", str(wt_path), "config", "--get", "core.hooksPath"]).stdout.strip()
        except cli.CLI_FAILURES:
            continue  # unset
        if not hooks_path:
            continue
        hp = Path(hooks_path)
        if hp.is_absolute():
            try:
                hp.resolve().relative_to(wt_path)
            except ValueError:
                problems.append(
                    f"DOCTOR [tier 0]: linked worktree {wt_path} uses absolute core.hooksPath {hooks_path}"
                    f" outside the worktree — run `git -C {wt_path} config extensions.worktreeConfig true`"
                    f" && `git -C {wt_path} config --worktree core.hooksPath <relative-dir>`"
                )


def run_check(repo_root, plugin_root=None, all_runs=False, git=None):
    """(version, info_lines, problems)."""
    repo_root = Path(repo_root).resolve()
    plugin_root = Path(plugin_root).resolve() if plugin_root else Path(__file__).resolve().parent.parent
    problems = []
    if not repo_root.is_dir():
        return "unknown", [], [f"DOCTOR [tier 0]: {repo_root} is not a directory — pass a valid repo root"]
    version = _check_plugin(plugin_root, problems)
    info_lines, skipped = _check_runs(repo_root, all_runs, problems)
    if skipped:
        info_lines.append(f"skipped {skipped} complete run(s) (pass --all-runs to check them)")
    _check_backlog(repo_root, problems)
    _check_worktree_hooks(repo_root, problems, git=git)
    return version, info_lines, problems


def main(argv):
    """`python3 tools/doctor.py [repo-root] [--plugin-root DIR] [--all-runs]` — Tier 0 health check."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    args = list(argv)
    plugin_root = None
    all_runs = False
    if "--all-runs" in args:
        all_runs = True
        args.remove("--all-runs")
    if "--plugin-root" in args:
        i = args.index("--plugin-root")
        if i + 1 >= len(args):
            print(USAGE)
            return 2
        plugin_root = args[i + 1]
        del args[i:i + 2]
    if any(a.startswith("-") for a in args) or len(args) > 1:
        print(USAGE)
        return 2
    repo_root = args[0] if args else "."
    version, info_lines, problems = run_check(repo_root, plugin_root=plugin_root, all_runs=all_runs)
    for line in info_lines:
        print(line)
    for p in problems:
        print(p)
    print(f"plugin: idea-to-prod {version}")
    if problems:
        n = len(problems)
        print(f"doctor: {n} problem(s) — tier 0 {n} problem(s)")
        return 1
    print("doctor: 0 problem(s) — tier 0 ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
