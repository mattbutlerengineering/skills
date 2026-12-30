"""kb_drift.py (issue #682): instruction-file drift — the claims
CLAUDE.md, AGENTS.md and .claude/rules/** make about the repo, checked
against what is on disk. Pinned against tempfile fixture trees; every
problem string is asserted exactly.
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import kb  # noqa: E402
import kb_drift  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class Tree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        write(self.root / "src" / "app.py", "x = 1\n")
        write(self.root / "scripts" / "build.sh", "echo\n")

    def file(self, rel, text):
        write(self.root / rel, text)

    def skill(self, name, base=".claude/skills"):
        write(self.root / base / name / "SKILL.md",
              f"---\nname: {name}\n---\n")

    def agent(self, filename, name):
        write(self.root / ".claude" / "agents" / filename,
              f"---\nname: {name}\n---\n")

    def drift(self):
        return kb_drift.drift(self.root)


class TestAPathAfterCd(Tree):
    """A command is run in the folder that the text went to."""

    def setUp(self):
        super().setUp()
        self.file("web/scripts/seed.py", "")
        self.file("web/api/scripts/load.py", "")

    def missing(self, text):
        """[(line, path)] said to be missing."""
        self.file("CLAUDE.md", text)
        found = [kb_drift.re.fullmatch(r"drift: CLAUDE.md:(\d+) names path '(.*)', which does not exist", line)
                 for line in self.drift()]
        return [(int(match[1]), match[2]) for match in found]

    def test_a_path_in_the_folder_is_there(self):
        for text in ("```bash\ncd web\npython scripts/seed.py\n```\n",
                     "```\ncd ./web/ && python scripts/seed.py\n```\n",
                     "Or `cd web && python scripts/seed.py`.\n",
                     "First `cd web`, then `python scripts/seed.py`.\n",
                     '`pushd "web"; python scripts/seed.py`\n',
                     "```\ncd web\ncd api\npython scripts/load.py\n```\n",
                     "```\ncd web/api\ncd ..\npython scripts/seed.py\n```\n",
                     "```\ncd web\nls\ncd ../src\n```\nand `src/app.py`\n",
                     "## A\n\n`cd web`\n\n### B\n\n`python scripts/seed.py`\n"):
            with self.subTest(text=text):
                self.assertEqual(self.missing(text), [])

    def test_a_path_in_neither_folder_is_not(self):
        for text, line in (("```\ncd web\npython scripts/gone.py\n```\n", 3),
                           ("```\npython scripts/gone.py\ncd web\n```\n", 2),
                           ("`cd nowhere && python scripts/gone.py`\n", 1),
                           ("`cd $DIR && python scripts/gone.py`\n", 1),
                           ("`cd ../.. && python scripts/gone.py`\n", 1)):
            with self.subTest(text=text):
                self.assertEqual(self.missing(text), [(line, "scripts/gone.py")])

    def test_the_folder_holds_for_what_follows_in_its_section(self):
        for text, line in (("```\npython scripts/seed.py\n```\n\n`cd web`\n", 2),
                           ("## A\n\n`cd web`\n\n## B\n\n`python scripts/seed.py`\n", 7),
                           ("### A\n\n`cd web`\n\n## B\n\n`python scripts/seed.py`\n", 7),
                           ("# A\n\n`cd web`\n\n## B\n\n`python scripts/seed.py`\n", 7),
                           ("The cd web player: `python scripts/seed.py`\n", 1)):
            with self.subTest(text=text):
                self.assertEqual(self.missing(text), [(line, "scripts/seed.py")])

    def test_the_root_may_be_relative(self):
        self.file("CLAUDE.md", "`cd web && python scripts/seed.py`\n")
        self.addCleanup(os.chdir, os.getcwd())
        for folder, root in ((self.root, "."), (self.root.parent, self.root.name), (self.root / "web", "..")):
            with self.subTest(root):
                os.chdir(folder)
                self.assertEqual(kb_drift.drift(root), [])

    def test_each_folder_gone_to_holds(self):
        for text in ("```\n(cd web && python scripts/seed.py)\n```\n",
                     "```\ncd web\n# load it\npython scripts/seed.py\n```\n",
                     "```\ncd web\ncd ../src\npython scripts/seed.py\n```\n"):
            with self.subTest(text=text):
                self.assertEqual(self.missing(text), [])

    def test_a_second_cd_starts_where_the_first_went(self):
        self.file("api/scripts/other.py", "")
        self.assertEqual(self.missing("```\ncd web\ncd api\npython scripts/other.py\n```\n"), [(4, "scripts/other.py")])
        self.assertEqual(self.missing("```\ncd web/scripts\ncd api\npython scripts/other.py\n```\n"), [])

    def test_a_folder_outside_the_repo_says_nothing(self):
        with tempfile.TemporaryDirectory() as other:
            write(Path(other) / "scripts" / "gone.py", "")
            inside = os.path.relpath(other, self.root)
            beside = self.root.parent / f"{self.root.name}-old"
            write(beside / "scripts" / "gone.py", "")
            self.addCleanup(shutil.rmtree, beside)
            for folder in (other, inside, f"../{beside.name}"):
                with self.subTest(folder):
                    self.assertEqual(self.missing(f"`cd {folder} && python scripts/gone.py`\n"),
                                     [(1, "scripts/gone.py")])


class TestFiles(Tree):
    def test_no_instruction_file_is_one_problem(self):
        self.assertEqual(self.drift(), [
            "drift: no instruction file (CLAUDE.md, AGENTS.md, GEMINI.md,"
            " .claude/CLAUDE.md, .claude/rules/**/*.md) to audit"])

    def test_gemini_md_is_audited(self):
        self.file("GEMINI.md", "See `src/gone.py`.\n")
        self.assertEqual(self.drift(), [
            "drift: GEMINI.md:1 names path 'src/gone.py',"
            " which does not exist"])

    def test_clean_file_has_no_problems(self):
        self.file("CLAUDE.md", "# Notes\n\nEdit `src/app.py`, then run"
                  " `bash scripts/build.sh`.\n")
        self.assertEqual(self.drift(), [])

    def test_rules_files_are_audited(self):
        self.file(".claude/rules/style/a.md", "See `src/gone.py`.\n")
        self.assertEqual(self.drift(), [
            "drift: .claude/rules/style/a.md:1 names path 'src/gone.py',"
            " which does not exist"])


class TestPaths(Tree):
    def test_dangling_paths_in_spans_links_and_commands(self):
        self.file("CLAUDE.md", "\n".join([
            "# Notes",
            "Read `docs/missing.md` and [the guide](docs/guide.md#top).",
            "```",
            "python3 tools/gone.py --flag",
            "node scripts/build.sh",
            "```",
            "Run `bash scripts/old.sh now`.",
        ]) + "\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:2 names path 'docs/missing.md', which does"
            " not exist",
            "drift: CLAUDE.md:2 names path 'docs/guide.md', which does not"
            " exist",
            "drift: CLAUDE.md:4 names path 'tools/gone.py', which does not"
            " exist",
            "drift: CLAUDE.md:7 names path 'scripts/old.sh', which does"
            " not exist",
        ])

    def test_a_fence_quoting_a_shorter_fence_stays_quoted(self):
        # issue #742: a parity toggle closed the ````md block at the
        # quoted ``` line and read the quoted link below it as a claim.
        self.file("CLAUDE.md", "\n".join([
            "````md",
            "```",
            "x",
            "[x](docs/nowhere-quoted.md)",
            "````",
        ]) + "\n")
        self.assertEqual(self.drift(), [])

    def test_titled_and_angle_bracket_dangling_links(self):
        self.file("CLAUDE.md", '[a](docs/a.md "Title") [b](<docs/b.md>)'
                  ' [ok](<src/app.py> "App")\n')
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:1 names path 'docs/a.md', which does not"
            " exist",
            "drift: CLAUDE.md:1 names path 'docs/b.md', which does not"
            " exist",
        ])

    def test_root_and_query_links_to_missing_files_are_reported(self):
        # issue #773: path_token read a leading slash or a ?query as "not
        # a path", so these dangling links were never checked.
        self.file("CLAUDE.md", "[a](/missing.md) [b](missing.md?raw=1)"
                  " [ok](/src/app.py) [ok](src/app.py?raw=1#x)\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:1 names path 'missing.md', which does not"
            " exist",
            "drift: CLAUDE.md:1 names path 'missing.md', which does not"
            " exist",
        ])

    def test_placeholders_urls_globs_home_and_absolute_are_skipped(self):
        self.file("CLAUDE.md", "\n".join([
            "`docs/features/<slug>/run.md` `https://x.io/a.md`",
            "`src/*.py` `~/.claude/skills/` `/etc/hosts.conf`",
            "`$HOME/a/b.md` `{a,b}/c.md` [web](https://x.io/b.md)",
            "`src/app.py:12` `a/b` `and/or`",
        ]) + "\n")
        self.assertEqual(self.drift(), [])

    def test_an_import_of_a_missing_file_is_reported(self):
        self.file("docs/a.md", "x\n")
        self.file("docs/with space.md", "x\n")
        self.file(".gitignore", "local/\n")
        self.file("CLAUDE.md", "@docs/a.md\nSee @docs/gone.md, and\n"
                  "@docs/with\\ space.md @~/me.md @/etc/x.md @../out.md\n"
                  "`@docs/span.md` me@example.md @scope/pkg @local/x.md\n"
                  "```\n@docs/fence.md\n```\n(@docs/paren.md)\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:2 imports 'docs/gone.md', which does not"
            " exist, so nothing loads"])

    def test_a_mention_that_is_not_an_import_is_left_alone(self):
        self.file("docs/f.md", "x\n")
        self.file("CLAUDE.md", "Write `` `@README.md` `` or `a wrapped\n"
                  "@docs/span.md` span.\n<!-- TODO: @docs/old.md\n"
                  "@docs/older.md -->\n@path/to/file.md @docs/f.md#setup\n"
                  "@prisma/client/runtime/library.js @next.js"
                  " @tsconfig/node20/tsconfig.json @src/utils\n")
        self.assertEqual(self.drift(), [])

    def test_an_import_after_a_comment_keeps_its_line(self):
        self.file("CLAUDE.md", "```\n<!-- `\n```\n<!-- a\nb -->\n\n@gone.json\n"
                  "@src/gone.ts\nan `odd backtick\n\n@docs/gone.mdc\n")
        self.assertEqual(self.drift(), [
            f"drift: CLAUDE.md:{line} imports {name!r}, which does not"
            " exist, so nothing loads" for line, name in (
                (7, "gone.json"), (8, "src/gone.ts"), (11, "docs/gone.mdc"))])

    def test_an_import_resolves_only_beside_its_file(self):
        self.file("docs/a.md", "x\n")
        self.file(".claude/CLAUDE.md", "@docs/a.md\n@../docs/a.md\n@a.md\n")
        self.assertEqual(self.drift(), [
            "drift: .claude/CLAUDE.md:1 imports '.claude/docs/a.md', which"
            " does not exist, so nothing loads",
            "drift: .claude/CLAUDE.md:3 imports '.claude/a.md', which does"
            " not exist, so nothing loads"])

    def test_an_ignore_marker_excuses_an_import(self):
        self.file("CLAUDE.md", "@docs/gone.md @b.md\n"
                  "<!-- drift-ignore: @docs/gone.md b.md -->\n")
        self.assertEqual(self.drift(), [])

    def test_a_name_too_long_for_a_file_is_missing_not_a_crash(self):
        long = "x" * 300 + ".md"
        self.file("CLAUDE.md", f"`{long}` `docs/{long}` @{long}\n")
        self.assertEqual(len(self.drift()), 3)

    def test_path_to_is_a_placeholder(self):
        self.file("CLAUDE.md", "Run `python3 path/to/x.py` on"
                  " `path/to/y.md`; [z](path/to/z.md).\n")
        self.assertEqual(self.drift(), [])

    def test_a_bare_extension_is_not_a_path(self):
        self.file("CLAUDE.md", "Edit `.md` and `.js/.ts` files.\n")
        self.assertEqual(self.drift(), [])

    def test_gitignored_output_paths_are_not_dangling(self):
        self.file(".gitignore", "# out\n/out/results/\ndist/\n*.txt\n"
                  "!keep.txt\n")
        self.file("CLAUDE.md", "`out/results/` `pkg/dist/x.js` `a.txt`"
                  " `out/other/` `keep.txt`\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:1 names path 'out/other/', which does not"
            " exist",
            "drift: CLAUDE.md:1 names path 'keep.txt', which does not"
            " exist",
        ])

    def test_a_bare_filename_resolves_anywhere_in_the_repo(self):
        self.file("CLAUDE.md", "`app.py` lives deep; `nowhere.py` does"
                  " not.\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:1 names path 'nowhere.py', which does not"
            " exist"])

    def test_a_link_resolves_against_its_file_too(self):
        self.file(".claude/rules/a.md", "[b](b.md)\n")
        self.file(".claude/rules/b.md", "ok\n")
        self.assertEqual(self.drift(), [])

    def test_ignore_marker_excuses_a_named_path(self):
        self.file("CLAUDE.md", "<!-- drift-ignore: docs/prd/ -->\nNever a"
                  " parallel `docs/prd/` tree.\n")
        self.assertEqual(self.drift(), [])


class TestTables(Tree):
    def test_skill_table_both_directions(self):
        self.skill("deploy")
        self.skill("tdd")
        self.skill("lint-fix")
        self.file("CLAUDE.md", "\n".join([
            "| Skill | Use |", "|---|---|",
            "| `/deploy` | ship |", "| `ghost` | gone |",
            "| `/lint-fix` | tidy |",
        ]) + "\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:4 lists skill 'ghost', which is not on disk",
            "drift: skill 'tdd' is on disk (.claude/skills/tdd/) but no"
            " skill table in an instruction file lists it",
        ])

    def test_a_skill_of_another_harness_is_on_disk(self):
        # Named, it resolves; not named, it may be one that an installer put there.
        for harness in (".agents", ".codex", ".opencode", ".pi", ".omp"):
            self.skill(harness[1:], f"{harness}/skills")
        self.skill("spare", ".agents/skills")
        self.file("AGENTS.md", "| Skill | Use |\n|---|---|\n| `agents` | a |\n| `codex` | b |\n| `ghost` | c |\n\n"
                  "Run `/opencode`, `/pi`, `/omp` or `/gone`.\n")
        self.assertEqual(self.drift(), [
            "drift: AGENTS.md:7 references /gone, which resolves to no skill or command in this repo",
            "drift: AGENTS.md:5 lists skill 'ghost', which is not on disk"])

    def test_agent_table_uses_the_frontmatter_name(self):
        self.agent("reviewer.md", "code-reviewer")
        self.agent("planner.md", "planner")
        self.file("AGENTS.md", "\n".join([
            "| Agent | Role |", "|---|---|",
            "| `reviewer` | reviews |", "| planner | plans |",
        ]) + "\n")
        self.assertEqual(self.drift(), [
            "drift: AGENTS.md:3 lists agent 'reviewer', which is not on"
            " disk",
            "drift: agent 'code-reviewer' is on disk"
            " (.claude/agents/reviewer.md) but no agent table in an"
            " instruction file lists it",
        ])

    def test_an_unreadable_agent_file_is_a_problem_not_a_crash(self):
        bad = self.root / ".claude" / "agents" / "x.md"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_bytes(b"---\nname: x\n---\n\xff\n")
        (self.root / ".claude" / "agents" / "y.md").mkdir()
        self.file("CLAUDE.md", "# Notes\n")
        problems = self.drift()
        read = [p for p in problems if "cannot read" in p]
        self.assertEqual(len(read), 1, problems)
        self.assertTrue(read[0].startswith(
            "drift: cannot read .claude/agents/x.md: "), problems)

    def test_an_unreadable_plugin_manifest_is_a_problem(self):
        """Its read problem was dropped, so slash-command checks fell back
        to the directory name with drift reporting 0 problems."""
        manifest = self.root / ".claude-plugin" / "plugin.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_bytes(b"\xff\xfe{")
        self.file("CLAUDE.md", "# Notes\n")
        read = [p for p in self.drift() if "plugin.json" in p]
        self.assertEqual(len(read), 1, read)
        self.assertTrue(read[0].startswith("drift: plugin.json "), read)

    def test_an_unreadable_instruction_file_is_a_problem(self):
        (self.root / "CLAUDE.md").write_bytes(b"# Notes\n\xff\n")
        read = [p for p in self.drift() if "CLAUDE.md" in p]
        self.assertEqual(len(read), 1, read)
        self.assertTrue(read[0].startswith("drift: cannot read CLAUDE.md: "),
                        read)

    def test_no_table_means_no_undocumented_entry_finding(self):
        self.skill("deploy")
        self.file("CLAUDE.md", "# Notes\n")
        self.assertEqual(self.drift(), [])


class TestSlashCommands(Tree):
    def test_unresolved_and_resolved_commands(self):
        self.skill("deploy")
        self.file(".claude/commands/ship.md", "x\n")
        self.file("CLAUDE.md", "Use `/deploy`, `/ship now`, `/help`,"
                  " `/tdd` and `/src/app.py`.\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:1 references /tdd, which resolves to no"
            " skill or command in this repo"])

    def test_filesystem_paths_and_bundled_skills_are_not_commands(self):
        self.file("CLAUDE.md", "Scratch goes in `/tmp`. Run `/loop 5m /foo`,"
                  " `/schedule`, `/simplify`, `/theme`.\n")
        self.assertEqual(self.drift(), [])

    def test_newer_built_ins_and_aliases_resolve(self):
        self.file("CLAUDE.md", "Use `/effort high`, `/fast`, `/plan`,"
                  " `/btw`, `/sandbox`, `/settings`,"
                  " `/slides` and `/branch`.\n")
        self.assertEqual(self.drift(), [])

    def test_a_route_is_not_a_command(self):
        self.file("CLAUDE.md", "The `/health` endpoint is public.\n"
                  "API routes: `/users`, `/orders`.\nRun `/gone` first.\n"
                  "Serve it at the URL `/app2`.\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:3 references /gone, which resolves to no"
            " skill or command in this repo"])

    def test_a_command_beside_the_word_route_is_still_checked(self):
        self.file("CLAUDE.md", "| `/create-endpoint` | Scaffold an endpoint |"
                  "\n`/ship-pr` opens a PR and prints its URL.\n"
                  "`/sort` routes each issue.\nCall `/users` and `/orders`"
                  " endpoints, GET `/ping`, or the `/live` route.\n"
                  "After the endpoint. `/late` runs.\n"
                  "Then post `/note`; Delete `/old`; see the API endpoint"
                  " `/v1`.\n")
        self.assertEqual(
            [p.split("references ")[1].split(",")[0] for p in self.drift()],
            ["/create-endpoint", "/ship-pr", "/sort", "/late",
             "/note", "/old"])

    def test_plugin_qualified_commands(self):
        write(self.root / ".claude-plugin" / "plugin.json",
              json.dumps({"name": "kit"}))
        self.skill("next", base="skills")
        self.skill("lint", base="plugins/tools/skills")
        write(self.root / ".claude" / "settings.json", json.dumps(
            {"enabledPlugins": {"remote@market": True,
                                "off@market": False}}))
        self.file("CLAUDE.md", "\n".join([
            "`/kit:next` `/kit:gone` `/tools:lint` `/remote:any`",
            "`/off:x` `/nope:y`",
        ]) + "\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:1 references /kit:gone, but plugin 'kit'"
            " has no skill or command 'gone'",
            "drift: CLAUDE.md:2 references /off:x, but plugin 'off' is"
            " neither in this repo nor enabled in .claude/settings.json",
            "drift: CLAUDE.md:2 references /nope:y, but plugin 'nope' is"
            " neither in this repo nor enabled in .claude/settings.json",
        ])

    def test_unreadable_settings_is_a_problem(self):
        write(self.root / ".claude" / "settings.json", "{oops")
        self.file("CLAUDE.md", "# Notes\n")
        problems = self.drift()
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith(
            "drift: .claude/settings.json is not valid JSON: "))


class TestSurfaces(Tree):
    def test_populated_undocumented_directory(self):
        self.agent("a.md", "a")
        self.agent("b.md", "b")
        write(self.root / ".claude" / "hooks" / "one.sh", "x\n")
        self.file("CLAUDE.md", "# Notes\n")
        self.assertEqual(self.drift(), [
            "drift: .claude/agents/ holds 2 entries but no instruction"
            " file mentions it or any of them"])

    def test_a_directory_named_or_an_entry_named_counts_as_documented(self):
        self.agent("a.md", "a")
        self.agent("b.md", "b")
        write(self.root / "plugins" / "x" / "p.json", "{}")
        write(self.root / "plugins" / "y" / "p.json", "{}")
        self.file("CLAUDE.md", "Agents live in .claude/agents.\n")
        self.file("AGENTS.md", "The `y` plugin is ours.\n")
        self.assertEqual(self.drift(), [])


class TestMain(Tree):
    def test_drift_reports_through_the_problem_contract(self):
        self.file("CLAUDE.md", "`gone/x.md`\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = kb.main(["drift", str(self.root)])
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue().splitlines(), [
            "drift: CLAUDE.md:1 names path 'gone/x.md', which does not"
            " exist",
            "drift: 1 problem(s)"])

    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = kb.main(["drift", *argv])
        return code, out.getvalue().splitlines()

    def test_help_prints_usage_and_exits_zero(self):
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                self.assertEqual(self.run_main([flag]), (
                    0, ["usage: python3 tools/kb.py drift [root]"]))

    def test_an_unknown_flag_is_usage_not_a_root(self):
        self.assertEqual(self.run_main(["--bogus"]), (
            2, ["usage: python3 tools/kb.py drift [root]"]))

    def test_a_root_that_is_not_a_directory_is_named(self):
        for root in (self.root / "missing", self.root / "src" / "app.py"):
            with self.subTest(root=root):
                self.assertEqual(self.run_main([str(root)]), (1, [
                    f"drift: {root} is not a directory",
                    "drift: 1 problem(s)"]))

    def test_agents_rules_files_are_checked_for_drift(self):
        rule = self.root / ".agents" / "rules" / "gotchas.md"
        rule.parent.mkdir(parents=True)
        rule.write_text("See `gone/missing.py`.\n", encoding="utf-8")
        problems = kb_drift.drift(self.root)
        self.assertTrue(any(".agents/rules/gotchas.md:1" in p
                            and "gone/missing.py" in p for p in problems),
                        problems)


class TestTasks(Tree):
    """The make targets and package scripts a file tells an agent to run."""

    def setUp(self):
        super().setUp()
        self.file("package.json", json.dumps({"scripts": {"test": "x", "lint:fix": "x"}}))
        self.file("web/package.json", json.dumps({"scripts": {"dev": "x"}}))
        self.file("Makefile", "check: a\n\techo\nrelease-%:\n\techo\n")
        self.file("infra/Makefile", "plan:\n\techo\n")
        self.file("node_modules/x/package.json", json.dumps({"scripts": {"vendored": "x"}}))

    def test_a_task_that_nothing_defines_is_named(self):
        self.file("CLAUDE.md", "Run `npm run gone` or `make gone all`.\n\n```bash\n$ pnpm run vendored && make check\n```\n"
                  "\n```\nyarn run a:b -- --fix\nmake a list\n```\n")
        self.assertEqual(self.drift(), [
            "drift: CLAUDE.md:1 runs npm script 'gone', which no package.json defines",
            "drift: CLAUDE.md:1 runs make target 'gone', which no Makefile defines",
            "drift: CLAUDE.md:1 runs make target 'all', which no Makefile defines",
            "drift: CLAUDE.md:4 runs pnpm script 'vendored', which no package.json defines",
            "drift: CLAUDE.md:8 runs yarn script 'a:b', which no package.json defines"])

    def test_a_task_defined_anywhere_in_the_repo_passes(self):
        self.file("CLAUDE.md", "`npm run test`, `npm run lint:fix -- --x`, `npm run dev`, `make check`, `make plan`,"
                  " `make release-1`, `make -kj8 plan V=1`, `npm run -s dev`, `make app.py`\n")
        self.assertEqual(self.drift(), [])

    def test_what_cannot_be_told_is_not_judged(self):
        self.file("CLAUDE.md", "`npm run <script>`, `npm run $X`, `npm run --if-present gone`, `npm run -w web gone`, `npm run`,"
                  " `make`, `make <target>`, `npm install`, `npm test`, `yarn run ng`, `make-believe`, run make gone.\n"
                  "\n```python\nmake gone\n```\n\n```sh\n# make gone\n```\n")
        self.assertEqual(self.drift(), [])

    def test_a_task_that_may_run_somewhere_else_is_not_judged(self):
        spans = ("cd ../api && make gone", "cd web && npm run gone", "make -C ../infra gone", "make -C $KDIR gone", "cd <dir>` then `make gone",
                 "make -f Makefile.dev gone", "make --directory x gone", "pushd x; make gone", "cd build && cmake .. && make gone",
                 "cmake -B build` and `make gone", "./configure && make gone", "npm run gone -w=web", "npm run --prefix x gone")
        fences = ("cd /tmp/b\nmake gone", "git clone x /tmp/b\ncd <b>\nmake gone\nnpm run gone", "(cd ../api && make gone)")
        steps = ["1. `cd ../api`\n2. `make gone`\n", "1. `cd ../api`\n\n2. `make gone`\n",
                 "1. In api:\n\n   ```sh\n   cd ../api\n   ```\n\n2. Then:\n\n   ```sh\n   make gone\n   ```\n",
                 "First `cd ../api`, then:\n\n```sh\nmake gone\n```\n", "`{ cd ../api; make gone; }`\n",
                 "## API\n\n`cd ../api`\n\n### Migrate\n\n`make gone`\n\n#### More\n\n`make gone`\n", "`Configure && make gone`\n",
                 "`for d in *; do (cd $d && make gone); done`\n", "`sudo cmake .`, `make gone`\n", "`phpize && make gone`\n"]
        for text in steps + [f"`{span}`\n" for span in spans] + [f"```sh\n{fence}\n```\n" for fence in fences]:
            with self.subTest(text):
                self.file("CLAUDE.md", text)
                self.assertEqual(self.drift(), [])
        self.file("CLAUDE.md", "```sh\nmake gone\ncd x\nmake gone\n# no heading\n```\n\n`make gone`\n\n## Next\n\n`make gone`\n")
        self.assertEqual([p.split()[1] for p in self.drift()], ["CLAUDE.md:2", "CLAUDE.md:12"])

    def test_a_change_of_folder_ends_with_its_section(self):
        for text, lines in (("### A\n\n`make gone`\n\n`cd x`\n\n# B\n\n`make gone`\n\n#### C\n\n`make gone`\n", [3, 9, 13]),
                            ("## A\n\n`cd x`\n\n### B\n\n`make gone`\n\n## C\n\n`make gone`\n", [11]),
                            ("# Title\n\n`git clone x && cd x`\n\n## Commands\n\n`make gone`\n", [7])):
            with self.subTest(text):
                self.file("CLAUDE.md", text)
                self.assertEqual([p.split()[1] for p in self.drift()], [f"CLAUDE.md:{n}" for n in lines])

    def test_a_word_that_may_be_no_task_is_not_judged(self):
        for span in ("make --jobs 4 check", "make -j 4 check", "make TARGET", "npm run SCRIPT", "npm run env", "npm run start", "make a/b",
                     "make main.o", "npm run build:", "npm run gone, npm run old", 'pnpm run "/^gone:/"', "npm run --loglevel silent gone",
                     "make hello", "npm run gone/x", "make test-PKG", "make N", "npm run --workspace a gone", "npm run gone --workspace a", "make V=1"):
            with self.subTest(span):
                self.file("hello.c", "")
                self.file("CLAUDE.md", f"`{span}`\n")
                self.assertEqual(self.drift(), [])

    def test_makefile_syntax_is_read(self):
        self.file("Makefile", "ifeq ($(A),b)\n  spaced:\n\techo\nendif\nfmt vet \\\ntidy:\n\techo\na\\:b:\n\techo\nc d&:\n\techo\n")
        self.file("CLAUDE.md", "`make spaced fmt vet tidy a:b c d`\n\n`make gone`\n")
        self.assertEqual(len(self.drift()), 1)
        self.file("Makefile", ".DEFAULT:\n\techo $@\n")
        self.assertEqual(self.drift(), [])

    def test_a_target_that_a_function_names_may_be_any(self):
        self.file("CLAUDE.md", "`make build-api`\n")
        for line in ("$(addprefix build-,$(S)):", "$(addprefix build-,$(S)): build-%:", "$(patsubst %,build-%,$(S)):",
                     "$(S:%=build-%): build-%:", "${S:%=build-%}: build-%:", "build-$(firstword $(sort $(S))):", "$(shell (echo a)): b", "$(sort (a) $(S)): b",
                     "$(foreach s,$(S),$(eval build-$(s): ;))", "$(foreach s,$(S),$(call one,$(s)))",
                     "X := $(foreach s,$(S),$(eval build-$(s): ;))", "$(strip $(foreach s,$(S),${eval build-$(s): ;}))", ".PHONY: build-api"):
            with self.subTest(line):
                self.file("Makefile", line + "\n\techo\n")
                self.assertEqual(self.drift(), [])
        for line in ("X := $(call f,$(S))", "X = $(S:%=build-%)", "x: $(S:%=build-%)", "build-apix:", "\t$(call f,x)", "\t$(eval X := 1)", "build-$(S)-x:",
                     "build-${S}-x:", "build-$(sort $(S))-x:"):
            with self.subTest(line):
                self.file("Makefile", line + "\n")
                self.assertEqual(len(self.drift()), 1)

    def test_a_makefile_that_cannot_be_told_ends_the_check(self):
        self.file("CLAUDE.md", "`make gone`\n")
        self.file("lib/common.mk", "a:\n")
        self.file("Makefile", "include $(KIT)/common.mk\n")
        self.assertEqual(self.drift(), [])
        (self.root / "Makefile").write_bytes(b"caf\xe9:\n")
        self.assertEqual(self.drift(), [])
        self.file("Makefile", "\ufeffgone:\n")
        self.assertEqual(self.drift(), [])

    def test_the_plain_forms_are_judged(self):
        self.file(".claude/worktrees/w/package.json", json.dumps({"scripts": {"gone": "x"}}))
        for span in ("npm run-script gone", "npm run -s gone", "pnpm run gone -- --prefix x", "make -k -j8 gone", "A=1 make gone", "make check-all"):
            with self.subTest(span):
                self.file("CLAUDE.md", f"`{span}`\n")
                self.assertEqual(len(self.drift()), 1)

    def test_a_definition_in_a_build_or_hidden_folder_counts(self):
        self.file("build/Makefile", "image:\n\techo\n")
        self.file(".storybook/package.json", json.dumps({"scripts": {"book": "x"}}))
        self.file("Makefile.dev", "up:\n\techo\n")
        self.file("CLAUDE.md", "In build/, `make image`; `npm run book`; `make up`.\n")
        self.assertEqual(self.drift(), [])

    def test_a_makefile_that_a_tool_writes_is_not_judged(self):
        for name in ("CMakeLists.txt", "lib/Makefile.am", "configure.ac"):
            with self.subTest(name):
                self.file("CLAUDE.md", "`make gone`\n")
                self.file(name, "")
                self.assertEqual(self.drift(), [])
                (self.root / name).unlink()
        self.assertEqual(len(self.drift()), 1)

    def test_a_folder_that_cannot_be_listed_ends_the_check(self):
        self.file("CLAUDE.md", "`make gone`, `npm run gone`\n")
        real = os.scandir

        def scandir(path):
            if Path(path).name == "infra":
                raise PermissionError(13, "no")
            return real(path)
        with mock.patch("os.scandir", scandir):
            self.assertEqual(self.drift(), [])

    def test_a_file_can_excuse_a_task(self):
        self.file("CLAUDE.md", "Never `npm run gone` or `make old`.\n<!-- drift-ignore: gone old -->\n")
        self.assertEqual(self.drift(), [])

    def test_a_definition_that_cannot_be_read_ends_the_check(self):
        self.file("CLAUDE.md", "`npm run gone`, `make gone`\n")
        self.file("web/package.json", "{")
        self.file("infra/Makefile", "include $(TOP)/rules.mk\n")
        self.assertEqual(self.drift(), [])

    def test_a_repo_with_no_such_file_is_not_judged(self):
        for name in ("package.json", "web/package.json", "Makefile", "infra/Makefile"):
            (self.root / name).unlink()
        self.file("CLAUDE.md", "In the app you make: `npm run dev`, `make gone`\n")
        self.assertEqual(self.drift(), [])

    def test_an_included_file_of_rules_counts(self):
        self.file("Makefile", "include mk/*.mk\n")
        self.file("mk/a.mk", "deep:\n\techo\n")
        self.file("CLAUDE.md", "`make deep gone`\n")
        self.assertEqual(self.drift(), ["drift: CLAUDE.md:1 runs make target 'gone', which no Makefile defines"])

    def test_a_package_with_no_scripts_is_read(self):
        self.file("lib/package.json", '{"name": "lib"}')
        self.file("CLAUDE.md", "`npm run gone`\n")
        self.assertEqual(len(self.drift()), 1)


if __name__ == "__main__":
    unittest.main()
