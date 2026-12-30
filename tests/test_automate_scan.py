"""Unit tests for tools/automate_scan.py."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import automate_scan  # noqa: E402
import cli_contract  # noqa: E402
import git_repo  # noqa: E402
import locked  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestAutomateScan(cli_contract.ReportContract,
                       cli_contract.CliContract,
                       unittest.TestCase):
    summary_line = "automate-scan: 0 problem(s)"
    usage_fragment = "automate-scan: usage:"
    bad_argv = ("--bogus",)

    def clean_cli(self):
        self._clean_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._clean_tmp.cleanup)
        return cli_contract.capture(automate_scan.main, [self._clean_tmp.name])

    def run_cli(self, argv):
        return cli_contract.capture(automate_scan.main, argv)

    def test_detects_inert_agent_missing_hook_binary_and_bad_make_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".claude/agents/broken.md", "# No frontmatter\n")
            write(root / ".claude/agents/good.md", "---\nname: helper\n---\n")
            write(root / ".claude/rules/a.md", 'Use subagent_type: "ghost"\n')
            write(root / ".claude/settings.json", json.dumps({
                "hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "no_such_bin_xyz arg"}]}]}
            }))
            write(root / "Makefile", "check:\n\techo ok\n")
            write(root / "README.md", "Run `make deploy` to release.\n")
            code, out = cli_contract.capture(automate_scan.main, [str(root), "--json"])
            self.assertEqual(code, 1, out)
            joined = "\n".join(json.loads(out)["problems"])
            self.assertIn("lacks frontmatter 'name:'", joined)
            self.assertIn("unknown subagent_type 'ghost'", joined)
            self.assertIn("no_such_bin_xyz", joined)
            self.assertIn("make deploy", joined)

    def _problems(self, files):
        with tempfile.TemporaryDirectory() as tmp:
            for rel, text in files.items():
                write(Path(tmp) / rel, text)
                if rel.endswith("here.sh"):
                    (Path(tmp) / rel).chmod(0o755)
            return automate_scan.scan(tmp, which=lambda name: None)[1]

    def test_readme_make_calls_are_read_from_code_only(self):
        makefile = "lint test: deps\n\ttrue\ndeps:\n\ttrue\nV := 1\n"
        readme = ("We make sure it works and make it fast.\n\n"
                  "Run `make lint`, `make -j 4 test V=2`, `make -C sub all` or `make <target>`.\n\n"
                  "```sh\n# make nothing\ncd x && make deps  # make sure\n$ make gone\n```\n")
        self.assertEqual(self._problems({"Makefile": "\ufeffcheck:\n\techo\n", "README.md": "`make check`\n"}), [])
        self.assertEqual(self._problems({"Makefile": makefile, "README.md": readme}), [
            "automate-scan: README.md names 'make gone' which is not a target in Makefile"])
        for extra in ("include more.mk\n", "%.o: %.c\n\ttrue\n"):
            with self.subTest(extra=extra):
                self.assertEqual(self._problems(
                    {"Makefile": makefile + extra, "README.md": readme}), [])

    def test_hook_paths_resolve_the_project_dir_and_shell_syntax(self):
        commands = ['"$CLAUDE_PROJECT_DIR"/.claude/hooks/gone.sh',
                    "${CLAUDE_PROJECT_DIR}/.claude/hooks/here.sh",
                    "$CLAUDE_PROJECT_DIR/gone2.sh --x",
                    "$OTHER/x.sh", "~nobody/x.sh", "~/no-such-hook-file.sh",
                    "[[ -f x ]] && true", "source ./x.sh"]
        settings = json.dumps({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": c} for c in commands]}]}})
        prefix = "automate-scan: .claude/settings.json hook command targets missing path "
        self.assertEqual(self._problems({".claude/settings.json": settings,
                                         ".claude/hooks/here.sh": "true\n"}), [
            prefix + "'$CLAUDE_PROJECT_DIR/.claude/hooks/gone.sh'",
            prefix + "'$CLAUDE_PROJECT_DIR/gone2.sh'",
            prefix + "'~/no-such-hook-file.sh'"])

    def _hook_problems(self, hooks, files=()):
        settings = json.dumps({"hooks": {"Stop": [{"hooks": [
            {"type": "command", **h} for h in hooks]}]}})
        with tempfile.TemporaryDirectory() as tmp:
            for rel, text in {".claude/settings.json": settings, **dict(files)}.items():
                write(Path(tmp) / rel, text)
            problems = automate_scan.scan(tmp, which=lambda name: name)[1]
        return [p.removeprefix("automate-scan: .claude/settings.json hook command ")
                for p in problems]

    def test_the_script_an_interpreter_runs_must_exist(self):
        for command, named in (
                ('python3 "$CLAUDE_PROJECT_DIR"/hooks/gone.py', "$CLAUDE_PROJECT_DIR/hooks/gone.py"),
                ("bash hooks/gone.sh", "hooks/gone.sh"),
                ("sh -x hooks/gone.sh", "hooks/gone.sh"),
                ("uv run hooks/gone.py", "hooks/gone.py"),
                ("X=1 /usr/bin/env python3 -u hooks/gone.py", "hooks/gone.py"),
                ("node ${CLAUDE_PROJECT_DIR:-.}/gone.mjs --x", "${CLAUDE_PROJECT_DIR:-.}/gone.mjs")):
            with self.subTest(command=command):
                self.assertEqual(self._hook_problems([{"command": command}]),
                                 [f"targets missing path '{named}'"])
        self.assertEqual(self._hook_problems([
            {"command": "node", "args": ["${CLAUDE_PROJECT_DIR}/my hooks/gone.js"]}]),
            ["targets missing path '${CLAUDE_PROJECT_DIR}/my hooks/gone.js'"])

    def test_an_interpreter_with_no_missing_script_is_fine(self):
        commands = ("python3 hooks/there.py gone.py", "python3 -m pytest gone.py",
                    "python3 -c 'x' gone.py", "bash -lc 'a' gone.sh", "node -e 1 gone.js",
                    "python3 $OTHER/gone.py", "uv run pytest", "uv run --with x gone.py",
                    "bun run build", "bash", "npx tool gone.js",
                    "deno run -A https://deno.land/x/gone.ts", "deno run jsr:@a/b/gone.ts",
                    "uv run --directory=sub gone.py", "bun --cwd=sub gone.ts",
                    "python3 .claude\\hooks\\gone.py", "python3 %CLAUDE_PROJECT_DIR%/gone.py",
                    "node '{env:HOME}/gone.js'", "bash \"`git rev-parse --show-toplevel`/gone.sh\"",
                    "python3 " + "x" * 300 + ".py", "python3 hooks/")
        self.assertEqual(self._hook_problems(
            [{"command": c} for c in commands], {"hooks/there.py": ""}), [])

    def test_a_hook_script_run_by_path_must_be_executable(self):
        files = {"hooks/a.sh": "true\n"}
        self.assertEqual(
            self._hook_problems([{"command": '"$CLAUDE_PROJECT_DIR"/hooks/a.sh'}], files),
            ["'$CLAUDE_PROJECT_DIR/hooks/a.sh' is not executable"
             " (chmod +x it, or name its interpreter)"])
        self.assertEqual(
            self._hook_problems([{"command": "bash hooks/a.sh"}], files), [])

    def test_a_powershell_script_needs_no_execute_bit(self):
        self.assertEqual(self._hook_problems(
            [{"command": "./a.ps1", "shell": "powershell"}], {"a.ps1": ""}), [])

    def test_a_path_that_cannot_be_read_is_not_called_missing(self):
        for silent, lock in locked.both("/root"):
            with self.subTest(silent=silent), lock:
                problems = []
                automate_scan._check_command(Path("/r"), "x", "bash /root/a.sh", str, problems)
                automate_scan._check_command(Path("/r"), "x", "/root/a.sh", str, problems)
                self.assertEqual(problems, [])

    def test_antigravity_commands_run_beside_hooks_json(self):
        hooks = json.dumps({"lint": {"Stop": [{"type": "command", "command": c} for c in (
            "node ./scripts/lint.js", "./scripts/here.sh", "node scripts/gone.js")]}})
        self.assertEqual([p for p in self._problems({
            ".agents/hooks.json": hooks, ".agents/scripts/lint.js": "",
            ".agents/scripts/here.sh": ""}) if "binary" not in p], [
            "automate-scan: .agents/hooks.json hook command targets missing path 'scripts/gone.js'"])

    def test_an_unreadable_agent_file_does_not_stop_the_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            for rel in ("a.md", "s/notes.md"):
                write(Path(tmp) / ".claude/agents" / rel, "")
                (Path(tmp) / ".claude/agents" / rel).write_bytes(b"---\nname: caf\xe9\n---\n")
            problems = automate_scan.scan(tmp)[1]
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(".claude/agents/a.md", problems[0])

    def test_a_missing_program_is_reported_whatever_the_cwd(self):
        for cwd in ("$HOME/x", "${workspaceFolder}", "sub"):
            with self.subTest(cwd=cwd):
                self.assertEqual(self._problems({".mcp.json": json.dumps(
                    {"mcpServers": {"a": {"command": "absent", "cwd": cwd},
                                    "b": {"command": "$TOOL", "cwd": cwd}}})}), [
                    "automate-scan: .mcp.json MCP 'a' command binary 'absent' not found on PATH"])

    def test_mcp_json_has_no_off_switch(self):
        server = {"command": "absent", "disabled": True}
        self.assertEqual(self._problems({
            ".mcp.json": json.dumps({"mcpServers": {"a": server}}),
            ".agents/mcp_config.json": json.dumps({"mcpServers": {"a": server}})}), [
            "automate-scan: .mcp.json MCP 'a' command binary 'absent' not found on PATH"])

    def test_a_server_the_settings_reject_is_left_alone(self):
        servers = {"a": {"command": "absent"}, "b": {"command": "absent"}}
        for rejected in (["a"], "ab", None, [["a"]]):
            with self.subTest(rejected=rejected):
                left = "b" if rejected == ["a"] else "ab"
                self.assertEqual(self._problems({
                    ".mcp.json": json.dumps({"mcpServers": servers}),
                    ".claude/settings.json": json.dumps({"disabledMcpjsonServers": rejected})}), [
                    f"automate-scan: .mcp.json MCP '{name}' command binary 'absent' not found on PATH"
                    for name in left])

    def test_an_mcp_servers_script_must_exist_where_it_runs(self):
        servers = {"a": {"command": "node", "args": ["gone.js"]},
                   "b": {"command": "node", "args": ["here.js"], "cwd": "sub"},
                   "c": {"command": "node", "args": ["gone.js"], "cwd": "sub"},
                   "d": {"command": "node", "args": ["gone.js"], "cwd": "$HOME/x"},
                   "e": {"command": "/no/such/bin", "cwd": "$HOME/x"}}
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "sub/here.js", "")
            write(Path(tmp) / ".mcp.json", json.dumps({"mcpServers": servers}))
            self.assertEqual(automate_scan.scan(tmp, which=lambda name: name)[1], [
                f"automate-scan: .mcp.json MCP '{name}' command targets missing path '{path}'"
                for name, path in (("a", "gone.js"), ("c", "gone.js"), ("e", "/no/such/bin"))])

    def test_mcp_servers_in_claude_settings_are_never_read(self):
        self.assertEqual(self._problems({".claude/settings.json": json.dumps(
            {"mcpServers": {"a": {"command": "absent"}}})}), [
            "automate-scan: .claude/settings.json has 'mcpServers', which"
            " Claude Code does not read there (move it to .mcp.json)"])

    def test_servers_claude_never_reads_are_not_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / ".claude/settings.json",
                  json.dumps({"mcpServers": {"context7": {"command": "true"}}}))
            model, _problems = automate_scan.scan(tmp, which=lambda name: name)
        self.assertEqual(model["surfaces"]["mcp_configs"], [])
        self.assertEqual(model["clis"]["claude"]["surfaces"]["mcp"], [])
        self.assertNotIn("context7", json.dumps(model))

    def test_an_antigravity_event_needs_a_hook_name_above_it(self):
        handler = [{"type": "command", "command": "true"}]
        self.assertEqual(self._problems({".agents/hooks.json": json.dumps(
            {"Stop": handler, "SessionStart": handler[0],
             "PreToolUse": {"matcher": "x", "hooks": handler},
             "PostToolUse": {"command": "true"},
             "mine": {"enabled": True, "Stop": handler}})}), [
            f"automate-scan: .agents/hooks.json has handlers directly under '{key}'"
            " (Antigravity reads a hook name there, with its events inside)"
            for key in ("Stop", "SessionStart", "PreToolUse", "PostToolUse")])

    def test_every_snippet_in_the_guide_passes_the_scan(self):
        guide = Path("skills/automate/references/cli-surfaces.md").read_text(encoding="utf-8")
        blocks = re.findall(r"^```(jsonc?|toml)\n(.*?)^```", guide, re.S | re.M)
        targets = [".claude/settings.json", ".mcp.json", ".codex/config.toml",
                   ".codex/hooks.json", ".agents/hooks.json",
                   ".agents/mcp_config.json", "opencode.jsonc", "package.json"]
        self.assertEqual(len(blocks), len(targets))
        files = {rel: body for rel, (_kind, body) in zip(targets, blocks)}
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "skills/a/SKILL.md", "---\nname: a\ndescription: d\n---\n")
            for rel, body in files.items():
                write(Path(tmp) / rel, body)
            self.assertEqual(automate_scan.scan(tmp, which=lambda name: name)[1], [])

    def test_opencode_servers_and_comments(self):
        for mcp in ({"a": {"command": ["absent"]}},
                    {"timeout": 5, "servers": {"a": {"command": ["absent"]}}}):
            with self.subTest(mcp=mcp):
                self.assertEqual(self._problems({
                    "opencode.json": "// local\n" + json.dumps({"mcp": mcp})}), [
                    "automate-scan: opencode.json MCP 'a' command binary 'absent' not found on PATH"])

    def test_opencode_mixes_old_and_new_servers(self):
        mcp = {"timeout": 5, "context7": {"command": ["gone"]},
               "off": {"command": ["gone"], "enabled": False},
               "servers": {"b": {"command": ["absent"]},
                           "c": {"command": ["absent"], "disabled": True}}}
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "opencode.json", json.dumps({"mcp": mcp}))
            model, problems = automate_scan.scan(tmp, which=lambda _name: None)
            self.assertEqual(problems, [
                f"automate-scan: opencode.json MCP '{name}' command binary '{binary}' not found on PATH"
                for name, binary in (("context7", "gone"), ("b", "absent"))])
            self.assertIn("context7", json.dumps(model["companion_tools"]))
            for odd in (None, [], "x", {"servers": None}, {"servers": []},
                        {"servers": {"command": ["true"]}}):
                write(Path(tmp) / "opencode.json", json.dumps({"mcp": odd}))
                automate_scan.scan(tmp, which=lambda name: name)

    def test_agents_a_reference_can_name(self):
        names = ("deep", "my-plugin:review:security", "claude-code-guide",
                 "statusline-setup", "web-fetch", "claude", "typo")
        self.assertEqual(self._problems({
            ".claude/agents/rev.md": "---\nname: rev\n---\n",
            ".claude/agents/team/deep.md": "---\nname: deep\n---\n",
            ".claude/agents/team/notes.md": "# Notes\n",
            ".claude/commands/x.md": "".join(f'subagent_type: "{n}"\n' for n in names)}),
            ["automate-scan: .claude/commands/x.md references unknown subagent_type 'typo'"])

    def test_clean_empty_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = cli_contract.capture(automate_scan.main, [tmp])
            self.assertEqual(code, 0, out)
            self.assertIn("automate-scan: 0 problem(s)", out)

    def test_detects_all_six_clis_configured_and_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".claude/settings.json", "{}\n")
            write(root / ".codex/config.toml", 'model = "gpt-5"\n')
            write(root / ".agents/hooks.json", "{}\n")
            write(root / ".antigravity-plugin/plugin.json", '{"name": "demo"}\n')
            write(root / "opencode.json", "{}\n")
            write(root / "skills/demo/SKILL.md", "---\nname: demo\ndescription: d\n---\n")
            write(root / "package.json", json.dumps({"pi": {"skills": ["./skills"]}}))
            write(root / ".claude-plugin/marketplace.json", '{"plugins": []}\n')

            installed = {"codex", "agy", "omp"}
            model, problems = automate_scan.scan(root, which=lambda name: f"/bin/{name}" if name in installed else None)
            self.assertEqual(problems, [])
            clis = model["clis"]
            self.assertEqual(set(clis.keys()), {"claude", "codex", "agy", "opencode", "omp", "grok"})
            for name in ("claude", "codex", "agy", "opencode", "omp", "grok"):
                self.assertTrue(clis[name]["configured"], f"{name} should be configured")
                self.assertEqual(clis[name]["installed"], name in installed, f"{name} installed mismatch")

    def test_omp_package_json_without_pi_skills_is_not_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "package.json", json.dumps({"name": "plain-node-app"}))
            model, problems = automate_scan.scan(root, which=lambda _name: None)
            self.assertEqual(problems, [])
            self.assertFalse(model["clis"]["omp"]["configured"])
            self.assertFalse(model["clis"]["grok"]["configured"])

    def test_cli_flag_filters_clis_and_problems(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".claude/agents/broken.md", "# No frontmatter\n")
            write(root / ".codex/config.toml", 'model = "gpt-5"\n')
            write(root / ".agents/hooks.json", "{}\n")

            code, out = cli_contract.capture(automate_scan.main, [str(root), "--cli", "codex", "--json"])
            self.assertEqual(code, 0, out)
            payload = json.loads(out)
            self.assertEqual(payload["cli"], "codex")
            self.assertEqual(list(payload["clis"].keys()), ["codex"])
            self.assertEqual(payload["problems"], [])

            code2, out2 = cli_contract.capture(automate_scan.main, [str(root), "--cli=agy", "--json"])
            self.assertEqual(code2, 0, out2)
            payload2 = json.loads(out2)
            self.assertEqual(payload2["cli"], "agy")
            self.assertEqual(list(payload2["clis"].keys()), ["agy"])

    def test_cli_flag_validation_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in (["--cli"], ["--cli", "unknown"], [tmp, "--cli", "claude", "--cli", "codex"],
                        [tmp, "--unknown-flag"]):
                with self.subTest(bad=bad):
                    code, out = cli_contract.capture(automate_scan.main, bad)
                    self.assertEqual(code, 2, out)
                    self.assertIn("automate-scan: usage:", out)

    def test_expanded_surface_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "CLAUDE.md", "# c\n")
            write(root / "AGENTS.md", "# a\n")
            write(root / "GEMINI.md", "# g\n")
            write(root / "CONTEXT.md", "# ctx\n")
            write(root / "GLOSSARY.md", "# gl\n")
            write(root / ".claude/agents/a.md", "---\nname: a\n---\n")
            write(root / ".codex/agents/reviewer.toml", 'name = "reviewer"\n')
            write(root / ".opencode/agents/op.md", "# op\n")
            write(root / ".claude/settings.json", json.dumps({"hooks": {}}))
            write(root / ".agents/hooks.json", "{}\n")
            write(root / ".codex/hooks.json", "{}\n")
            write(root / ".codex/config.toml", 'model = "gpt-5"\n')
            write(root / ".opencode/plugins/lint.ts", "// plugin\n")
            write(root / ".mcp.json", json.dumps({"mcpServers": {}}))
            write(root / ".agents/mcp_config.json", json.dumps({"mcpServers": {}}))
            write(root / "opencode.json", json.dumps({"mcp": {}}))
            write(root / "opencode.jsonc", '// comment\n{"mcp": {}}\n')
            write(root / "skills/alpha/SKILL.md", "---\nname: alpha\ndescription: d\n---\n")
            write(root / ".opencode/skills/beta/SKILL.md", "---\nname: beta\ndescription: d\n---\n")
            write(root / ".pi/skills/gamma/SKILL.md", "---\nname: gamma\ndescription: d\n---\n")
            write(root / ".omp/skills/delta/SKILL.md", "---\nname: delta\ndescription: d\n---\n")
            write(root / ".claude-plugin/plugin.json", '{"name": "p"}\n')
            write(root / ".antigravity-plugin/plugin.json", '{"name": "p"}\n')
            write(root / ".codex-plugin/plugin.json", '{"name": "p"}\n')
            write(root / ".agents/plugins/marketplace.json", '{"plugins": []}\n')
            write(root / "package.json", json.dumps({"pi": {"skills": ["./skills"]}}))

            model, problems = automate_scan.scan(root, which=lambda name: f"/bin/{name}")
            self.assertEqual(problems, [])
            s = model["surfaces"]
            self.assertIn(".claude/agents/a.md", s["agents"])
            self.assertIn(".codex/agents/reviewer.toml", s["agents"])
            self.assertIn(".opencode/agents/op.md", s["agents"])
            for hook in (".claude/settings.json", ".agents/hooks.json", ".codex/hooks.json",
                         ".codex/config.toml", ".opencode/plugins/lint.ts"):
                self.assertIn(hook, s["hook_configs"])
            for mcp in (".mcp.json", ".agents/mcp_config.json", ".codex/config.toml",
                        "opencode.json", "opencode.jsonc"):
                self.assertIn(mcp, s["mcp_configs"])
            for skill in ("skills/alpha/SKILL.md", ".opencode/skills/beta/SKILL.md",
                          ".pi/skills/gamma/SKILL.md", ".omp/skills/delta/SKILL.md"):
                self.assertIn(skill, s["skills"])
            for plugin in (".claude-plugin/plugin.json", ".antigravity-plugin/plugin.json",
                           ".codex-plugin/plugin.json", ".agents/plugins/marketplace.json",
                           ".opencode/plugins/lint.ts", "package.json"):
                self.assertIn(plugin, s["plugins"])

    def test_antigravity_hooks_top_level_key_traps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".agents/hooks.json", json.dumps({
                "version": 1,
                "$schema": "https://example.com/hooks.json",
                "hooks": {},
                "PreToolUse": [{"type": "command", "command": "python3 -V"}],
            }))
            _model, problems = automate_scan.scan(root, which=lambda name: f"/bin/{name}")
            joined = "\n".join(problems)
            self.assertIn(".agents/hooks.json", joined)
            self.assertIn("version", joined)
            self.assertIn("$schema", joined)
            self.assertIn("hooks", joined)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".agents/hooks.json", json.dumps({
                "mine": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python3 -V"}]}],
                         "Stop": [{"type": "command", "command": "echo done"}]},
            }))
            _model, problems = automate_scan.scan(root, which=lambda name: f"/bin/{name}")
            self.assertEqual(problems, [])

    def test_antigravity_plugin_forbids_experimental(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".antigravity-plugin/plugin.json", json.dumps({
                "name": "demo",
                "experimental": {"foo": True},
            }))
            _model, problems = automate_scan.scan(root, which=lambda _name: None)
            self.assertTrue(any(".antigravity-plugin/plugin.json" in p and "experimental" in p for p in problems),
                            problems)

    def test_malformed_json_configs_reported(self):
        for rel in (".claude/settings.json", ".mcp.json", ".agents/hooks.json",
                    ".codex/hooks.json", "opencode.json", ".claude-plugin/plugin.json",
                    ".antigravity-plugin/plugin.json", ".codex-plugin/plugin.json"):
            with self.subTest(rel=rel), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                write(root / rel, "{not valid json\n")
                _model, problems = automate_scan.scan(root, which=lambda _name: None)
                self.assertTrue(any(rel in p for p in problems), f"expected error for {rel}, got {problems}")

    def test_opencode_jsonc_parses_comments_urls_and_trailing_commas(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "opencode.jsonc", """
            {
              // top comment
              "mcp": {
                "remote": {
                  "type": "remote",
                  "url": "https://example.com/mcp", // keep URL intact
                },
                "local": {
                  "type": "local",
                  "command": ["python3", "-m", "server"], /* block */
                },
              },
            }
            """)
            _model, problems = automate_scan.scan(root, which=lambda name: "/usr/bin/python3" if name == "python3" else None)
            self.assertEqual(problems, [])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "opencode.jsonc", '// broken\n{"mcp": [\n')
            _model, problems = automate_scan.scan(root, which=lambda _name: None)
            self.assertTrue(any("opencode.jsonc" in p for p in problems), problems)

    def test_codex_toml_malformed_and_mcp_binary_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".codex/config.toml", "[broken toml\n")
            write(root / ".codex/agents/bad.toml", "name = \n")
            _model, problems = automate_scan.scan(root, which=lambda _name: None)
            self.assertTrue(any(".codex/config.toml" in p for p in problems), problems)
            self.assertTrue(any(".codex/agents/bad.toml" in p for p in problems), problems)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".codex/config.toml", """
[mcp_servers.bad]
command = "no_such_mcp_bin_xyz"
args = ["--stdio"]

[mcp_servers.good]
command = "python3"

[mcp_servers.remote]
url = "https://example.com/mcp"

[mcp_servers.envvar]
command = "$MCP_BIN"
""")
            _model, problems = automate_scan.scan(
                root, which=lambda name: "/usr/bin/python3" if name == "python3" else None
            )
            self.assertEqual(len(problems), 1, problems)
            self.assertIn(".codex/config.toml", problems[0])
            self.assertIn("no_such_mcp_bin_xyz", problems[0])

    def test_mcp_command_binaries_across_claude_agy_and_opencode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".mcp.json", json.dumps({
                "mcpServers": {
                    "bad": {"command": "no_such_dot_mcp"},
                    "remote": {"url": "https://example.com/sse"},
                    "env": {"command": "$ENV_MCP"},
                }
            }))
            write(root / ".agents/mcp_config.json", json.dumps({
                "mcpServers": {"bad3": {"command": "no_such_agy_mcp"}}
            }))
            write(root / "opencode.json", json.dumps({
                "mcp": {
                    "bad_list": {"command": ["no_such_oc_list", "--flag"]},
                    "bad_str": {"command": "no_such_oc_str --flag"},
                    "remote": {"type": "remote", "url": "https://example.com/mcp"},
                }
            }))
            _model, problems = automate_scan.scan(root, which=lambda _name: None)
            joined = "\n".join(problems)
            for bin_name in ("no_such_dot_mcp", "no_such_agy_mcp",
                             "no_such_oc_list", "no_such_oc_str"):
                self.assertIn(bin_name, joined)
            self.assertNotIn("example.com", joined)
            self.assertNotIn("$ENV_MCP", joined)

    def test_hook_binaries_in_codex_and_agy_hooks_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".codex/hooks.json", json.dumps({
                "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "no_such_codex_hook"}]}]}
            }))
            write(root / ".agents/hooks.json", json.dumps({
                "PreToolUse": [{"type": "command", "command": "no_such_agy_hook"}]
            }))
            _model, problems = automate_scan.scan(root, which=lambda _name: None)
            joined = "\n".join(problems)
            self.assertIn("no_such_codex_hook", joined)
            self.assertIn("no_such_agy_hook", joined)

    def test_omp_pi_skills_missing_directory_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "skills/real/SKILL.md", "---\nname: real\ndescription: d\n---\n")
            write(root / "package.json", json.dumps({
                "pi": {"skills": ["./skills", "./missing-skills"]}
            }))
            _model, problems = automate_scan.scan(root, which=lambda _name: None)
            self.assertEqual(len(problems), 1, problems)
            self.assertIn("package.json", problems[0])
            self.assertIn("./missing-skills", problems[0])

    def test_companion_tools_detection_across_clis_and_mcp_configs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".mcp.json", json.dumps({
                "mcpServers": {"context7": {"url": "https://example.com/sse"}}
            }))
            write(root / ".codex/config.toml", '[mcp_servers.playwright]\ncommand = "python3"\n')
            write(root / ".agents/mcp_config.json", json.dumps({
                "mcpServers": {"serena-local": {"command": "python3"}}
            }))
            write(root / "opencode.jsonc", '// comment\n{"mcp": {"chrome-devtools": {"type": "local", "command": ["python3"],},}}\n')
            model, problems = automate_scan.scan(
                root,
                which=lambda name: f"/usr/bin/{name}" if name in ("ripwire", "wt", "deepsec", "python3") else None,
            )
            self.assertEqual(problems, [])
            self.assertEqual(
                model["companion_tools"],
                {
                    "installed_cli": ["deepsec", "ripwire", "worktrunk"],
                    "configured_mcp": ["chrome-devtools-mcp", "context7", "playwright", "serena"],
                    "installed_skills": [],
                    "checked_cli_count": len(automate_scan.COMPANION_CLI_BINS),
                    "checked_mcp_count": len(automate_scan.COMPANION_MCP_KEYS),
                    "checked_skill_count": len(automate_scan.COMPANION_SKILL_SLUGS),
                },
            )

    def test_companion_tools_wave3_wave4_and_skills_coverage(self):
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".mcp.json", json.dumps({
                "mcpServers": {
                    "codegraph-local": {"command": "python3"},
                    "agentmemory": {"url": "http://localhost:3111"},
                }
            }))
            write(root / ".codex/config.toml", '[mcp_servers.hindsight]\ncommand = "python3"\n')
            write(root / ".claude/skills/ponytail/SKILL.md", "---\nname: ponytail\ndescription: d\n---\n")
            write(root / ".agents/skills/archify/SKILL.md", "---\nname: archify\ndescription: d\n---\n")
            write(root / ".codex/skills/ratchet-unrelated/SKILL.md", "---\nname: other\ndescription: d\n---\n")
            write(root / ".opencode/skills/ui-ux-pro-max/SKILL.md", "---\nname: ui-ux-pro-max\ndescription: d\n---\n")
            bins = {"skylos", "hallmark", "gepa", "fastmcp", "ratchet", "gitingest", "agent-browser", "roundtable", "herdr-app", "hindsight", "python3"}
            model, problems = automate_scan.scan(
                root,
                which=lambda name: f"/usr/bin/{name}" if name in bins else None,
            )
            self.assertEqual(problems, [])
            ct = model["companion_tools"]
            self.assertEqual(
                ct["installed_cli"],
                ["agent-browser", "fastmcp", "gepa", "gitingest", "hallmark", "herdr-app", "hindsight", "ratchet", "roundtable", "skylos"],
            )
            self.assertEqual(ct["configured_mcp"], ["agentmemory", "codegraph", "hindsight"])
            self.assertEqual(ct["installed_skills"], ["archify", "ponytail", "ui-ux-pro-max"])
            self.assertEqual(ct["checked_cli_count"], len(automate_scan.COMPANION_CLI_BINS))
            self.assertEqual(ct["checked_mcp_count"], len(automate_scan.COMPANION_MCP_KEYS))
            self.assertEqual(ct["checked_skill_count"], len(automate_scan.COMPANION_SKILL_SLUGS))
            buf = io.StringIO()
            with redirect_stdout(buf):
                automate_scan.main([str(root)])
            self.assertIn("skills=[archify, ponytail, ui-ux-pro-max]", buf.getvalue())

    def test_companion_tools_wave5_detection_and_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".mcp.json", json.dumps({
                "mcpServers": {
                    "xerj-search": {"command": "python3"},
                    "agent_desktop": {"command": "python3"},
                }
            }))
            write(root / ".claude/skills/emilkowalski-skills/SKILL.md", "---\nname: emilkowalski-skills\ndescription: d\n---\n")
            write(root / ".agents/skills/docling/SKILL.md", "---\nname: docling\ndescription: d\n---\n")
            bins = {"orca", "codexbar", "docling", "crit", "ocr", "strix", "coi", "agent-desktop", "herdr", "t3", "xerj", "python3"}
            model, problems = automate_scan.scan(
                root,
                which=lambda name: f"/usr/bin/{name}" if name in bins else None,
            )
            self.assertEqual(problems, [])
            ct = model["companion_tools"]
            self.assertEqual(
                ct["installed_cli"],
                ["agent-desktop", "code-on-incus", "codexbar", "crit", "docling", "herdr", "open-code-review", "orca", "strix", "t3code", "xerj"],
            )
            self.assertEqual(ct["configured_mcp"], ["agent-desktop", "xerj"])
            self.assertEqual(ct["installed_skills"], ["docling", "emilkowalski-skills"])
            self.assertEqual(ct["checked_cli_count"], len(automate_scan.COMPANION_CLI_BINS))
            self.assertEqual(ct["checked_mcp_count"], len(automate_scan.COMPANION_MCP_KEYS))
            self.assertEqual(ct["checked_skill_count"], len(automate_scan.COMPANION_SKILL_SLUGS))

    def test_companion_tools_tolerates_malformed_configs_and_prints_line(self):
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".mcp.json", "{broken")
            write(root / ".codex/config.toml", "[broken")
            write(root / "opencode.jsonc", "{/* unclosed")
            model, _problems = automate_scan.scan(root, which=lambda _name: None)
            self.assertEqual(
                model["companion_tools"],
                {
                    "installed_cli": [],
                    "configured_mcp": [],
                    "installed_skills": [],
                    "checked_cli_count": len(automate_scan.COMPANION_CLI_BINS),
                    "checked_mcp_count": len(automate_scan.COMPANION_MCP_KEYS),
                    "checked_skill_count": len(automate_scan.COMPANION_SKILL_SLUGS),
                },
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                automate_scan.main([str(root)])
            self.assertIn("automate-scan: companion_tools installed=[", buf.getvalue())
            self.assertIn("] mcp=[]", buf.getvalue())
            self.assertNotIn("skills=[", buf.getvalue())


class TestTopChurn(unittest.TestCase):
    """The most changed files are where the audit skill looks first."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        git_repo.init(self.root, "-b", "main")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

    def commit(self, *names):
        for name in names:
            path = os.path.join(os.fsencode(self.root), os.fsencode(name))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a") as out:
                out.write("x\n")
        self.git("add", ".")
        self.git("commit", "-qm", "c")

    def churn(self, folder="."):
        return {c["path"]: c["commits"] for c in automate_scan.scan(self.root / folder)[0]["recon"]["top_churn"]}

    def test_a_file_that_is_gone_is_not_listed(self):
        self.commit("old.py", "kept.py")
        self.commit("old.py")
        self.git("rm", "-q", "old.py")
        self.git("commit", "-qm", "gone")
        self.assertEqual(self.churn(), {"kept.py": 1})

    def test_a_file_outside_a_sparse_checkout_is_listed(self):
        self.commit("a/x.py", "b/y.py")
        self.git("sparse-checkout", "set", "a")
        self.assertEqual(self.churn(), {"a/x.py": 1, "b/y.py": 1})

    def test_names_are_as_they_are_on_disk(self):
        self.commit("caf\u00e9.py", "two words.py", b"caf\xe9.py")
        self.assertEqual(self.churn(), {"caf\u00e9.py": 1, "two words.py": 1, "caf\ufffd.py": 1})
        self.assertEqual(cli_contract.capture(automate_scan.main, [str(self.root)])[0], 0)

    def test_a_folder_of_a_repo_lists_its_own_files(self):
        self.commit("api/a.py", "web/b.py")
        for _ in range(3):
            self.commit("web/b.py")
        with mock.patch.object(automate_scan, "CHURN_COMMITS", 2):
            self.assertEqual(self.churn("api"), {"a.py": 1})

    def test_the_edge_of_a_shallow_clone_changed_nothing(self):
        for name in ("a.py", "b.py", "a.py"):
            self.commit(name)
        whole = self.root
        for depth, churn in ((1, {}), (2, {"a.py": 1}), (3, {"a.py": 1, "b.py": 1}), (4, {"a.py": 2, "b.py": 1})):
            with self.subTest(depth=depth), tempfile.TemporaryDirectory() as tmp:
                self.root = git_repo.clone(whole.as_uri(), Path(tmp) / "c", "--depth", str(depth))
                self.assertEqual(self.churn(), churn)
                self.assertEqual("top churn: the clone is shallow, so older commits are not counted (git fetch --unshallow)"
                                 in cli_contract.capture(automate_scan.main, [str(self.root)])[1], depth < 4)

    def test_a_shallow_list_that_names_a_missing_commit(self):
        for name in ("a.py", "b.py", "a.py"):
            self.commit(name)
        with tempfile.TemporaryDirectory() as tmp:
            self.root = git_repo.clone(self.root.as_uri(), Path(tmp) / "c", "--depth", "2")
            with open(self.root / ".git" / "shallow", "a") as out:
                out.write("12345678" * 5 + "\n")
            self.assertEqual(self.churn(), {"a.py": 1})

    def test_a_merge_does_not_use_up_a_commit(self):
        self.commit("a.py")
        self.git("checkout", "-qb", "side")
        self.commit("b.py")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "m", "side")
        with mock.patch.object(automate_scan, "CHURN_COMMITS", 2):
            self.assertEqual(self.churn(), {"a.py": 1, "b.py": 1})


class TestALockedFolder(unittest.TestCase):
    """A folder the scan reads that cannot be opened is one problem."""

    FOLDERS = (".claude", ".claude/rules", ".claude/agents", ".claude/agents/deep/er", ".claude/skills", ".claude/skills/a",
               ".agents", ".agents/rules", ".agents/plugins", ".agents/skills", ".codex", ".codex/agents", ".codex/skills",
               ".opencode", ".opencode/agents", ".opencode/plugins", ".opencode/skills", ".pi", ".pi/skills", ".omp", ".omp/skills",
               ".github", ".github/workflows", ".claude-plugin", ".antigravity-plugin", ".codex-plugin", "skills", "skills/a")

    def scan(self, root):
        return automate_scan.scan(root, which=lambda _: None)[1]

    def denied(self, root, rel):
        return f"automate-scan: cannot open {rel}: [Errno 13] Permission denied: '{root if rel == '.' else root / rel}'"

    def test_each_folder_it_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for rel in self.FOLDERS:
                (root / rel).mkdir(parents=True, exist_ok=True)
            write(root / ".claude/agents/one.md", "---\nname: one\ndescription: x\n---\n")
            self.assertEqual(self.scan(root), [])
            for rel in (".", *self.FOLDERS):
                for silent, lock in locked.both(root / rel):
                    with self.subTest(rel, silent=silent), lock:
                        self.assertEqual(self.scan(root), [self.denied(root, rel)])

    def test_a_link_into_a_locked_folder(self):
        for rel in ("docs", ".claude", ".agents", ".claude/agents", ".claude/skills", "skills/a", ".claude/skills/graphify"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve() / "repo"
                (root.parent / "private/x").mkdir(parents=True)
                (root / rel).parent.mkdir(parents=True)
                (root / rel).symlink_to(root.parent / "private/x")
                if not rel.startswith(".claude"):  # its name is looked for in .claude and .agents
                    write(root / ".claude/agents/one.md", "---\nname: one\ndescription: x\n---\n")
                self.assertEqual(self.scan(root), [])
                for silent, lock in locked.both(root.parent / "private"):
                    with self.subTest(rel, silent=silent), lock:
                        self.assertEqual(self.scan(root), [self.denied(root, rel)])

    def test_a_file_that_links_into_a_locked_folder(self):
        for rel in (*automate_scan._FILES, "package.json", "README.md", "docs/backlog.md", "docs/a/retro.md", ".claude/settings.json",
                    ".claude/rules/r.md", ".claude/agents/one.md", ".codex/agents/one.toml", ".pi/one.ts", "skills/a/SKILL.md"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve() / "repo"
                private = root.parent / "private/x"
                write(private, "")
                (root / rel).parent.mkdir(parents=True)
                (root / rel).symlink_to(private)
                write((root / rel).parent / "other.txt", "x")
                (root / rel).with_name("other").symlink_to(root / "gone")
                for silent, lock in locked.both(private.parent):
                    with self.subTest(rel, silent=silent), lock:
                        self.assertEqual(self.scan(root), [self.denied(root, rel)])

    def test_a_linked_file_it_does_not_read_is_not_its_business(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "repo"
            write(root.parent / "private/x", "")
            for rel in ("notes.md", "docs/a.md", ".claude/notes.json", ".claude/rules/r.txt", ".codex/other", ".github/workflows/x.md"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).symlink_to(root.parent / "private/x")
            for _, lock in locked.both(root.parent / "private"):
                with lock:
                    self.assertEqual(self.scan(root), [])

    def test_a_linked_team_of_agents_is_read_and_a_link_in_docs_is_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "repo"
            write(root.parent / "private/two.md", "---\nname: two\ndescription: x\n---\n")
            write(root / ".claude/agents/one.md", "---\nname: one\ndescription: x\n---\n")
            write(root / ".claude/skills/a/SKILL.md", '---\nname: a\ndescription: x\n---\nsubagent_type: "two"\n')
            write(root / "docs/a.md", "x")
            for link in (root / ".claude/agents/team", root / "docs/team"):
                link.symlink_to(root.parent / "private")
            self.assertEqual(self.scan(root), [])
            for silent, lock in locked.both(root.parent / "private"):
                with self.subTest(silent=silent), lock:
                    self.assertEqual(self.scan(root), [self.denied(root, ".claude/agents/team")])

    def test_links_to_nowhere_and_files_are_no_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "skills/README.md", "x")
            write(root / ".claude", "x")
            (root / "skills/gone").symlink_to(root / "nowhere")
            self.assertEqual(self.scan(root), [])
            (root / "docs").symlink_to("docs")
            self.assertRegex("\n".join(self.scan(root)), r"^automate-scan: cannot open docs: \[Errno \d+\] Too many levels[^\n]*$")

    def test_a_very_deep_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            here = os.open(tmp, os.O_RDONLY)
            try:
                for name in ["docs"] + ["d"] * 1200:
                    os.mkdir(name, dir_fd=here)
                    below = os.open(name, os.O_RDONLY, dir_fd=here)
                    os.close(here)
                    here = below
            finally:
                os.close(here)
            try:
                self.assertEqual(automate_scan._closed(Path(tmp), ["docs/**/retro.md"]), [])
            finally:  # level by level: rmtree() recurses before Python 3.13
                top, spare = Path(tmp, "docs"), Path(tmp, "spare")
                while (top / "d").is_dir():
                    (top / "d").rename(spare)
                    top.rmdir()
                    spare.rename(top)

    def test_a_file_named_as_a_companion_skill_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / ".claude/skills/graphify", "x")
            found = lambda: automate_scan.scan(tmp, which=lambda _: None)[0]["companion_tools"]["installed_skills"]
            self.assertEqual(found(), [])
            (Path(tmp) / ".agents/skills/graphify").mkdir(parents=True)
            self.assertEqual(found(), ["graphify"])

    def test_what_is_known_to_be_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "file", "x")
            (root / "loop").symlink_to("loop")
            for name, missing in (("file", False), ("gone", True), ("file/x", True), ("loop", True), ("a\0b", True)):
                with self.subTest(name):
                    self.assertIs(automate_scan._is_missing(root / name), missing)

    def test_a_listing_is_asked_for_only_where_names_are_looked_for(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for rel in ("docs/a", *self.FOLDERS):
                (root / rel).mkdir(parents=True, exist_ok=True)
            for rel in (".agents", ".codex", ".opencode", ".github", ".claude-plugin", "skills/a"):
                with self.subTest(rel), locked.listing(root / rel):
                    self.assertEqual(self.scan(root), [])
            for rel in ("docs", "docs/a", ".claude", ".claude/skills", ".pi", ".omp", "skills", ".github/workflows"):
                with self.subTest(rel), locked.listing(root / rel):
                    self.assertEqual(self.scan(root), [self.denied(root, rel)])

    def test_two_are_named_in_order_and_others_are_not_its_business(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for rel in ("docs/b", "docs/a", ".claude/worktrees/x", "src"):
                (root / rel).mkdir(parents=True)
            with locked.folder(root / "docs/b"), locked.folder(root / "docs/a"), locked.folder(root / ".claude/worktrees"), locked.folder(root / "src"):
                self.assertEqual(self.scan(root), [self.denied(root, "docs/a"), self.denied(root, "docs/b")])

    def test_an_agent_that_may_be_in_it_is_not_called_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / ".claude/agents/one.md", "---\nname: one\ndescription: x\n---\n")
            write(root / ".claude/agents/team/two.md", "---\nname: two\ndescription: x\n---\n")
            write(root / ".claude/skills/a/SKILL.md", '---\nname: a\ndescription: x\n---\nsubagent_type: "two"\n')
            self.assertEqual(self.scan(root), [])
            for silent, lock in locked.both(root / ".claude/agents/team"):
                with self.subTest(silent=silent), lock:
                    self.assertEqual(self.scan(root), [self.denied(root, ".claude/agents/team")])

    def test_a_pi_skills_folder_that_may_be_there_is_not_called_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "package.json", '{"pi": {"skills": ["lib/skills", "gone"]}}')
            (root / "lib/skills").mkdir(parents=True)
            for silent, lock in locked.both(root / "lib"):
                with self.subTest(silent=silent), lock:
                    self.assertEqual(self.scan(root), ["automate-scan: package.json pi.skills entry 'gone' does not exist"])


class TestALockedDocsFolder(unittest.TestCase):
    def test_retros_and_seeds_that_cannot_be_counted_are_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write(root / "docs/features/a/retro.md", "x")
            write(root / "docs/fixes/b/retro.md", "x")
            for rel, retros in (("docs", []), ("docs/features", ["docs/fixes/b/retro.md"]), ("docs/features/a", ["docs/fixes/b/retro.md"])):
                for silent, lock in locked.both(root / rel):
                    with self.subTest(rel, silent=silent), lock:
                        model, problems = automate_scan.scan(root, which=lambda _: None)
                        self.assertEqual(problems, [f"automate-scan: cannot open {rel}: [Errno 13] Permission denied: '{root / rel}'"])
                        self.assertEqual(model["surfaces"]["retros"], retros)

if __name__ == "__main__":
    unittest.main()
