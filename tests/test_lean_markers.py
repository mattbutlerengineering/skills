"""Unit tests for tools/lean_markers.py."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
import git_repo  # noqa: E402
import lean_markers  # noqa: E402
import linear_time  # noqa: E402
import locked  # noqa: E402


class TestLeanMarkers(unittest.TestCase):
    def test_harvests_valid_and_flags_missing_trigger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text(
                "# lean: simple linear scan;\n"
                "# upgrade to index when rows > 1000\n"
                "x = 1\n",
                encoding="utf-8")
            (root / "b.js").write_text(
                "// lean: hardcoded timeout shortcut\n",
                encoding="utf-8")
            code, out = cli_contract.capture(lean_markers.main, [str(root), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            self.assertEqual(len(data["markers"]), 2)
            self.assertTrue(data["markers"][0]["has_trigger"])
            self.assertFalse(data["markers"][1]["has_trigger"])
            self.assertEqual(len(data["problems"]), 1)

    def test_clean_empty_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = cli_contract.capture(lean_markers.main, [tmp])
            self.assertEqual(code, 0, out)
            self.assertIn("0 marker(s), 0 problem(s)", out)

    def test_this_plugins_own_installed_copy_is_not_the_users_debt(self):
        # `npx skills add` puts the tools into the user's repo.
        with tempfile.TemporaryDirectory() as tmp:
            for name in (".claude/skills/idea-to-prod-runtime/tools/a.py", "idea-to-prod-runtime-notes/b.py", "src/c.py"):
                (Path(tmp) / name).parent.mkdir(parents=True)
                (Path(tmp) / name).write_text("# lean: naive\n", encoding="utf-8")
            markers, problems = lean_markers.scan(tmp)
        self.assertEqual([m["file"] for m in markers], ["idea-to-prod-runtime-notes/b.py", "src/c.py"])
        self.assertEqual(len(problems), 2)

    def found(self, name, text):
        """[(line, text, has_trigger)] for one file holding TEXT."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / name).write_text(text, encoding="utf-8")
            markers, _ = lean_markers.scan(tmp)
        return [(m["line"], m["text"], m["has_trigger"]) for m in markers]

    def test_the_skills_own_example_names_a_trigger(self):
        skill = Path(lean_markers.__file__).parents[1] / "skills/lean/SKILL.md"
        lines = skill.read_text(encoding="utf-8").splitlines()
        start = next(i for i, line in enumerate(lines)
                     if line.startswith("    # lean:"))
        example = "\n".join(line[4:] for line in lines[start:start + 2])
        self.assertEqual([m[2] for m in self.found("a.py", example)], [True])

    def test_a_marker_is_read_in_every_comment_style(self):
        for name, text in (
                ("a.py", "x = f()  # lean: sync read"),
                ("a.ts", "foo(); // lean: sync read"),
                ("a.ts", "foo() /* lean: sync read */"),
                ("a.ts", "/** lean: sync read */"),
                ("a.tsx", "  {/* lean: sync read */}"),
                ("a.sql", "-- lean: sync read"),
                ("a.vue", "<!-- lean: sync read -->"),
                ("a.html", "<div><!-- lean: sync read -->"),
                ("a.py", "\ufeff# lean: sync read"),
                ("a.py", "## lean: sync read"),
                ("a.rs", "/// lean: sync read"),
                ("a.ts", "f(/* lean: sync read */ 3)"),
                ("a.ts", "if (c == '\"') // lean: sync read"),
                ("a.ts", "select 1`; // lean: sync read"),
                ("a.py", 'b"""  # lean: sync read'),
                ("a.ts", '"say \\"hi"; // lean: sync read')):
            with self.subTest(text=text):
                self.assertEqual(self.found(name, text + "\n"),
                                 [(1, "sync read", False)])

    def test_a_marker_quoted_in_a_string_or_prose_is_not_one(self):
        for text in ('s = "# lean: x"', 's = "a # lean: x"',
                     "s = 'a # lean: x'", r"s = 'it\'s # lean: x'",
                     'see http://lean: x',
                     '"""Collects `# lean:` comments."""',
                     "u = 'http://lean: x'"):
            with self.subTest(text=text):
                self.assertEqual(self.found("a.py", text + "\n"), [])

    def test_only_its_own_comment_supplies_the_trigger(self):
        for text in (
                "/* lean: x */\n// remove when done\n",
                "a()  # lean: x\n# when b is ready, call it\n",
                "/* lean: x */ if (a > b) {}\n",
                "# lean: x\n\n# when b is ready\n",
                "# lean: maps a -> b\n"):
            with self.subTest(text=text):
                self.assertEqual([m[2] for m in self.found("a.ts", text)],
                                 [False])

    def test_a_marker_runs_on_through_its_own_comment(self):
        for text in (
                "# lean: x\n# until y\n",
                "a()  # lean: x\n     # until y\n",
                "/* lean: x\n * until y\n */\nb()\n",
                "/* lean: x\n   until y */\nb()\n",
                "<!-- lean: x\n until y -->\n"):
            with self.subTest(text=text):
                self.assertEqual(self.found("a.ts", text),
                                 [(1, "x until y", True)])

    def test_a_marker_is_read_on_any_line_of_a_block(self):
        for text, line, words in (
                ("/**\n * Writes one at a time.\n * lean: x\n */\nb()\n", 3, "x"),
                ("/*\n * lean: x\n * y\n */\n", 2, "x y"),
                ("/*\n lean: x */ when(b)\n", 2, "x"),
                ("  {/*\n    lean: x\n  */}\n", 2, "x"),
                ("<div>\n<!--\n  lean: x\n-->\n", 3, "x"),
                ("/* a */\n/*\n * lean: x\n */\n", 3, "x"),
                ("/**\n * lean: x\n *\n * Read when y.\n */\n", 2, "x"),
                ("/**\n * lean: x\n * @returns null if y\n */\n", 2, "x"),
                ("/**\r\n * lean: x\r\n */\r\n", 2, "x")):
            with self.subTest(text=text):
                self.assertEqual(self.found("a.ts", text), [(line, words, False)])

    def test_each_marker_of_a_block_is_judged_alone(self):
        self.assertEqual(self.found("a.ts", "/* lean: x\n * lean: y\n * until z\n */\n"),
                         [(1, "x", False), (2, "y until z", True)])

    def test_a_line_outside_a_block_comment_is_no_marker(self):
        for text in ("a: 1\nlean: x\n", "/* a */\nlean: x\n", "/*\n a\n*/\n * lean: x\n",
                     "/* never closed\nlean: x\n", 'g = "src/*"\nlean: x\nh = "*/a"\n',
                     "- src/*\nlean: x\n- '*/b'\n", "/*\n * so lean: x\n */\n"):
            with self.subTest(text=text):
                self.assertEqual(self.found("a.yaml", text), [])

    def test_blocks_are_read_in_linear_time(self):
        for text in ("/*\n" * 40000, "/*\n * lean: x\n" * 20000, "/*\n" + " * lean: x\n" * 40000 + "*/",
                     "/*\n * lean: x\n" + " * y\n" * 80000 + "*/", "/* a */" * 30000):
            with self.subTest(text[:20]), linear_time.quick(2):
                lean_markers.markers_in(text)

    def test_what_a_trigger_can_say(self):
        for text in ("move to Redis after 10k users", "fine below 500 rows; then an index", "an index past ~1,000 rows",
                     "websockets as soon as users complain", "good for under 50 ms", "split it at over 3 teams",
                     "beyond 2 regions, shard it"):
            with self.subTest(text=text):
                self.assertEqual(self.found("a.ts", f"// lean: {text}\n"), [(1, text, True)])
        for text in ("cleans up after itself", "built on top of v2", "carried over from v1", "one lock under the map",
                     "goes past the end", "undergoes 3 passes"):
            with self.subTest(text=text):
                self.assertEqual(self.found("a.ts", f"// lean: {text}\n"), [(1, text, False)])

    def test_the_skill_says_which_words_are_a_trigger(self):
        skill = Path(lean_markers.__file__).parents[1] / "skills/lean/SKILL.md"
        said = re.search(r"Word the trigger with\s(.*?), or", skill.read_text(encoding="utf-8"), re.S)[1]
        words = re.findall(r"`([^`]+)`", said)
        self.assertGreater(len(words), 3)
        for word in words:
            with self.subTest(word=word):
                self.assertEqual(self.found("a.ts", f"// lean: x, {word} y\n"), [(1, f"x, {word} y", True)])

    def test_an_apostrophe_is_not_a_quote(self):
        for before in ("""raise E("can't open")  # """,
                       """x = "can't connect"; // """,
                       "impl Foo<'_> { // ", "<p>don't</p> {/* ",
                       "foo// ", '"a"// ', "case 1:# "):
            with self.subTest(before=before):
                self.assertEqual(
                    self.found("a.ts", before + "lean: isn't kept\n"),
                    [(1, "isn't kept", False)])

    def test_a_string_closed_above_the_marker_does_not_hide_it(self):
        for before in ("select 1`; ", '"""  ', "'''  "):
            with self.subTest(before=before):
                self.assertEqual(self.found(
                    "a.ts", before + "// lean: the \"x\" `y` 'z' map\n"),
                    [(1, "the \"x\" `y` 'z' map", False)])

    def test_a_byte_order_mark_or_form_feed_moves_no_comment(self):
        for mark in ("\ufeff", "\x0c"):
            with self.subTest(mark=mark):
                self.assertEqual(
                    self.found("a.ts", mark + "// lean: x\n// until y\n"),
                    [(1, "x until y", True)])

    def test_an_unclosed_block_is_its_first_line(self):
        self.assertEqual(self.found("a.ts", "/* lean: x\nwhen(b)\n"),
                         [(1, "x", False)])

    def test_a_file_name_that_is_not_utf8_hides_nothing_else(self):
        with tempfile.TemporaryDirectory() as tmp:
            git_repo.init(tmp)
            (Path(tmp) / ".gitignore").write_text("out.py\n")
            for name in (b"a.py", b"out.py", b"\xff.py"):
                with open(os.path.join(os.fsencode(tmp), name), "w") as f:
                    f.write("# lean: x\n")
            markers, _ = lean_markers.scan(tmp)
        self.assertEqual([m["file"] for m in markers], ["a.py"])

    def test_a_source_file_in_another_encoding_is_read(self):
        text = "x = 'caf\u00e9'\r\n# lean: caf\u00e9 scan;\r\n#   swap when slow\r\n"
        for encoding, shown in (("be16", "caf\u00e9"), ("be32", "caf\u00e9"), ("latin-1", "caf\ufffd"), ("utf-8-sig", "caf\u00e9"), ("utf-16", "caf\u00e9"), ("utf-32", "caf\u00e9")):
            with self.subTest(encoding), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "a.py").write_bytes(
                    ("\ufeff" + text).encode(f"utf-{encoding[2:]}-be") if encoding[:2] == "be" else text.encode(encoding))
                self.assertEqual(lean_markers.scan(tmp), ([{"file": "a.py", "line": 2, "text": f"{shown} scan; swap when slow", "has_trigger": True}], []))

    def test_a_binary_file_holds_no_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in (("a.bin", b"\x00\xe9\n# lean: x\n"), ("b.bin", b"# lean: x\n\x00\xe9"), ("c.bin", b"\xff\xfe\x00")):
                (Path(tmp) / name).write_bytes(data)
            (Path(tmp) / "gone.py").symlink_to("nowhere.py")
            (Path(tmp) / "dir.py").mkdir()
            os.mkfifo(Path(tmp) / "pipe.py")
            self.assertEqual(lean_markers.scan(tmp), ([], []))

    def test_a_zero_byte_in_utf8_text_hides_no_marker(self):
        self.assertEqual(self.found("k.js", "const SEP = '\0';\n// lean: caf\u00e9 until slow\n"), [(2, "caf\u00e9 until slow", True)])

    def test_a_line_end_of_any_kind_ends_a_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.py").write_bytes(b"x\r# lean: x\ry\r\n# lean: z\n")
            self.assertEqual([(m["line"], m["text"]) for m in lean_markers.scan(tmp)[0]], [(2, "x"), (4, "z")])

    def test_what_cannot_be_opened_is_a_problem(self):
        for in_git in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                for name in ("a.py", "lib/src/b.py", "z.py"):
                    (Path(tmp) / name).parent.mkdir(parents=True, exist_ok=True)
                    (Path(tmp) / name).write_text("# lean: x until y\n")
                if in_git:
                    git_repo.init(tmp)
                    subprocess.run(["git", "-C", tmp, "add", "."], check=True, capture_output=True)
                for silent, lock in locked.both(Path(tmp) / "lib/src"):
                    with self.subTest(in_git=in_git, silent=silent), lock:
                        code, out = cli_contract.capture(lean_markers.main, [tmp])
                        self.assertEqual(code, 1, out)
                        self.assertIn(f"lean-markers: cannot read {'lib/src/b.py' if in_git else 'lib/src'}: ", out)
                        self.assertIn("2 marker(s), 1 problem(s)", out)

    def test_a_file_not_yet_added_to_git_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            git_repo.init(tmp)
            (Path(tmp) / ".gitignore").write_text("out.py\n")
            for name in ("new.py", "out.py"):
                (Path(tmp) / name).write_text("# lean: x\n")
            markers, _ = lean_markers.scan(tmp)
        self.assertEqual([m["file"] for m in markers], ["new.py"])


if __name__ == "__main__":
    unittest.main()
