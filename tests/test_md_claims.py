"""md_claims.py (issue #685): the deterministic half of the audit skill's
markdown-claims mode. It extracts the claims a human-facing doc makes
that a lookup can settle — links, inline paths, fenced shell commands —
and checks each one against the tree without ever running a documented
command.

Pinned against tempfile fixture trees, through the public interface:
check() returns the exact problem strings, extract() the claim records,
main() the summary line and exit code.
"""
import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import md_claims  # noqa: E402

FENCE = "```"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def shell(*lines, lang="sh"):
    return "\n".join([FENCE + lang, *lines, FENCE, ""])


class Tree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def readme(self, text):
        write(self.root / "README.md", text)

    def check(self, paths=None):
        return md_claims.check(self.root, paths)


class LinkClaims(Tree):
    def test_a_missing_relative_link_is_a_problem(self):
        self.readme("See [setup](docs/setup.md).\n")
        self.assertEqual(self.check(), [
            "md-claims: README.md:1: link target 'docs/setup.md' does not"
            " exist"])

    def test_a_link_from_the_root_of_the_docs_passes(self):
        write(self.root / "docs" / "use" / "a.md", "[b](/use/b.md#x) [c](/c.md) [d](/docs/use/b.md)\n[e](/b.md)[f](/use/c.md)\n")
        write(self.root / "docs" / "use" / "b.md", "[c](/c.md)")
        write(self.root / "c.md", "[b](/use/b.md)")
        self.assertEqual(self.check(), ["md-claims: c.md:1: link target '/use/b.md' does not exist",
                                        "md-claims: docs/use/a.md:2: link target '/use/c.md' does not exist"])

    def test_a_link_from_a_doc_named_in_full_stays_in_the_root(self):
        write(self.root / "docs" / "a.md", f"[a]({self.root}/docs/a.md) [b](/docs/a.md)\n")
        named = str(self.root / "docs" / "a.md")
        self.assertEqual(self.check([named]), [f"md-claims: {named}:1: link target '{self.root}/docs/a.md' does not exist"])
        write(self.root / "in" / "b.md", "[a](/docs/a.md) [b](/in/b.md)\n")
        self.assertEqual(md_claims.check(self.root / "in", ["../docs/a.md", "b.md"]), [
            f"md-claims: ../docs/a.md:1: link target '{self.root}/docs/a.md' does not exist",
            "md-claims: ../docs/a.md:1: link target '/docs/a.md' does not exist",
            "md-claims: b.md:1: link target '/docs/a.md' does not exist",
            "md-claims: b.md:1: link target '/in/b.md' does not exist"])

    def test_a_missing_link_is_named_beside_a_folder_that_cannot_be_entered(self):
        self.readme("[a](nope.md) [b](label) [c](docs/)\n")
        write(self.root / "a.md", "(label)=\n")
        write(self.root / "locked" / "y.md", "(nope.md)=\n")
        real = Path.is_file

        def is_file(path, **kwargs):  # as before Python 3.14
            if path.name == "y.md":
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, **kwargs)
        with mock.patch.object(Path, "is_file", is_file):
            self.assertEqual(self.check(), [f"md-claims: README.md:1: link target {name!r} does not exist" for name in ("nope.md", "docs/")])

    def test_a_relative_link_is_read_from_its_own_folder_only(self):
        write(self.root / "docs" / "use" / "a.md", "[b](b.md)\n")
        write(self.root / "docs" / "b.md", "")
        self.assertEqual(self.check(), ["md-claims: docs/use/a.md:1: link target 'b.md' does not exist"])

    def test_a_link_to_a_sphinx_label_passes(self):
        write(self.root / "docs" / "a.md", "(labels/exit-code)=\n## Exit code\n\n  (Two words)=\n\nSee (none)= here.\n")
        write(self.root / "docs" / "b.rst", ".. _from-rst:\n\nText\n\n.. _`Quoted One`:\n\n.. _site: https://x.io\n")
        self.readme("[a](labels/exit-code) [b](<two words>) [c](from-rst) [d](<quoted one>)\n[e](labels/exit) [f](none) [g](site)\n")
        self.assertEqual(self.check(), [f"md-claims: README.md:2: link target {name!r} does not exist"
                                        for name in ("labels/exit", "none", "site")])

    def test_present_links_urls_and_anchors_pass(self):
        write(self.root / "docs" / "setup.md", "# Setup\n")
        self.readme("[a](docs/setup.md#install) [b](https://x.io/y)"
                    " [c](#top) [d](/docs/setup.md) [e](mailto:a@b.c)\n")
        self.assertEqual(self.check(), [])

    def test_a_link_resolves_against_the_linking_doc(self):
        write(self.root / "docs" / "a.md", "[b](b.md) [up](../README.md)\n")
        write(self.root / "docs" / "b.md", "\n")
        self.readme("\n")
        self.assertEqual(self.check(), [])

    def test_links_in_fences_and_inline_code_are_examples(self):
        self.readme("`[x](gone.md)`\n" + shell("echo '[y](gone.md)'",
                                               lang="md"))
        self.assertEqual(self.check(), [])


class PathClaims(Tree):
    def test_a_reference_link_is_a_claim(self):
        write(self.root / "docs" / "a.md", "x\n")
        self.readme("See [a][1], [b][2].\n\n[1]: docs/a.md 'A'\n"
                    "[2]: <docs/gone.md>\n[3]: https://x.example/gone\n"
                    "[^4]: docs/note.md is a footnote.\n"
                    "[P1]: Cannot find docs/x.md here.\n[P2]: Cannot\n")
        self.assertEqual(self.check(), [
            "md-claims: README.md:4: link target 'docs/gone.md' does not"
            " exist"])

    def test_a_label_before_prose_is_not_a_link(self):
        self.readme("[Note]: etc.\n[Example]: e.g.\n[a]: www.example.com\n"
                    "[b]: www.example.com/x\n[c]: gone.md\n[d]: and/or\n"
                    "[e]: example.com/x\n[h]: *.py\n[i]: www.a.example/x.html\n[f]: //cdn.x/y\n[g]: data:image/"
                    + "a/" * 60000 + " =100x20\n")
        self.assertEqual(self.check(), [
            "md-claims: README.md:5: link target 'gone.md' does not exist"])

    def test_a_reference_link_is_read_as_an_inline_one_is(self):
        targets = ("docs/my%20gone.md", "docs/gone(1).md",
                   "docs/gone.md?raw=1", "<./no file>", "<docs/no file.md>")
        self.readme("".join(f"[a]: {target}\n" for target in targets))
        self.assertEqual([p.split(":")[2] for p in self.check()],
                         ["1", "2", "3", "4", "5"])

    def test_path_to_is_a_placeholder(self):
        self.readme("Edit `path/to/file.py`.\n"
                    + shell("python3 path/to/file.py"))
        self.assertEqual(self.check(), [])

    def test_a_missing_inline_path_is_a_problem(self):
        self.readme("The config lives in `config/app.toml`.\n")
        self.assertEqual(self.check(), [
            "md-claims: README.md:1: path 'config/app.toml' does not exist"])

    def test_a_present_path_passes_with_its_line_suffix(self):
        write(self.root / "src" / "app.py", "\n")
        self.readme("See `src/app.py:12` and `src/app.py` and `src/`.\n")
        self.assertEqual(self.check(), [])

    def test_a_bare_filename_passes_when_it_exists_anywhere(self):
        write(self.root / "pkg" / "deep" / "tool.py", "\n")
        self.readme("Run `tool.py` from its package.\n")
        self.assertEqual(self.check(), [])

    def test_a_bare_filename_found_nowhere_is_a_problem(self):
        self.readme("Edit `settings.yml`.\n")
        self.assertEqual(self.check(), [
            "md-claims: README.md:1: path 'settings.yml' does not exist"])

    def test_a_slashed_path_passes_as_a_suffix_of_a_real_path(self):
        write(self.root / "templates" / "tools" / "gate.py", "\n")
        self.readme("A stamped repo gets `tools/gate.py`.\n")
        self.assertEqual(self.check(), [])

    def test_a_parent_relative_path_passes_as_a_suffix(self):
        write(self.root / "docs" / "protocol.md", "\n")
        self.readme("Skills read `../../docs/protocol.md`.\n")
        self.assertEqual(self.check(), [])

    def test_non_paths_are_not_claims(self):
        self.readme("`owner/repo` `--flag` `<slug>/x.md` `docs/*.md`"
                    " `$HOME/x.md` `~/x.md` `/etc/hosts.txt`"
                    " `a b/c.md` `idea-to-prod@skills` `https://x.io/a.md`"
                    " `docs/{a,b}.md` `x.y`"
                    " `.py` `routine/` `.agents/`\n")
        self.assertEqual(self.check(), [])


class CommandClaims(Tree):
    def test_a_missing_script_is_a_problem(self):
        self.readme(shell("python3 tools/run.py --fast"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: command runs 'tools/run.py', which"
            " does not exist"])

    def test_a_flag_the_script_never_mentions_is_a_problem(self):
        write(self.root / "run.py",
              "parser.add_argument('--fast')\nparser.add_argument('--n')\n")
        self.readme(shell("python3 -I run.py --fast --n=3 --slow"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: flag '--slow' does not appear in"
            " run.py"])

    def test_a_flag_prefix_is_not_a_mention(self):
        write(self.root / "run.py", "'--fast-mode'\n")
        self.readme(shell("python3 run.py --fast"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: flag '--fast' does not appear in"
            " run.py"])

    def test_a_flag_the_script_cannot_be_judged_on_passes(self):
        for source, flags in (
                ("execute_from_command_line(sys.argv)\n", "--noinput"),
                ("add_argument('--fast')\n", "--help"),
                ("add_argument('--fast', action=BooleanOptionalAction)\n",
                 "--no-fast"),
                ("@option('--fast')\n@version_option()\n", "--version"),
                ("add_argument('--fast')\n_, rest = p.parse_known_args()\n",
                 "--slow"),
                ("docker run --rm img \"$@\"\n", "--slow"),
                ("add_argument('--fast')\n", "-- --slow")):
            with self.subTest(source=source, flags=flags):
                write(self.root / "run.py", source)
                self.readme(shell(f"python3 run.py {flags}"))
                self.assertEqual(self.check(), [])

    def test_a_shell_script_that_reads_its_own_arguments_is_judged(self):
        write(self.root / "run.sh",
              'for arg in "$@"; do case $arg in --go) ;; esac; done\n')
        self.readme(shell("bash run.sh --go --slow"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: flag '--slow' does not appear in"
            " run.sh"])

    def test_cd_carries_to_the_later_lines_of_its_block(self):
        write(self.root / "web" / "package.json", '{"scripts": {"dev": ""}}')
        write(self.root / "web" / "src" / "a.py", "\n")
        write(self.root / "b.py", "\n")
        self.readme(shell("git clone https://x.example/y.git", "cd y",
                          "cd web", "npm run dev", "python3 b.py",
                          "cd src", "python3 a.py", "cd ../..",
                          "python3 b.py", "python3 a.py")
                    + shell("python3 a.py") + shell(
                        'cd "$DIR"', "python3 a.py")
                    + shell("cd ..", "python3 a.py"))
        self.assertEqual(self.check(), [
            f"md-claims: README.md:{line}: command runs 'a.py', which does"
            " not exist" for line in (11, 14)])

    def test_every_way_a_script_hands_its_arguments_on(self):
        for call in ('docker run --rm x \\\n  "$@"', '"${BIN}" "$@"',
                     'if ! pytest "$@"; then', 'npm run x -- $*',
                     '[ $# -gt 0 ] && exec pytest "$@"', 'exec "$BIN" "$@"',
                     'args=("$@")', 'FOO=1 time pytest "${@:2}"',
                     'echo "+ $*"; exec "$@"', 'exec "$@"', '"$@"', 'time "$@"', 'env A=1 "$@"',
                     'ARGS=( "$@" )', 'ARGS="$@"', 'ARGS=$@',
                     'run() {\n  docker run x "$@"\n}\nrun "$@"',
                     'main() { run "$@"; }\nrun() { "$@"; }\nmain "$@"'):
            with self.subTest(call=call):
                write(self.root / "run.sh",
                      "case $1 in --foo) ;; esac\n" + call + "\n")
                self.readme(shell("bash run.sh --slow"))
                self.assertEqual(self.check(), [])

    def test_a_long_word_before_the_arguments_is_read_quickly(self):
        write(self.root / "run.sh", "--foo\n" + ("x" * 900 + '; echo "$@"\n') * 200)
        self.readme(shell("bash run.sh --slow"))
        started = time.monotonic()
        self.assertEqual(len(self.check()), 1)
        self.assertLess(time.monotonic() - started, 5)

    def test_a_message_helper_does_not_pass_arguments_on(self):
        for helper in ('die() { echo "$*" >&2; exit 1; }',
                       'log() { printf "%s" "$@"; }',
                       'main() {\n  x\n}\nmain "$@"',
                       'main() { # note\n  x\n}\nmain "$@"',
                       'echo "args; $@"', 'echo "a | b $*"',
                       'run() { "$@"; }\nrun ls',
                       'log() {\n  local msg="$*"\n  logger "$*"\n'
                       '  printf "%s | %s" x "$*"\n}\nlog hi',
                       'f() { f "$@"; }\nf "$@"', 'logger "$*"'):
            with self.subTest(helper=helper):
                write(self.root / "run.sh", helper + "\n# --go\n")
                self.readme(shell("bash run.sh --slow"))
                self.assertEqual(self.check(), [
                    "md-claims: README.md:2: flag '--slow' does not appear"
                    " in run.sh"])

    def test_a_path_shaped_program_must_exist(self):
        write(self.root / "scripts" / "ok.sh", "case --go\n")
        self.readme(shell("./scripts/ok.sh --go && scripts/gone.sh"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: command runs 'scripts/gone.sh', which"
            " does not exist"])

    def test_cd_moves_the_base_for_the_rest_of_the_line(self):
        write(self.root / "pkg" / "run.py", "\n")
        self.readme(shell("cd pkg && python3 run.py"))
        self.assertEqual(self.check(), [])

    def test_a_script_may_resolve_against_the_doc_directory(self):
        write(self.root / "pkg" / "run.py", "\n")
        write(self.root / "pkg" / "README.md", shell("python3 run.py"))
        self.assertEqual(self.check(["pkg"]), [])

    def test_make_targets_are_checked_against_the_makefile(self):
        write(self.root / "Makefile", ".PHONY: check\ncheck lint: deps\n"
                                      "\ttrue\nX := 1\n")
        self.readme(shell("make check lint V=1", "make -C . chek"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:3: make target 'chek' is not defined in"
            " Makefile"])

    def test_make_patterns_variables_and_includes_define_targets(self):
        write(self.root / "Makefile", "include common.mk\n-include .env\n"
              "%.o: %.c\n\tcc\n$(BIN)/app: x\n\tcc\n")
        write(self.root / "common.mk", "lint:\n\ttrue\n")
        write(self.root / "sub" / "Makefile", "all:\n\ttrue\n")
        self.readme(shell("make lint a.o bin/app gone",
                          "make --directory=sub all gone",
                          "make -Csub all", "make --directory sub all"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: make target 'gone' is not defined in"
            " Makefile",
            "md-claims: README.md:3: make target 'gone' is not defined in"
            " sub/Makefile"])
        write(self.root / "Makefile", "include $(TOP)/rules.mk\nall:\n")
        self.readme(shell("make lint"))
        self.assertEqual(self.check(), [])

    def test_a_target_make_builds_with_no_rule_passes(self):
        write(self.root / "Makefile", "CFLAGS = -O2\n")
        write(self.root / "sub" / "Makefile", "x:\n")
        for name in ("hello.c", "notes.txt", "sub/deep.c", "test/a.txt"):
            write(self.root / name, "")
        self.readme(shell("make hello", "make hello.o", "make notes.txt", "make -C sub deep", "make gone", "make deep",
                          "make gone.o", "make test"))
        self.assertEqual(self.check(), [
            f"md-claims: README.md:{line}: make target '{name}' is not defined in Makefile"
            for line, name in ((6, "gone"), (7, "deep"), (8, "gone.o"), (9, "test"))])

    def test_many_variables_in_a_target_are_quick(self):
        write(self.root / "Makefile", "".join(f"$(V{n})" for n in range(16)) + "x:\n")
        self.readme(shell("make " + "a" * 24))
        started = time.perf_counter()
        self.assertEqual(len(self.check()), 1)
        self.assertLess(time.perf_counter() - started, 5)

    def test_a_root_with_odd_characters_is_still_checked(self):
        for name in ("My Project", "repo[1]", "proj~1"):
            with self.subTest(name=name):
                root = self.root / name
                write(root / "Makefile", "build:\n")
                write(root / "my dir" / "Makefile", "all:\n")
                write(root / "README.md",
                      shell("make gone", 'make -C "my dir" gone'))
                self.assertEqual(len(md_claims.check(root)), 2)

    def test_make_without_a_makefile_is_a_problem(self):
        self.readme(shell("make check"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: command runs make, but no Makefile"
            " exists in ."])

    def test_package_scripts_are_checked(self):
        write(self.root / "package.json", '{"scripts": {"test": "x"}}\n')
        self.readme(shell("npm run test", "pnpm run build", "yarn add x"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:3: script 'build' is not defined in"
            " package.json"])

    def test_run_flags_are_skipped_and_the_program_is_named(self):
        # #1978: `npm run --silent build` looked up script '--silent'
        write(self.root / "package.json", '{"scripts": {"test": "x"}}\n')
        self.readme(shell("npm run --silent test", "npm run --silent build"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:3: script 'build' is not defined in"
            " package.json"])
        (self.root / "package.json").unlink()
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: command runs npm test, but no"
            " package.json exists in .",
            "md-claims: README.md:3: command runs npm build, but no"
            " package.json exists in ."])

    def test_a_script_run_in_a_workspace_is_not_judged(self):
        write(self.root / "package.json", '{"scripts": {"test": "x"}}\n')
        self.readme(shell(
            "npm run dev -w web", "npm run --workspace web dev",
            "npm run dev --workspace=web", "npm run dev --workspaces",
            "pnpm run -r dev", "pnpm run --filter web dev",
            "npm run dev --if-present", "npm run dev -- -w"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:9: script 'dev' is not defined in"
            " package.json"])

    def test_yarn_run_may_name_an_installed_program(self):
        write(self.root / "package.json",
              '{"devDependencies": {"jest": "1", "typescript": "5"}}\n')
        self.readme(shell("yarn run jest", "yarn run tsc", "npm run jest"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:4: script 'jest' is not defined in"
            " package.json"])

    def test_a_malformed_package_json_is_no_crash(self):
        for value in ("1", "true", '[["a"]]', '"x"', "null"):
            with self.subTest(value=value):
                write(self.root / "package.json",
                      f'{{"dependencies": {value}, "devDependencies": {value}}}')
                self.readme(shell("yarn run build"))
                self.assertEqual(self.check(), [
                    "md-claims: README.md:2: script 'build' is not defined"
                    " in package.json"])

    def test_a_name_too_long_for_a_file_is_no_crash(self):
        long = "x" * 300
        self.readme(f"[a]({long}.md)\n`docs/{long}.md`\n" + shell(
            f"cd {long}", f"python3 {long}.py", f"make -C {long} x"))
        self.assertEqual(len(self.check()), 4)

    def test_a_subshell_keeps_its_cd_to_itself(self):
        write(self.root / "web" / "package.json", '{"scripts": {"dev": ""}}')
        write(self.root / "b.py", "'--x'\n")
        self.readme(shell("(cd web && npm run dev) && python3 b.py",
                          "(cd web; npm run dev); python3 gone.py",
                          "python3 b.py $(cat y) docs/z.py"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:3: command runs 'gone.py', which does"
            " not exist"])

    def test_a_command_substitution_is_a_placeholder(self):
        write(self.root / "Makefile", "build:\n")
        write(self.root / "web" / "package.json", '{"scripts": {"dev": ""}}')
        self.readme(shell(
            "make -C $(top) nope", "make -j$(nproc)", "make -j`nproc` build", "make -j$((2 + 1))",
            "make $(basename $(pwd)) build",
            "(cd web && echo $(date) && npm run dev)", "make -j$(nproc) gone"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:8: make target 'gone' is not defined in"
            " Makefile"])

    def test_a_missing_directory_outside_the_root_is_not_a_clone(self):
        write(self.root / "Makefile", "build:\n")
        self.readme(shell("cd ../other", "make other")
                    + shell("cd ../other && make other"))
        self.assertEqual(self.check(), [])

    def test_an_unmatched_parenthesis_is_no_crash(self):
        self.readme(shell("make x &&)", ")", "(cd web", ") ; ("))
        self.assertEqual(len(self.check()), 1)

    def test_cd_into_a_clone_on_one_line_stays_at_the_root(self):
        write(self.root / "Makefile", "build:\n")
        self.readme(shell("git clone u/foo && cd foo && make build"))
        self.assertEqual(self.check(), [])

    def test_console_blocks_check_only_prompted_lines(self):
        self.readme(shell("$ python3 gone.py", "python3 output.py",
                          lang="console"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: command runs 'gone.py', which does"
            " not exist"])

    def test_a_prompt_makes_the_other_lines_of_any_block_output(self):
        self.readme(shell("# setup", "$ python3 gone.py \\", "  --x",
                          "HTTP/1.1 200 OK"))
        self.assertEqual(self.check(), [
            "md-claims: README.md:3: command runs 'gone.py', which does"
            " not exist"])

    def test_external_programs_placeholders_and_heredocs_are_skipped(self):
        self.readme(shell(
            "# python3 commented.py",
            "git log --oneline --bogus",
            "python3 <skill dir>/tool.py",
            "python3 -m unittest discover tests",
            "FOO=1 python3 \"$DIR/x.py\"",
            "cat > out.txt <<'EOF'",
            "python3 inside-heredoc.py",
            "EOF",
            "python3 a.py \\",
            "  --x",
            "echo 'unbalanced",
            "python3 swallowed-by-the-open-quote.py"))
        write(self.root / "a.py", "'--x'\n")
        self.assertEqual(self.check(), [])

    def test_a_quoted_argument_may_span_lines(self):
        self.readme(shell("python3 -c \"import x", "print(x)\"",
                          "python3 gone.py"))
        self.assertEqual(md_claims.extract(self.root), [
            {"file": "README.md", "line": 2, "kind": "command",
             "text": "python3 -c \"import x\nprint(x)\""},
            {"file": "README.md", "line": 4, "kind": "command",
             "text": "python3 gone.py"}])
        self.assertEqual(self.check(), [
            "md-claims: README.md:4: command runs 'gone.py', which does"
            " not exist"])

    def test_a_closed_block_counts_though_a_later_fence_never_closes(self):
        self.readme(shell("python3 gone.py") + FENCE + "\n")
        self.assertEqual(self.check(), [
            "md-claims: README.md:2: command runs 'gone.py', which does"
            " not exist"])

    def test_only_shell_fences_hold_commands(self):
        self.readme(shell("python3 gone.py", lang="python"))
        self.assertEqual(self.check(), [])


class Scope(Tree):
    def test_the_default_set_is_readme_root_docs_and_docs_tree(self):
        write(self.root / "CONTRIBUTING.md", "`a/gone.md`\n")
        write(self.root / "docs" / "x" / "y.md", "`b/gone.md`\n")
        write(self.root / "docs" / "2026-01-01-snapshot.md", "`c/gone.md`\n")
        write(self.root / "CLAUDE.md", "`d/gone.md`\n")
        write(self.root / "src" / "notes.md", "`e/gone.md`\n")
        self.readme("\n")
        self.assertEqual(self.check(), [
            "md-claims: CONTRIBUTING.md:1: path 'a/gone.md' does not exist",
            "md-claims: docs/x/y.md:1: path 'b/gone.md' does not exist"])

    def test_a_root_date_prefixed_snapshot_is_skipped(self):
        # #1978: the snapshot exclusion applied only under docs/
        write(self.root / "2026-01-01-snapshot.md", "`c/gone.md`\n")
        self.readme("\n")
        self.assertEqual(self.check(), [])

    RUN = "---\nstage: {}\ndate: 2026-01-01\n---\n\n`c/gone.md`\n"

    def docs(self, *paths):
        return md_claims.doc_set(self.root, paths)[0]

    def test_records_are_not_in_the_default_set(self):
        records = {"docs/features/login/prd.md": self.RUN.format("prd"),
                   "docs/features/login/notes/more.md": "`c/gone.md`\n",
                   "docs/fixes/crash/defect.md": self.RUN.format("capture"),
                   "docs/prd.md": self.RUN.format("prd"),
                   "docs/adr/0001-x.md": "`c/gone.md`\n", "docs/adr/ADR-002-y.md": "`c/gone.md`\n",
                   "docs/backlog.md": "- `c/gone.md` (from: feature:login)\n"}
        living = {"README.md": "x\n", "docs/setup.md": "x\n", "docs/adr/README.md": "x\n",
                  "docs/architecture.md": "# How it fits together\n",
                  "docs/features/export.md": "# Export\n", "docs/features/search/guide.md": "# Search\n",
                  "docs/features/search/release.md": "---\ntitle: Releases\n---\n",
                  "docs/features/theme/idea.md": "---\nstage: beta\n---\n",
                  "docs/features/map/idea.md": "---\nstage:\n  # one of: beta, ga\n---\n",
                  "docs/guides/login/prd.md": self.RUN.format("prd").replace("c/gone.md", "docs"),
                  "docs/process.md": "---\nstage: prd\n---\n",
                  "docs/adr/old/0001-x.md": "x\n", "docs/guides/backlog.md": "x\n"}
        for name, text in {**records, **living}.items():
            write(self.root / name, text)
        self.assertEqual(sorted(self.docs()), sorted(living))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(md_claims.main(["check", str(self.root)]), 0)
        self.assertEqual(out.getvalue(), "md-claims: 0 problem(s) across 13 doc(s), 7 record(s) left out\n")

    def test_a_changelog_is_a_record(self):
        for name in ("CHANGELOG.md", "CHANGES.md", "History.md", "NEWS.md", "RELEASE_NOTES.md", "docs/release-notes.md", "docs/changelog/1.0.md"):
            write(self.root / name, "Removed `src/old.py`.\n")
        living = ("RELEASING.md", "docs/changes-to-make.md", "docs/releases.md", "docs/history-api.md")
        for name in living:
            write(self.root / name, "Edit `src/old.py`.\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(md_claims.main(["check", str(self.root)]), 1)
        self.assertEqual(out.getvalue().splitlines(), [f"md-claims: {name}:1: path 'src/old.py' does not exist" for name in sorted(living)]
                         + ["md-claims: 4 problem(s) across 4 doc(s), 7 record(s) left out"])
        self.assertEqual(len(self.check(["CHANGELOG.md"])), 1)

    def test_a_record_that_is_named_is_read(self):
        write(self.root / "docs/features/login/prd.md", self.RUN.format("prd"))
        write(self.root / "docs/adr/0001-x.md", "x\n")
        for path in ("docs/features/login/prd.md", "docs/features", "docs/features/login"):
            self.assertEqual(self.docs(path), ["docs/features/login/prd.md"])
        self.assertEqual(self.docs("docs/adr"), ["docs/adr/0001-x.md"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            md_claims.main(["check", str(self.root), "docs/adr"])
        self.assertEqual(out.getvalue(), "md-claims: 0 problem(s) across 1 doc(s)\n")

    def test_a_folder_that_cannot_be_searched_is_no_crash(self):
        write(self.root / "docs/features/login/prd.md", self.RUN.format("prd"))
        for name in ("is_file", "open"):
            with self.subTest(name), mock.patch.object(Path, name, side_effect=PermissionError(13, "no")):
                self.assertEqual(self.docs(), ["docs/features/login/prd.md"])

    def test_a_run_that_cannot_be_read_is_still_checked(self):
        path = self.root / "docs/features/login/prd.md"
        write(path, "")
        path.write_bytes(b"---\nstage: prd\n---\n\xff\n")
        self.assertEqual(len(self.check()), 1)

    def test_explicit_paths_replace_the_default_set(self):
        write(self.root / "CLAUDE.md", "`d/gone.md`\n")
        self.readme("`r/gone.md`\n")
        self.assertEqual(self.check(["CLAUDE.md"]), [
            "md-claims: CLAUDE.md:1: path 'd/gone.md' does not exist"])

    def test_an_explicit_path_that_does_not_exist_is_a_problem(self):
        self.assertEqual(self.check(["nope.md"]), [
            "md-claims: nope.md does not exist"])

    def test_the_ignore_marker_covers_its_line_the_next_and_a_fence(self):
        self.readme("<!-- md-claims: ignore --> `a/gone.md`\n"
                    "<!-- md-claims: ignore -->\n"
                    "`b/gone.md`\n"
                    "<!-- md-claims: ignore -->\n"
                    + shell("python3 gone.py", "python3 gone2.py")
                    + "`c/gone.md`\n")
        self.assertEqual(self.check(), [
            "md-claims: README.md:9: path 'c/gone.md' does not exist"])


class Extract(Tree):
    def test_extract_lists_every_claim_with_its_kind(self):
        self.readme("[s](docs/s.md) uses `src/a.py`.\n"
                    + shell("python3 src/a.py --x"))
        self.assertEqual(md_claims.extract(self.root), [
            {"file": "README.md", "line": 1, "kind": "link",
             "text": "docs/s.md"},
            {"file": "README.md", "line": 1, "kind": "path",
             "text": "src/a.py"},
            {"file": "README.md", "line": 3, "kind": "command",
             "text": "python3 src/a.py --x"}])


class Main(Tree):
    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = md_claims.main(list(argv))
        return code, out.getvalue()

    def test_check_prints_problems_and_a_summary(self):
        self.readme("`a/gone.md`\n")
        code, out = self.run_main("check", str(self.root))
        self.assertEqual((code, out), (1, (
            "md-claims: README.md:1: path 'a/gone.md' does not exist\n"
            "md-claims: 1 problem(s) across 1 doc(s)\n")))

    def test_a_clean_tree_exits_zero(self):
        self.readme("Nothing to see.\n")
        self.assertEqual(self.run_main("check", str(self.root)),
                         (0, "md-claims: 0 problem(s) across 1 doc(s)\n"))

    def test_extract_prints_json(self):
        self.readme("`src/a.py`\n")
        code, out = self.run_main("extract", str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), [
            {"file": "README.md", "line": 1, "kind": "path",
             "text": "src/a.py"}])

    def test_extract_with_a_missing_doc_reports_it_not_an_empty_list(self):
        """`extract . no-such.md` printed [] and exited 0, so a typo read
        as 'no claims'; check already reported the missing doc."""
        code, out = self.run_main("extract", str(self.root), "no-such.md")
        self.assertEqual((code, out), (
            1, "md-claims: no-such.md does not exist\n"
               "md-claims: 1 problem(s)\n"))

    def test_paths_follow_the_root(self):
        write(self.root / "CLAUDE.md", "`a/gone.md`\n")
        code, out = self.run_main("check", str(self.root), "CLAUDE.md")
        self.assertEqual(code, 1)
        self.assertIn("md-claims: CLAUDE.md:1:", out)

    def test_a_root_that_is_not_a_directory_exits_two_for_both_verbs(self):
        """A doc passed where the root goes (`check README.md`) used to
        pass with 0 docs checked, a silent fail-open."""
        self.readme("`src/gone.py`\n")
        target = str(self.root / "README.md")
        for verb in ("check", "extract"):
            with self.subTest(verb=verb):
                code, out = self.run_main(verb, target)
                self.assertEqual(code, 2)
                self.assertIn("md-claims: root", out)
                self.assertIn("is not a directory", out)
                self.assertIn(md_claims.USAGE, out)

    def test_bad_usage_exits_two(self):
        self.assertEqual(self.run_main(), (2, md_claims.USAGE + "\n"))
        self.assertEqual(self.run_main("fix"), (2, md_claims.USAGE + "\n"))


if __name__ == "__main__":
    unittest.main()
