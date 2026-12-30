"""The interface signals that tools/review_preflight.py finds removed."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import linear_time  # noqa: E402
import review_preflight as rp  # noqa: E402
from review_repo import Repo, git, init_repo, write  # noqa: E402


class TestInterface(Repo, unittest.TestCase):
    def test_a_dropped_ui_signal_is_found_from_a_subfolder(self):
        root = self._repo()
        write(root / "app/web/a.tsx", "<b/>\n")
        found = "review-preflight: interface signal removed in app/web/a.tsx: 'aria-label'"
        for start in (root, root / "app", root / "app/web"):
            with self.subTest(start=start.name):
                self.assertIn(found, rp.run("HEAD", root=start)[1])
        git(root, "commit", "-am", "drop")
        self.assertEqual(rp.run("HEAD~1", root=root / "app", committed_only=True)[1], [found])

    def test_a_ui_file_taken_out_of_git_keeps_what_is_on_disk(self):
        for name in ("app/web/a.tsx", "app/web/é a.tsx", "a.tsx"):
            for start in (".", "app", "docs"):
                with self.subTest(name=name, start=start):
                    root = self._repo()
                    found = f"review-preflight: interface signal removed in {name}: 'aria-label'"
                    write(root / name, '<a Aria-Label="x">\r\n<b/>\r\n')
                    write(root / "app/b.py", "x = 'aria-label'\n")
                    git(root, "add", ".")
                    git(root, "commit", "--allow-empty", "-m", "a")
                    git(root, "rm", "-q", "--cached", name, "app/b.py")
                    self.assertEqual(rp.run("HEAD", root=root / start)[1], [])
                    write(root / name, "<b/>\n")
                    self.assertEqual(rp.run("HEAD", root=root / start)[1], [found])
                    (root / name).unlink()
                    self.assertEqual(rp.run("HEAD", root=root / start)[1], [found])

    def test_a_ui_file_taken_out_of_git_is_compared_however_it_is_written(self):
        root = self._repo()
        page, line = root / "app/web/a.tsx", b'<a aria-label="caf\xe9">'
        found = ["review-preflight: interface signal removed in app/web/a.tsx: 'aria-label'"]
        page.write_bytes(line + b"\n")
        git(root, "commit", "-am", "latin-1")
        git(root, "rm", "-q", "--cached", "app/web/a.tsx")
        for data, said in ((line, []), (b"\xef\xbb\xbf\t" + line + b" \r\n", []), (b"", found), (b"\0\xff", found),
                           (line.replace(b"caf", b"tea"), found)):
            for ignored in ("", "*.tsx\n"):
                with self.subTest(data=data, ignored=ignored):
                    page.write_bytes(data)
                    write(root / ".gitignore", ignored)
                    self.assertEqual(rp.run("HEAD", root=root)[1], said)
        page.unlink()
        write(page, '<a aria-label="x">\n')
        git(root, "add", "-f", "app/web/a.tsx")
        git(root, "commit", "-m", "utf-8")
        git(root, "rm", "-q", "--cached", "app/web/a.tsx")
        page.write_bytes('<a aria-label="x">\n'.encode("utf-16"))
        self.assertEqual(rp.run("HEAD", root=root)[1], [])
        real = Path.read_bytes

        def read_bytes(path):
            if path.name == "a.tsx":
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)
        with mock.patch.object(Path, "read_bytes", read_bytes):
            model, problems, _ = rp.run("HEAD", root=root)
        self.assertEqual(problems, [])
        self.assertIn("removed interface signals not checked: app/web/a.tsx cannot be read: [Errno 13]",
                      [note.split("] ")[0] + "]" for note in model["not_checked"]])

    def test_an_edited_line_that_keeps_its_signal_removed_none(self):
        kept = [
            ('#a:hover { color: var(--t) }', '#a:hover, #a:focus-visible { color: var(--t) }'),
            ('a { color: var(--a) }', 'a { color: var(--a, #fff) }'),
            ('a { margin-inline: 1px }', 'a { margin-inline: 2px }'),
            ("<a :aria-label='t(\"a\")'>", "<a class='b' :aria-label='t(\"a\")'>"),
            ('<a aria-label={t("go")}>', '<Link aria-label={t("go")}>'),
            ('@media (prefers-reduced-motion: reduce) {', '@media (prefers-reduced-motion: reduce) and (width > 1px) {'),
            ('<a class="focus-visible:outline-2 p-1">', '<a class="p-2 focus-visible:outline-2">'),
            ('<a aria-label="Go">x</a>', '<a\n  class="b"\n  aria-label="Go">x</a>'),
            ('<img alt="">', '<img class="a" alt="">'),
            ('<input alt="a">', '<input accept="image/*" alt="a">'),
            ('a:focus-visible { top: 0 }', 'a:hover, a:focus-visible { top: 0 }'),
            ('<a aria-label=\n"Go">', '<b aria-label=\n"Go">'),
            ('<a aria-label="Go">', '<a aria-label=\n"Go">'),
            ('<i tabindex="-1" />', '<b tabindex="-1" />'),
            ('a { outline: none }', 'b { outline: none }'),
            ('<a aria-label="a">\n<a aria-label="b">', '<b aria-label="b">\n<b aria-label="a">'),
        ]
        lost = [
            ('<a aria-label="Go">', '<a>', "aria-label"),
            ('<a aria-label="Go">', '<a aria-label="">', "aria-label"),
            ("<a aria-label='Go'>", "<a aria-label={''}>", "aria-label"),
            ('<img alt="Logo">', '<img alt="">', "alt="),
            ('<img alt="Logo">', '<img alt>', "alt="),
            ('<i tabindex="0" />', '<i tabindex="-1" />', "tabindex"),
            ('<i tabIndex={0} />', '<i tabIndex={-1} />', "tabindex"),
            ('a { outline: 2px solid }', 'a { outline: 0 }', "outline"),
            ('a { color: var(--a); fill: var(--b) }', 'a { color: var(--a); fill: red }', "var(--"),
            ('a { outline: 2px solid }', 'a { outline-width: 0 }', "outline"),
            ('a { outline: 2px solid }', 'a { outline-offset: 2px }', "outline"),
            ('a { outline: 2px solid }', '/* a { outline: 2px solid } */', "outline"),
            ('<a aria-label="Go">', '{/* <a aria-label="Go"> */}', "aria-label"),
            ('a:focus-visible {\n  top: 0;\n}', '/* a:focus-visible {\n  top: 0;\n} */', ":focus-visible"),
            ('<a aria-label="Go">\n<X/>\n</a>', '{/* <a aria-label="Go">\n<X/>\n</a> */}', "aria-label"),
            ('<img alt="Go">\n<hr>\n', '<!-- <img alt="Go">\n<hr>\n-->', "alt="),
            ('a:focus-visible { box-shadow: 0 0 2px }', 'a:focus-visible { box-shadow: none }', ":focus-visible"),
            ('a:focus-visible { box-shadow: 0 0 2px }', 'a:focus-visible { }', ":focus-visible"),
            ('a:focus-visible, a:hover { top: 1px }', 'a:focus-visible, a:hover { }', ":focus-visible"),
            ('a:is(:focus-visible, :hover) { top: 1px }', 'a:is(:focus-visible, :hover) { top: 0 }', ":focus-visible"),
            ('<li><a aria-label="Go">\n<X/>\n</a>', '<li><!-- <a aria-label="Go">\n<X/>\n</a> -->', "aria-label"),
            ('b{}a:focus-visible {\n  top: 0;\n}', 'b{}/* a:focus-visible {\n  top: 0;\n} */', ":focus-visible"),
            ('@media (prefers-reduced-motion: reduce) { a { animation: none } }', '@media (prefers-reduced-motion: reduce) { }', "prefers-reduced-motion"),
            ('@media (prefers-reduced-motion: reduce) {', '@media (prefers-reduced-motion: no-preference) {', "prefers-reduced-motion"),
            ('<a lang="en">', '<a lang="">', "lang="),
            ("<a dir='rtl'>", "<a dir=''>", "dir="),
            ('<a [attr.aria-label]="go">', '<a [attr.aria-label]="">', "aria-label"),
            ('<a aria-label="Go">', '  // <a aria-label="Go">', "aria-label"),
            ('<a aria-label=\n"Go">', '<a>', "aria-label"),
            ('<a aria-label="Go">', '<!-- <a aria-label="Go"> -->', "aria-label"),
            ('<a aria-label="Go">', '<a aria-label={undefined}>', "aria-label"),
            ('<a aria-label="Go">', '<a data-aria-label="Go">', "aria-label"),
            ('<html lang="en">', '<html><a hreflang="en">', "lang="),
            ('<a class="focus-visible:outline-2">', '<a class="focus-visible:outline-none">', "outline"),
            ("<a style={{ outline: '1px' }}>", "<a style={{ outline: 'none' }}>", "outline"),
            ('.a:focus-visible { top: 0 }', '.b:focus-visible { top: 0 }', ":focus-visible"),
            ('<img alt="A">', '<img>\n<img alt="B">', "alt="),
            ('a { color: var(--a) }', 'a { color: var(--b) }', "var(--"),
            # It keeps the first signal and loses the second.
            ('<a aria-label="a" lang="de">', '<a aria-label="a">', "lang="),
            # The line that has one now is another element, past a line that did not change.
            ('<a aria-label="Go">\n<hr>\n<p>', '<a>\n<hr>\n<p aria-label="x">', "aria-label"),
        ]
        for before, after, signal in [(*pair, None) for pair in kept] + lost:
            for ending in ("\n", ""):
                with self.subTest(before=before, after=after, ending=ending), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    init_repo(root)
                    write(root / "a.tsx", before + ending)
                    git(root, "add", ".")
                    git(root, "commit", "-m", "base")
                    write(root / "a.tsx", after + ending)
                    problems = [p for p in rp.run("HEAD", root=root)[1] if "signal removed" in p]
                    self.assertEqual(problems, [f"review-preflight: interface signal removed in a.tsx: '{signal}'"] if signal else [])

    def test_a_signal_added_elsewhere_or_in_another_file_replaces_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "a.tsx", '<p>\n<hr>\n<a lang="de">\n')
            write(root / "a.py", 'lang="de"\n')
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            write(root / "a.tsx", '<p lang="de">\n<hr>\n<a>\n')
            write(root / "a.py", "\n")
            self.assertEqual(rp.run("HEAD", root=root)[1], ["review-preflight: interface signal removed in a.tsx: 'lang='"])

    def test_signals_are_compared_in_linear_time(self):
        for line in ("tabindex=" + " " * 200_000, "outline" * 30_000, "a" * 200_000 + ":focus-visible", "/*" * 100_000, "<!--" * 60_000,
                     "a{color:var(--a)}" * 20_000, "aria-label={" * 20_000, "a:focus-visible " * 20_000, "prefers-reduced-motion) " * 20_000, 'alt="' * 40_000):
            with self.subTest(line[:20]), linear_time.quick(2):
                rp._signals([line])

    def test_a_line_that_only_moved_in_a_tracked_ui_file_is_still_named(self):
        root = self._repo()
        rest = "".join(f"<p>{n}</p>\n" for n in range(9))
        write(root / "app/web/a.tsx", '<a aria-label="x">\n' + rest)
        git(root, "commit", "-am", "first")
        write(root / "app/web/a.tsx", rest + '<a aria-label="x">\n')
        for start in (".", "app", "docs"):
            with self.subTest(start=start):
                self.assertEqual(rp.run("HEAD", root=root / start)[1],
                                 ["review-preflight: interface signal removed in app/web/a.tsx: 'aria-label'"])
        git(root, "rm", "-q", "--cached", "app/web/a.tsx")
        git(root, "commit", "-m", "out")
        # What is on disk has no say in what was committed.
        self.assertEqual(rp.run("HEAD~1", root=root, committed_only=True)[1],
                         ["review-preflight: interface signal removed in app/web/a.tsx: 'aria-label'"])

    def test_a_ui_signal_dropped_in_a_renamed_file_is_found_once(self):
        root = self._repo()
        write(root / "app/web/a.tsx", '<a aria-label="x">\n' + "<b/>\n" * 20)
        git(root, "commit", "-am", "long")
        git(root, "mv", "app/web/a.tsx", "app/web/b.tsx")
        write(root / "app/web/b.tsx", "<b/>\n" * 20)
        self.assertEqual(rp.run("HEAD", root=root)[1], ["review-preflight: interface signal removed in app/web/a.tsx: 'aria-label'"])


if __name__ == "__main__":
    unittest.main()
