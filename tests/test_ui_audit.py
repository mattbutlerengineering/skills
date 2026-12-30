"""Unit tests for tools/ui_audit.py."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linear_time  # noqa: E402
import cli_contract  # noqa: E402
import locked  # noqa: E402
import ui_audit  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestThisPluginInAUsersRepo(unittest.TestCase):
    """`npx skills add` puts the tools and the skills into the user's repo."""

    def test_the_installed_tools_are_not_the_users_interface(self):
        page = '<style>a:hover { display: block }</style><p>{n === 1 ? "item" : "items"}</p>\n'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ours = root / ".claude/skills/idea-to-prod-runtime/tools"
            for path in (ours / "a.html", root / "idea-to-prod-runtime-notes/b.html", root / "src/c.html"):
                path.parent.mkdir(parents=True)
                path.write_text(page, encoding="utf-8")
            for mode in ("polish", "writing"):
                with self.subTest(mode):
                    out = cli_contract.capture(ui_audit.main, ["--mode", mode, str(root)])[1]
                    self.assertNotIn("tools/a.html", out)
                    self.assertIn("notes/b.html", out)
                    self.assertIn("src/c.html", out)
            # One named on the command line is still read.
            self.assertIn("a.html", cli_contract.capture(ui_audit.main, ["--mode", "polish", str(root), str(ours)])[1])

    def test_the_diagram_a_user_copies_passes_the_audit(self):
        assets = Path(__file__).resolve().parent.parent / "skills/animated-diagram/assets"
        code, out = cli_contract.capture(ui_audit.main, ["--mode", "polish", str(assets)])
        self.assertEqual(code, 0, out)


class TestUiAudit(unittest.TestCase):
    def test_polish_mode_detects_wcag_patterns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "app.html", (
                '<html><head><meta name="viewport" content="width=device-width, maximum-scale=1">'
                '<style>.btn { outline: none; transition: opacity 0.2s; }'
                '.box { height: 40px; overflow: hidden; }'
                '.card:hover { opacity: 1; }</style></head>'
                '<body><div onclick="go()">x</div>'
                '<img src="a.png">'
                '<input placeholder="Email">'
                '<button tabindex="3">Hi</button></body></html>'
            ))
            code, out = cli_contract.capture(ui_audit.main, ["--mode", "polish", str(root), "--json"])
            self.assertEqual(code, 1, out)
            rules = {f["rule"] for f in json.loads(out)["findings"]}
            for expected in ("outline-removed", "viewport-zoom-locked", "clickable-non-interactive",
                             "img-missing-alt", "placeholder-only-input", "positive-tabindex",
                             "hover-without-focus", "fixed-height-clipped", "missing-reduced-motion"):
                self.assertIn(expected, rules)

    def test_patterns_mode_counts_and_lints_ux_patterns_doc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "src/a.tsx", 'window.confirm("x"); <Link to="/"/> <Suspense/>')
            write(root / "docs/ux-patterns.md",
                  "See `src/missing.tsx`.\n\n## Decision log\n\n- Picked dialogs\n")
            code, out = cli_contract.capture(ui_audit.main, ["--mode", "patterns", str(root), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            self.assertEqual(data["counts"]["destructive"]["window-confirm"], 1)
            rules = {f["rule"] for f in data["findings"]}
            self.assertEqual(rules, {"dangling-evidence-path", "undated-decision"})

    def test_writing_mode_glossary_copy_and_i18n_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "docs/ux-patterns.md",
                  "## Voice & terms\n\n| Preferred | Avoid |\n|---|---|\n| Project | Workspace |\n")
            write(root / "locales/en.json", json.dumps({"msg": "Please open your Workspace"}))
            write(root / "view.tsx", (
                '<img alt="logo.png"/>'
                '<button>Submit</button>'
                '<p>{count === 1 ? "item" : "items"}</p>'
            ))
            code, out = cli_contract.capture(ui_audit.main, ["--mode", "writing", str(root), "--json"])
            self.assertEqual(code, 1, out)
            rules = {f["rule"] for f in json.loads(out)["findings"]}
            for expected in ("glossary-avoid", "filler-word", "bad-alt-text",
                             "generic-label", "ternary-plural"):
                self.assertIn(expected, rules)

    def _polish_rules(self, name, text):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / name, text)
            return [(f["line"], f["rule"]) for f in ui_audit.scan_polish(tmp, [])]

    def test_polish_reads_past_an_arrow_function_or_quoted_gt(self):
        self.assertEqual(self._polish_rules("ok.tsx", (
            '<div onClick={() => go()} role="button" tabIndex={0}>x</div>\n'
            '<img onLoad={() => done({a: "}"})} alt="A chart" />\n'
            '<input placeholder="Name" onChange={e => set(e)} aria-label="Name" />\n'
            '<button type="submit" className="disabled:opacity-50" aria-disabled={x}>Go</button>\n'
            '<span title="a > b" role="button" onclick="go()">y</span>\n')), [])
        self.assertEqual(self._polish_rules("bad.tsx", (
            '<div onMouseEnter={() => hi()}\n  onClick={go}>x</div>\n'
            '<img data-alt="x" src={a > b ? c : d} />\n'
            '<input onChange={e => set(e)} placeholder="Name" />\n'
            '<button onClick={() => go()} type="submit" disabled={busy}>Go</button>\n')),
            [(1, "clickable-non-interactive"), (3, "img-missing-alt"),
             (4, "placeholder-only-input"), (5, "disabled-submit")])

    def test_polish_accepts_vue_bound_attributes(self):
        self.assertEqual(self._polish_rules("a.vue", (
            '<img :alt="label" src="a.png">\n<img v-bind:alt="label" src="a.png">\n'
            '<input :placeholder="p" :id="x">\n')), [])

    def test_polish_finds_a_click_handler_as_each_framework_writes_it(self):
        for name, handler in (("a.vue", '@click="go"'), ("a.vue", 'v-on:click="go()"'), ("a.vue", '@click.prevent.stop="go"'),
                              ("a.vue", 'class="b"\n  @click="n > 1 ? go() : no()"'), ("a.html", 'x-on:click="open = true"'),
                              ("a.svelte", "on:click={go}"), ("a.svelte", "on:click|once|preventDefault={() => go()}"),
                              ("a.svelte", "onclick={go}"), ("a.svelte", "{onclick}"), ("a.html", '(click)="go()"'), ("a.html", 'on-click="go()"')):
            for tag in ("div", "span"):
                with self.subTest(handler, tag=tag):
                    self.assertEqual(self._polish_rules(name, f"<{tag} {handler}>x</{tag}>\n"), [(1, "clickable-non-interactive")])
                    self.assertEqual(self._polish_rules(name, f"<button {handler}>x</button>\n"), [])

    def test_polish_accepts_a_role_tabindex_or_key_handler_as_each_framework_writes_it(self):
        for name, handler, others in (
                ("a.vue", '@click="go"', (':role="r"', 'v-bind:role="r"', ':tabindex="0"', 'role="button"', '@keydown.enter="go"',
                                          '@keyup="go"', 'v-on:keypress.space.prevent="go"', 'v-on="handlers"', 'v-bind="all"')),
                ("a.html", '@click="go"', ('x-on:keydown.enter="go"', 'x-bind:tabindex="0"', 'x-bind="all"')),
                ("a.svelte", "on:click={go}", ("on:keydown={go}", "on:keyup|preventDefault={go}", "{role}", "{...rest}", "tabindex={0}")),
                ("a.html", '(click)="go()"', ('(keydown.enter)="go()"', '(keyup)="go()"', '[attr.role]="r"', '[tabindex]="0"',
                                              '[attr.tabindex]="0"', '[tabIndex]="0"', 'on-keydown="go()"'))):
            for other in others:
                with self.subTest(handler, other=other):
                    self.assertEqual(self._polish_rules(name, f"<div {handler} {other}>x</div>\n"), [])

    def test_polish_leaves_a_click_that_makes_no_control(self):
        # On the backdrop alone, elsewhere on the page, or only stopped here.
        for attr in ('@click.self="close"', '@click.outside="close"', '@click.away="close"', '@click.window="close"',
                     'x-on:click.document="close"', "on:click|self={close}", "@click.stop", "@click.prevent.stop", "on:click|stopPropagation",
                     '@clicked="go"', '@click-row="go"', '(clickOutside)="close()"', 'data-on:click="x"', 'title="@click=x"'):
            with self.subTest(attr):
                self.assertEqual(self._polish_rules("a.vue", f"<div {attr}>x</div>\n"), [])

    MODES = ("polish", "patterns", "writing")

    def audit(self, mode, tmp, *args):
        code, out = cli_contract.capture(ui_audit.main, ["--mode", mode, str(tmp), *map(str, args)])
        code_json, found = cli_contract.capture(ui_audit.main, ["--mode", mode, str(tmp), *map(str, args), "--json"])
        self.assertEqual(code, code_json)
        unread = json.loads(found)["unread"]
        for problem in unread:
            self.assertIn(f"ui-audit: {problem}\n", out)
        return code, [p.split(":")[0] for p in unread], out

    def test_a_file_that_is_not_text_is_a_problem_in_every_mode(self):
        for mode in self.MODES:
            with self.subTest(mode), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / "src/a.html", "<p>Hi</p>")
                self.assertEqual(self.audit(mode, tmp)[:2], (0, []))
                (Path(tmp) / "src/b.html").write_bytes(b"<p>caf\xe9</p>")
                code, unread, out = self.audit(mode, tmp)
                self.assertEqual((code, unread), (1, ["cannot read src/b.html"]))
                self.assertIn("1 problem(s)", out)
                self.assertEqual(self.audit(mode, tmp, "src/b.html", "src")[1], ["cannot read src/b.html"])

    def test_a_locked_folder_is_a_problem_in_every_mode(self):
        for mode in self.MODES:
            for args in ((), ("src",), ("src/a.html",)):
                with tempfile.TemporaryDirectory() as tmp:
                    write(Path(tmp) / "src/a.html", "<p>Hi</p>")
                    for silent, lock in locked.both(Path(tmp) / "src"):
                        with self.subTest(mode=mode, args=args, silent=silent), lock:
                            self.assertEqual(self.audit(mode, tmp, *args)[:2], (1, [f"cannot read {args[0] if args else 'src'}"]))

    def test_a_file_no_mode_needs_may_be_unreadable(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("logo.png", "data/table.json", "package.json", "node_modules/a.html"):
                write(Path(tmp) / name, "")
                (Path(tmp) / name).write_bytes(b"\xff\x00\xe9")
            (Path(tmp) / "gone.html").symlink_to("nowhere.html")
            (Path(tmp) / "folder.html").mkdir()
            write(Path(tmp) / "docs", "a file")
            for mode in self.MODES:
                self.assertEqual(self.audit(mode, tmp)[:2], (0, []), mode)

    def test_an_unreadable_glossary_or_patterns_page_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/ux-patterns.md", "")
            write(Path(tmp) / "a.html", "")
            for name in ("docs/ux-patterns.md", "terms.md"):
                (Path(tmp) / name).write_bytes(b"\xe9")
            for mode, unread in (("polish", []), ("patterns", ["cannot read docs/ux-patterns.md"]), ("writing", ["cannot read docs/ux-patterns.md"])):
                self.assertEqual(self.audit(mode, tmp)[:2], (bool(unread), unread), mode)
            self.assertEqual(self.audit("writing", tmp, "--glossary", Path(tmp) / "terms.md")[1], [f"cannot read {tmp}/terms.md"])
            os.mkfifo(Path(tmp) / "pipe")
            for given in (tmp, f"{tmp}/pipe", f"{tmp}/gone.md", "/dev/null"):
                self.assertEqual(cli_contract.capture(ui_audit.main, ["--mode", "writing", tmp, "--glossary", given]),
                                 (2, f"ui-audit: {given} does not exist\n"))
            for silent, lock in locked.both(Path(tmp) / "docs"):
                with self.subTest(silent=silent), lock:
                    self.assertEqual(self.audit("patterns", tmp)[1], ["cannot read docs", "cannot read docs/ux-patterns.md"])
                    self.assertIn(f"cannot read {tmp}/docs/terms.md", self.audit("writing", tmp, "--glossary", f"{tmp}/docs/terms.md")[1])

    def test_a_cited_path_in_a_locked_folder_is_not_called_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "docs/ux-patterns.md", "`src/a.tsx` `lib/b.tsx`")
            write(Path(tmp) / "src/a.tsx", "")
            for silent, lock in locked.both(Path(tmp) / "src"):
                with self.subTest(silent=silent), lock:
                    self.assertEqual([p["detail"] for p in ui_audit.scan_patterns(tmp, [])[1]], ["cited path 'lib/b.tsx' does not exist"])

    def test_which_files_are_read_and_in_what_order(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other:
            for name in ("b.css", "a/z.css", "a.min.css", "c.txt"):
                write(Path(tmp) / name, "a{outline:none}")
            write(Path(other) / "o.css", "a{outline:none}")
            for paths, names in (([], ["a/z.css", "b.css"]), (["c.txt", "a.min.css"], ["a.min.css", "c.txt"]),
                                 (["."], ["a/z.css", "a.min.css", "b.css"]), ([other], [f"{other}/o.css"])):
                self.assertEqual([f["file"] for f in ui_audit.scan_polish(tmp, paths)], [str(n) for n in names], paths)

    def test_utf_16_and_utf_32_text_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, how in (("a.strings", "utf-16"), ("b.strings", "utf-16-be"), ("bb.strings", "utf-32")):
                bom = b"" if how != "utf-16-be" else b"\xfe\xff"
                (Path(tmp) / name).write_bytes(bom + '"k" = "Caf\u00e9";'.encode(how))
            inventory, _ = ui_audit.scan_writing(tmp, [])
            self.assertEqual([i["text"] for i in inventory], ["Caf\u00e9"] * 3)
            (Path(tmp) / "c.strings").write_bytes(b"\xff\xfea")
            self.assertEqual(self.audit("writing", tmp)[1], ["cannot read c.strings"])

    def scan(self, scanner, name, text):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / name, text)
            return scanner(tmp, [])

    def texts(self, text, name="App.tsx"):
        inventory, _ = self.scan(ui_audit.scan_writing, name, text)
        return [item["text"] for item in inventory]

    def test_writing_reads_labels_as_react_code_writes_them(self):
        for source, expected in (
                ("<button onClick={() => go()}>Submit</button>", "Submit"),
                ("<button\n  type='button'\n>\n  Save\n  it\n</button>",
                 "Save it"),
                ("<button title={a > b}><Icon size={2} /> Submit</button>",
                 "Submit"),
                ("<a href='/x'>Learn <b>more</b></a>", "Learn more"),
                ("<h2>Hi{' '}there</h2>", "Hi there"),
                ('<input placeholder="Don\'t worry" />', "Don't worry"),
                ("<input placeholder='Say \"hi\"' />", 'Say "hi"'),
                ("<button type='button' // don't submit\n>Submit</button>",
                 "Submit"),
                ("<button onClick={() => { // don't\n go() }}>Go</button>",
                 "Go"),
                ("const a = 'GET /*';\n<b/><button>Submit</button>\n/* x */",
                 "Submit"),
                ("<a href=/docs/>Click here</a>", "Click here"),
                ("<R path={`${base}/*`} />\n<button>Submit</button>\n"
                 "{/* foot */}", "Submit"),
                ("<R path={`${base}/*/x`} />\n<button>Submit</button>\n"
                 "{/* foot */}", "Submit"),
                ('<button>Press "+" to add</button>', 'Press "+" to add'),
                ("s = '<button>\\n Clear ' + x + ' now\\n</button>'",
                 "Clear {…} now"),
                ('<img alt="Image of {{ p.title }}">', "Image of {…}"),
                ('<a title="Edit <%= x("a") %>">', "Edit {…}"),
                ("s = '<a title=\"Edit ' + x.name + ' now\">'",
                 "Edit {…} now"),
                ("s = '<a title=\"Edit ' + (x ? \"a\" : b)", "Edit {…}"),
                ("<a title={`x`} aria-label=\"Say 'hi', ok\" />",
                 "Say 'hi', ok"),
                ('<input placeholder={"Please type"} />', "Please type")):
            with self.subTest(source=source):
                self.assertEqual(self.texts(source), [expected])

    def test_writing_reads_no_code_as_copy(self):
        for source in (
                "<button>{label}</button>", "<button>Hi {name}</button>",
                "<Button onClick={() => go()} />\n<p>x</p><Button></Button>",
                "<input :placeholder=\"ok ? 'Just a' : 'b'\">",
                "<input placeholder=\"{{ 'just.key' | translate }}\">",
                "<button>Submit <%= @order.name %></button>",
                "<a href='/'><% if a %>Yes<% else %>No<% end %></a>",
                "s = '<a title=\"' + item.name + '\" href=\"#\">'",
                "s = ['<a title=\"', item.name, '\">']",
                "<a title=\"<%= t('x') %>\" alt=\"${x}\">",
                "s = '<button>' + str + '</button>'",
                "s = '<a href=\"#\">\\n <i></i>\\n</a>'",
                "<!-- <button>Submit</button> -->",
                "{/* <button>Submit</button> */}",
                "  // <button>Submit</button>"):
            with self.subTest(source=source):
                self.assertEqual(self.texts(source, "App.vue"), [])

    def catalogue(self, name, text):
        inventory, _ = self.scan(ui_audit.scan_writing, name, text)
        return [(i["line"], i["key"], i["text"]) for i in inventory]

    def test_json_catalogue_lists_and_lines(self):
        self.assertEqual(self.catalogue("locales/en.json", (
            '{\n "a": {"steps": ["One", "Caf\u00e9"]},\n "n": 3,\n'
            ' "b": "One",\n "c": "\\u00e9t\\u00e9"\n}\n')), [
            (2, "a.steps.0", "One"), (2, "a.steps.1", "Caf\u00e9"),
            (4, "b", "One"), (5, "c", "\u00e9t\u00e9")])
        self.assertEqual(self.catalogue("locales/en.json", (
            '{"a": "",\n"b": "",\n"go": "go",\n"c": "go",\n'
            '"d": "a\\/b \\"go\\": ",\n"c": "go"}')), [
            (1, "a", ""), (2, "b", ""), (3, "go", "go"), (4, "c", "go"),
            (5, "d", 'a/b "go": '), (6, "c", "go")])
        for depth in (1500, 9000):
            self.assertEqual(self.catalogue(
                "locales/en.json", "[" * depth + "]" * depth), [])

    def test_a_json_catalogue_may_hold_comments_and_trailing_commas(self):
        text = ('// the "start" page\n{\n "a": "One", // "x": "no"\n /* "b": "no",\n */ "url": "http://x/*", \n'
                ' "c": ["Two", ",]", ],\n "d": "a \\"// b", /* x */\n}\n')
        for name in ("locales/en.json", "app_en.arb"):
            self.assertEqual(self.catalogue(name, text), [
                (3, "a", "One"), (5, "url", "http://x/*"), (6, "c.0", "Two"), (6, "c.1", ",]"), (7, "d", 'a "// b')])

    def test_a_trailing_comma_may_follow_any_value(self):
        for value in ("1", "true", '{"b": 2}', "[3]", '"\\n // c"', '"\\" ,]"', "null ", "null // x\r", "9" * 5000):
            with self.subTest(value[:12]), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / "locales/en.json", '{"a": "One", "v": [' + value + ',],\n"z": "Two"}')
                code, unread, out = self.audit("writing", tmp)
                self.assertEqual((code, unread), (0, []), out)
                self.assertIn(f"{3 if value[0] == chr(34) else 2} string(s)", out)

    def test_a_broken_json_catalogue_is_a_problem(self):
        good = '{"a": "One"}'
        for bad in ('<<<<<<< HEAD\n{"a": "One"}\n', '{"a": "One" "b": "Two"}', '{"a": "One"', "{'a': 'One'}", '{"a": "One"} x', "[" * 9000, '{,}', '{ ,}', '[ , ]', '["One",,]', '["One", // x\n , ]', '{"a": /* "One"}', '{"a": "One"} /* x', '{"a": "One"} /*/'):
            for name in ("locales/en.json", "app_en.arb"):
                with self.subTest(bad=bad[:20], name=name), tempfile.TemporaryDirectory() as tmp:
                    write(Path(tmp) / "locales/fr.json", good)
                    write(Path(tmp) / name, bad)
                    code, unread, out = self.audit("writing", tmp)
                    self.assertEqual((code, unread), (1, [f"{name} cannot be parsed as JSON"]), out)
                    self.assertIn("1 string(s), 1 problem(s)", out)
                    self.assertRegex(out, r"cannot be parsed as JSON: \w[^\n]{9,}\n")

    def test_a_catalogue_line_that_cannot_be_read_is_a_problem(self):
        po, ftl, strings = 'msgid "a"\nmsgstr "One"\n', "a = One\n", '"a" = "One";\n'
        for name, text, line, shown, more in (
                ("l/en.po", po + "<<<<<<< HEAD\n" + po + "=======\n>>>>>>> b\n", 3, "<<<<<<< HEAD", 2),
                ("l/en.po", po + '\nmsgid "b\nmsgstr "Two"\n', 4, 'msgid "b', 0),
                ("l/en.po", po + '<<<<<<<\n"left over"\n', 3, "<<<<<<<", 1),
                ("l/en.po", '"left over"\n' + po, 1, '"left over"', 0),
                ("l/x.POT", "msgid 'b'\r\n" + po, 1, "msgid 'b'", 0),
                ("l/en.po", po + "x" * 200 + "\n", 3, "x" * 60, 0),
                ("l/en.po", po + "a\x1b[31m\n", 3, "a\\x1b[31m", 0),
                ("locales/en.ftl", "<<<<<<< HEAD\n" + ftl + "=======\n", 1, "<<<<<<< HEAD", 1),
                ("locales/en.ftl", ftl + "two words = Two\n", 2, "two words = Two", 0),
                ("locales/en.ftl", ftl + "// old comment\n", 2, "// old comment", 0),
                ("en-US/i18n/a.ftl", ftl + "[[ Section ]]\n#### x\n#x\n", 2, "[[ Section ]]", 2),
                ("l10n/a.ftl", ftl + "c = ${ $n } [#1]\n* one\n", 3, "* one", 0),
                ("en.strings", strings + '"b" = "Two"\n"c" = "Three";\n', 2, '"b" = "Two"', 0),
                ("en.strings", strings + "\n\nb = Two words;\n", 4, "b = Two words;", 0),
                ("en.strings", strings + '"b" = "Say "two"";\n', 2, '"b" = "Say "two"";', 0),
                ("en.strings", strings + '/* open\n"b" = "Two";\n', 2, "/* open", 0),
                ("en.strings", '<?xml version="1.0"?>\n<plist><dict>\n</dict></plist>\n', 1, '<?xml version="1.0"?>', 2)):
            with self.subTest(name=name, text=text[-40:]), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / name, text)
                unread = []
                ui_audit.scan_writing(tmp, [], unread=unread)
                self.assertEqual(unread, [f"{name}:{line}: this line of the catalogue cannot be read, so its text is not checked: {shown}" + (f" (and {more} more)" if more else "")])
                self.assertEqual(self.audit("writing", tmp)[0], 1)

    def test_a_catalogue_that_is_well_written_is_no_problem(self):
        for name, text, texts in (
                ("l/en.po", 'domain "x"\n#, fuzzy\n#| msgid "o"\nmsgid"a"\nmsgstr"One"\n\n\t\n#~ msgid "b"\n#~ "c"\n#~| msgid "d"\n', ["One"]),
                ("l/en.po", 'msgid "a"\r\nmsgstr "One "\r\n  "two"\r\n', ["One two"]),
                ("l/en.po", 'msgid "a"\n\n# why\n"b"\nmsgstr [0] "One "\n\n  # why\n"two"\n', ["One two"]),
                ("l/en.po", "", []), ("locales/en.ftl", "\n", []), ("src/.deps/a.Po", "a.o: a.c \\\n /usr/include/stdio.h\n", []),
                ("locales/en.ftl", "a =\n{ $x } One\nb = { $n ->\n*[other] { F(\n$n\n) }\n}\n", ["{ $x } One", "{ F("]),
                ("en.strings", "CFBundleName = App;\n", ["App"]), ("en.strings", "\n \n", []),
                ("locales/en.ftl", "### Top\n## Group\n#\n# note\n-brand = One\na = { $n ->\n[one] Two\n*[other] Three\n}\n.title = Four\n", ["One", "Two", "Three", "Four"]),
                ("en.strings", '/* one */ "a" = "One"; // "x" = "no";\n"b" = "Two"; /* t\n u */ "c"\n  = "http://x";\n// it\'s "odd\n;', ["One", "Two", "http://x"])):
            with self.subTest(name=name, text=text[:20]), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / name, text)
                unread = []
                self.assertEqual([i["text"] for i in ui_audit.scan_writing(tmp, [], unread=unread)[0]], texts)
                self.assertEqual(unread, [])

    def test_a_freemarker_template_is_no_catalogue(self):
        for text in ("<#if a>\nDear ${name},\n  x = y\n</#if>\n", "<html>\na = b\n<p>Hi there</p>\n", "Dear ${name},\nThanks!\n",
                     "[#if a]\na = b\nHi there!\n[/#if]\n", "${a}\na = b\nHi there!\n", "a = b\nversion ${a}\n", "a = b\n  <#if a>\nHi there!\n", "a = b\nHi [@m/] there!\n", "a = b\nHi there <@m/>\n", "a = b\nHi there</#if>\n", "a = b\nHi there[/#if]\n", "<@page>\na = b\nHi there!\n"):
            with self.subTest(text), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / "locales/mail.ftl", text)
                unread = []
                ui_audit.scan_writing(tmp, [], unread=unread)
                self.assertEqual(unread, [])
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "templates/build.gradle.ftl", "plugins {\n    id 'java'\n}\nversion = '1'\n")
            self.assertEqual(self.audit("writing", tmp)[:2], (0, []))

    def test_a_catalogue_with_many_odd_lines_is_read_quickly(self):
        for name, text in (("en.po", 'msgid "a"\n' + "x\n" * 20_000), ("l10n/en.ftl", "a = b\n" + "x y\n" * 20_000), ("en.strings", "x\n" * 20_000),
                           ("en.strings", "/*" * 20_000), ("en.strings", '";\n' * 5_000)):
            with self.subTest(name=name, text=text[:8]), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / name, text)
                unread = []
                with linear_time.quick(2):
                    ui_audit.scan_writing(tmp, [], unread=unread)
                self.assertEqual(len(unread), 1)

    def test_json_that_is_no_catalogue_is_not_judged(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "a.html", "")
            for name, text in (("data/a.json", "{"), ("locales/package.json", "{"), ("locales/empty.json", ""), ("locales/blank.json", " \n")):
                write(Path(tmp) / name, text)
            self.assertEqual(self.audit("writing", tmp)[:2], (0, []))
            self.assertEqual(self.audit("polish", tmp)[:2], (0, []))

    def test_a_hostile_catalogue_is_read_quickly(self):
        for text in ("/*", "//", ",", ", ", '"', '\\"', '{"a": "', "/* */", ",\n"):
            with self.subTest(text), tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp) / "locales/en.json", text * 50000)
                with linear_time.quick(5):
                    self.assertEqual(self.audit("writing", tmp)[:2], (1, ["locales/en.json cannot be parsed as JSON"]))

    def test_a_byte_order_mark_hides_no_entry(self):
        for name, text in (("locales/a.json", '{"k": "V"}'),
                           ("a.strings", '"k" = "V";'),
                           ("a.po", 'msgid ""\nmsgstr "Language: en"\n\n'
                            'msgid "k"\nmsgstr "V"\n')):
            with self.subTest(name=name):
                self.assertEqual([row[1:] for row in self.catalogue(
                    name, "\ufeff" + text)], [("k", "V")])

    def test_catalogue_escapes_read_as_their_characters(self):
        self.assertEqual(self.catalogue(
            "a.strings", '"a" = "\\U00e9 \\Ud83d\\Ude00"; "b" = "\\\\303";'),
            [(1, "a", "\u00e9 \U0001f600"), (1, "b", "\\303")])
        self.assertEqual(self.catalogue(
            "a.po", 'msgid "k"\nmsgstr "caf\\303\\251"\n'),
            [(2, "k", "caf\u00e9")])

    def test_arb_catalogue_without_its_metadata(self):
        self.assertEqual(self.catalogue("lib/app_en.arb", (
            '{"@@locale": "en", "wait": "Please wait",\n'
            ' "@wait": {"description": "just a note"}}')),
            [(1, "wait", "Please wait")])

    def test_strings_catalogue(self):
        self.assertEqual(self.catalogue("en.lproj/Localizable.strings", (
            '/* "x" = "no"; */\n"save" = "Please save";\n// "y" = "no";\n'
            '"q"="Say \\"just\\"\\nnow";\nCFName = "App";\n')), [
            (2, "save", "Please save"), (4, "q", 'Say "just" now'),
            (5, "CFName", "App")])

    def test_po_catalogue(self):
        self.assertEqual(self.catalogue("locale/en.po", (
            'msgid ""\nmsgstr ""\n"Language: en\\n"\n\n#: a.py:3\n'
            'msgctxt "menu"\nmsgid "wait"\nmsgstr "Please wait"\n\n'
            'msgid "Just "\n"click"\nmsgstr ""\n\n'
            'msgid "%d item"\nmsgid_plural "%d items"\n'
            'msgstr[0] "%d thing"\nmsgstr[1] ""\n"%d \\"things\\""\n\n'
            '#~ msgid "old"\n#~ msgstr "old"\n')), [
            (8, "wait", "Please wait"), (10, "Just click", "Just click"),
            (16, "%d item", "%d thing"), (17, "%d item", '%d "things"')])

    def test_a_po_source_is_read_from_its_own_language_only(self):
        entry = 'msgid "Please wait"\nmsgstr ""\n'
        done = 'msgid "Save"\nmsgstr "X"\n'
        for name, text, expected in (
                ("locale/fr/LC_MESSAGES/a.po", done + entry, ["X"]),
                ("locale/en_GB/LC_MESSAGES/a.po", done + entry,
                 ["X", "Please wait"]),
                ("locale/en.po", done + entry, ["X", "Please wait"]),
                ("token/fr.po", done + entry, ["X"]),
                ("locale/a.pot", entry, ["Please wait"])):
            with self.subTest(name=name):
                self.assertEqual(
                    [row[2] for row in self.catalogue(name, text)], expected)

    def po_files(self, files):
        """The file of each string, for FILES {path: [(msgid, msgstr)]}."""
        with tempfile.TemporaryDirectory() as tmp:
            for name, entries in files.items():
                path = Path(tmp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("".join(f'msgid "{m}"\nmsgstr "{t}"\n\n' for m, t in entries), encoding="utf-8")
            inventory, findings = ui_audit.scan_writing(tmp, [])
            self.assertEqual({field for i in inventory for field in i}, {"file", "line", "kind", "key", "text"})
            self.assertEqual([f["file"] for f in findings], [i["file"] for i in inventory if "Please" in i["text"]])
            return [i["file"] for i in inventory]

    def test_a_message_that_is_the_same_in_many_languages_is_one_string(self):
        wait, done = [("Please wait", "")], [("Please wait", "Please wait")]
        for kept, others in (
                ("l/x.pot", ("l/de/LC_MESSAGES/x.po", "l/en/LC_MESSAGES/x.po", "l/pt_BR/LC_MESSAGES/x.po")),
                ("l/en/LC_MESSAGES/x.po", ("l/de/LC_MESSAGES/x.po", "l/ast/LC_MESSAGES/x.po", "l/sr@latin/LC_MESSAGES/x.po", "l/zh_TW.Big5/LC_MESSAGES/x.po")),
                ("l/de/LC_MESSAGES/x.po", ("l/fr/LC_MESSAGES/x.po",)),
                ("l/en/LC_MESSAGES/app.po", ("l/de/LC_MESSAGES/app.po", "l/fr/LC_MESSAGES/app.po")),
                ("l/my_app.pot", ("l/de/LC_MESSAGES/my_app.po",)), ("l/X.POT", ("l/de/LC_MESSAGES/x.po", "l/en/LC_MESSAGES/x.po")),
                ("w/my-plugin-en.po", ("w/my-plugin-de_DE.po",)), ("po/en.po", ("po/de.po", "po/fr.po")), ("po/x.pot", ("po/de.po",)), ("LC_MESSAGES/en.po", ("LC_MESSAGES/de.po",))):
            with self.subTest(kept):
                self.assertEqual(self.po_files({kept: wait, **{other: wait for other in others}}), [kept])
                self.assertEqual(self.po_files({kept: done, **{other: done for other in others}}), [kept])

    def test_messages_that_differ_are_each_a_string(self):
        wait = [("Please wait", "")]
        for files in ({"a/l/en/LC_MESSAGES/x.po": wait, "b/l/en/LC_MESSAGES/x.po": wait}, {"app/x.po": wait, "web/x.po": wait}, {"ui-core/x.pot": wait, "ui-docs/x.pot": wait}, {"my-blog/x.po": wait, "my-shop/x.po": wait},
                      {"my-app/x.po": wait, "my-lib/x.po": wait}, {"a/po/de.po": wait, "b/po/de.po": wait}, {"a/l/de/app.po": wait, "b/l/de/app.po": wait},
                      {"l/de/LC_MESSAGES/x.po": [("a", "Please A")], "l/en/LC_MESSAGES/x.po": [("a", "Please")]},
                      {"l/de/LC_MESSAGES/x.po": [("a", "Please")], "l/en/LC_MESSAGES/x.po": [("b", "Please")]}):
            with self.subTest(list(files)):
                self.assertEqual(self.po_files(files), list(files))
        self.assertEqual(self.po_files({"l/en.po": [("a", "Please"), ("a", "Please")], "l/de.po": [("a", "Please")]}), ["l/en.po"] * 2)

    def test_a_long_file_name_is_read_quickly(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("de/aa" + "_a" * 60 + "!.po", "aa" + "_a" * 60 + "!/x.po", "aa" + "-AA" * 60 + "!/LC_MESSAGES/x.po"):
                (Path(tmp) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(tmp) / name).write_text('msgid "a"\nmsgstr "b"\n' * 2000, encoding="utf-8")
            with linear_time.quick(5):
                ui_audit.scan_writing(tmp, [])

    def test_an_untranslated_po_plural_reads_its_source(self):
        self.assertEqual(self.catalogue("a.po", (
            'msgid "%d item"\nmsgid_plural "%d items"\n'
            'msgstr[0] ""\nmsgstr[1] ""\n')), [
            (1, "%d item", "%d item"), (2, "%d item", "%d items")])

    def test_ftl_catalogue(self):
        self.assertEqual(self.catalogue("en/main.ftl", (
            "# just = a comment\nwait = Please wait\nlogin =\n"
            "    Just sign in\n    .title = Sign in\n"
            "n = { $n ->\n    [one] One item\n   *[other] { $n } items\n"
            "}\nw = Next ->\nm =\n    {\n        $n ->\n       *[other] Many\n    }\n")), [
            (2, "wait", "Please wait"), (4, "login", "Just sign in"),
            (5, "login.title", "Sign in"), (7, "n", "One item"),
            (8, "n", "{ $n } items"), (10, "w", "Next ->"),
            (14, "m", "Many")])

    def test_a_label_inside_a_link_is_read_once(self):
        self.assertEqual(self.texts(
            "<a href='/x'><h3>Just this</h3><p>More</p></a>"), ["Just this"])

    def test_a_comment_keeps_later_line_numbers(self):
        _, findings = self.scan(ui_audit.scan_writing, "a.html",
                                "<!-- a\nb -->\n<button>Submit</button>")
        self.assertEqual([f["line"] for f in findings], [3])

    def css(self, text, name="a.css"):
        """[(line, rule)] that polish finds in one file."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / name).write_text(text, encoding="utf-8")
            return [(f["line"], f["rule"]) for f in ui_audit.scan_polish(tmp, [])]

    def test_an_outline_is_missed_only_where_nothing_else_shows_the_focus(self):
        rule = "outline-removed"
        for text in (".b{outline:none}.b:focus-visible{outline:2px solid}", ".b:focus{outline:0;box-shadow:0 0 0 2px red}", ".b:focus{outline:none;border-color:red}",
                     ".b:focus:not(:focus-visible){outline:none}", ".b{outline:none}.b:focus{background:#eee}", ".b{outline:none}.b:focus{stroke:red;stroke-width:2px}", ".x .b.c{outline:none}.b:focus-visible{outline:auto}",
                     ".b{outline:none}:focus-visible{outline:2px solid}", ".b{outline:none}*:focus-visible{outline:2px solid}", ".b{outline:none}button:focus-visible{box-shadow:0 0 1px}",
                     ".b{outline:none}:is(a,button):focus-visible{outline:auto}", ".b{outline:none;&:focus-visible{outline:auto}}", ".a,.b{outline:none;&:focus-visible{outline:auto}}",
                     ".b{outline:none}.a:focus-visible,.b:focus-visible{outline:auto}", ".s:focus-within{box-shadow:0 0 1px}.s input{outline:none}", ".s>.b{outline:none}.s:focus-within{border:1px solid}",
                     ":focus{outline:none}:focus-visible{outline:2px solid}", ":focus{outline:none}*:focus-visible{outline:2px solid}", ":host{outline:none}:host(:focus-visible){outline:auto}",
                     "@mixin f{&:focus{outline:none}&:focus-visible{outline:auto}}", "input{outline:none}input:focus-visible~.track{outline:auto}",
                     ".i{outline:none}.i:focus-visible~.track{box-shadow:0 0 1px}", ".b{outline:none}.b:focus-visible .c{outline:auto}", ".b{outline:none}.b:focus>.c{outline:auto}",
                     ".wrap .i{outline:none}.wrap:has(:focus-visible){box-shadow:0 0 1px}", ".wrap .i{outline:none}.wrap:has(.i:focus-visible){border:1px solid}",
                     ".b{outline:none}.b:is(:focus,:focus-visible){outline:auto}", ".b{outline:none}:is(.b,.c):focus-visible{outline:auto}", ".b{outline:none}:where(.c,.b):focus-visible{outline:auto}",
                     ".x{.a,.b{.c,.d{outline:none;&:focus-visible{outline:auto}}}}", ".b{outline:none;&:focus-visible{@include focus-ring;}}", ".b{outline:none;&:focus-visible{@extend %ring;}}",
                     ".b{outline:none;&:focus-visible{@apply ring-2;}}", ".b{outline:none}.b:focus{text-decoration:underline}", ".md\\:b{outline:none}.md\\:b:focus{border:1px solid}",
                     ".a.b.c{outline:none}.b.c:focus{border:1px solid}", ".a.b.c.d.e.f.g.h{outline:none}.h:focus{border:1px solid}", ".b:not(.c){outline:none}.b:focus{border:1px solid}",
                     "[tabindex='-1']:focus{outline:none}", ".b[tabindex='-1']{outline:none}", "a:active,a:hover{outline:0}", ".b{outline:none;outline:2px solid}", ".b{outline:0.5px solid}", ".b{outline-offset:0}",
                     ".b:focus::after{border:1px solid}.b{outline:none}", ".b{outline:none}@media print{.b:focus-visible{outline:auto}}", "$outline: none;"):
            with self.subTest(text):
                self.assertEqual(self.css(text, "a.scss"), [])
        for text, name in ((".b{outline:none}", ".b"), (".b{ OUTLINE : 0 !important }", ".b"), (".b:focus{outline:none}", ".b:focus"), (".b:focus{outline:none;box-shadow:none}", ".b:focus"),
                           (".b:focus{outline:none;border:0;color:red}", ".b:focus"), (".b:focus{outline:none;border-color:transparent}", ".b:focus"),
                           (".b{outline:none;box-shadow:0 0 1px}", ".b"),
                           (".b{outline:0 solid red}", ".b"), (".b{outline:0 none #000}", ".b"), (".b{outline:none medium}", ".b"), (".b{outline:none}.b:focus{outline:0 solid red}", ".b"),
                           (".b:focus{outline:none;@include transition(border-color .2s)}", ".b:focus"), (".b:focus{outline:none;border:0 solid red}", ".b:focus"),
                           (".md\\:b{outline:none}.md\\:c:focus{border:1px solid}", ".md\\:b"), (".b:focus{outline:none;border-collapse:collapse;background-size:1px}", ".b:focus"),
                           (".b{outline:0 none}", ".b"), (".b{outline:none 0 !important}", ".b"), (".b{outline:0 solid}", ".b"), (".b:focus{outline:0 none;color:#fff}", ".b:focus"),
                           (".b{outline:none}.b:focus{outline:0 none}", ".b"), (".b:focus{outline:none;border:0 none}", ".b:focus"), (".b:focus{outline:none;background:0 0}", ".b:focus"),
                           (".b:focus{outline:none;box-shadow:0 0 0 0 transparent}", ".b:focus"), (".b:focus{outline:none;outline-offset:2px;border-top-left-radius:4px}", ".b:focus"),
                           (".b:focus{outline:none;border:1px solid transparent;border-color:inherit}", ".b:focus"), (".b:focus{outline:none;@apply outline-none;}", ".b:focus"),
                           (":focus:not([tabindex='-1']){outline:none}", ":focus:not([tabindex='-1'])"), (".b:not([tabindex='-1']):focus{outline:none}", ".b:not([tabindex='-1']):focus"),
                           ("[tabindex='-1'] .b{outline:none}", "[tabindex='-1'] .b"), (".m:active .b{outline:none}", ".m:active .b"), (".b:focus:hover{outline:none}", ".b:focus:hover"),
                           (".b{outline:none}.b:not(:focus){border:1px solid}", ".b"), (".b:not(.c){outline:none}.c:focus{border:1px solid}", ".b:not(.c)"), (".b{outline:none}.c:focus-visible{outline:auto}", ".b"), (".b{outline:none}.b.c:focus-visible{outline:auto}", ".b"),
                           (".b{outline:none}.b:focus-visible{outline:none}", ".b"), (".b,.c{outline:none}.b:focus{outline:auto}", ".b,.c"), (".a{.b{outline:none}}", ".b"),
                           (".s .b{outline:none}.t:focus-within{border:1px solid}", ".s .b"), (".b{outline:none}.s:focus-within{border:1px solid}", ".b"), ("a,a:hover{outline:0}", "a,a:hover")):
            with self.subTest(text):
                found = self.scan(ui_audit.scan_polish, "a.scss", text)
                self.assertEqual({f["rule"] for f in found}, {rule})
                self.assertEqual(found[0]["detail"], f"selector '{name}' removes the outline, and nothing else shows the focus")
        page = "<style>\n.b{outline:none}\n.c{outline:none}.c:focus-visible{outline:auto}\n</style>\n"
        self.assertEqual(self.css(page, "a.html"), [(2, rule)])
        # What is no rule of a style sheet is judged by the file.
        for text, name in (("<i style='outline: none'>", "a.html"), ("const B = styled.b`outline: none;`", "a.jsx"), (".b\n  outline: none\n", "a.sass")):
            with self.subTest(text):
                self.assertEqual([r for _, r in self.css(text, name)], [rule])
                self.assertEqual(self.css(f"{text}\n.c:focus-visible\n", name), [])

    def test_a_hover_style_that_only_repaints_is_not_a_finding(self):
        for body in ("color:red", "background:#eee;border-color:var(--a, #{$b})", "BACKGROUND-COLOR : red !important ; Box-Shadow:0 1px 2px #0003",
                     "text-decoration:underline;cursor:pointer;transition:none", "fill:red;stroke:red;filter:brightness(1.1);outline:1px solid",
                     "opacity:.8", "opacity: 80%", "transform:translateY(-2px)", "transform:translate(1px, -2px) scale(1.02)", "transform:scale(.98)",
                     "transform:translate3d(0, -12px, 0) rotate(180deg)", "transform: translateY(-.5px)",
                     "border:1px solid red;border-bottom-color:red", "-webkit-filter:none;-moz-box-shadow:none", "/* display:block */color:red", "", "&::after{color:red}", "@media print{color:red}"):
            with self.subTest(body):
                self.assertEqual(self.css(f".b:hover{{{body}}}", "a.scss"), [])
        for body in ("display:block", "color:red;visibility:visible", "opacity:1", "opacity:0", "opacity: 100%", "transform:none", "transform:translateX(0)", "transform:translate(0, 0px)", "transform:translateY(-2px) translateX(0)", "transform:scale(1)", "transform:scale(1.5)", "transform:scale(1.2)", "transform:scale(.5)",
                     "opacity:.05", "background:image-set('a.png' 1x)", "background-image:cross-fade(a, b)",
                     "transform:translateX(-100%)", "transform:translateY(-40px)", "max-height:20em", "left:0", "content:'x'", "width:auto", "background:url(x.png)", "--open:1",
                     "@include show", ".show();", "@apply block", "color:red;.tip{display:block}", ".tip{.i{display:block}color:red}", "animation:show 1s", "clip-path:none"):
            with self.subTest(body):
                self.assertEqual(self.css(f".b:hover{{{body}}}", "a.scss"), [(1, "hover-without-focus")])
        # What the file hides, a hover style may bring back.
        for hidden, body in (("opacity:0", "opacity:.9"), ("opacity: 0.0 !important", "opacity:90%"), ("color:transparent", "color:red"), ("fill: transparent", "fill:red"),
                             ("color:rgba(#fff, 0)", "color:#333"), ("color:rgba(var(--rgb), 0)", "color:#333"), ("color:rgb(var(--rgb) / 0)", "color:#333"),
                             ("color:hsla(0, 0%, 0%, 0)", "color:#333"), ("color:oklch(1 0 0 / 0)", "color:#333"), ("opacity:5%", "opacity:.9"), ("filter:grayscale(1) blur(2px)", "filter:none"),
                             ("background:#222;color:#222 !important", "background:#fff"), ("background-color:#222;color:#222", "background-color:red"),
                             ("transform:scaleX(0)", "transform:translateX(5px)"), ("transform:scale(0, 0)", "transform:translateX(5px)"),
                             ("opacity:.01", "opacity:.9"), ("stroke:none", "stroke:red"), ("color:rgba(255, 255, 255, 0)", "color:#fff"), ("COLOR:#FFF0", "color:red"),
                             ("color:rgb(0 0 0 / 0%)", "color:red"), ("color:#00000000", "color:red"), ("filter:blur(6px)", "filter:none"), ("filter: opacity(0)", "filter:none"),
                             ("-webkit-filter:blur(6px)", "filter:none"), ("transform:scale(0)", "transform:scale(1.05)"), ("transform:translateX(-100%)", "transform:translateX(5px)"),
                             ("transform:rotateY(90deg)", "transform:rotate(0deg)"), ("background:#222;color:#222", "color:#fff"), ("color:#222;x:y;background-color: #222", "color:#fff")):
            with self.subTest(hidden):
                self.assertEqual(self.css(f".b i{{{hidden}}}\n.b:hover i{{{body}}}"), [(2, "hover-without-focus")])
        for hidden in ("background-color:transparent", "opacity:.5", "opacity:0.55", "color:#f00", "color:#ffee00", "color:rgba(0,0,0,.5)", "color:rgb(0,0,0)", "color:rgba(#fff, .5)", "color:rgb(var(--rgb) / 50%)", "opacity:50%", "transform:scale(0.5)",
                       "filter:grayscale(1)", "transform:translate(-50%, -50%)", "background:#222;color:#fff", "color:#222}i{background:#222"):
            with self.subTest(hidden):
                self.assertEqual(self.css(f".b{{{hidden}}}.b:hover{{color:red;opacity:.9;filter:none;transform:scale(1.02)}}"), [])

    def test_a_hover_style_is_matched_with_the_focus_style_of_the_same_file(self):
        hover = "hover-without-focus"
        for text in (".b:hover{x:y}\n.b:focus-visible{x:y}", ".b:focus{x:y}.b:hover{x:y}",
                     ".b:hover:not(:disabled){x:y}.b:focus-visible{x:y}", "a:hover, a:focus{x:y}",
                     ".c:hover .t{x:y}\n.c:focus-within  .t{x:y}", "a:hover,b:hover{x:y}b:focus,a:focus{x:y}",
                     "@media (hover:hover){a:hover{x:y}}a:focus{x:y}", ".c{&:hover{x:y}&:focus-within{x:y}}",
                     ".c{.t{&:hover{x:y}}}.c .t:focus{x:y}", ".a,.b{&:hover{x:y}@media print{&:focus{x:y}}}",
                     ".a-#{$n}{&:hover{x:y}}.a-#{$n}:focus{x:y}", ":global(.b:hover){x:y}:global(.b:focus){x:y}",
                     ".b:is(:hover,:active){x:y}.b:is(:focus-visible,:active){x:y}", ".b:not(:hover){x:y}", ".b::before:HOVER{x:y}.b:focus{x:y}",
                     ".a{b,i{&:hover{x:y}}}.a{b,i{&:focus{x:y}}}", ".b:hover:not(:is(.x,.y)){x:y}.b:focus{x:y}",
                     "@media (hover:hover){.b{x:y}}", ".b{@at-root .c:hover{x:y}}.c:focus{x:y}"):
            self.assertEqual(self.css(text, "a.scss"), [], text)
        for text, line in ((".b:hover{x:y}\n.c:focus{x:y}", 1), ("i{x:y}\n\n  .b:hover{x:y}", 3), ("a:hover,\nb:hover{x:y}a:focus{x:y}", 1),
                           (".c:hover .t{x:y}.c .t:focus{x:y}", 1), (".a{&:hover{x:y}}\n.b{&:focus{x:y}}", 1),
                           (".a{x:y; // it {\n  &:hover{x:y}\n  w:z /* } */}", 2), ("@import 'x';\na:hover{x:y}", 2),
                           (":global(.b:hover){x:y}", 1), (":deep(.b:hover){x:y}", 1), (":host(:hover) .a{x:y}", 1), ("::slotted(a:hover){x:y}", 1),
                           (".a:is(:hover,:active){x:y}", 1), (".a:has(.b:hover){x:y}", 1), (":global(.b):hover{x:y}:global(.c):focus{x:y}", 1),
                           (":is(.a,.b):hover{x:y}:is(.c,.d):focus{x:y}", 1), (".md\\:a:hover{x:y}.md\\:b:focus{x:y}", 1),
                           (".a-@{n}:hover{x:y}.a-@{m}:focus{x:y}", 1), ("@{b}:hover{x:y}", 1), (".b{@at-root .c:hover{x:y}}", 1), (".b{@nest .c &:hover{x:y}}", 1),
                           (".n{a,b{c,d{e,f{&:hover{x:y}}}}}.o{a,b{c,d{e,f{&:focus{x:y}}}}}", 1),
                           (".a:hover{@media (hover:hover){x:y}}", 1), (".a{x:y}// it's {\n.b:hover{x:y}", 2), (".a{x:y}/* it's { */\n.b:hover{x:y}", 2),
                           (f"{'.long, ' * 500}.z:hover{{x:y}}", 1), (f"{'.long, ' * 500}.z{{&:hover{{x:y}}}}", 1),
                           (".a,.b{&:hover{x:y}}.a,.b:focus{x:y}", 1), (".a:hover{b{x:y}c:focus{x:y}}", 1)):
            self.assertEqual(self.css(text, "a.scss"), [(line, hover)], text)

    def test_a_disabled_control_needs_no_focus_style(self):
        for text in ("select[disabled]:hover{x:y}", ".b:disabled:hover{x:y}", ".b:hover:disabled{x:y}", "p .b[disabled='']:hover::after{x:y}", "a,.b[disabled]:hover{x:y}",
                     ".b:DISABLED:hover i{x:y}", ".b{&[disabled]{&:hover{x:y}}}", "a-b[disabled]:hover{x:y}", ".a[disabled]:hover{x:y}", "#a[a]:disabled:hover{x:y}", ".a-a[disabled]:hover{x:y}", ".b:HOVER:disabled:not(:active){x:y}", ".b:hover[disabled],.c:hover{x:y}.c:focus{x:y}"):
            self.assertEqual(self.css(text, "a.scss"), [], text)
        for text in (".b:not(:disabled):hover{x:y}", ".b:hover:not([disabled]){x:y}", ".b[aria-disabled=true]:hover{x:y}", ".b.disabled:hover{x:y}",
                     "fieldset:disabled .b:hover{x:y}", ".b[disabled]+.c:hover{x:y}", ".b[disabled]:hover,.c:hover{x:y}", ".b\\:disabled:hover{x:y}",
                     "a[disabled]:hover{x:y}", ".c > a.b:hover[disabled]{x:y}", "summary[disabled]:hover{x:y}", "a .b[disabled]:hover{x:y}", "a{&[disabled]:hover{x:y}}", "a,button{&[disabled]:hover{x:y}}",
                     ":is(a,button)[disabled]:hover{x:y}", "a[title='x y'][disabled]:hover{x:y}", "A:disabled:hover{x:y}", ".x>a[disabled]:hover{x:y}",
                     ".b:is(:hover:disabled,.d:hover){x:y}", ".b:disabled:hover~.c:hover{x:y}", ".b:hover:disabled-x{x:y}", ".b[disabled] .c\\:hover:hover{x:y}",
                     ".b:is(:disabled,.c):hover{x:y}", ".b:has(:disabled):hover{x:y}", ".b:hover>i[disabled]{x:y}", ".b[disabled-x]:hover{x:y}"):
            self.assertEqual(self.css(text, "a.scss"), [(1, "hover-without-focus")], text)

    def test_only_a_height_that_holds_text_in_is_a_clipped_one(self):
        for body in ("line-height:20px;overflow:hidden", "min-height:20px;overflow:hidden", "height:20px;overflow-x:hidden",
                     "height:auto;overflow:hidden", "--height:20px;overflow:hidden", "height:20px", "height:1px;overflow:hidden", "height:.01em;overflow:hidden"):
            self.assertEqual(self.css(f".a{{{body}}}"), [], body)
        for body in ("height:20px;overflow:hidden", "overflow-y:hidden;HEIGHT : 1.5em", "max-height:.5rem;overflow:hidden",
                     "height:20px;b{x:y}overflow:hidden"):
            self.assertEqual(self.css(f"i{{x:y}}\n.a{{{body}}}"), [(2, "fixed-height-clipped")], body)

    def test_a_string_or_address_in_css_is_no_part_of_it(self):
        for text in ('a[href="x;y"]:hover{x:y}', "a[t='{']:hover{x:y}"):
            found = self.scan(ui_audit.scan_polish, "a.css", text)
            self.assertEqual([f["detail"] for f in found], [f"selector '{text[:-5]}' styles :hover without :focus"])
        for value in ("url( //x.com/a.png)", "url(//x.com/a.png)", "url(data:a;b,{)", '"//"', '"/*"', "url('//x')"):
            self.assertEqual(self.css(f"i{{a:b}}\n.a{{b:{value};height:20px;overflow:hidden}}"), [(2, "fixed-height-clipped")], value)

    def test_css_set_as_html_on_a_style_element_is_read(self):
        css = ".b:hover{x:y}\n.c > i{height:20px;overflow:hidden}${more}"
        page = "a = <p>\n<style dangerouslySetInnerHTML={{ __html: `\n%s` }} />\n<i>{b ? {c: 1} : {}}</i></p>"
        self.assertEqual(self.css(page % css, "a.jsx"), [(3, "hover-without-focus"), (4, "fixed-height-clipped")])
        for given in ("<style dangerouslySetInnerHTML={{__html: css}} />", "<style />", '<style media="(width > 3px)" />'):
            self.assertEqual(self.css(given + "\n{x}.b:hover{x:y}", "a.jsx"), [], given)
        self.assertEqual(self.css('<style media="(width > 3px)">\n.b:hover{x:y}</style >.c:hover{x:y}', "a.html"), [(2, "hover-without-focus")])
        self.assertEqual(self.css("<style>\n.b:hover{x:y}", "a.html"), [(2, "hover-without-focus")])

    def test_every_way_to_put_css_in_a_style_element_is_read(self):
        css = ".b:hover{x:y} .c > i{height:20px;overflow:hidden}"
        both = [("hover-without-focus", ".b:hover"), ("fixed-height-clipped", ".c > i")]
        for page in ('<style dangerouslySetInnerHTML={{ __html: "%s" }} />', "<style dangerouslySetInnerHTML={{'__html': '%s'}}></style>",
                     "<style nonce={n} dangerouslySetInnerHTML={{__html: css`%s`}}/>", "<style children={`%s`} />", '<style>{"%s"}</style>',
                     "<style>\n{'%s'}\n</style>", "<style jsx global>{`%s`}</style>", "<style>{css`%s`}</style>", "<style>{String.raw(`%s`)}</style>",
                     "<script>a = '<style>'</script><style>%s</style>", "<script src=a /><style>%s</style>", "<script>\n<style>%s</style>", "<style>%s</style>",
                     "<style <%%= nonce_attr %%>>%s</style>", "<style nonce=<%%= a > b %%>>%s</style>", "<style <?= $a->b ?>>%s</style>",
                     "<style {%% if a > 1 %%}x{%% endif %%}>%s</style>", "<style media='(width > 3px)' lang=\"a>b\">%s</style>", "<STYLE>%s</STYLE >",
                     "<style type=text/css>%s", "<style nonce={a/b}>%s</style>",
                     "<Script src='a' onLoad={() => go()} />\n<style>{`%s`}</style><Script>{`x`}</Script>", "<style onLoad={() => go()}>%s</style>",
                     "useRef<Script>(null)\n<style>%s</style><script></script>", '<p title="<script>">x</p><style>%s</style><script></script>',
                     "// the <style> tag\n<style>%s</style>", "<style onLoad={() => go()} dangerouslySetInnerHTML={{__html: '%s'}}/>",
                     '<style>{dark && "%s"}</style>', '<style>{dark ? "%s" : ""}</style>', "<style>{[\n'%s'].join('')}</style>",
                     "<style>{/* it's */ '%s'}</style>", "<style media=a/>%s</style>", "<style>{`i{x:y}` + '%s'}</style>", "<style>{`i{x:y}`}{\"%s\"}</style>",
                     "<style>{dark ? `i{x:y}` : '%s'}</style>", "<style>{'i{x:y}' + `%s` + 'i{x:y}'}</style>", "<style>{`i{x:y}` + '%s' + `i{x:y}`}</style>",
                     "<style dangerouslySetInnerHTML={{__html: `i{x:y}` + '%s'}} />", "<style dangerouslySetInnerHTML={markup(`%s`)} />",
                     "<style dangerouslySetInnerHTML={a ? {__html: `%s`} : undefined} />", "<style {...{dangerouslySetInnerHTML: {__html: '%s'}}} />",
                     "<style>{t === 'dark' ? `%s` : ``}</style>", "<style>{`${a ? '}' : `i{${b}}`}%s`}</style>", "<style>{// it's\n`%s`}</style>",
                     "<script>a = '<style>.q{'</script><style>%s</style>", "<p>a <style> { tag</p><style>%s</style>", "<style-guide>it's { </style-guide><style>%s</style>", "<style nonce={a > b ? {c: '}'} : 2}>%s</style>",
                     "<style>{/* c */}{'%s'}</style>", "<style>{/* c */}%s</style>", "<style>{'i{x:y}\\n%s'}</style>",
                     "<style>{'i{content:\\'}\\'}%s'}</style>", "<style set:html={`%s`}></style>",
                     "<style>{`${a ? `i{}` : ''}%s`}</style>", "<style>{% block a %}%s{% endblock %}</style>".replace("{% ", "{%% ").replace(" %}", " %%}"), "<style title=it's>%s</style>", "<style {%% if a < 1 %%}>%s</style>"):
            with self.subTest(page):
                found = self.scan(ui_audit.scan_polish, "a.html", page % css + "\n<i>.z:hover{x:y}</i>"
                                  if "</" in page.lower() or "/>" in page else page % css)
                self.assertEqual([(f["rule"], f["detail"].split("'")[1]) for f in found], both)

    def test_css_joined_from_strings_is_read(self):
        page = "<style>{'.a{x:y}' +\n'.b:hover{x:y}' +\n'.c' + '{height:20px;overflow:hidden}'}</style>"
        found = self.scan(ui_audit.scan_polish, "a.jsx", page)
        self.assertEqual([(f["line"], f["detail"].split("'")[1]) for f in found], [(2, ".b:hover"), (3, ".c")])

    def test_a_hostile_stylesheet_is_read_quickly(self):
        for text in ("a{overflow:hidden;height:" + "1" * 50000, "a{" * 20000, "&:hover{" * 20000 + "}" * 20000, "a /*" * 20000,
                     "url(" * 20000, "a{opacity:" + "0" * 50000 + "x}", "a:hover{opacity:" + "0" * 50000 + "x}", ".a{outline:none}" * 9000 + "".join(f".b{n}:focus{{border:1px}}" for n in range(9000)), "a.b" * 20000 + "{outline:none}",
                     "[tabindex=-1]" * 20000 + " b{outline:none}", "[tabindex=-1" * 20000 + " b{outline:none}",
                     ":hover" * 20000 + " b{outline:none}", "(" * 20000 + "a:focus{outline:none}", ".a " * 20000 + "{outline:none}", ".a," * 20000 + "a{outline:none}", "a{" + "outline:none;" * 20000, "a{" + "transform:" * 20000, "a{" + "filter:blur" * 20000, "a{color:" + "rgb(0,0,0," * 20000,
                     "a{scale(" + "0" * 50000, "a{transform:scale(" + " " * 50000, "a{" + "color:red;" * 20000, "a:hover{transform:" + "translate(1px) " * 20000 + "x}", "&&{" * 20000 + "}" * 20000, "a:hover," * 20000 + "{}", "a:hover" + "[disabled=" * 20000 + "{}", "<style " * 20000, "<style <%" * 20000, "<style `" * 20001, "<script " * 20000, "<script>" * 20000, "<style>" * 20000,
                     "<style =>" * 20000, "<style {" + "{}" * 20000, "<style " + "{" * 20000, "<style" + " {% %}" * 20000, "<style>{'" * 20000, "<style>{" + "`${" * 20000, "<style>{" + "`${`" * 20000, "<style>{" + "`" * 20001, "<style a=" * 20000):
            for name in ("a.scss", "a.html"):
                with self.subTest(text=text[:20], name=name), linear_time.quick(5):
                    self.css(text, name)

    def test_a_selector_is_shown_as_written_on_one_line(self):
        found = self.scan(ui_audit.scan_polish, "a.scss", ".a-#{$n} b,\n  i:hover{x:y}")
        self.assertEqual([f["detail"] for f in found], ["selector '.a-#{$n} b, i:hover' styles :hover without :focus"])
        for before in ("// it's {\n", "i{x:y}// it's {\n", "@import 'x';// it's {\n", "/* it's { */"):
            found = self.scan(ui_audit.scan_polish, "a.scss", before + ".b:hover{x:y}")
            self.assertEqual([f["detail"] for f in found], ["selector '.b:hover' styles :hover without :focus"], before)

    def test_no_transition_is_no_motion(self):
        for value in ("none", "none !important", "0s", "0", "0ms", "none 0s"):
            self.assertEqual(self.css(f".a{{transition:{value}}}\n.b{{transition : {value};}}"), [], value)
        self.assertEqual(self.css("@keyframes a{from{x:y}}"), [(1, "missing-reduced-motion")])
        for value in ("all 1s", "none, color 1s", "0.2s"):
            self.assertEqual(self.css(f".a{{transition:{value}}}"), [(1, "missing-reduced-motion")], value)

    def test_a_page_is_judged_by_its_style_elements(self):
        page = "<script>if (x) { a = {b: 1} }</script>\n<style>\n.b:hover{x:y}\n</style>\n<p>\n<style jsx>{`\n  a:hover{x:y}\n`}</style>"
        self.assertEqual(self.css(page, "a.html"), [(3, "hover-without-focus"), (7, "hover-without-focus")])
        self.assertEqual(self.css(page + "<style>.b:focus,a:focus{x:y}</style>", "a.html"), [])

    def test_a_viewport_that_locks_zoom_with_a_zero_is_found(self):
        for value, found in (("user-scalable=0", 1), ("user-scalable=no", 1), ("maximum-scale=1", 1), ("user-scalable=1", 0)):
            self.assertEqual(len(self.css(f'<meta name="viewport" content="width=device-width, {value}">', "a.html")), found, value)

    def test_polish_judges_no_attribute_it_cannot_see(self):
        for source in ("<img {...props} />", "<img src={u} {alt}>",
                       "<img :src='u' v-bind='attrs'>",
                       "<div {...bind} onClick={go}>x</div>",
                       "// <img src='old.png'>", "<!-- <img src=x> -->",
                       "{/* <img src='x'> */}"):
            with self.subTest(source=source):
                self.assertEqual(
                    self.scan(ui_audit.scan_polish, "a.svelte", source), [])

    def test_polish_still_reports_beside_other_braces(self):
        for source in ("<img {src}>", "<img src={{...a}} />",
                       "<input accept='image/*' /><img src='a.png' />"
                       "<i title='*/' />"):
            with self.subTest(source=source):
                self.assertEqual([f["rule"] for f in self.scan(
                    ui_audit.scan_polish, "a.svelte", source)],
                    ["img-missing-alt"])

    def test_a_commented_css_rule_is_not_judged(self):
        self.assertEqual(self.scan(ui_audit.scan_polish, "a.css",
                                   "/* a { outline: none } */\n"), [])

    def test_a_scan_that_finds_no_file_to_read_is_a_problem(self):
        reads = {"polish": ".tsx", "patterns": ".ts", "writing": ".po"}
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("README.md", "ios/View.swift", "lib/a.ts", "node_modules/x/a.html", "package.json", "web/a.html", "web/data.json", "empty/a.html"):
                write(Path(tmp) / name, "{}" if name.endswith(".json") else "")
            for mode, suffix in reads.items():
                for args, where in ((("ios",), "ios"), (("ios", "node_modules/x/none"), "ios, node_modules/x/none"), (("lib",), "lib" if mode == "polish" else None),
                                    (("empty",), None), (("ios", "web"), None), (("ios/View.swift",), None), ((), None)):
                    (Path(tmp) / "node_modules/x/none").mkdir(exist_ok=True)
                    with self.subTest(mode=mode, args=args):
                        code, unread, out = self.audit(mode, tmp, *args)
                        self.assertEqual((code, len(unread)), (1, 1) if where else (0, 0))
                        if where:
                            self.assertIn(f"ui-audit: nothing was checked: no file in {where} is of a kind that {mode} mode reads (", out)
                            self.assertRegex(out, rf"\{suffix}[,)]")
                with self.subTest(mode=mode, root="ios"):
                    self.assertIn("nothing was checked: no file in the root is of a kind", self.audit(mode, f"{tmp}/ios")[2])
            write(Path(tmp) / "go/package.json", "{}")
            write(Path(tmp) / "go/data.json", "{}")
            for args in (("go",), ("go/data.json",)):
                code, _unread, out = self.audit("writing", tmp, *args)
                self.assertEqual(code, 1)
                self.assertIn("; .json only where the path has i18n, locale, lang, messages or strings in it)", out)
            out = self.audit("polish", tmp, "ios")[2]
            self.assertNotIn(".ts,", out)
            self.assertNotIn(".json", out)
            self.assertIn("(.astro, .css, ", out)

    def test_a_patterns_page_that_was_read_is_not_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / "ios/View.swift", "")
            page = Path(tmp) / "docs/ux-patterns.md"
            for text, found in ((b"See `ios/View.swift`.\n", (0, [])), (b"See `ios/Gone.swift`.\n", (1, [])),
                                (b"", (1, ["nothing was checked"])), (b"\xe9", (1, ["cannot read docs/ux-patterns.md"]))):
                page.parent.mkdir(exist_ok=True)
                page.write_bytes(text)
                with self.subTest(text=text):
                    self.assertEqual(self.audit("patterns", tmp)[:2], found)
                    self.assertEqual(self.audit("patterns", tmp, "ios")[:2], found)

    def test_a_missing_path_is_an_error_not_a_clean_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ("polish", "patterns", "writing"):
                with self.subTest(mode=mode):
                    self.assertEqual(
                        cli_contract.capture(ui_audit.main, ["--mode", mode, tmp, "srcc"]),
                        (2, "ui-audit: srcc does not exist\n"))
            self.assertEqual(
                cli_contract.capture(ui_audit.main,
                                     ["--mode", "writing", tmp, "--glossary", "no.md"]),
                (2, "ui-audit: no.md does not exist\n"))

    def test_bad_usage_exits_2(self):
        code, out = cli_contract.capture(ui_audit.main, [])
        self.assertEqual(code, 2)
        self.assertIn("ui-audit: usage:", out)


if __name__ == "__main__":
    unittest.main()
