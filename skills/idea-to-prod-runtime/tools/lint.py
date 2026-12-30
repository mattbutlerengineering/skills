#!/usr/bin/env python3
"""Structural lint for the idea-to-prod plugin.

Checks the things that break an install or the router: manifest validity,
skill frontmatter, artifact templates, router references, protocol doc,
and ledger coverage. Exit 0 = clean, 1 = problems (printed one per line).

Every checker takes the repo root as a parameter; the CLI entry passes
the real repo, the test suite passes fixture trees.
"""
import ast
import inspect
import json
import os
import re
import sys
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path

import eval_schema
import protocol
from cli import read_file, report
from knowledge_plane import local_link_targets, resolve_link, unfenced
from protocol import (ALL_SKILLS, MAINTENANCE_STAGES, STAGES,
                      TEMPLATED_STAGES, UTILITY_SKILLS)


def check_manifest(root):
    data, problem = read_file(root / ".claude-plugin" / "plugin.json",
                              "plugin.json", dict)
    if problem:
        return [problem]
    if data is None:
        return ["missing .claude-plugin/plugin.json"]
    return ([f"plugin.json missing field: {field}"
             for field in ("name", "description", "version")
             if not data.get(field)]
            + (["plugin.json description is not a string"]
               if data.get("description")
               and not isinstance(data["description"], str) else []))


def check_plugin_skills(root):
    """Every utility skill in the taxonomy is named in plugin.json's
    description. That string is what a reader sees first when deciding
    whether to install, and check_manifest asserts only that the field is
    non-empty — so a skill can be added, registered, tested and released
    without the install surface ever hearing about it. That is the same
    gap check_readme_skills closes for README.md, on the surface that had
    no checker: three diagram skills went unnamed here while the README
    and the ledger were held to the full list.

    Utility skills only. The description names stages as title-case prose
    ("Idea", "UX Design") rather than by slug, so holding the whole
    taxonomy to a substring test would demand a restyling nobody asked
    for. The parenthetical utility list is the part that claims to be
    exhaustive, so it is the part held to the taxonomy.

    Whole slugs, never substrings — the same rule check_readme_skills
    holds README.md to, and the same function: `implement`
    occurs inside `implement-queue`, so a plain `in`
    test would call the list complete after the shorter name was dropped
    from it — a blind spot for one of the very skills this checker
    exists to catch. names_slug is the one owner of that rule; this
    checker no longer retypes it.

    A missing, unreadable, unparseable or non-object manifest returns
    nothing — read_file's problem is discarded on purpose: check_manifest
    already reports it, and this checker reporting it too would give one
    broken file two problem strings.
    """
    data, _ = read_file(root / ".claude-plugin" / "plugin.json",
                        "plugin.json", dict)
    if data is None:
        return []
    text = data.get("description") or ""
    if not isinstance(text, str):
        return []
    return [f"plugin.json's description never names utility skill {slug!r}"
            for slug in UTILITY_SKILLS if not names_slug(text, slug)]


def check_pi_package(root):
    """The oh-my-pi (omp) discovery manifest. Its own packaging layer beside
    the Claude plugin manifest (ADR-0027): omp finds the skills through a
    `package.json` `pi.skills` entry. Guarded like check_manifest so the
    dual-target packaging can't silently drift."""
    data, problem = read_file(root / "package.json", "package.json", dict)
    if problem:
        return [problem]
    if data is None:
        return ["missing package.json"]
    problems = []
    if data.get("private") is not True:
        problems.append("package.json must set private: true")
    keywords = data.get("keywords")
    if not isinstance(keywords, list) or "pi-package" not in keywords:
        problems.append("package.json keywords must include 'pi-package'")
    pi = data.get("pi")
    skills = pi.get("skills") if isinstance(pi, dict) else None
    if not isinstance(skills, list) or "./skills" not in skills:
        problems.append("package.json pi.skills must include './skills'")
    return problems


def _local_marketplace_source(source):
    """The relative path a marketplace plugin source names, or None.

    Grok accepts a plain string or {"type": "local", "path": "..."}
    (ADR-0076). A git URL source, an absolute path, and a path that
    climbs out of the repo are not a path in this package."""
    if isinstance(source, str):
        raw = source
    elif isinstance(source, dict) and source.get("type") == "local" \
            and isinstance(source.get("path"), str):
        raw = source["path"]
    else:
        return None
    if not raw:
        return None
    candidate = Path(raw)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    return raw


def check_grok_marketplace(root):
    """Grok installs this repo from the Claude marketplace manifest
    (ADR-0076). There is no second copy: Grok reads `.claude-plugin/`
    itself. This pins the shape `check_manifest` does not see — the
    plugin entry's name matches plugin.json, and its source is a
    relative path inside the repo whose tree contains `skills/`.

    A missing or unreadable plugin.json contributes nothing here.
    check_manifest already reports that file; a name this checker
    cannot read is not a second problem about the same break.
    """
    data, problem = read_file(root / ".claude-plugin" / "marketplace.json",
                              "marketplace.json", dict)
    if problem:
        return [problem]
    if data is None:
        return ["missing .claude-plugin/marketplace.json"]
    plugins = data.get("plugins")
    if not isinstance(plugins, list):
        return ["marketplace.json plugins must be a list"]
    manifest, manifest_problem = read_file(
        root / ".claude-plugin" / "plugin.json", "plugin.json", dict)
    plugin_name = None
    if manifest is not None and manifest_problem is None:
        plugin_name = manifest.get("name") or None
    matches = [plugin for plugin in plugins
               if isinstance(plugin, dict)
               and (plugin_name is None or plugin.get("name") == plugin_name)]
    if not matches:
        if plugin_name:
            return [f"marketplace.json names no plugin {plugin_name!r}"]
        return ["marketplace.json names no plugin"]
    problems = []
    for plugin in matches:
        source = _local_marketplace_source(plugin.get("source"))
        if source is None:
            problems.append(
                "marketplace.json plugin source must be a relative path"
                " inside the repo")
            continue
        skills = (root / source / "skills").resolve()
        try:
            skills.relative_to(root.resolve())
        except ValueError:
            problems.append(
                "marketplace.json plugin source must be a relative path"
                " inside the repo")
            continue
        if not skills.is_dir():
            problems.append(
                f"marketplace.json plugin source {source!r}"
                " has no skills directory")
    return problems


# one-owner: npx_bundle._author (ADR-0061) — independent root-only tool reading plugin manifest author.name
def _author_name(data):
    author = data.get("author") if isinstance(data, dict) else None
    name = author.get("name") if isinstance(author, dict) else None
    return name if isinstance(name, str) and name else None


def _manifest_parity(label, data, primary):
    """Fields that a sibling plugin manifest must keep in lockstep with
    .claude-plugin/plugin.json (ADR-0144). Absent when primary is
    missing or unreadable (check_manifest owns that defect)."""
    if not isinstance(primary, dict):
        return []
    problems = []
    for field in ("name", "version", "description"):
        expected = primary.get(field)
        found = data.get(field)
        if expected and found and found != expected:
            problems.append(
                f"{label} {field} is {found!r}, expected {expected!r}"
                " (from .claude-plugin/plugin.json)")
    expected_author = _author_name(primary)
    found_author = _author_name(data)
    if expected_author and found_author != expected_author:
        problems.append(
            f"{label} author.name is {found_author!r},"
            f" expected {expected_author!r} (from .claude-plugin/plugin.json)")
    return problems


def check_antigravity_plugin(root):
    """The Antigravity plugin manifest (ADR-0144). Antigravity's
    validator reads `.antigravity-plugin/plugin.json` directly and warns
    on Claude Code's `experimental` field, so it sits beside
    `.claude-plugin/plugin.json` and stays in lockstep with it."""
    label = ".antigravity-plugin/plugin.json"
    data, problem = read_file(root / ".antigravity-plugin" / "plugin.json",
                              label, dict)
    if problem:
        return [problem]
    if data is None:
        return [f"missing {label}"]
    problems = [f"{label} missing field: {field}"
                for field in ("name", "description", "version")
                if not data.get(field)]
    if data.get("description") and not isinstance(data["description"], str):
        problems.append(f"{label} description is not a string")
    if "experimental" in data:
        problems.append(f"{label} must not set 'experimental'"
                        " (agy plugin validate warns on unknown fields)")
    primary, primary_problem = read_file(
        root / ".claude-plugin" / "plugin.json", "plugin.json", dict)
    if primary_problem is None:
        problems += _manifest_parity(label, data, primary)
    return problems


def _codex_marketplace_source(source):
    """The relative path a Codex marketplace plugin source names, or
    None. Codex expects {"source": "local", "path": "..."}."""
    if not isinstance(source, dict) or source.get("source") != "local":
        return None
    raw = source.get("path")
    if not isinstance(raw, str) or not raw:
        return None
    candidate = Path(raw)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    return raw


def check_codex_plugin(root):
    """The Codex plugin and marketplace manifests (ADR-0144):
    `.codex-plugin/plugin.json` (in lockstep with
    `.claude-plugin/plugin.json` and pointing `skills` at `./skills/`)
    and `.agents/plugins/marketplace.json` naming the plugin at a
    relative local source inside the repo."""
    manifest_label = ".codex-plugin/plugin.json"
    data, problem = read_file(root / ".codex-plugin" / "plugin.json",
                              manifest_label, dict)
    problems = []
    codex_name = None
    if problem:
        problems.append(problem)
    elif data is None:
        problems.append(f"missing {manifest_label}")
    else:
        codex_name = data.get("name") or None
        problems += [f"{manifest_label} missing field: {field}"
                     for field in ("name", "description", "version", "skills")
                     if not data.get(field)]
        if data.get("description") and not isinstance(data["description"],
                                                      str):
            problems.append(f"{manifest_label} description is not a string")
        skills_rel = data.get("skills")
        if skills_rel:
            if not isinstance(skills_rel, str):
                problems.append(f"{manifest_label} skills must be a string")
            else:
                candidate = Path(skills_rel)
                if candidate.is_absolute() or ".." in candidate.parts:
                    problems.append(
                        f"{manifest_label} skills must be a relative path"
                        " inside the repo")
                elif (root / candidate).resolve() != (root / "skills").resolve():
                    problems.append(
                        f"{manifest_label} skills {skills_rel!r} must point"
                        " to './skills/'")
        primary, primary_problem = read_file(
            root / ".claude-plugin" / "plugin.json", "plugin.json", dict)
        if primary_problem is None:
            problems += _manifest_parity(manifest_label, data, primary)

    mp_label = ".agents/plugins/marketplace.json"
    mp, mp_problem = read_file(
        root / ".agents" / "plugins" / "marketplace.json", mp_label, dict)
    if mp_problem:
        return problems + [mp_problem]
    if mp is None:
        return problems + [f"missing {mp_label}"]
    plugins = mp.get("plugins")
    if not isinstance(plugins, list):
        return problems + [f"{mp_label} plugins must be a list"]
    if codex_name is None:
        primary, primary_problem = read_file(
            root / ".claude-plugin" / "plugin.json", "plugin.json", dict)
        if primary is not None and primary_problem is None:
            codex_name = primary.get("name") or None
    matches = [plugin for plugin in plugins
               if isinstance(plugin, dict)
               and (codex_name is None or plugin.get("name") == codex_name)]
    if not matches:
        if codex_name:
            return problems + [f"{mp_label} names no plugin {codex_name!r}"]
        return problems + [f"{mp_label} names no plugin"]
    for plugin in matches:
        source = _codex_marketplace_source(plugin.get("source"))
        if source is None:
            problems.append(
                f"{mp_label} plugin source must be a local relative path"
                " inside the repo")
            continue
        skills = (root / source / "skills").resolve()
        try:
            skills.relative_to(root.resolve())
        except ValueError:
            problems.append(
                f"{mp_label} plugin source must be a local relative path"
                " inside the repo")
            continue
        if not skills.is_dir():
            problems.append(
                f"{mp_label} plugin source {source!r} has no skills directory")
    return problems


def extra_skills(root):
    """Skill directories on disk that the protocol taxonomy doesn't know —
    a dir under skills/ installs as a skill, so the frontmatter and ledger
    checks must see it even before protocol.py registers it (issue #28).
    Dotdirs are ignored (harnesses don't install them)."""
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        return []
    return sorted(p.name for p in skills_dir.iterdir()
                  if p.is_dir() and not p.name.startswith(".")
                  and p.name not in ALL_SKILLS)


def names_slug(text, slug):
    """True when TEXT names SLUG, as a whole slug and not as part of one.

    Slug characters are lowercase letters, digits and hyphens, so the
    boundary is "not one of those on either side" — `implement`
    inside `implement-queue` is not a mention of the
    shorter name. Registered slugs can be contained in a longer
    one, and a plain `in` test reports none of them missing.
    """
    return re.search(rf"(?<![a-z0-9-]){re.escape(slug)}(?![a-z0-9-])",
                     text) is not None


def check_skills(root):
    """Frontmatter contract per skill: protocol.skill_frontmatter_problems
    owns the rules and the strings (ADR-0052); this checker keeps the
    taxonomy walk."""
    def problems_for(slug):
        return protocol.skill_frontmatter_problems(root, slug)
    # An unregistered dir is itself a problem: taxonomy membership is what
    # subjects a skill to the routing-coverage policy (ADR-0023). Its
    # frontmatter is still checked so both defects surface in one run.
    return [p for slug in ALL_SKILLS for p in problems_for(slug)] + [
        p for slug in extra_skills(root)
        for p in ([f"skills/{slug} is not in the skill taxonomy "
                   "(protocol.py ALL_SKILLS)"] + problems_for(slug))
    ]


# Every session loads every description in the skill listing, whether or
# not a skill runs (#2411). A repo budget, far under protocol's Pi limit,
# which stays the loader's hard contract so older trees still load.
DESCRIPTION_BUDGET = 300
# Aggregate startup payload ceiling across all skill descriptions loaded
# on every session turn (#2567).
DESCRIPTION_TOTAL_BYTE_BUDGET = 8000
# Post-compaction re-attachment clips long SKILL.md files past ~20,000
# bytes (docs/kb/skills-repos-survey-2026-12-12.md): keep every skill's
# Rules section safely inside that ceiling by moving detail to references/.
SKILL_BODY_BUDGET = 20000


def check_description_budget(root):
    """Each SKILL.md description fits DESCRIPTION_BUDGET and the aggregate
    UTF-8 byte total fits DESCRIPTION_TOTAL_BYTE_BUDGET. A missing file
    or frontmatter block is check_skills' finding, not repeated here."""
    problems = []
    total_bytes = 0
    for slug in list(ALL_SKILLS) + extra_skills(root):
        path = protocol.skill_path(root, slug)
        fields = protocol.read_frontmatter(path) if path.is_file() else None
        description = (fields or {}).get("description")
        if isinstance(description, str):
            total_bytes += len(description.encode("utf-8"))
            if len(description) > DESCRIPTION_BUDGET:
                problems.append(
                    f"skills/{slug}/SKILL.md description is {len(description)} "
                    f"chars, over the {DESCRIPTION_BUDGET}-char budget")
    if total_bytes > DESCRIPTION_TOTAL_BYTE_BUDGET:
        problems.append(
            f"total skill descriptions are {total_bytes} UTF-8 bytes, "
            f"over the {DESCRIPTION_TOTAL_BYTE_BUDGET}-byte aggregate budget")
    return problems


def check_skill_size(root):
    """Each SKILL.md fits SKILL_BODY_BUDGET bytes so late sections (such
    as Rules) cannot be clipped after context compaction."""
    problems = []
    for slug in list(ALL_SKILLS) + extra_skills(root):
        path = protocol.skill_path(root, slug)
        if not path.is_file():
            continue
        size = len(path.read_bytes())
        if size > SKILL_BODY_BUDGET:
            problems.append(
                f"skills/{slug}/SKILL.md is {size} bytes, over the "
                f"{SKILL_BODY_BUDGET}-byte budget (move detail to references/)")
    return problems


def check_skill_authors(root):
    """Every SKILL.md carries the Agent Skills spec's metadata.author,
    equal to plugin.json's author.name (#1778). Only a nested
    `metadata: author:` counts — a top-level `author:` is the wrong
    place — and a metadata value that is not a map, or an author that is
    not a non-empty string, reads as missing rather than raising.

    A missing skill file or frontmatter block is check_skills' finding,
    and an unreadable manifest check_manifest's, so neither is repeated
    here. The frontmatter is read through protocol (the one parser)."""
    data, _ = read_file(root / ".claude-plugin" / "plugin.json",
                        "plugin.json", dict)
    if data is None:
        return []
    author = data.get("author")
    expected = author.get("name") if isinstance(author, dict) else None
    if not isinstance(expected, str) or not expected:
        return ["plugin.json has no author.name"]
    problems = []
    for slug in list(ALL_SKILLS) + extra_skills(root):
        path = protocol.skill_path(root, slug)
        fields = protocol.read_frontmatter(path) if path.is_file() else None
        if fields is None:
            continue
        metadata = fields.get("metadata")
        found = metadata.get("author") if isinstance(metadata, dict) else None
        label = f"skills/{slug}/SKILL.md metadata.author"
        if not isinstance(found, str) or not found:
            problems.append(f"{label} is missing")
        elif found != expected:
            problems.append(f"{label} is {found!r}, expected {expected!r}")
    return problems


# The recital vocabulary check_skill_recitals is strict about (ADR-0052):
# a numbered process step, a backticked artifact filename inside one, and
# a "next stage is <stage>" claim (stage names read hyphens as spaces,
# and phrases may wrap across lines).
STEP_LINE = re.compile(r"^\d+\.\s")
GATE_ARTIFACT = re.compile(r"`([a-z0-9._-]+\.md)`")


def _numbered_steps(text):
    """The `N. ` process steps of a skill body; a step runs to the next
    numbered step or heading."""
    steps, current = [], None
    for line in text.splitlines():
        if STEP_LINE.match(line):
            if current is not None:
                steps.append("\n".join(current))
            current = [line]
        elif line.startswith("#"):
            if current is not None:
                steps.append("\n".join(current))
            current = None
        elif current is not None:
            current.append(line)
    if current is not None:
        steps.append("\n".join(current))
    return steps


def _next_stage_claims(text):
    """Every stage a 'next stage is <stage>' phrase in the body names."""
    normalized = re.sub(r"[-\s]+", " ", text.lower())
    return [slug for slug in STAGES + MAINTENANCE_STAGES
            if re.search(rf"next stage is {slug.replace('-', ' ')}\b",
                         normalized)]


def _gate_problems(label, text, expected, upstream, spine_artifacts):
    """The soft-gate step names every expected predecessor artifact and
    no stage artifact from further down the pipeline."""
    steps = [s for s in _numbered_steps(text) if "soft gate" in s.lower()]
    if not steps:
        return [f"{label} has no soft-gate step"]
    named = {a for step in steps for a in GATE_ARTIFACT.findall(step)}
    return ([f"{label} soft gate never names predecessor artifact {a!r}"
             for a in sorted(expected - named)]
            + [f"{label} soft gate names downstream artifact {a!r}"
               for a in sorted(named & (spine_artifacts - upstream))])


def _hand_off_problems(label, slug, text, successor, skip_target):
    """Every 'next stage is <stage>' claim names the table successor; the
    stage before the conditional UX stage also names the skip target."""
    claims = _next_stage_claims(text)
    if successor is None:
        return [f"{label} states next stage {claim!r}, "
                f"but {slug!r} completes the run" for claim in claims]
    problems = ([f"{label} never states next stage {successor!r}"]
                if successor not in claims else [])
    problems += [f"{label} states next stage {claim!r}, "
                 f"expected {successor!r}"
                 for claim in claims if claim != successor]
    if skip_target and not re.search(
            rf"\b{skip_target}\b", re.sub(r"[-\s]+", " ", text.lower())):
        problems.append(f"{label} never names the ux-skip target "
                        f"{skip_target!r}")
    return problems


def _capture_problems(label, text):
    """Capture's hand-off is the re-entry conditional: both recorded
    frontmatter options must be recited, and any 'next stage is' claim
    must be one of the re-entry stages."""
    lowered = text.lower()
    problems = [f"{label} never records re-entry option {option!r}"
                for option in ("re-entry: implement", "re-entry: architect")
                if option not in lowered]
    return problems + [
        f"{label} states next stage {claim!r}, expected re-entry to "
        "'implement' or 'architect'"
        for claim in _next_stage_claims(text)
        if claim not in ("implement", "architect")]


# The protocol subsection the run-STARTING skills must recite. Derived,
# never a second list: a run starts at the head of the spine or at the
# maintenance entry, and those are protocol.py's to name.
RUN_STARTING = (STAGES[0], *MAINTENANCE_STAGES)
IN_FLIGHT_HEADING = "Work already in flight"
# Waiting for review is not the only place finished work hides: a run
# whose verify failed never opened a PR, and sits on an unmerged branch
# or worktree. The protocol names the worktree; the skills own the recipe.
IN_FLIGHT_BRANCH_RECIPE = "git branch -a --no-merged"
IN_FLIGHT_WORKTREE = "worktree"


def _states(text, phrase):
    """Does `text` state `phrase`, ignoring how it happens to be wrapped?

    Every document this module reads is hard-wrapped near 72 columns, so a
    multi-word phrase lands across a line break routinely — and a raw
    substring test then fails a correct statement, which is pinning the
    formatting and calling it the fact. Its two callers ask the same
    question of a skill and of the protocol doc, and asking it twice in
    two spellings is the drift this repo keeps writing ADRs about."""
    return phrase.lower() in " ".join(text.lower().split())


def _in_flight_problems(label, text):
    """A skill that starts a run recites the protocol's in-flight guard.

    Pins the section name and nothing else. Whether an agent actually
    looked at the open review work is not a thing a linter can know, and a
    checker that implied otherwise would be manufacturing exactly the
    false clean result that section exists to forbid.

    Whitespace is normalized before the comparison, unlike the artifact
    and stage recitals beside it. Those pin single tokens; this pins four
    words, and every one of these documents is hard-wrapped near 72
    columns — so a raw substring test fails a correct recital that happens
    to wrap. `_states` owns that comparison for both callers."""
    if not _states(text, IN_FLIGHT_HEADING):
        return [f"{label} never names the protocol's "
                f"{IN_FLIGHT_HEADING!r} check, which is where a run that "
                "is already open in review gets caught"]
    if not _states(text, IN_FLIGHT_BRANCH_RECIPE):
        return [f"{label} never gives the unmerged-branch recipe "
                f"{IN_FLIGHT_BRANCH_RECIPE!r}, which is where a run that "
                "never opened a pull request gets caught"]
    return []


def check_skill_recitals(root):
    """Stage-skill prose recites the protocol — soft-gate predecessor,
    own artifact, hand-off successor. Vended skills can't import
    protocol.py (ADR-0008), so the copies are forced; this checker pins
    them to STAGE_ARTIFACTS / MAINTENANCE_STAGE_ARTIFACTS so drift is
    loud (ADR-0052). Robust to phrasing, strict on the facts: artifact
    filenames and stage names."""
    spine = [stage for stage, _ in protocol.STAGE_ARTIFACTS]
    artifact = dict(protocol.STAGE_ARTIFACTS
                    + protocol.MAINTENANCE_STAGE_ARTIFACTS)
    spine_artifacts = {a for _, a in protocol.STAGE_ARTIFACTS}
    problems = []
    for i, slug in enumerate(spine):
        path = protocol.skill_path(root, slug)
        if not path.is_file():
            continue  # absence already reported by check_skills
        text = path.read_text(encoding="utf-8")
        label = f"skills/{slug}/SKILL.md"
        if i > 0:
            # the conditional UX stage gates on its own artifact OR the
            # one before it (ADR-0017), so its successor's gate must
            # recite both
            expected = {artifact[spine[i - 1]]}
            if spine[i - 1] == "ux-design":
                expected.add(artifact[spine[i - 2]])
            upstream = {artifact[s] for s in spine[:i]}
            problems += _gate_problems(label, text, expected, upstream,
                                       spine_artifacts)
        if f"`{artifact[slug]}`" not in text:
            problems.append(f"{label} never names its artifact "
                            f"{artifact[slug]!r}")
        if slug in RUN_STARTING:
            problems += _in_flight_problems(label, text)
        successor = spine[i + 1] if i + 1 < len(spine) else None
        skip_target = spine[i + 2] if successor == "ux-design" else None
        problems += _hand_off_problems(label, slug, text, successor,
                                       skip_target)
    for slug in MAINTENANCE_STAGES:  # entry stages: no soft gate to pin
        path = protocol.skill_path(root, slug)
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        label = f"skills/{slug}/SKILL.md"
        if f"`{artifact[slug]}`" not in text:
            problems.append(f"{label} never names its artifact "
                            f"{artifact[slug]!r}")
        if slug in RUN_STARTING:
            problems += _in_flight_problems(label, text)
        problems += _capture_problems(label, text)
    return problems


# Bundled-file paths a SKILL.md names without linking them: "read
# `references/playbook.md`". Reference files use markdown links instead.
# The lookbehind keeps it from matching inside a longer path: without
# it, "../audit/references/playbook.md" also yields a bare
# "references/playbook.md" resolved against the wrong directory.
SKILL_ASSET = re.compile(
    r"(?<![A-Za-z0-9._/-])(?:references|assets)/[A-Za-z0-9._-]*[A-Za-z0-9_-]")
# A SKILL.md naming a sibling skill's bundled file, the way plugin skills
# install side by side: "apply `../lean/references/ladder.md`". Group 1 is
# the sibling slug. Same lookbehind as SKILL_ASSET.
SIBLING_ASSET = re.compile(
    r"(?<![A-Za-z0-9._/-])\.\./([a-z0-9-]+)/"
    r"((?:references|assets)/[A-Za-z0-9._-]*[A-Za-z0-9_-])")


def named_files(root, path, skill_dir):
    """(reference-as-written, path it names) for every local file `path`
    names, resolved by knowledge_plane.resolve_link (issue #773). Links
    resolve against the LINKING file's own directory, because that is
    how a reader resolves them — a reference file's `language.md` is its
    sibling, not the skill root's."""
    text = path.read_text(encoding="utf-8")
    named = [(ref, resolve_link(root, path, ref))
             for ref in local_link_targets(text)]
    if path.name == "SKILL.md":
        named += [(ref, resolve_link(root, skill_dir / "SKILL.md", ref))
                  for ref in SKILL_ASSET.findall(text)]
    return sorted({(ref, target) for ref, target in named if target})


def check_skill_assets(root):
    """Every local file a skill's own markdown names actually ships
    beside it, and none of them reaches outside the skill directory.
    Skills are self-contained (ADR-0008) and nothing enforced either
    half: a reference renamed, or never committed, fails only at runtime
    in the agent's hands — as a read that quietly returns nothing — and
    no gate sees it. Every .md in the skill is walked, not just
    SKILL.md, because reference files link to each other too. Missing
    SKILL.md files are check_skills' finding, not this one's."""
    def ships(directory, name):
        """Case-exact existence. Path.exists() answers with the local
        filesystem's case folding, so on macOS a SKILL.md naming
        'references/Playbook.md' passes beside a file called
        playbook.md — and then fails on the case-sensitive filesystem
        the plugin installs onto. Reading the directory is what makes
        this check unsatisfiable by the wrong file."""
        try:
            return name in {entry.name for entry in directory.iterdir()}
        except OSError:
            return False

    known = set(ALL_SKILLS + extra_skills(root))
    referenced = set()

    def sibling_problems(slug, skill_dir):
        text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        linked = set(local_link_targets(text))  # reported as outside
        problems = []
        for match in sorted(set(SIBLING_ASSET.finditer(text)),
                            key=lambda m: m.group(0)):
            ref, sibling, rest = match.group(0), match.group(1), match.group(2)
            if ref in linked:
                continue
            target = root / "skills" / sibling / rest
            if sibling not in known:
                problems.append(f"skills/{slug}/SKILL.md names {ref!r}, "
                                "which is not a known skill")
            elif not ships(target.parent, target.name):
                problems.append(f"skills/{slug}/SKILL.md names {ref!r}, "
                                "which does not exist")
            else:
                referenced.add(target.resolve())
        return problems

    def problems_for(slug):
        skill_dir = root / "skills" / slug
        if not (skill_dir / "SKILL.md").is_file():
            return []
        problems = sibling_problems(slug, skill_dir)
        for path in sorted(skill_dir.rglob("*.md")):
            source = path.relative_to(skill_dir).as_posix()
            for ref, named in named_files(root, path, skill_dir):
                target = named.resolve()
                if not target.is_relative_to(skill_dir.resolve()):
                    problems.append(
                        f"skills/{slug}/{source} names {ref!r}, which is "
                        "outside the skill directory (ADR-0008: skills "
                        "are self-contained)")
                elif not ships(target.parent, target.name):
                    problems.append(f"skills/{slug}/{source} names {ref!r}, "
                                    "which does not exist")
                else:
                    referenced.add(target)
        return problems

    slugs = ALL_SKILLS + extra_skills(root)
    return [p for slug in slugs for p in problems_for(slug)]


def check_unused_skill_assets(root):
    """Every file shipped under a skill's references/ or assets/ directory
    is referenced by at least one skill markdown file. Prevents dead draft
    references from shipping inert while lint stays green."""
    slugs = ALL_SKILLS + extra_skills(root)
    known = set(slugs)
    referenced = set()
    for slug in slugs:
        skill_dir = root / "skills" / slug
        if not (skill_dir / "SKILL.md").is_file():
            continue
        text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        for match in SIBLING_ASSET.finditer(text):
            sibling, rest = match.group(1), match.group(2)
            if sibling in known:
                referenced.add((root / "skills" / sibling / rest).resolve())
        for path in sorted(skill_dir.rglob("*.md")):
            for _, named in named_files(root, path, skill_dir):
                referenced.add(named.resolve())
    problems = []
    for slug in slugs:
        skill_dir = root / "skills" / slug
        if not (skill_dir / "SKILL.md").is_file():
            continue
        for subdir in ("references", "assets"):
            folder = skill_dir / subdir
            if not folder.is_dir():
                continue
            for asset in sorted(folder.rglob("*")):
                if asset.is_file() and asset.resolve() not in referenced:
                    rel = asset.relative_to(skill_dir).as_posix()
                    problems.append(
                        f"skills/{slug}/{rel} is not referenced by any "
                        "markdown file in the skill")
    return problems


def check_templates(root):
    return [f"missing skills/{slug}/TEMPLATE.md"
            for slug in TEMPLATED_STAGES
            if not (root / "skills" / slug / "TEMPLATE.md").is_file()]


# The router's hand-off list: "  - <slug> -> the `<slug>` skill".
HANDOFF_LINE = re.compile(r"^\s*-\s+([a-z][a-z-]*)\s+→\s+the\s+"
                          r"`([a-z][a-z-]*)`\s+skill")


def routed_order():
    """The order the router must hand off in, DERIVED from protocol's two
    walk tables rather than restated: the product/feature walk, preceded by
    any stage only a maintenance run enters (ADR-0025). The maintenance
    tail is a suffix of the product walk, so this is a total order, not a
    merge that has to pick sides."""
    product = [stage for stage, _ in protocol.STAGE_ARTIFACTS]
    entry = [stage for stage, _ in protocol.MAINTENANCE_STAGE_ARTIFACTS
             if stage not in product]
    return entry + product


def check_router(root):
    """The router skill is prose an agent reads at RUNTIME, so drift in it
    is drift in the shipped behaviour — and nothing was pinning it. The
    mention check below passes on the word "idea" appearing anywhere, so a
    hand-off list that omitted a stage, named a retired one, or listed them
    out of pipeline order stayed green.

    What is checkable is the list itself: its membership and its order are
    derivable from protocol's walk tables. The CONDITIONALS the router also
    carries — the UX field, the re-entry field, the Implement checkbox rule
    — are English; check_router_conditionals pins those (issue #444).
    """
    router = protocol.skill_path(root, "next")
    if not router.is_file():
        return []  # absence already reported by check_skills
    text = router.read_text(encoding="utf-8")
    # the full routed taxonomy: the spine plus maintenance entry points
    # (ADR-0025) — utility skills are excluded because the router never
    # routes to them (ADR-0023)
    problems = [f"router never mentions stage skill {slug!r}"
                for slug in STAGES + MAINTENANCE_STAGES if slug not in text]
    listed = []
    for line in text.splitlines():
        match = HANDOFF_LINE.match(line)
        if not match:
            continue
        stage, skill = match.groups()
        if stage != skill:
            problems.append(f"router hands {stage!r} off to the {skill!r}"
                            " skill; a stage routes to the skill of the"
                            " same name")
        listed.append(stage)
    if not listed:
        problems.append("router has no hand-off list — step 5's"
                        " '<stage> → the `<stage>` skill' lines are what"
                        " route a run, and nothing else names the order")
        return problems
    expected = routed_order()
    unknown = [stage for stage in listed if stage not in expected]
    problems.extend(f"router hands off to {stage!r}, which protocol's walk"
                    " tables do not route to" for stage in unknown)
    missing = [stage for stage in expected if stage not in listed]
    problems.extend(f"router's hand-off list omits stage skill {stage!r}"
                    for stage in missing)
    if not unknown and not missing and listed != expected:
        problems.append("router's hand-off list is out of pipeline order:"
                        f" expected {' → '.join(expected)}, got"
                        f" {' → '.join(listed)}")
    return problems


# The router's four frontmatter conditionals (issue #444; the Ship
# outcome, issue #942; the Operate population, issue #944): the field
# it names, the file that field lives in, and the protocol.py function
# that actually reads it. A rename on either side — the prose or the
# code — must go red; deriving these from protocol.py's own source
# (below) means neither side is hand-typed against the other, without
# turning the router's prose into generated output (that fork was
# raised and declined — a five-line human-facing paragraph is not a
# good codegen target).
ROUTER_CONDITIONALS = (("ux", "prd.md", protocol._ux_skipped),
                      ("re-entry", "defect.md", protocol._re_entry_architect),
                      ("outcome", "release.md", protocol._ship_reached),
                      ("users-observed", "retro.md",
                       protocol._retro_populated),
                      ("signal-source", "retro.md",
                       protocol._retro_populated))

# "the `<field>:` field in `<file>`" — the phrase this repo's own prose
# already uses everywhere it names one of these conditionals. Requiring
# this shape, rather than "field and file both appear somewhere in the
# document", is what catches a field bound to the WRONG file (issue #444
# review round 1: swapping which file each conditional claims to live in
# passed a membership-only check clean).
CONDITIONAL_PHRASE = re.compile(
    r"`(?P<field>[a-z][a-z-]*):`\s*field\s+in\s*`(?P<file>[\w.-]+)`")


def _code_literals(func):
    """Every string-literal VALUE in FUNC's body, excluding its docstring.

    inspect.getsource returns the docstring and any comments verbatim —
    review round 1 planted a stale field name in a migration-note
    docstring while the real `.get(...)` call read the renamed key, and a
    plain substring search over that text found the decoy and stayed
    quiet. ast.walk never sees comments at all (they are not nodes), and
    dropping the leading Expr(Constant(str)) statement drops the
    docstring the same way — so what is left is only string literals the
    function actually executes, exact-matched rather than substring-
    matched (a literal equal to "ux" only, not one that merely contains
    it).
    """
    source = textwrap.dedent(inspect.getsource(func))
    body = ast.parse(source).body[0].body
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        body = body[1:]
    return {node.value for stmt in body for node in ast.walk(stmt)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)}


def check_router_conditionals(root):
    """check_router pins the hand-off list; this pins the sentence beside
    it (step 3) that names the router's five conditionals — the `ux:`
    field, the `re-entry:` field, the `outcome:` field, the
    `users-observed:` field, and the Implement checkbox rule. Those are
    English, restating protocol._stage_complete /
    _maintenance_stage_complete, and nothing checked that the restatement
    still says what the code does.

    Cross-checked against the field name each function's own body ACTUALLY
    reads (`_code_literals`, an ast-derived exact-match set — see its
    docstring for why not a raw text search), not a second hand-typed copy
    of "ux" and "re-entry" — so a field rename in protocol.py, with the
    router prose left alone, is caught here rather than only showing up as
    a run silently routing wrong.

    Deliberately NOT covered: docs/pipeline-protocol.md's "Complete when"
    column carries the same restatement and is equally unpinned
    (check_protocol_tables's docstring says so) — a sibling gap, not
    fixed here; issue #444 scoped this to the router.
    """
    router = protocol.skill_path(root, "next")
    if not router.is_file():
        return []  # absence already reported by check_skills
    text = router.read_text(encoding="utf-8")
    named = {m["field"]: m["file"] for m in
            (m.groupdict() for m in CONDITIONAL_PHRASE.finditer(text))}
    problems = []
    for field, filename, func in ROUTER_CONDITIONALS:
        if field not in named:
            problems.append(f"router names no {field!r} conditional"
                            f" (`{field}:` field in `<file>`)")
        elif named[field] != filename:
            problems.append(f"router's {field!r} conditional names"
                            f" {named[field]!r}; protocol.{func.__name__}"
                            f" reads it from {filename!r}")
        literals = _code_literals(func)
        if field not in literals:
            problems.append(f"protocol.{func.__name__} no longer reads"
                            f" {field!r} — the router prose is stale")
        if filename not in literals:
            problems.append(f"protocol.{func.__name__} no longer reads"
                            f" {filename} — the router prose is stale")
    if "Implement checkbox" not in text:
        problems.append("router names no Implement checkbox rule")
    if f"`{protocol.COMPACTED_SUMMARY}`" not in text:
        problems.append(f"router names no {protocol.COMPACTED_SUMMARY!r}"
                        " compaction rule")
    return problems


def check_readme_skills(root):
    """Every skill in the taxonomy is named in README.md. The README is
    where a reader learns what the plugin ships, and it is prose — so a
    skill can be added, registered, tested, and released without the
    README ever hearing about it. That is not hypothetical: it is how
    interactive-architecture-diagram shipped undocumented.

    Same bar as check_ledger, different shape, because the two files are
    different shapes: the ledger is a table with a row per skill and this
    is prose, so naming the skill anywhere is the whole requirement. What
    both share is that the name has to be the whole slug — see
    names_slug."""
    path = root / "README.md"
    if not path.is_file():
        return ["missing README.md"]
    text = path.read_text(encoding="utf-8")
    return [f"README.md never names skill {slug!r}"
            for slug in ALL_SKILLS + extra_skills(root)
            if not names_slug(text, slug)]


# The README's `## Stages` heading through the next `## ` heading (or end
# of file): the table of stage skills, a short lead-in, then the table of
# utility skills (ADR-0023 — one row per slug since the readme-skill-map
# run; before it a prose paragraph introduced them one by one, and that
# paragraph was their only mention). Together they are the one part of
# README.md whose entire job is enumerating what the plugin currently
# ships — the same role LEDGER.md's table plays for
# check_ledger_no_orphans, just split across two tables under one heading.
STAGES_HEADING = "## Stages"
STAGES_SECTION = re.compile(
    rf"^{re.escape(STAGES_HEADING)}\n(.*?)(?=^## |\Z)", re.M | re.S)

# The README's first figure — the other README structural fact lint owns
# (docs/features/readme-skill-map/architecture.md): a committed SVG whose
# visible text is a hand-placed copy of the roster, so check_readme_figure
# holds it to the same taxonomy check_readme_skills holds the prose to.
README_FIGURE = "docs/assets/skill-map.svg"

# A slug-shaped backtick token — same character class names_slug and
# extra_skills use. A filename (`idea.md`) or a doc path
# (`docs/pipeline-protocol.md`) has a dot or a slash in it and never
# matches, so those are filtered out for free.
SLUG_TOKEN = re.compile(r"`([a-z0-9][a-z0-9-]*)`")


def readme_stage_mentions(text):
    """Every slug-shaped backtick token inside README.md's `## Stages`
    section, or None when that section can't be found.

    Scoped on purpose, not a whole-document scan: elsewhere in the same
    README, `` `claude` `` names the CLI tool under the on-demand-commands
    section, not a skill — a slug-shaped backtick token is not reliably a
    skill claim anywhere in the document (confirmed against the current,
    correct file; see
    docs/fixes/nothing-notices-a-dropped-readme-mention/defect.md).
    Inside the Stages section there is no such exception today: both
    tables' first cells are skill slugs, and the lead-in between them
    backticks nothing — every token found there is a skill mention by
    that section's own, single purpose.
    """
    match = STAGES_SECTION.search(text)
    if not match:
        return None
    return set(SLUG_TOKEN.findall(match.group(1)))


def check_readme_no_orphans(root):
    """The reverse of check_readme_skills (issue #502 — the README half
    of #455 that check_ledger_no_orphans left open): a skill named in
    README.md's `## Stages` section that the current taxonomy no longer
    registers.

    check_ledger_no_orphans reverses check_ledger by reading the exact
    same structural element both ways (a table row). check_readme_skills
    has no equivalent to reverse: its forward direction accepts a mention
    anywhere in the whole document, prose included, and there is no "set
    of things README.md claims are skills" to read back out of free text
    in general — only within `## Stages` does every slug-shaped backtick
    token happen to be one, because naming the plugin's skills is that
    section's entire job (see readme_stage_mentions).

    Only that section is scanned. A skill named elsewhere in the document
    is not this checker's concern, the same way check_ledger_no_orphans
    does not scan LEDGER.md's reading notes below its table: that prose
    can discuss a retired skill historically without a live claim being
    made about it. Unlike check_ledger_no_orphans, which never leaves its
    row boundary, this checker does read prose — a known, bounded cost: a
    future edit that adds an unrelated slug-shaped backtick term inside
    `## Stages` (one that does not name a skill) would read as a false
    orphan here. That risk is accepted in exchange for catching a retired
    *utility* skill's stale prose mention, which is the case issue #502
    was actually raised about and a table-only reading would have
    silently missed — at the time utility skills had no table row to
    lose, only a paragraph, and the lead-in is still prose.

    A missing or renamed `## Stages` heading is its own problem, not a
    silent []: check_readme_skills's forward direction never depended on
    that heading, so nothing else would notice it disappearing.
    """
    path = root / "README.md"
    if not path.is_file():
        return []  # absence already reported by check_readme_skills
    mentions = readme_stage_mentions(path.read_text(encoding="utf-8"))
    if mentions is None:
        return [f"README.md has no {STAGES_HEADING!r} section — it is "
                "where check_readme_no_orphans reads which skills are "
                "currently claimed"]
    known = set(ALL_SKILLS) | set(extra_skills(root))
    return [f"README.md's {STAGES_HEADING!r} section names {slug!r}, "
            "which the taxonomy no longer registers"
            for slug in sorted(mentions - known)]


def check_readme_figure(root):
    """Every skill in the taxonomy is named in README.md's first figure,
    and README.md still embeds that figure. The figure is a committed
    SVG (README_FIGURE) hand-placed by a person, so it is a second copy
    of the roster that nothing else would notice drifting — the way
    plugin.json's utility list once did (check_plugin_skills). Same
    roster as check_readme_skills, same two functions: ALL_SKILLS plus
    extra_skills, whole slugs through names_slug, no list of its own.

    Read off the figure's visible text, never its raw bytes: the joined
    content of every `<text>` element (tspans included — a label that
    wraps is still one label), elements separated so no two fuse into a
    token. An `id` attribute, a comment or a `<style>` rule that carries
    a slug is not a name a reader can see, and a box whose label says
    "Ship" while its id says `ship` is exactly the rotted figure this
    exists to catch.

    One string and an early return for a figure that is missing,
    unreadable or not well-formed XML, so a broken file never fans out
    into one line per skill. A missing or unreadable README.md is left
    to check_readme_skills, as check_readme_no_orphans leaves it; the
    embed line can only be judged on a README that reads.
    """
    text, problem = read_file(root / README_FIGURE, README_FIGURE, str)
    if problem:
        return [problem]
    if text is None:
        return [f"missing {README_FIGURE}"]
    try:
        tree = ET.fromstring(text)
    except ET.ParseError as err:
        return [f"{README_FIGURE} is not valid SVG: {err}"]
    visible = " ".join("".join(element.itertext())
                       for element in tree.iter()
                       if element.tag.rpartition("}")[2] == "text")
    problems = [f"{README_FIGURE} never names skill {slug!r}"
                for slug in ALL_SKILLS + extra_skills(root)
                if not names_slug(visible, slug)]
    readme, _ = read_file(root / "README.md", "README.md", str)
    if readme is not None and README_FIGURE not in readme:
        problems.append(f"README.md never embeds {README_FIGURE!r}")
    return problems


def check_protocol(root):
    """The doc exists, and still says the thing two skills send readers to.

    The second half closes a loop the recital pin leaves open: that pin
    holds `capture` and `idea` to IN_FLIGHT_HEADING, and IN_FLIGHT_HEADING
    to nothing. Delete the section and all three still agree — with both
    skills pointing at a heading that is gone. Checked here rather than in
    the recital pin because it is a fact about the doc, and the doc's
    checker is this one."""
    path = root / "docs" / "pipeline-protocol.md"
    if not path.is_file():
        return ["missing docs/pipeline-protocol.md"]
    doc = path.read_text(encoding="utf-8")
    if not _states(doc, IN_FLIGHT_HEADING):
        return [f"docs/pipeline-protocol.md no longer states "
                f"{IN_FLIGHT_HEADING!r}, which capture and idea both "
                "recite"]
    _, _, rest = doc.partition(f"### {IN_FLIGHT_HEADING}")
    section = rest.split("\n### ", 1)[0]
    if not _states(section, IN_FLIGHT_WORKTREE):
        return [f"docs/pipeline-protocol.md's {IN_FLIGHT_HEADING!r} "
                f"section never names {IN_FLIGHT_WORKTREE!r}s, where "
                "finished work with no pull request lives"]
    return []


# A row of either orientation table in the protocol doc:
# "| UX Design | `ux.md` | file exists ... |".
# The hyphen matters: the doc writes stages in prose ("UX Design"),
# but a slug ("ux-design") is just as reasonable, and a row this
# fails to match is dropped silently — surfacing as an order
# mismatch rather than as the formatting difference it is.
TABLE_ROW = re.compile(r"^\|\s*([A-Za-z][A-Za-z -]*?)\s*\|\s*(.+?)\s*\|")
# The artifact cell when it names a file rather than what the stage
# produces. Implement's cell reads "code" and is deliberately not a file.
ARTIFACT_CELL = re.compile(r"^`([a-z]+\.md)`$")


def doc_table(text, heading):
    """The (stage-slug, artifact-or-None) rows of the markdown table that
    follows `heading` in the protocol doc, in document order. Stage names
    are title-case prose there and slugs in protocol.py, so "UX Design"
    normalizes to "ux-design"; the artifact is None when the cell names a
    product rather than a file. Returns [] when the heading or its table
    is absent, which check_protocol_tables reports as its own problem."""
    after = text.split(heading, 1)
    if len(after) < 2:
        return []
    rows = []
    for line in after[1].splitlines():
        if not line.startswith("|"):
            if rows:
                break       # the table ended
            continue        # prose between the heading and the table
        match = TABLE_ROW.match(line)
        if not match:
            continue
        stage, artifact = match.groups()
        if stage.lower() in ("stage", "---"):
            continue
        cell = ARTIFACT_CELL.match(artifact)
        rows.append((stage.lower().replace(" ", "-"),
                     cell.group(1) if cell else artifact.strip()))
    return rows


def check_protocol_tables(root):
    """The protocol doc's two orientation tables agree with protocol.py's
    walk tables. Both are authorities and neither derives from the other:
    in a stamped repo the offline tools read protocol.py, while in a
    consuming repo the doc is what an agent reads at runtime — doctor
    calls it the runtime interface precisely because there is no
    protocol.py to fall back on there. A stage added to one and not the
    other routes two different ways in the same pipeline, and nothing
    was red.

    Deliberately NOT covered, so a green run is not misread: the
    "Complete when" column, which carries the Implement checkbox rule and
    the ux:/re-entry: conditionals in English. Those still restate
    protocol._stage_complete with nothing pinning them."""
    path = root / "docs" / "pipeline-protocol.md"
    if not path.is_file():
        return []  # absence already reported by check_protocol
    text = path.read_text(encoding="utf-8")
    problems = []
    for heading, table in (("## Artifacts are the state",
                            protocol.STAGE_ARTIFACTS),
                           ("### Maintenance-run orientation",
                            protocol.MAINTENANCE_STAGE_ARTIFACTS)):
        rows = doc_table(text, heading)
        if not rows:
            problems.append(f"protocol doc has no orientation table under "
                            f"{heading!r} — it is what an agent reads to "
                            "orient a run, and nothing else states the order")
            continue
        documented = [stage for stage, _ in rows]
        expected = [stage for stage, _ in table]
        if documented != expected:
            problems.append(
                f"protocol doc's {heading!r} table is out of step with "
                f"protocol.py: expected {' → '.join(expected)}, "
                f"got {' → '.join(documented)}")
            continue
        problems.extend(
            f"protocol doc gives stage {stage!r} artifact {named!r}; "
            f"protocol.py reads {artifact!r}"
            for (stage, named), (_, artifact) in zip(rows, table)
            if stage != "implement" and named != artifact)
    return problems


PROTOCOL_HEADING_LINE = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
PROTOCOL_FENCE_LINE = re.compile(r"^\s*(`{3,}|~{3,})")
PROTOCOL_SECTIONS_BLOCK = re.compile(
    r"sections?\s+of\s+`(?:(?:\.\./)+)?docs/pipeline-protocol\.md`\s*:\s*"
    r"((?:\"[^\"]+\"\s*(?:,\s*(?:and\s+)?|\band\s+)?)+)",
    re.S,
)
PROTOCOL_QUOTED_REF = re.compile(r"protocol's\s+\"([^\"]+)\"")
PROTOCOL_UNSCOPED_READ = re.compile(
    r"\bread\s+`(?:(?:\.\./)+)?docs/pipeline-protocol\.md`",
    re.I,
)
PROTOCOL_OTHER_SECTIONS = "read another section when a step names it"
QUOTED_HEADING = re.compile(r'"([^"]+)"')


def _strip_fences(text):
    """Lines of TEXT outside fenced code blocks (` ``` ` or `~~~`)."""
    kept = []
    fence = None
    for line in text.splitlines():
        match = PROTOCOL_FENCE_LINE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
            continue
        if fence is None:
            kept.append(line)
    return "\n".join(kept)


def _protocol_headings(text):
    """Every normalized markdown heading text in docs/pipeline-protocol.md,
    ignoring lines inside fenced code blocks (such as `# comment` lines in
    the YAML frontmatter example)."""
    headings = set()
    for line in _strip_fences(text).splitlines():
        match = PROTOCOL_HEADING_LINE.match(line)
        if match:
            headings.add(" ".join(match.group(1).split()))
    return headings


def check_protocol_sections(root):
    """Every docs/pipeline-protocol.md heading cited by a skill's SKILL.md
    actually exists, and no skill reverts to an unscoped
    `Read ../../docs/pipeline-protocol.md` (#2526). A skill that says to
    read only some sections lists each one it names later, or says that a
    step may name another. Absent doc is
    check_protocol's finding, not repeated here."""
    proto = root / "docs" / "pipeline-protocol.md"
    if not proto.is_file():
        return []  # absence already reported by check_protocol
    headings = _protocol_headings(proto.read_text(encoding="utf-8"))
    problems = []
    for slug in list(ALL_SKILLS) + extra_skills(root):
        path = protocol.skill_path(root, slug)
        if not path.is_file():
            continue
        text = _strip_fences(path.read_text(encoding="utf-8"))
        label = f"skills/{slug}/SKILL.md"
        if PROTOCOL_UNSCOPED_READ.search(text):
            problems.append(
                f"{label} reads docs/pipeline-protocol.md without naming "
                "sections"
            )
        listed = []
        for match in PROTOCOL_SECTIONS_BLOCK.finditer(text):
            listed.extend(QUOTED_HEADING.findall(match.group(1)))
        cited = listed + PROTOCOL_QUOTED_REF.findall(text)
        only = listed and PROTOCOL_OTHER_SECTIONS not in " ".join(text.split())
        listed = {" ".join(raw.split()) for raw in listed}
        seen = set()
        for raw in cited:
            heading = " ".join(raw.split())
            if heading in seen:
                continue
            seen.add(heading)
            if heading not in headings:
                problems.append(
                    f"{label} cites unknown docs/pipeline-protocol.md "
                    f"heading {heading!r}"
                )
            elif only and heading not in listed:
                problems.append(
                    f"{label} names the protocol's {heading!r} section, but "
                    "step 1 says to read only others: list it, or say "
                    f"{PROTOCOL_OTHER_SECTIONS!r}"
                )
    return problems


def check_evals(root):
    _, problems = eval_schema.load(root / "evals" / "routing.json",
                                   ALL_SKILLS, label="evals/routing.json")
    return problems


def check_output_evals(root):
    """Record shape is owned by eval_schema (issue #25); this checker keeps
    the filesystem half — file walk, JSON parse, stem naming, fixture stat."""
    def problems_for(path):
        slug = path.stem
        label = f"evals/output/{path.name}"
        # Hand-written rather than cli.read_file (ADR-0075): the shape
        # check is validate_output's, reported beside the stem line, and
        # a directory the glob matched is "cannot read", not absent.
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as err:
            return [f"cannot read {label}: {err}"]
        except (ValueError, RecursionError, UnicodeDecodeError) as err:
            return [f"{label} is not valid JSON: {err}"]
        return (
            ([f"{label} stem is not a skill slug"]
             if slug not in ALL_SKILLS else [])
            + eval_schema.validate_output(data, slug, label)
            + [f"{label} eval {eid!r} run_fixture {ref!r} does not exist"
               for eid, ref in eval_schema.fixture_refs(data)
               if not (root / ref).is_dir()]
        )
    output_dir = root / "evals" / "output"
    if not output_dir.is_dir():
        return []
    return [p for path in sorted(output_dir.glob("*.json"))
            for p in problems_for(path)]


# The first cell of a LEDGER.md table row, which is the skill slug. The
# header (`| Skill |`) and the separator (`|---|`) are not rows: a slug is
# lowercase and a row's first cell holds nothing else. The leading
# character class matches names_slug's — extra_skills accepts any
# directory name, so a slug that opens with a digit has to read as a row
# here exactly as it reads as a mention there.
LEDGER_ROW = re.compile(r"^\|\s*([a-z0-9][a-z0-9-]*)\s*\|", re.M)


def ledger_rows(text):
    """Every skill slug LEDGER.md has a table row for.

    A set of exact slugs, not a search over the file. Both halves of that
    matter, and each closes a way the old `slug not in text` was blind.

    Exact, because registered slugs can be contained in a longer
    one — `implement` in `implement-queue`. A substring test can
    never find the shorter row missing, and the shorter sibling of a
    longer name is the case the README's checker exists for.

    Rows, because the problem string says row and the file is a table
    followed by paragraphs of reading notes that name skills by slug. A
    row deleted while the reading still mentions the skill passed the
    check that claimed to look for the row.
    """
    return set(LEDGER_ROW.findall(text))


def check_ledger(root):
    """Every skill in the taxonomy has a maturity row in LEDGER.md.

    ledger_rows owns what counts as a row; this checker owns which slugs
    must have one. check_ledger_links reads the same file for a different
    fact (the eval-evidence links) and keeps reading the whole text —
    those links live in the row cells and in the reading below alike.
    """
    path = root / "LEDGER.md"
    if not path.is_file():
        return ["missing LEDGER.md"]
    rows = ledger_rows(path.read_text(encoding="utf-8"))
    return [f"LEDGER.md has no row for skill {slug!r}"
            for slug in ALL_SKILLS + extra_skills(root) if slug not in rows]


def check_ledger_no_orphans(root):
    """The reverse of check_ledger (issue #455): a row naming a skill the
    taxonomy no longer registers.

    Issue #455 framed the reverse direction as needing a source of truth
    for "was a skill" — a historical registry the taxonomy does not keep.
    It does not: `ALL_SKILLS + extra_skills(root)` is already the trusted
    "is a skill, right now" set check_ledger holds LEDGER.md to in the
    forward direction, and a row naming something outside it is exactly as
    wrong whether that name was renamed, dropped, or never a skill at all
    — the checker does not need to know which. Same set, same row
    extraction (ledger_rows), read the other way.

    Row-scoped like check_ledger, for the same reason: the reading notes
    below the table name skills by slug too, and a retired skill can stay
    in that prose (an explicit "dropped" note, say) without a live row
    claiming a maturity that no longer exists.
    """
    path = root / "LEDGER.md"
    if not path.is_file():
        return []  # absence already reported by check_ledger
    known = set(ALL_SKILLS) | set(extra_skills(root))
    rows = ledger_rows(path.read_text(encoding="utf-8"))
    return [f"LEDGER.md has a row for skill {slug!r}, which the taxonomy "
            "no longer registers" for slug in sorted(rows - known)]


def check_backlog(root):
    """The seed backlog is strictly opt-in (ADR-0029): an absent
    docs/backlog.md is no problem. protocol.check_backlog owns the entry
    grammar; this checker keeps the filesystem half — existence and
    readability."""
    path = root / "docs" / "backlog.md"
    if not path.is_file():
        return []
    # Hand-written rather than cli.read_file (ADR-0075): this checker's
    # phrase is "is unreadable", where read_file says "cannot read".
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        return [f"backlog: docs/backlog.md is unreadable: {err}"]
    return protocol.check_backlog(text.removeprefix("\ufeff"))


def check_ledger_links(root):
    """Every eval-evidence link in LEDGER.md follows the results naming
    grammar (eval_schema owns it, issue #26) and resolves to a results
    file. Both facts are independent, so an off-grammar link to a missing
    target surfaces both problems in one run."""
    path = root / "LEDGER.md"
    if not path.is_file():
        return []  # absence already reported by check_ledger
    # Filtered on where the link lands, not on its spelling: a
    # "./evals/results/…" link to a missing file passed unchecked.
    results = os.path.normpath(root / "evals" / "results")
    links = []
    for target in local_link_targets(path.read_text(encoding="utf-8")):
        named = resolve_link(root, path, target)
        if named is None:
            continue
        named = Path(os.path.normpath(named))
        if os.path.commonpath([results, named]) == results:
            links.append((target, named))
    return (
        [f"LEDGER.md links to eval results path {target!r} "
         "that does not match the results naming grammar"
         for target, named in links if not eval_schema.valid_results_link(
             named.relative_to(root).as_posix())]
        + [f"LEDGER.md links to missing eval results file {target!r}"
           for target, named in links if not named.is_file()]
    )


# A LEDGER table row whose last cell is "P/T — [label](link)".
LEDGER_COUNT_ROW = re.compile(
    r"^\|\s*(?P<slug>[a-z0-9-]+)\s*\|.*\|\s*(?P<passed>\d+)/(?P<total>\d+)"
    r"\s*—\s*\[[^\]]*\]\((?P<link>[^)\s]+)\)\s*\|\s*$")


def _trigger_counts(named, slug):
    """(passed, total) of SLUG's routing cases in one trigger record, or
    None when the record cannot be read (check_ledger_links and the
    eval checks report that)."""
    try:
        data = json.loads(named.read_text(encoding="utf-8"))
        rows = [r for r in data["results"] if r.get("expected") == slug]
    except (OSError, ValueError, RecursionError, KeyError, TypeError,
            AttributeError):
        return None
    return sum(1 for r in rows if r.get("pass") is True), len(rows)


def check_ledger_counts(root):
    """A row's "P/T — [..](link)" cell says what the linked run recorded
    for that skill ("Counts are routing cases passed, from the linked
    recorded run"): P never exceeds T; a trigger link's counts are the
    row skill's cases in that file; an output link names the row's own
    skill. Links that miss or break the grammar are check_ledger_links'."""
    path = root / "LEDGER.md"
    if not path.is_file():
        return []
    problems = []
    for line in path.read_text(encoding="utf-8").splitlines():
        match = LEDGER_COUNT_ROW.match(line)
        if not match:
            continue
        slug, link = match["slug"], match["link"]
        passed, total = int(match["passed"]), int(match["total"])
        if passed > total:
            problems.append(f"LEDGER.md row {slug!r} claims {passed}/{total}"
                            " — more passed than run")
            continue
        named = resolve_link(root, path, link)
        if named is None or not Path(named).is_file():
            continue
        named = Path(named)
        if named.name == "grading.json":
            parsed = eval_schema.parse_results_stem(named.parent.name)
            if parsed and parsed[4] != slug:
                problems.append(f"LEDGER.md row {slug!r} cites"
                                f" {parsed[4]!r}'s output grading {link!r}")
            continue
        parsed = eval_schema.parse_results_stem(named.stem)
        if not parsed or parsed[0] != "trigger":
            continue
        counts = _trigger_counts(named, slug)
        if counts is not None and counts != (passed, total):
            problems.append(f"LEDGER.md row {slug!r} claims {passed}/{total}"
                            f" but {link!r} records {counts[0]}/{counts[1]}"
                            f" for it")
    return problems


SKILL_URI = re.compile(r"skill://")
# Bare /clear slash command (Claude Code's context-reset command).
# Lookbehind excludes file/URL paths such as src/clear or https://.../clear.
BARE_CLEAR = re.compile(r"(?<![A-Za-z0-9_.:/-])/clear(?![A-Za-z0-9_/-])")


def check_harness_portability(root):
    """Cross-harness constraints on every SKILL.md beyond the char-based
    checks already owned by check_skills and check_description_budget:
    - Pi (oh-my-pi) caps descriptions at SKILL_DESCRIPTION_LIMIT UTF-8 bytes;
      a multi-byte description can stay under 1024 chars yet drop on omp.
    - `skill://` URIs outside fenced code blocks break outside omp.
    - Bare `/clear` slash commands outside fenced code blocks assume Claude
      Code; use portable wording ('clear context or start a fresh session').
    """
    problems = []
    limit = protocol.SKILL_DESCRIPTION_LIMIT
    for slug in list(ALL_SKILLS) + extra_skills(root):
        path = protocol.skill_path(root, slug)
        if not path.is_file():
            continue
        label = f"skills/{slug}/SKILL.md"
        fields = protocol.read_frontmatter(path)
        description = (fields or {}).get("description")
        if isinstance(description, str):
            byte_len = len(description.encode("utf-8"))
            if byte_len > limit:
                problems.append(
                    f"{label} description is {byte_len} UTF-8 bytes, "
                    f"over Pi's {limit}-byte limit")
        lines = path.read_text(encoding="utf-8").splitlines()
        for lineno, line in unfenced(lines):
            if SKILL_URI.search(line):
                problems.append(
                    f"{label} line {lineno} uses non-portable 'skill://' URI")
            if BARE_CLEAR.search(line):
                problems.append(
                    f"{label} line {lineno} uses Claude-specific '/clear'; "
                    "use portable wording ('clear context or start a fresh "
                    "session')")
    return problems


UNICODE_SAFETY_GLOBS = (
    "skills/**/*.md",
    "output-styles/**/*.md",
    "docs/pipeline-protocol.md",
    "CLAUDE.md",
    "AGENTS.md",
    "tools/*.py",
)


def check_unicode_safety(root):
    """Scan instruction markdown docs, skills, and tools/*.py Python sources
    for raw Trojan-Source bidi/zero-width/tag/mid-file-BOM codepoints
    (protocol.unicode_safety_problems)."""
    problems = []
    seen = set()
    for pattern in UNICODE_SAFETY_GLOBS:
        for path in sorted(root.glob(pattern)):
            if not path.is_file():
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            rel = path.relative_to(root).as_posix()
            text, problem = read_file(path, rel, str)
            if problem or text is None:
                continue
            problems.extend(protocol.unicode_safety_problems(path, text, rel))
    return problems


def check_skill_safety(root):
    """Scan every SKILL.md and reference markdown file for piped
    remote-script install hazards (protocol.piped_install_problems)."""
    problems = []
    for slug in list(ALL_SKILLS) + extra_skills(root):
        skill_md = protocol.skill_path(root, slug)
        candidates = []
        if skill_md.is_file():
            candidates.append((skill_md, f"skills/{slug}/SKILL.md"))
        refs_dir = root / "skills" / slug / "references"
        if refs_dir.is_dir():
            for ref in sorted(refs_dir.rglob("*.md")):
                if ref.is_file():
                    rel = ref.relative_to(root).as_posix()
                    candidates.append((ref, rel))
        for path, label in candidates:
            text = path.read_text(encoding="utf-8")
            problems.extend(protocol.piped_install_problems(path, text, label))
    return problems


CHECKERS = (check_manifest, check_plugin_skills,
            check_pi_package, check_grok_marketplace,
            check_antigravity_plugin, check_codex_plugin, check_skills,
            check_description_budget, check_skill_size,
            check_unicode_safety, check_skill_safety,
            check_harness_portability,
            check_skill_authors, check_skill_recitals, check_skill_assets,
            check_unused_skill_assets, check_templates,
            check_router, check_router_conditionals,
            check_readme_skills, check_readme_no_orphans,
            check_readme_figure, check_protocol,
            check_protocol_tables, check_protocol_sections,
            check_backlog, check_evals,
            check_output_evals, check_ledger, check_ledger_no_orphans,
            check_ledger_links, check_ledger_counts)


# The markdown the checkers parse. They read it bare, so a non-UTF-8
# file would escape one of them as a traceback; lint() runs them only
# once every one of these decodes.
DOC_GLOBS = ("README.md", "LEDGER.md", "docs/pipeline-protocol.md",
             "skills/**/*.md")


def unreadable_docs(root):
    """`cannot read <rel>: <err>` for each doc in DOC_GLOBS that will not
    read as UTF-8 text (cli.read_file, ADR-0075)."""
    problems = []
    for pattern in DOC_GLOBS:
        for path in sorted(root.glob(pattern)):
            if path.is_file():
                _, problem = read_file(path, path.relative_to(root).as_posix(),
                                       str)
                if problem:
                    problems.append(problem)
            else:
                problems.append(f"cannot read {path.relative_to(root).as_posix()}: not a file")
    return problems


def lint(root):
    """Every checker's problems, or only the unreadable docs when there
    are any: a checker would crash on them, not report."""
    return unreadable_docs(root) or [p for checker in CHECKERS
                                     for p in checker(root)]


def budget_report(root):
    """Structured headroom report reusing SKILL_BODY_BUDGET,
    DESCRIPTION_BUDGET, and DESCRIPTION_TOTAL_BYTE_BUDGET."""
    skills = []
    descriptions = []
    total_desc_bytes = 0
    for slug in list(ALL_SKILLS) + extra_skills(root):
        path = protocol.skill_path(root, slug)
        if not path.is_file():
            continue
        size = len(path.read_bytes())
        skills.append({
            "slug": slug,
            "bytes": size,
            "pct": round(size * 100.0 / SKILL_BODY_BUDGET, 1),
            "headroom": SKILL_BODY_BUDGET - size,
            "over": size > SKILL_BODY_BUDGET,
        })
        fields = protocol.read_frontmatter(path)
        desc = (fields or {}).get("description")
        if isinstance(desc, str):
            desc_bytes = len(desc.encode("utf-8"))
            total_desc_bytes += desc_bytes
            descriptions.append({
                "slug": slug,
                "chars": len(desc),
                "bytes": desc_bytes,
                "over": len(desc) > DESCRIPTION_BUDGET,
            })
    skills.sort(key=lambda r: (-r["bytes"], r["slug"]))
    descriptions.sort(key=lambda r: (-r["bytes"], r["slug"]))
    desc_over = total_desc_bytes > DESCRIPTION_TOTAL_BYTE_BUDGET
    ok = (
        not desc_over
        and all(not s["over"] for s in skills)
        and all(not d["over"] for d in descriptions)
    )
    return {
        "skill_body_ceiling": SKILL_BODY_BUDGET,
        "skills": skills,
        "description_char_ceiling": DESCRIPTION_BUDGET,
        "description_total_ceiling": DESCRIPTION_TOTAL_BYTE_BUDGET,
        "description_total_bytes": total_desc_bytes,
        "description_headroom_bytes": DESCRIPTION_TOTAL_BYTE_BUDGET - total_desc_bytes,
        "description_pct": round(total_desc_bytes * 100.0 / DESCRIPTION_TOTAL_BYTE_BUDGET, 1),
        "description_over": desc_over,
        "top_descriptions": descriptions,
        "ok": ok,
    }


def _print_budget_report(data):
    print(
        f"lint budgets: startup descriptions {data['description_total_bytes']}/"
        f"{data['description_total_ceiling']} bytes ({data['description_pct']}%, "
        f"headroom {data['description_headroom_bytes']} bytes)"
    )
    print(f"lint budgets: SKILL.md compaction ceiling {data['skill_body_ceiling']} bytes")
    for s in data["skills"]:
        flag = " OVER" if s["over"] else ""
        print(
            f"  {s['slug']:<22} {s['bytes']:>6} B  ({s['pct']:>5.1f}%, "
            f"headroom {s['headroom']:>6} B){flag}"
        )
    print("lint budgets: top descriptions by UTF-8 bytes:")
    for d in data["top_descriptions"][:10]:
        flag = " OVER" if d["over"] else ""
        print(f"  {d['slug']:<22} {d['chars']:>4} chars / {d['bytes']:>4} bytes{flag}")


def main():
    root = Path(__file__).resolve().parent.parent
    problems = lint(root)
    checked = len(ALL_SKILLS) + len(extra_skills(root))
    # Checker strings carry no label (their suite pins them bare); the
    # LINT: prefix is print-time dress, applied before the shared epilogue.
    return report("lint", [f"LINT: {p}" for p in problems],
                  suffix=f" across {checked} skills")


if __name__ == "__main__":
    argv = sys.argv[1:]
    if argv in (["-h"], ["--help"]):
        print("usage: python3 tools/lint.py [--budgets [--json]]")
        sys.exit(0)
    if argv in (["--budgets"], ["--budgets", "--json"], ["--json", "--budgets"]):
        data = budget_report(Path(__file__).resolve().parent.parent)
        if "--json" in argv:
            print(json.dumps(data, indent=2))
        else:
            _print_budget_report(data)
        sys.exit(0 if data["ok"] else 1)
    if argv:
        # Same refusal factory.py makes for the routed verb: an argument
        # silently dropped would look as if it applied.
        print("lint: takes no arguments (use --budgets [--json] or --help)",
              file=sys.stderr)
        sys.exit(2)
    sys.exit(main())
