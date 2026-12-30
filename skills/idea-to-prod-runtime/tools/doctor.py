#!/usr/bin/env python3
"""doctor: read-only Tier 0 health check for plugin install, artifacts, specs, backlog, and worktree hooks.

Reuses protocol.py, knowledge_plane.py, reap_worktrees.py, spec_lint.py, and cli.py.
Never writes a file, commits, or opens an issue. Stdlib only, portable.
"""
import json
import re
import sys
from pathlib import Path

import cli
import knowledge_plane as kp
import pipeline
import protocol
import reap_worktrees
import spec_lint

LABEL = "doctor"
USAGE = "doctor: usage: python3 tools/doctor.py [repo-root] [--plugin-root DIR] [--all-runs] [--json]"


def _skill_file_for(plugin_root, slug):
    """Return (skill_md_path, label) for native plugin checkout or npx runtime sibling."""
    direct = protocol.skill_path(plugin_root, slug)
    if direct.is_file():
        return direct, f"skills/{slug}/SKILL.md"
    if plugin_root.name == "idea-to-prod-runtime":
        sibling = plugin_root.parent / slug / "SKILL.md"
        return sibling, f"{slug}/SKILL.md"
    return direct, f"skills/{slug}/SKILL.md"


def _check_sibling_manifests(plugin_root, version, problems):
    """Check optional multi-harness manifests present beside .claude-plugin/plugin.json."""
    for rel in (".antigravity-plugin/plugin.json", ".codex-plugin/plugin.json"):
        path = plugin_root / rel
        if not path.is_file():
            continue
        data, prob = cli.read_file(path, rel, dict)
        if prob or data is None:
            problems.append(f"DOCTOR [tier 0]: cannot parse {rel}: {prob} — reinstall or sync plugin manifests")
            continue
        other = data.get("version")
        if version != "unknown" and other is not None and str(other) != version:
            problems.append(
                f"DOCTOR [tier 0]: {rel} version {other!r} disagrees with "
                f".claude-plugin/plugin.json {version!r} — reinstall or sync plugin manifests"
            )
        if rel == ".antigravity-plugin/plugin.json" and "experimental" in data:
            problems.append(
                f"DOCTOR [tier 0]: {rel} contains forbidden 'experimental' key — remove it for Antigravity"
            )

    pkg = plugin_root / "package.json"
    if pkg.is_file():
        data, prob = cli.read_file(pkg, "package.json", dict)
        if prob or data is None:
            problems.append(f"DOCTOR [tier 0]: cannot parse package.json: {prob} — fix package.json")
            return
        pi = data.get("pi")
        if isinstance(pi, dict) and "skills" in pi:
            skills = pi["skills"]
            if not isinstance(skills, list) or not all(isinstance(s, str) for s in skills):
                problems.append("DOCTOR [tier 0]: package.json pi.skills must be a list of directory paths — fix package.json")
                return
            for entry in skills:
                if not (plugin_root / entry).exists():
                    problems.append(
                        f"DOCTOR [tier 0]: package.json pi.skills entry '{entry}' does not exist — fix package.json"
                    )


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
    _check_sibling_manifests(plugin_root, version, problems)
    for slug in protocol.ALL_SKILLS:
        sfile, label = _skill_file_for(plugin_root, slug)
        for p in protocol.skill_file_frontmatter_problems(sfile, slug, label):
            problems.append(f"DOCTOR [tier 0]: {p} — reinstall the idea-to-prod plugin")
        if sfile.is_file():
            text, read_prob = cli.read_file(sfile, label, str)
            if not read_prob and text is not None:
                for p in protocol.skill_safety_problems(sfile, text, label):
                    problems.append(
                        f"DOCTOR [tier 0]: {p} — inspect and remove unsafe payload"
                    )
    return version


def _check_artifact_frontmatter(path, rel, ref, problems):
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
    elif ref and run_val != ref and protocol._BACKLOG_RUN_REF.fullmatch(ref):
        problems.append(
            f"DOCTOR [tier 0]: {rel} has run: {run_val!r}, expected {ref!r} — fix frontmatter"
        )
    if not fm.get("date"):
        problems.append(
            f"DOCTOR [tier 0]: {rel} has no date: field — add YYYY-MM-DD date"
        )
    elif not pipeline._is_iso_date(fm["date"]):
        problems.append(
            f"DOCTOR [tier 0]: {rel} has date: {fm['date']!r} — write a real day as YYYY-MM-DD"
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
    unlisted = []
    rdirs = kp.run_dirs(repo_root, unlisted)
    for parent, err in unlisted:
        problems.append(f"DOCTOR [tier 0]: cannot open {parent.relative_to(repo_root).as_posix()}: {err} — make the folder readable")
    if not rdirs and not unlisted:
        return ["orient: greenfield repo (no active runs) -> idea"], 0
    orient_lines, notes = [], []
    skipped, unread = 0, bool(unlisted)
    for rdir in rdirs:
        try:
            kp.enter(rdir)
        except OSError as err:
            problems.append(f"DOCTOR [tier 0]: cannot open {rdir.relative_to(repo_root).as_posix()}: {err} — make the folder readable")
            unread = True
            continue
        try:
            notes += [f"orient: docs/{name} {protocol.OWN_DOCUMENT}" for name in protocol.own_documents(rdir)]
            if not protocol.holds_run(rdir) and not protocol._compacted(rdir):
                continue
            nxt = protocol.next_stage(rdir)
        except (OSError, UnicodeDecodeError) as err:
            rel = rdir.relative_to(repo_root).as_posix()
            problems.append(f"DOCTOR [tier 0]: cannot orient {rel}: {err} — fix unreadable artifact")
            unread = True
            continue
        if nxt == "complete" and not all_runs:
            notes += [f"orient: docs/{name} {protocol.UNMARKED}" for name in protocol.completed_by_unmarked(rdir)]
            skipped += 1
            continue
        rel = rdir.relative_to(repo_root).as_posix()
        orient_lines.append(f"orient: {rel} -> {nxt}")
        orient_lines += [f"orient: {rel}/{pipeline.open_not_read_line(item)}" for item in pipeline.open_not_read(rdir, nxt)]
        unmarked = protocol.unmarked_artifacts(rdir)
        orient_lines += [f"orient: {rel}/{name} {protocol.UNMARKED}" for name in unmarked]
        # A symlinked run's artifacts name the directory it points at.
        ref = None if rdir.is_symlink() else protocol.run_ref(repo_root, rdir)
        problems += [f"DOCTOR [tier 0]: {rel}/{name} does not say that it is of a run — add protocol frontmatter"
                     " if it is this run's artifact, else move it" for name in unmarked]
        for name in protocol.RUN_ARTIFACTS:
            art = rdir / name
            if name not in unmarked and art.is_file():
                try:
                    _check_artifact_frontmatter(
                        art, f"{rel}/{name}", ref, problems)
                except (OSError, UnicodeDecodeError) as err:
                    problems.append(f"DOCTOR [tier 0]: cannot read {rel}/{name}: {err} — fix file encoding")
    if not orient_lines:
        orient_lines.append("orient: no active runs that can be read" if unread else "orient: no active runs -> idea")
    return orient_lines + notes, skipped


def _check_typed_ids(repo_root, problems):
    """Flag an id two prd.md files declare: a citation of it names neither.
    Complete runs count too, since their ids stay cited."""
    holders = {}
    for rdir in kp.run_dirs(repo_root, []):  # _check_runs reports the unlisted
        path = rdir / "prd.md"
        try:
            fm = protocol.read_frontmatter(path) if path.is_file() else None
        except (OSError, UnicodeDecodeError):
            continue  # _check_runs reports it
        typed_id = (fm or {}).get("id")
        if isinstance(typed_id, str) and re.fullmatch(r"[A-Z]+-\d+", typed_id) and not rdir.is_symlink():
            holders.setdefault(typed_id, []).append(path.relative_to(repo_root).as_posix())
    for typed_id, paths in holders.items():
        if len(paths) > 1:
            problems.append(
                f"DOCTOR [tier 0]: {typed_id} is the id of {' and '.join(paths)} — give the newer one an unused id"
            )


def _check_backlog(repo_root, problems):
    if kp.refused(repo_root / "docs", listing=False):  # _check_runs reports it
        return
    text, problem = cli.read_file(repo_root / "docs" / "backlog.md", "docs/backlog.md", str)
    if text is None and not problem:
        return
    if problem:
        problems.append(f"DOCTOR [tier 0]: {problem} — fix docs/backlog.md")
        return
    for p in protocol.check_backlog(text):
        problems.append(f"DOCTOR [tier 0]: {p} — match '- <seed text> (from: <run-ref>)'")


def _check_specs(repo_root, problems):
    if kp.refused(repo_root / "docs", listing=False):  # _check_runs reports it
        return
    for p in spec_lint.check_specs(repo_root):
        problems.append(f"DOCTOR [tier 0]: {p} — fix docs/spec/ per ADR-0146")


def _check_worktree_hooks(repo_root, problems, git=None):
    """Flag linked worktrees whose core.hooksPath is absolute and outside the worktree."""
    git = git or cli.runner("git")
    try:
        wt_out = git(["-C", str(repo_root), "worktree", "list", "--porcelain", "-z"]).stdout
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
    _check_typed_ids(repo_root, problems)
    _check_backlog(repo_root, problems)
    _check_specs(repo_root, problems)
    _check_worktree_hooks(repo_root, problems, git=git)
    return version, info_lines, problems


def _parse_args(argv):
    plugin_root = None
    all_runs = False
    as_json = False
    positional = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--all-runs":
            all_runs = True
        elif arg == "--json":
            as_json = True
        elif arg == "--plugin-root":
            if plugin_root is not None or i + 1 >= len(argv):
                return None
            plugin_root = argv[i + 1]
            i += 1
        elif arg.startswith("-"):
            return None
        else:
            positional.append(arg)
        i += 1
    if len(positional) > 1:
        return None
    return (positional[0] if positional else cli.project_root("docs"), plugin_root, all_runs, as_json)


def main(argv):
    """`python3 tools/doctor.py [repo-root] [--plugin-root DIR] [--all-runs] [--json]` — Tier 0 health check."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    parsed = _parse_args(argv)
    if parsed is None:
        print(USAGE)
        return 2
    repo_root, plugin_root, all_runs, as_json = parsed
    version, info_lines, problems = run_check(repo_root, plugin_root=plugin_root, all_runs=all_runs)
    if as_json:
        print(json.dumps({"version": version, "info": info_lines, "problems": problems}, indent=2))
        return 1 if problems else 0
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
