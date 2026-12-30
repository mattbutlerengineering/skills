"""Unit tests for tools/review_preflight.py."""
import contextlib
import io
import json
import re
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import linear_time  # noqa: E402
import cli_contract  # noqa: E402
import git_repo  # noqa: E402
import locked  # noqa: E402
import review_preflight as rp  # noqa: E402
from review_repo import Repo, git, init_repo, write  # noqa: E402


class TestReviewPreflight(Repo, cli_contract.ReportContract,
                          cli_contract.CliContract,
                          unittest.TestCase):
    summary_line = "review-preflight: 0 problem(s)"
    usage_fragment = "review-preflight: usage:"
    bad_argv = ("main", "--bogus")

    def clean_cli(self):
        self._clean_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._clean_tmp.cleanup)
        root = Path(self._clean_tmp.name)
        init_repo(root)
        write(root / "docs/notes.md", "base\n")
        git(root, "add", ".")
        git(root, "commit", "-m", "base")
        git(root, "checkout", "-b", "feat")
        write(root / "docs/notes.md", "base\nupdated\n")
        git(root, "add", ".")
        git(root, "commit", "-m", "doc update")
        return cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root)])

    def run_cli(self, argv):
        return cli_contract.capture(rp.main, argv)

    def test_classify_domains(self):
        dom = rp.classify_domains([
            "src/stripe/checkout.ts",
            "migrations/001.sql",
            "package.json",
            "src/App.tsx",
            "dist/app.min.css",
            "README.md",
        ])
        self.assertEqual(dom, {
            "Payments": ["src/stripe/checkout.ts"],
            "Migrations": ["migrations/001.sql"],
            "Dependencies": ["package.json"],
            "Interface": ["src/App.tsx"],
        })

    def test_detects_adr_rewrite_skip_test_ui_and_sql_hazards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "docs/adr/0001-keep.md", "# Title\n\n## Decision\n\nKeep A.\n")
            write(root / "src/view.tsx", '<img alt="logo" aria-label="go"/>\n')
            write(root / "docs/standards.json", json.dumps([
                {"id": "S1", "status": "enforced", "domain": "all", "statement": "Never guess"}
            ]))
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            git(root, "checkout", "-b", "feat")
            write(root / "docs/adr/0001-keep.md", "# Title\n\n## Decision\n\nActually B.\n")
            write(root / "tests/test_x.py", "@unittest.skip('later')\ndef test_a(): pass\n")
            write(root / "src/view.tsx", '<img style="outline: none"/>\n')
            write(root / "migrations/002.sql", "DROP TABLE users;\nALTER TABLE t ADD COLUMN c int NOT NULL;\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "feat")

            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            joined = "\n".join(data["problems"])
            self.assertIn("modifies existing ## Decision", joined)
            self.assertIn("broken-verification gap", joined)
            self.assertIn("interface signal removed", joined)
            self.assertIn("interface anti-pattern added", joined)
            self.assertIn("DROP TABLE", joined)
            self.assertIn("ADD COLUMN NOT NULL without DEFAULT", joined)
            self.assertEqual(len(data["standards"]), 1)

    def test_this_plugins_own_installed_copy_is_searched_for_secrets_only(self):
        # `npx skills add` puts the tools, whose patterns match themselves, into the user's repo.
        bad = "# lean: naive\neval(x)\ntry:\n    f()\nexcept:\n    pass\n"
        key = "AKIA" + "Q3EGRJ7XWM2PLZKT"
        for committed in (True, False):
            with self.subTest(committed=committed), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                init_repo(root)
                ours = root / ".agents/skills/idea-to-prod-runtime/tools"
                write(ours / "old.html", '<p aria-label="x">\n')
                git(root, "add", ".")
                git(root, "commit", "-m", "base")
                git(root, "checkout", "-b", "feat")
                write(ours / "old.html", "<style>a { outline: none }</style>\n")
                write(ours / "migrations/a.sql", "DROP TABLE t;\n")
                write(ours / "a.py", bad)
                if committed:
                    git(root, "add", ".")
                    git(root, "commit", "-m", "install")
                model, problems, code = rp.run("main", root=root)
                self.assertEqual((problems, code), ([], 0))
                self.assertEqual((model["security_hazards"], model["silent_failures"]), ([], []))
                self.assertEqual(model["not_checked"], [
                    "searched for secrets only: 3 changed file(s) in .agents/skills/idea-to-prod-runtime, as an installed copy of this plugin"])
                write(ours / "a.py", bad + f"key = '{key}'\n")
                write(root / "src/a.py", bad)
                model, problems, _ = rp.run("main", root=root)
                self.assertEqual([p.split(" in ", 1)[1].split(":")[0].split(" ")[0] for p in problems],
                                 [".agents/skills/idea-to-prod-runtime/tools/a.py", "src/a.py"])
                self.assertEqual({lead["file"] for lead in model["security_hazards"] + model["silent_failures"]}, {"src/a.py"})

    def test_only_a_folder_of_that_exact_name_is_an_installed_copy(self):
        # Each folder is named, so that one put there to hide code stands out.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "a.txt", "a\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            for name in ("idea-to-prod-runtime/a.py", "src/idea-to-prod-runtime/b/c.py",
                         "idea-to-prod-runtime-notes/a.py", "my-idea-to-prod-runtime/a.py", "x/idea-to-prod-runtime",
                         "z\n0/idea-to-prod-runtime/a.py"):
                write(root / name, "#!/usr/bin/env python3\neval(x)\nx.innerHTML = y\n")
            model, _, _ = rp.run("main", root=root)
        self.assertEqual({lead["file"] for lead in model["security_hazards"]},
                         {"idea-to-prod-runtime-notes/a.py", "my-idea-to-prod-runtime/a.py", "x/idea-to-prod-runtime"})
        self.assertEqual(model["not_checked"], [
            "searched for secrets only: 3 changed file(s) in idea-to-prod-runtime, src/idea-to-prod-runtime, z 0/idea-to-prod-runtime, as an installed copy of this plugin"])

    def test_includes_staged_unstaged_and_untracked_changes_unless_committed_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "docs/readme.md", "base\n")
            write(root / "src/app.tsx", "<button>ok</button>\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            git(root, "checkout", "-b", "feat")
            write(root / "docs/readme.md", "base\ncommitted doc\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "doc")

            # Staged UI anti-pattern, unstaged SQL hazard, untracked skipped test
            write(root / "src/app.tsx", '<button style="outline: none">ok</button>\n')
            git(root, "add", "src/app.tsx")
            write(root / "migrations/001.sql", "DROP TABLE accounts;\n")
            git(root, "add", "-N", "migrations/001.sql")
            write(root / "tests/test_new.py", "@pytest.mark.skip(reason='todo')\ndef test_it(): pass\n")

            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            self.assertIn("Interface", data["domains"])
            self.assertIn("Migrations", data["domains"])
            joined = "\n".join(data["problems"])
            self.assertIn("interface anti-pattern added", joined)
            self.assertIn("DROP TABLE", joined)
            self.assertIn("broken-verification gap", joined)

            # With --committed-only, only the doc commit is inspected
            code2, out2 = cli_contract.capture(
                rp.main, ["main", "HEAD", "--root", str(root), "--committed-only", "--json"]
            )
            self.assertEqual(code2, 0, out2)
            data2 = json.loads(out2)
            self.assertEqual(data2["problems"], [])
            self.assertEqual(data2["domains"], {})

    def test_untracked_ui_and_sql_hazards_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            write(root / "src/page.tsx", '<a tabindex="5">go</a>\n')
            write(root / "migrations/009.sql", "TRUNCATE sessions;\n")

            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 1, out)
            joined = "\n".join(json.loads(out)["problems"])
            self.assertIn("interface anti-pattern added", joined)
            self.assertIn("TRUNCATE", joined)

    def test_uncommitted_stale_verification_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "src/app.py", "def run(): return 1\n")
            write(root / "docs/features/demo/verification.md", "# Verified\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "verified")
            run_dir = root / "docs/features/demo"

            # Doc-only edit after verification.md is clean
            write(root / "docs/notes.md", "notes\n")
            code, out = cli_contract.capture(
                rp.main, ["main", "HEAD", "--root", str(root), "--run-dir", str(run_dir), "--json"]
            )
            self.assertEqual(code, 0, out)

            # Uncommitted non-doc edit triggers stale-verification gap
            write(root / "src/app.py", "def run(): return 2\n")
            code, out = cli_contract.capture(
                rp.main, ["main", "HEAD", "--root", str(root), "--run-dir", str(run_dir), "--json"]
            )
            self.assertEqual(code, 1, out)
            self.assertIn("stale-verification gap", "\n".join(json.loads(out)["problems"]))

            # --committed-only ignores uncommitted edit
            git(root, "checkout", "-qb", "feat")
            git(root, "add", "docs/notes.md")
            git(root, "commit", "-m", "notes")
            code, out = cli_contract.capture(
                rp.main,
                ["main", "HEAD", "--root", str(root), "--run-dir", str(run_dir), "--committed-only", "--json"],
            )
            self.assertEqual(code, 0, out)

    ADR = ("# A\n\n- Status: accepted\n\n## Context\n\nWhy.\n\n## Decision\n\nUse a queue for all jobs.\n\n"
           "### Detail\n\nOne worker.\n\n## Consequences\n\nMore.\n")

    KEY = "AKIA" + "ABCDEFGHIJKLMNOP"

    def test_a_secret_is_found_in_any_text_file(self):
        key = self.KEY.encode()
        utf16 = f"caf\u00e9\r\n{self.KEY}\r\n"
        for why, data, line in (
                ("latin-1", b"# caf\xe9\n" + key + b"\n", 2), ("utf-16 le", b"\xff\xfe" + utf16.encode("utf-16-le"), 2),
                ("utf-16 be", b"\xfe\xff" + utf16.encode("utf-16-be"), 2),
                ("utf-16 cyrillic", ("\u0436\u201c \n" + utf16).encode("utf-16"), 3),
                ("utf-16 be cjk", b"\xfe\xff" + ("\u4e2d\u6587\n" + utf16).encode("utf-16-be"), 3), ("marked -diff", key + b"\n", 1),
                ("binary", b"\x89PNG\0\xff\xfe" + key + b"\n", 0)):
            root = self.verified()
            git(root, "checkout", "-q", "--", ".")
            write(root / ".gitattributes", "*.lock -diff\n")
            git(root, "add", ".")
            git(root, "commit", "-qm", "attributes")
            git(root, "checkout", "-qb", "feat")
            name = "a b\u00e9.lock" if why == "marked -diff" else "conf.env"
            want = [f"review-preflight: potential secret added in {name}: AWS access key ID (remove and rotate), line {line}"] * bool(line)
            (root / name).write_bytes(data)
            with self.subTest(why, state="untracked"):
                self.assertEqual(rp.run("main", root=root)[1], want)
            git(root, "add", ".")
            with self.subTest(why, state="staged"):
                self.assertEqual(rp.run("main", root=root)[1], want)
            git(root, "commit", "-qm", "it")
            with self.subTest(why, state="committed"):
                self.assertEqual(rp.run("main", root=root, committed_only=True)[1], want)
            git(root, "checkout", "-q", "main")
            with self.subTest(why, state="named head"):
                self.assertEqual(rp.run("main", "feat", root=root)[1], want)

    def test_utf16_is_scanned_for_secrets_only_staged_or_not(self):
        root = self.verified()
        git(root, "checkout", "-q", "--", ".")
        (root / "app.test.js").write_bytes(("it." + "skip('x'); eval" + "(a); // lean" + ": later\n").encode("utf-16"))
        for state in ("untracked", "staged"):
            with self.subTest(state):
                model, problems, _ = rp.run("main", root=root)
                self.assertEqual((problems, model["security_hazards"]), ([], []))
            git(root, "add", ".")

    def test_odd_names_and_kinds_do_not_stop_the_check(self):
        root = self.verified()
        git(root, "checkout", "-q", "--", ".")
        for name in ("sub.bin", "link.bin", "gone.bin"):
            (root / name).write_bytes(b"\0\xff")
        git(root, "add", ".")
        git(root, "commit", "-qm", "binaries")
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        git(root, "checkout", "-qb", "feat")
        write(root.parent / "outside.txt", self.KEY)
        for name in ("sub.bin", "link.bin", "gone.bin"):
            (root / name).unlink()
        (root / "link.bin").symlink_to("../outside.txt")
        secret = f"{self.KEY}\n".encode("utf-16")
        with open(os.path.join(os.fsencode(root), b"caf\xe9.bin"), "wb") as out:
            out.write(secret)
        (root / "tab\t").write_bytes(secret)
        git(root, "add", ".")
        git(root, "update-index", "--add", "--cacheinfo", f"160000,{head},sub.bin")
        git(root, "commit", "-qm", "odd")
        write(root / "app/x.py", "x\n")
        git(root, "config", "diff.relative", "true")
        said = "potential secret added in {}: AWS"
        for where in (root, root / "app"):
            for committed in (False, True):
                with self.subTest(where.name, committed=committed):
                    model, problems, code = rp.run("main", root=where, committed_only=committed)
                    self.assertEqual(code, 1, problems)
                    self.assertEqual(sorted(p.partition(": ")[2][:len(said) + 4].partition(": ")[0] for p in problems), [
                        "potential secret added in caf\ufffd.bin", "potential secret added in tab\t"])
                    "\n".join(problems).encode("utf-8")  # can be printed

    def test_a_carriage_return_hides_no_line(self):
        """Neither what follows it on its line nor the lines after that."""
        root = self.verified()
        for name in ("a.py", "b.css", "c.py", "d.py"):
            write(root / name, "x\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "base")
        git(root, "checkout", "-qb", "feat")
        for fake in ("diff --git a/z b/z", "@@ 50%", "@@ -1 +700 @@", "+ z", "- z", "+++ b/z", ""):
            (root / "a.py").write_bytes(f"x = '\r{fake}'\neval(a)\n\rkey = '{self.KEY}'\n".encode())
            (root / "b.css").write_bytes(f"/* \r{fake} */\na:focus {{ outline: none; }}\n".encode())
            (root / "c.py").write_bytes(b"x\r\neval(a)\r\r\n")
            (root / "d.py").write_bytes(b"x\reval(a)\r")
            for flags in ((), ("--committed-only",)):
                if flags:
                    git(root, "add", ".")
                    git(root, "commit", "-qm", "new")
                with self.subTest(fake, flags=flags):
                    model, problems, _ = rp.run("main", root=root, committed_only=bool(flags))
                    self.assertEqual([(lead["file"], lead["line"], lead["also"]) for lead in model["security_hazards"]],
                                     [("a.py", 2, []), ("c.py", 2, []), ("d.py", 1, [])])
                    self.assertEqual([p for p in problems if "secret" in p], ["review-preflight: potential secret added in a.py: AWS access key ID (remove and rotate), line 3"])
                    self.assertEqual(len([p for p in problems if "anti-pattern added in b.css" in p]), 1, problems)
            git(root, "reset", "-q", "--hard", "main")

    def test_the_parts_between_carriage_returns_are_lines(self):
        root = self.verified()
        (root / "a.tsx").write_bytes(b"// x\r<a alt=\"\">\r<b aria-label=\"y\">\r<i/>\r")
        write(root / "b.py", "x\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "base")
        git(root, "checkout", "-qb", "feat")
        (root / "b.py").write_bytes(b"# x\reval(a)\rtry: f()\rexcept:\r    pass\r")
        (root / "a.tsx").write_bytes(b"// x\r<a alt=\"\">\r<b aria-label=\"y\">\r<u/>\r")
        model, problems, _ = rp.run("main", root=root)
        self.assertEqual([lead["kind"] for lead in model["security_hazards"] + model["silent_failures"]],
                         ["dynamic eval/exec call", "bare except: pass"])
        self.assertEqual([p for p in problems if "interface" in p], [])
        (root / "a.tsx").write_bytes(b"// x\r<u/>\r")
        self.assertEqual([p for p in rp.run("main", root=root)[1] if "interface" in p],
                         ["review-preflight: interface signal removed in a.tsx: 'alt='",
                          "review-preflight: interface signal removed in a.tsx: 'aria-label'"])

    def test_every_byte_of_a_utf16_file_counts(self):
        # Both hold a carriage return byte: U+4E0D and U+010D.
        root, adr = self.base_adr("x\n")
        text = self.ADR.replace("a queue", "\u4e0d\u7528 \u010d")
        adr.write_bytes(text.encode("utf-16"))
        (root / "a.env").write_bytes(f"\u010d {self.KEY}\n".encode("utf-16"))
        git(root, "add", ".")
        git(root, "commit", "-qm", "base")
        git(root, "checkout", "-qb", "feat")
        (root / "a.env").write_bytes(f"\u010d {self.KEY}\nmore\n".encode("utf-16"))
        for new, bad in ((text.replace("Why.", "So."), False), (text.replace("\n", "\r\n"), False),
                         (text.replace("\u4e0d", "\u4e0a"), True)):
            adr.write_bytes(new.encode("utf-16"))
            git(root, "commit", "-qam", "edit")
            for committed in (False, True):
                with self.subTest(new[:60], committed=committed):
                    said = rp.run("main", root=root, committed_only=committed)[1]
                    self.assertEqual(["modifies existing" in p for p in said], [True] * bad)
        (root / "b.env").write_bytes(b"\xff\xfe" + f"\u0d0a\n{self.KEY}\n".encode("utf-16-le"))
        git(root, "add", ".")
        git(root, "commit", "-qm", "key")
        self.assertIn("secret added in b.env", str(rp.run("main", root=root, committed_only=True)[1]))

    def test_a_problem_says_its_line(self):
        skip = "@pytest.mark." + "skip"
        root = self.verified()
        write(root / "src/a.py", "".join(f"x{n} = {n}\n" for n in range(9)))
        write(root / "src/a.css", "a {}\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "base")
        git(root, "checkout", "-qb", "feat")
        lines = (root / "src/a.py").read_text(encoding="utf-8").splitlines()
        lines[4:4] = [f"k = '{self.KEY}'", "", f"K = '{self.KEY}' or '{self.KEY}'"]
        write(root / "src/a.py", "\n".join([*lines, *[f"z = '{self.KEY}'"] * 5]) + "\n")
        write(root / "src/a.css", "a {}\n\na:focus { outline: none; }\n")
        write(root / "tests/test_a.py", f"import pytest\n\n{skip}\ndef test_a():\n    pass\n")
        (root / "a.env").write_bytes(f"A=1\n\nK={self.KEY}\n".encode("utf-16"))
        self.assertEqual(rp.run("main", root=root)[1], [
            "review-preflight: potential secret added in a.env: AWS access key ID (remove and rotate), line 3",
            "review-preflight: interface anti-pattern added in src/a.css:3: a:focus { outline: none; }",
            "review-preflight: potential secret added in src/a.py: AWS access key ID (remove and rotate), line 5, 7, 13, 14, 15 and 2 more",
            f"review-preflight: broken-verification gap in tests/test_a.py:3: {skip}"])

    def test_an_untracked_file_whose_name_is_not_utf8_is_scanned(self):
        root = self.verified()
        with open(os.path.join(os.fsencode(root), b"caf\xe9.env"), "w") as out:
            out.write(self.KEY)
        self.assertEqual(rp.run("main", root=root)[1], [
            "review-preflight: potential secret added in caf\ufffd.env: AWS access key ID (remove and rotate), line 1"])

    def test_files_that_are_no_part_of_the_change(self):
        root = self.verified()
        git(root, "checkout", "-q", "--", ".")
        write(root / ".gitattributes", "*.lock -diff\n")
        write(root / "a.lock", "x\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "base")
        git(root, "checkout", "-qb", "feat")
        write(root / ".gitignore", "a.lock\n")
        git(root, "rm", "-q", "--cached", "a.lock")
        write(root / "a.lock", self.KEY)  # a local copy, no longer shared
        os.mkfifo(root / "pipe")
        (root / "to-pipe").symlink_to("pipe")
        self.assertEqual(rp.run("main", root=root)[1], [])

    def test_a_hidden_name_is_not_a_pattern(self):
        root = self.verified()
        write(root / ".gitattributes", "*.lock -diff\n")
        write(root / ":x.lock", self.KEY)
        write(root / ":!y.lock", "x\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "it")
        self.assertIn("secret added in :x.lock", str(rp.run("HEAD~1", root=root, committed_only=True)[1]))

    def test_a_very_large_hidden_file_is_named_not_read(self):
        root = self.verified()
        git(root, "checkout", "-q", "--", ".")
        git(root, "checkout", "-qb", "feat")
        (root / "a.bin").write_bytes(f"{self.KEY}\n".encode("utf-16"))
        git(root, "add", ".")
        git(root, "commit", "-qm", "big")
        with mock.patch.object(rp, "HIDDEN_LIMIT", 10):
            for committed in (False, True):
                model, problems, _ = rp.run("main", root=root, committed_only=committed)
                self.assertEqual((problems, model["not_checked"]), ([], ["secrets not scanned: a.bin is over 10 bytes"]))
        git(root, "checkout", "-qb", "next")
        (root / "a.bin").write_bytes(f"{self.KEY}\n".encode("utf-16")[:-4])
        with mock.patch.object(rp, "HIDDEN_LIMIT", 41):
            for committed in (False, True):
                model, problems, _ = rp.run("feat", root=root, committed_only=committed)
                self.assertEqual((problems, model["not_checked"]), (
                    [], ["secrets not scanned: a.bin was over 41 bytes before"]))
                git(root, "commit", "--allow-empty", "-qam", "smaller")

    def test_a_generated_file_is_scanned_for_secrets_only(self):
        root = self.verified()
        git(root, "checkout", "-q", "--", ".")
        write(root / ".gitattributes", "*.min.js -diff\n")
        write(root / "tests/app.test.min.js", "it." + "skip('x'); eval" + "(a); // lean" + ": later\n")
        git(root, "add", ".")
        model, problems, _ = rp.run("main", root=root)
        self.assertEqual((problems, model["security_hazards"], model["silent_failures"]), ([], [], []))

    def test_a_secret_that_was_there_is_not_added(self):
        root = self.verified()
        (root / "a.env").write_bytes(f"{self.KEY}\n".encode("utf-16"))
        git(root, "add", ".")
        git(root, "commit", "-qm", "old")
        git(root, "checkout", "-qb", "feat")
        (root / "a.env").write_bytes(f"{self.KEY}\r\n".encode("utf-16"))  # only its line ends changed
        self.assertEqual(rp.run("main", root=root)[1], [])
        git(root, "config", "diff.renames", "false")
        (root / "a.env").rename(root / "b.env")
        (root / "b.env").write_bytes(f"{self.KEY}\nmore\n".encode("utf-16"))
        git(root, "add", ".")
        self.assertEqual(rp.run("main", root=root)[1], [])
        (root / "b.env").unlink()
        self.assertEqual(rp.run("main", root=root)[1], [])

    def test_a_file_that_is_not_utf8_does_not_stop_the_check(self):
        root = self.verified()
        (root / "docs/adr").mkdir()
        (root / "docs/adr/0001-a.md").write_bytes(self.ADR.replace("Why.", "caf\u00e9").encode("latin-1"))
        git(root, "add", ".")
        git(root, "commit", "-qm", "adr")
        git(root, "checkout", "-qb", "feat")
        (root / "docs/adr/0001-a.md").write_bytes(self.ADR.replace("Why.", "caf\u00e9!").encode("latin-1"))
        model, problems, code = rp.run("main", root=root)
        self.assertEqual((code, problems, model["changed_files"]), (0, [], 1))

    def test_a_hidden_file_that_cannot_be_read_is_a_problem(self):
        root = self.verified()
        real = rp.cli.runner("git")

        def failing(args):
            if "--numstat" in args:
                raise subprocess.CalledProcessError(128, "git", stderr="fatal: bad object")
            return real(args)
        self.assertEqual(rp.run("main", root=root, git=failing), (None, ["review-preflight: git diff failed: fatal: bad object"], 2))

    def adr_problems(self, change, base_change=None, commit=False, flags=()):
        """What the pre-pass says of CHANGE to a repo with one accepted ADR,
        its base moved on by BASE_CHANGE."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            init_repo(root)
            write(root / "docs/adr/0001-a.md", self.ADR)
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            git(root, "checkout", "-qb", "feat")
            change(root / "docs/adr")
            git(root, "add", ".")
            if commit or base_change:
                git(root, "commit", "--allow-empty", "-m", "change")
            if base_change:
                git(root, "checkout", "-q", "main")
                base_change(root / "docs/adr")
                git(root, "commit", "-qam", "meanwhile")
                git(root, "checkout", "-q", "feat")
            return rp.run("main", root=root, committed_only=bool(flags))[1]

    def edited(self, old, new, name="0001-a.md"):
        def change(folder):
            (folder / "0001-a.md").unlink()
            write(folder / name, self.ADR.replace(old, new))
        return change

    def test_a_decision_is_compared_by_its_text(self):
        rewrite = "review-preflight: docs/adr/{} modifies existing ## Decision section"
        for why, old, new, bad in (
                ("text", "a queue", "a cron", True), ("detail", "One worker", "Two workers", True),
                ("added to", "One worker.\n", "One worker.\n\nAlso cron.\n", True), ("heading", "## Decision", "## Old", True),
                ("status", "accepted", "superseded by ADR-0002", False), ("context", "Why.", "Why not?", False),
                ("a section after it", "## Consequences", "## Notes\n\nx\n\n## Consequences", False),
                ("line above it", "## Decision", "Amended.\n\n## Decision", False),
                ("another decision section", "## Consequences", "## Decision log\n\nx\n\n## Consequences", False),
                ("one before it", "## Decision", "## Decision drivers\n\nx\n\n## Decision", False),
                ("trailing and blank space", "all jobs.\n", "all jobs.  \n\n\n", False)):
            ways = [("0001-a.md", False)]
            if why in ("text", "context"):
                ways += [("0001-a.md", True), ("0001-new-name.md", False), ("0002-a.md", True)]
            for name, commit in ways:
                with self.subTest(why, name=name, commit=commit):
                    said = self.adr_problems(self.edited(old, new, name), commit=commit)
                    self.assertEqual([p.startswith(rewrite.format(name)) for p in said], [True] * bad, said)

    def test_a_base_that_moved_on_is_not_the_text_compared(self):
        def grew(folder):
            write(folder / "0001-a.md", self.ADR.replace("accepted\n", "accepted\n- a\n- b\n- c\n- d\n- e\n- f\n- g\n"))

        def redecided(folder):
            write(folder / "0001-a.md", self.ADR.replace("a queue", "a cron"))
        for flags in ((), ("--committed-only",)):
            with self.subTest(flags):
                self.assertEqual(len(self.adr_problems(self.edited("a queue", "a cron"), grew, flags=flags)), 1)
                self.assertEqual(self.adr_problems(self.edited("More.", "Much more."), grew, flags=flags), [])
                self.assertEqual(self.adr_problems(self.edited("More.", "Much more."), redecided, flags=flags), [])

    def test_an_adr_that_had_decided_nothing_may_decide(self):
        for stub in ("", "## Decision\n\n", "### Decision\n\nUse a queue.\n\n"):
            root = self.verified()
            text = f"# A\n\n## Context\n\nWhy.\n\n{stub}"
            write(root / "docs/adr/0001-a.md", text)
            git(root, "add", ".")
            git(root, "commit", "-qm", "stub")
            write(root / "docs/adr/0001-a.md", "# A\n\n## Context\n\nWhy.\n\n## Decision\n\nUse a queue.\n")
            with self.subTest(stub):
                self.assertEqual(rp.run("main", root=root)[1], [])
                (root / "docs/adr/0001-a.md").write_text(text)
                (root / "docs/adr/0001-a.md").rename(root / "docs/adr/0001-b.md")
                self.assertEqual(rp.run("main", root=root)[1], [])
                (root / "docs/adr/0001-b.md").unlink()
                self.assertIn("0001-a.md is removed", str(rp.run("main", root=root)[1]))

    def test_a_named_head_and_a_nested_root(self):
        root = self.verified()
        write(root / "app/docs/adr/0001-a.md", self.ADR)
        git(root, "add", ".")
        git(root, "commit", "-qm", "adr")
        git(root, "checkout", "-qb", "feat")
        write(root / "app/docs/adr/0001-a.md", self.ADR.replace("a queue", "a cron"))
        git(root, "commit", "-qam", "rewrite")
        want = ["review-preflight: docs/adr/0001-a.md modifies existing ## Decision section"
                " (ADRs are never rewritten \u2014 supersede instead)"]
        self.assertEqual(rp.run("main", root=root / "app")[1], want)
        git(root, "checkout", "-q", "main")
        self.assertEqual(rp.run("main", "feat", root=root / "app")[1], want)

    def test_one_unreadable_adr_does_not_hide_the_others(self):
        def change(folder):
            self.edited("a queue", "a cron")(folder)
            (folder / "0002-b.md").unlink()
            (folder / "0002-b.md").symlink_to("nowhere.md")
        root = self.verified()
        for name in ("0001-a.md", "0002-b.md"):
            write(root / "docs/adr" / name, self.ADR)
        git(root, "add", ".")
        git(root, "commit", "-qm", "adrs")
        change(root / "docs/adr")
        said = "\n".join(rp.run("main", root=root)[1])
        self.assertIn("0001-a.md modifies existing", said)
        self.assertIn("0002-b.md cannot be compared", said)

    def test_a_removed_decision_is_a_problem(self):
        for commit in (False, True):
            said = self.adr_problems(lambda folder: (folder / "0001-a.md").unlink(), commit=commit)
            self.assertEqual(said, ["review-preflight: docs/adr/0001-a.md is removed"
                                    " (ADRs are never rewritten \u2014 supersede instead)"])

        def replaced(folder):
            (folder / "0001-a.md").unlink()
            write(folder / "0002-b.md", "# B\n\n## Decision\n\nSomething else.\n")
        self.assertIn("0001-a.md is removed", str(self.adr_problems(replaced)))

    def base_adr(self, text):
        root = self.verified()
        write(root / "docs/adr/0001-a.md", text)
        git(root, "add", ".")
        git(root, "commit", "-qm", "adr")
        return root, root / "docs/adr/0001-a.md"

    def test_a_heading_can_be_the_decision(self):
        text = "# A\n\n## Decision: use Postgres\n\n## Rationale\n\nFast.\n"
        root, adr = self.base_adr(text)
        for new in (text.replace("Postgres", "MySQL"), text.replace("## Decision: use Postgres\n\n", "")):
            write(adr, new)
            self.assertIn("0001-a.md modifies existing", str(rp.run("main", root=root)[1]))
        write(adr, text.replace("Fast.", "Fast and known."))
        self.assertEqual(rp.run("main", root=root)[1], [])

    def test_each_of_two_decisions_must_stay(self):
        root, adr = self.base_adr(self.ADR + "\n## Decision on naming\n\nShort names.\n")
        write(adr, self.ADR)
        self.assertIn("0001-a.md modifies existing", str(rp.run("main", root=root)[1]))

    def test_an_unreadable_new_adr_does_not_hide_the_moved_one(self):
        root, adr = self.base_adr(self.ADR)
        adr.rename(root / "docs/adr/0003-moved.md")
        (root / "docs/adr/0002-link.md").symlink_to("nowhere.md")
        self.assertEqual(rp.run("main", root=root)[1], [])
        (root / "docs/adr/0003-moved.md").unlink()
        self.assertIn("0001-a.md cannot be compared", str(rp.run("main", root=root)[1]))

    def test_what_does_not_save_or_break_a_decision(self):
        def copied(folder):  # the old words live on, but not in the ADR that had them
            write(folder / "0002-b.md", self.ADR)
            write(folder / "0001-a.md", self.ADR.replace("a queue", "a cron"))
        self.assertIn("0001-a.md modifies existing", str(self.adr_problems(copied)))
        root = self.verified()
        write(root / "docs/adr/0001-a.md", "# A\n\n## Context\n\nWhy.\n")
        write(root / "docs/notes/0001-n.md", self.ADR)
        git(root, "add", ".")
        git(root, "commit", "-qm", "base")
        write(root / "docs/notes/0001-n.md", self.ADR.replace("a queue", "a cron"))  # no ADR
        self.assertEqual(rp.run("main", root=root)[1], [])
        (root / "docs/adr/0001-a.md").unlink()  # had no decision that another could hold
        write(root / "docs/adr/0002-b.md", "# B\n\n## Decision\n\nOther.\n")
        self.assertIn("0001-a.md is removed", str(rp.run("main", root=root)[1]))

    def test_a_rename_git_cannot_pair_is_not_a_removal(self):
        def moved(folder):  # renumbered, and all but the Decision rewritten
            text = (folder / "0001-a.md").read_text(encoding="utf-8")
            (folder / "0001-a.md").unlink()
            write(folder / "0002-b.md", text.replace("Why.", "x y z\n" * 80))
        self.assertEqual(self.adr_problems(moved, commit=True), [])
        root = self.verified()
        write(root / "docs/adr/0001-a.md", self.ADR)
        git(root, "add", ".")
        git(root, "commit", "-qm", "adr")
        git(root, "checkout", "-qb", "feat")
        (root / "docs/adr/0001-a.md").rename(root / "docs/adr/0001-b.md")  # not staged
        self.assertEqual(rp.run("main", root=root)[1], [])

    def test_a_decision_that_cannot_be_compared_is_a_problem(self):
        real = rp.cli.runner("git")
        for verb, said in (("--name-status", "ADR check failed"), ("show", "docs/adr/0001-a.md cannot be compared")):
            def failing(args):
                if verb in args:
                    raise subprocess.CalledProcessError(128, "git", stderr="fatal: bad object")
                return real(args)
            root = self.verified()
            write(root / "docs/adr/0001-a.md", self.ADR)
            git(root, "add", ".")
            git(root, "commit", "-qm", "adr")
            write(root / "docs/adr/0001-a.md", self.ADR.replace("a queue", "a cron"))
            with self.subTest(verb):
                self.assertIn(f"review-preflight: {said}: fatal: bad object",
                              rp.run("main", root=root, git=failing)[1])

    def test_a_utf16_adr_is_compared_as_any_other(self):
        for encoding in ("utf-16", "latin-1"):
            root = self.verified()
            text = self.ADR.replace("a queue", "a queue caf\u00e9")
            adr = root / "docs/adr/0001-a.md"
            adr.parent.mkdir()
            adr.write_bytes(text.encode(encoding))
            git(root, "add", ".")
            git(root, "commit", "-qm", "adr")
            git(root, "checkout", "-qb", "feat")
            for new, bad in (("a cron caf\u00e9", True), ("a queue caf\u00e8", True), ("a queue caf\u00e9", False)):
                adr.write_bytes(text.replace("a queue caf\u00e9", new).replace("Why.", "Because.").encode(encoding))
                git(root, "commit", "-qam", "edit")
                for committed in (False, True):
                    with self.subTest(encoding, new=new, committed=committed):
                        said = rp.run("main", root=root, committed_only=committed)[1]
                        self.assertEqual(["modifies existing" in p for p in said], [True] * bad)
        adr.write_bytes(b"\0\xff\0")
        self.assertIn("0001-a.md cannot be compared: not a text file", str(rp.run("main", root=root)[1]))

    def test_an_adr_whose_name_is_not_utf8_can_be_reported(self):
        root = self.verified()
        write(root / "docs/adr/0002-b.md", "x\n")
        with open(os.path.join(os.fsencode(root), b"docs/adr/0001-caf\xe9.md"), "w") as out:
            out.write(self.ADR)
        git(root, "add", ".")
        git(root, "commit", "-qm", "adr")
        os.unlink(os.path.join(os.fsencode(root), b"docs/adr/0001-caf\xe9.md"))
        code, out = self.preflight(root, "HEAD")
        self.assertIn("0001-caf\ufffd.md is removed", out)
        out.encode("utf-8")

    def test_adr_decision_insertion_immediately_after_heading_and_uncommitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(
                root / "docs/adr/0002-sample.md",
                "# Sample\n\n## Context\n\nCtx.\n\n## Decision\n\nOriginal.\n\n## Consequences\n\nDone.\n",
            )
            git(root, "add", ".")
            git(root, "commit", "-m", "base")

            # Editing Context and Consequences only must NOT false-positive
            write(
                root / "docs/adr/0002-sample.md",
                "# Sample\n\n## Context\n\nCtx updated.\n\n## Decision\n\nOriginal.\n\n## Consequences\n\nDone updated.\n",
            )
            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 0, out)

            # Inserting directly after "## Decision" MUST be caught (even uncommitted)
            write(
                root / "docs/adr/0002-sample.md",
                "# Sample\n\n## Context\n\nCtx.\n\n## Decision\nAdded line.\n\nOriginal.\n\n## Consequences\n\nDone.\n",
            )
            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 1, out)
            self.assertIn("modifies existing ## Decision", "\n".join(json.loads(out)["problems"]))

    def verified(self):
        """A repo whose run was verified, then its code changed."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve() / "repo"
        init_repo(root)
        write(root / "src/app.py", "def run(): return 1\n")
        write(root / "docs/features/demo/verification.md", "# Verified\n")
        git(root, "add", ".")
        git(root, "commit", "-m", "verified")
        write(root / "src/app.py", "def run(): return 2\n")
        return root

    def preflight(self, where, *argv, base="main"):
        with contextlib.chdir(where), contextlib.redirect_stderr(io.StringIO()):
            return cli_contract.capture(rp.main, [base, *argv])

    def test_a_run_is_found_from_a_subfolder_too(self):
        root = self.verified()
        for where, name in ((".", "docs/features/demo"), ("src", "docs/features/demo"), ("src", "../docs/features/demo"),
                            ("docs/features/demo", ".")):
            with self.subTest(where=where, name=name):
                code, out = self.preflight(root / where, "HEAD", "--run-dir", name)
                self.assertEqual(code, 1)
                self.assertIn("stale-verification gap: 1 non-doc file(s) changed since docs/features/demo/verification.md", out)

    def test_a_run_folder_that_cannot_be_used_is_a_problem(self):
        root = self.verified()
        write(root.parent / "other/verification.md", "x\n")
        for name, why in (("docs/features/dmeo", "is not a folder"), ("docs/features/demo/verification.md", "is not a folder"),
                          ("../other", "is outside")):
            with self.subTest(name):
                code, out = self.preflight(root, "HEAD", "--run-dir", name)
                self.assertEqual(code, 1)
                self.assertIn(f"review-preflight: --run-dir {name} {why}", out)
                self.assertIn("review-preflight: 1 problem(s)", out)

    def test_a_check_that_had_nothing_to_read_says_so(self):
        root = self.verified()
        (root / "docs/features/new").mkdir()
        said = "review-preflight: stale-verification not checked: docs/features/new/verification.md "
        code, out = self.preflight(root, "HEAD", "--run-dir", "docs/features/new")
        self.assertEqual((code, f"{said}does not exist\n" in out), (0, True), out)
        write(root / "docs/features/new/verification.md", "x\n")
        code, out = self.preflight(root, "HEAD", "--run-dir", "docs/features/new")
        self.assertEqual((code, f"{said}is not committed yet\n" in out), (0, True), out)
        self.assertIn(f"{said}is not committed yet\n", self.preflight(
            root, "HEAD", "--run-dir", "docs/features/new", "--committed-only")[1])
        model = json.loads(self.preflight(root, "HEAD", "--run-dir", "docs/features/new", "--json")[1])
        self.assertEqual(model["not_checked"], [f"{said}is not committed yet".partition(": ")[2]])
        self.assertNotIn("not checked", self.preflight(root, "HEAD", "--run-dir", "docs/features/demo")[1])

    def test_a_verification_is_dated_on_the_branch_under_review(self):
        root = self.verified()
        git(root, "commit", "-qam", "code")
        git(root, "checkout", "-qb", "feat")
        write(root / "docs/features/late/verification.md", "x\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "verify")
        write(root / "src/app.py", "def run(): return 3\n")
        git(root, "commit", "-qam", "code after it")
        write(root / "docs/features/late/verification.md", "again\n")
        git(root, "commit", "-qam", "verify again")
        code, out = self.preflight(root, "feat~1", "--run-dir", "docs/features/late")
        self.assertIn("stale-verification gap: 1 non-doc", out)

    def test_a_run_on_a_branch_that_is_not_checked_out(self):
        root = self.verified()
        git(root, "checkout", "-q", "--", ".")
        git(root, "checkout", "-qb", "feat")
        write(root / "docs/features/late/verification.md", "x\n")
        write(root / "docs/features/bare/idea.md", "x\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "verify")
        write(root / "src/app.py", "def run(): return 3\n")
        git(root, "commit", "-qam", "code after it")
        git(root, "checkout", "-q", "main")
        self.assertIn("gap: 1 non-doc", self.preflight(root, "feat", "--run-dir", "docs/features/late")[1])
        code, out = self.preflight(root, "feat", "--run-dir", "docs/features/bare")
        self.assertEqual((code, "docs/features/bare/verification.md does not exist" in out), (0, True), out)
        self.assertIn("is not a folder", self.preflight(root, "feat", "--run-dir", "docs/features/none")[1])

        # Through a symlinked repo path, and never from the disk of another branch.
        (root.parent / "link").symlink_to(root)
        self.assertIn("gap: 1 non-doc", self.preflight(
            root, "feat", "--run-dir", str(root.parent / "link/docs/features/late"))[1])
        self.assertIn("is not a folder", self.preflight(root, "HEAD", "--run-dir", "docs/features/late")[1])
        # A file where the branch has a folder is not that run.
        write(root / "docs/features/late", "x\n")
        self.assertIn("is not a folder", self.preflight(root, "feat", "--run-dir", "docs/features/late")[1])
        # A file on disk says nothing about the branch under review.
        write(root / "docs/features/bare/verification.md", "x\n")
        self.assertIn("does not exist", self.preflight(root, "feat", "--run-dir", "docs/features/bare")[1])

    def test_a_run_deleted_from_disk_is_not_read_from_head(self):
        root = self.verified()
        git(root, "rm", "-rqf", "docs/features/demo")
        self.assertIn("is not a folder", self.preflight(root, "HEAD", "--run-dir", "docs/features/demo")[1])
        write(root / "docs/features/demo/idea.md", "x\n")
        self.assertIn("verification.md does not exist", self.preflight(root, "HEAD", "--run-dir", "docs/features/demo")[1])

    def test_an_empty_run_folder_is_a_problem(self):
        code, out = self.preflight(self.verified(), "HEAD", "--run-dir", "")
        self.assertEqual((code, "review-preflight: --run-dir '' is not a folder\n" in out), (1, True), out)

    def test_symlinked_runs_and_files_are_dated_by_what_they_name(self):
        root = self.verified()
        (root / "docs/now").symlink_to(root / "docs/features/demo")
        write(root / "docs/features/alias/idea.md", "x\n")
        (root / "docs/features/alias/verification.md").symlink_to("../demo/verification.md")
        git(root, "add", "docs")
        git(root, "commit", "-qm", "links")
        git(root, "commit", "-qam", "code")
        for name in ("docs/now", "docs/features/alias"):
            with self.subTest(name):
                self.assertIn("since docs/features/demo/verification.md", self.preflight(root, "HEAD", "--run-dir", name)[1])

    def test_the_run_of_the_root_that_was_given(self):
        root = self.verified()
        here = root.parent / "here"
        write(here / "docs/features/demo/idea.md", "x\n")
        self.assertIn("gap: 1 non-doc", self.preflight(
            here, "HEAD", "--root", str(root), "--run-dir", "docs/features/demo")[1])

    def test_a_run_name_is_not_a_pattern(self):
        root = self.verified()
        write(root / "docs/features/a[b]/verification.md", "x\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "verify")
        write(root / "src/app.py", "def run(): return 3\n")
        git(root, "commit", "-qam", "code")
        write(root / "docs/features/ab/verification.md", "x\n")
        git(root, "add", ".")
        git(root, "commit", "-qm", "another run")
        self.assertIn("gap: 1 non-doc", self.preflight(root, "HEAD", "--run-dir", "docs/features/a[b]")[1])

    def test_a_shallow_clone_cannot_date_the_verification(self):
        root = self.verified()
        git(root, "commit", "-qam", "code")
        shallow = root.parent / "shallow"
        git_repo.clone(root.as_uri(), shallow, "--depth", "1")
        write(shallow / "docs/notes.md", "x\n")
        code, out = self.preflight(shallow, "HEAD", "--run-dir", "docs/features/demo")
        said = ("not checked: this shallow clone may not reach the commit of"
                " docs/features/demo/verification.md")
        self.assertEqual((code, said in out), (0, True), out)
        # What did change after the point where it ends is still a gap.
        write(shallow / "src/app.py", "def run(): return 4\n")
        code, out = self.preflight(shallow, "HEAD", "--run-dir", "docs/features/demo")
        self.assertEqual((code, "gap: 1 non-doc" in out, said in out), (1, True, False), out)
        # The commit is within reach: the check stands.
        write(root / "docs/features/demo/verification.md", "again\n")
        git(root, "commit", "-qam", "verify again")
        deeper = root.parent / "deeper"
        git_repo.clone(root.as_uri(), deeper, "--depth", "2")
        write(deeper / "docs/notes.md", "x\n")
        code, out = self.preflight(deeper, "HEAD", "--run-dir", "docs/features/demo")
        self.assertEqual((code, "not checked" in out), (0, False), out)

    def test_the_users_log_settings_do_not_matter(self):
        root = self.verified()
        git(root, "checkout", "-q", "--", ".")
        write(root / "docs/notes.md", "x\n")
        seen = []
        real = rp.cli.runner("git")

        def run(args):
            seen.append(args)
            return real(args)
        self.assertEqual(rp.run("main", root=root, run_dir=root / "docs/features/demo", git=run)[1], [])
        self.assertFalse([args for args in seen if "log" in args or "show" in args])

    def test_a_deleted_verification_does_not_exist(self):
        root = self.verified()
        git(root, "rm", "-q", "docs/features/demo/verification.md")
        for flags in ((), ("--committed-only",)):
            write(root / "docs/features/demo/idea.md", f"{flags}\n")
            git(root, "add", ".")
            git(root, "commit", "-qm", "gone")
            code, out = self.preflight(root, "HEAD", "--run-dir", "docs/features/demo", *flags, base="HEAD~1")
            self.assertEqual((code, "verification.md does not exist" in out), (0, True), out)

    def test_a_git_failure_is_never_a_clean_check(self):
        root = self.verified()
        real = rp.cli.runner("git")

        def failing(args):
            if "rev-list" in args:
                raise subprocess.CalledProcessError(128, "git", stderr="fatal: bad object")
            return real(args)
        _, problems, code = rp.run("main", root=root, run_dir=root / "docs/features/demo", git=failing)
        self.assertEqual((code, problems), (1, ["review-preflight: stale-verification check failed: fatal: bad object"]))

    def test_cross_language_skip_detection_and_non_test_files_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")

            write(root / "tests/test_py.py", "@pytest.mark.xfail\n@unittest.expectedFailure\ndef test_a(): pass\n")
            write(root / "pkg/foo_test.go", 'func TestX(t *testing.T) { t.Skipf("later") }\n')
            write(root / "src/bar_test.rs", "#[ignore]\nfn it_works() {}\n")
            write(root / "web/a.spec.ts", "describe.skip('s', () => {});\ntest.fixme('f', () => {});\n")
            # Non-test file should not trigger broken-verification gap
            write(root / "src/helper.py", "# pytest.skip('example in comment')\n")

            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 1, out)
            joined = "\n".join(json.loads(out)["problems"])
            for path in ("tests/test_py.py", "pkg/foo_test.go", "src/bar_test.rs", "web/a.spec.ts"):
                self.assertIn(path, joined)
            self.assertNotIn("src/helper.py", joined)

    def test_standards_that_cannot_be_read_are_a_problem(self):
        root = self._repo()
        for text, said in (
                ('[{"id": "S1"},]', "docs/standards.json is not valid JSON: "),
                ("", "docs/standards.json is not valid JSON: "),
                ('{"standard": []}', 'docs/standards.json is not a list, and has no "standards" list'),
                ('{"standards": {}}', 'docs/standards.json is not a list, and has no "standards" list'),
                ("[" * 200000, "docs/standards.json is not valid JSON: "),
                ('"a"', 'docs/standards.json is not a list, and has no "standards" list')):
            with self.subTest(text=text):
                write(root / "docs/standards.json", text)
                model, problems, code = rp.run("HEAD", root=root)
                self.assertEqual((model["standards"], len(problems), code), ([], 1, 1))
                self.assertTrue(problems[0].startswith(f"review-preflight: standards not checked: {said}"), problems)
        for text, count in (("[]", 0), ('{"standards": []}', 0), ('{"standards": [{"id": "S1", "status": "advisory"}]}', 1),
                            ('\ufeff[{"id": "S1", "status": "enforced"}]', 1)):
            with self.subTest(text=text):
                write(root / "docs/standards.json", text)
                model, problems, _ = rp.run("HEAD", root=root)
                self.assertEqual((len(model["standards"]), problems), (count, []))
        (root / "docs/standards.json").write_bytes(b'["\xff"]')
        self.assertTrue(rp.run("HEAD", root=root)[1][0].startswith("review-preflight: standards not checked: cannot read docs/standards.json: "))
        (root / "docs/standards.json").unlink()
        self.assertEqual(rp.run("HEAD", root=root)[1], [])

    def test_standards_in_a_folder_that_cannot_be_opened_are_a_problem(self):
        root = self._repo()
        write(root / "a.py", "x = 1\n")
        for silent, lock in locked.both(root / "docs"):
            with self.subTest(silent=silent), lock:
                self.assertEqual([p.split(" [")[0] for p in rp.run("HEAD", root=root)[1]],
                                 ["review-preflight: standards not checked: cannot read docs/standards.json:"])

    def _standards(self, entries, *paths):
        """The ids that apply when PATHS are added, and the rest of what is
        said about ENTRIES, the standards."""
        root = self._repo()
        write(root / "docs/standards.json", json.dumps(entries))
        git(root, "commit", "-am", "standards")
        for path in paths:
            write(root / path, "x\n")
        model, problems, code = rp.run("HEAD", root=root)
        self.assertEqual((problems, code), ([], 0))
        return ([s["id"] for s in model["standards"]], [s["id"] for s in model["other_standards"]], model["not_checked"])

    def test_a_standard_applies_to_the_paths_that_name_its_domain(self):
        names = ("api", "web app", "Billing", "docs", "pipeline", "eval", "all", "wallet", "error-handling", ["cli", "api"], "", None)
        entries = [{"slug": str(name), "status": "enforced", "domain": name} for name in names]
        always = ["all", "", "None"]
        for path, applies in (
                ("src/api/a.py", ["api", "['cli', 'api']"]), ("api.go", ["api", "['cli', 'api']"]), ("src/rapid/a.py", []),
                ("packages/web-app/a.ts", ["web app"]), ("web/a.ts", []), ("src/billing_rules.py", ["Billing"]),
                ("docs/guide.md", ["docs", "pipeline"]), ("skills/a/SKILL.md", ["docs", "pipeline"]), ("evals/a.json", ["eval"]),
                ("src/wallet/a.py", ["wallet"]), ("lib/error/handling.py", ["error-handling"])):
            with self.subTest(path=path):
                found, others, notes = self._standards(entries, path)
                self.assertEqual(sorted(found), sorted(applies + always))
                self.assertEqual(sorted(found + others), sorted(map(str, names)))
                self.assertEqual(notes, [])

    def test_a_domain_may_be_written_in_more_than_one_way(self):
        for path, fit, others in (
                ("src/web/a.ts", ["api, web"],
                 ["src/api"]),
                ("src/api/a.ts", ["api / web", "src/api"],
                 []),
                ("web/a.ts", ["api|web"],
                 []),
                ("lib/a.ts", [],
                 ["api|web"]),
                ("web/a", [["x", "b;web"]],
                 []),
                ("a.ts", ["all files", "ALL ", "api, all", "all code", "*", "**", "**/*", "*.*", ", "],
                 ["overall", "all except tests", "src/all", "src/**", "???", "-", ["", "api"]]),
                ("src/a.c", ["C/C++", "C & C++"],
                 []),
                ("src/API/a", ["API"],
                 []),
                ("api/7/a", [7],
                 [])):
            with self.subTest(path=path):
                entries = [{"slug": str(domain), "status": "enforced", "domain": domain} for domain in fit + others]
                self.assertEqual(self._standards(entries, path)[:2], (list(map(str, fit)), list(map(str, others))))

    def test_the_standards_of_other_domains_are_counted(self):
        root = self._repo()
        write(root / "docs/standards.json", json.dumps([
            {"slug": n, "status": "advisory", "domain": d} for n, d in (("a", "web"), ("b", "api"), ("c", "web"), ("d", ["x", "y"]))]))
        _, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root)])
        self.assertIn("review-preflight: standards of other domains, for you to judge: api (1), web (2), x, y (1)\n", out)

    def test_a_standard_that_is_left_out_is_named(self):
        found, others, notes = self._standards([
            {"slug": "a", "status": "enforce"}, {"id": "b"}, "c", {"status": None, "domain": "api"}, {"slug": "d", "status": "Enforced"}], "a.py")
        self.assertEqual((found, others), (["d"], []))
        self.assertEqual(notes, ["standards not checked: 4 without the status enforced or advisory: a, b, entry 3, entry 4"])
        retired = [{"slug": status, "status": status} for status in ("deprecated", "Retired", "superseded", "draft", "proposed", "disabled", "off")]
        self.assertEqual(self._standards(retired, "a.py"), ([], [], []))
        many = [{"slug": f"s{n}"} for n in range(12)] + [{"slug": "x\ny" * 99}]
        self.assertEqual(self._standards(many, "a.py")[2], [
            "standards not checked: 13 without the status enforced or advisory: s0, s1, s2, s3, s4, s5, s6, s7, s8, s9 and 3 more"])
        self.assertEqual(self._standards(many[:10], "a.py")[2], [
            "standards not checked: 10 without the status enforced or advisory: s0, s1, s2, s3, s4, s5, s6, s7, s8, s9"])
        self.assertEqual(self._standards(many[-1:] + [{"slug": " "}], "a.py")[2], [
            f"standards not checked: 2 without the status enforced or advisory: {('x y' * 99)[:80]}, entry 2"])

    def test_an_added_file_that_cannot_be_read_is_named(self):
        root = self._repo()
        write(root / "a.py", "x = 1\n")
        write(root / "b.py", "x = 1\n")
        real = Path.read_bytes

        def read_bytes(path):
            if path.suffix == ".py":
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)
        with mock.patch.object(Path, "read_bytes", read_bytes):
            model, problems, code = rp.run("HEAD", root=root)
        self.assertEqual((problems, code), ([], 0))
        self.assertEqual([line.split(": [")[0] for line in model["not_checked"]], ["not scanned: a.py cannot be read", "not scanned: b.py cannot be read"])

    def _gaps(self, files):
        """The skipped tests reported when FILES, {path: lines}, are added."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            for path, lines in files.items():
                write(root / path, "\n".join(lines) + "\n")
            _, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
        return sorted(json.loads(out)["problems"])

    # The `~` keeps this file from reading as a skipped test itself.
    SKIPS = {
        "src/a.test.ts": ["it.o~nly('a', f)", "describe.o~nly('a', f)", "it.s~kip.each([1])('a', f)", "test.concurrent.s~kip('a', f)",
                          "test.o~nly.each`x`", "f~it('a', f)", "fdes~cribe('a', f)", "xte~st('a', f)", "xcon~text('a', f)", "context.o~nly('a', f)",
                          "xi~t.each([1])('a', f)", "f~it.each`x`", "fdes~cribe.each([1])('a', f)", "test.o~nly<A>('a', f)", "  this.s~kip();", "t.s~kip('a')",
                          "test.describe.serial.o~nly('a', f)", "suite.s~kip('a', f)", "xspe~cify('a', f)"],
        "cypress/e2e/a.cy.ts": ["it.s~kip('a', f)"],
        "src/__tests__/a.ts": ["it.s~kip('a', f)"],
        "accounts/tests.py": ["@unittest.s~kip('a')", "raise unittest.Skip~Test('a')"],
        "tests/conftest.py": ["    pytest.s~kip('a')"],
        "src/ATest.java": ["@Dis~abled", "  @Ig~nore(\"a\")", "@Test(enab~led = false)", "@Test(groups = {\"a\"}, enab~led=false)"],
        "src/ATest.kt": ["@Ig~nore", 'xi~t("a") {', 'xdes~cribe("a") {', 'xte~st("a") {', 'f~it("a") {'],
        "Tests/QSpec.swift": ['xi~t("a") {', 'xcon~text("a") {', 'fdes~cribe("a") {'],
        "AppTests/AppTests.m": ['XCTS~kip(@"a");', 'xi~t(@"a", ^{', 'fi~t(@"a", ^{'],
        # Not in the table, so every marker is looked for.
        "test/a_test.dart": ["it.s~kip('a')", "xi~t('a')"], "a_test.go.tmpl": ["t.S~kip()"], "test_a.PY": ["@unittest.s~kip('a')"],
        "features/a.feature": ["@Ig~nore", "  @smoke @s~kip", "@dis~abled", "@ig~nore(\"a\")"],
        "a/tests/b.rs": ["#[ig~nore = \"a\"]"],
        "a/b_test.go": ["t.S~kipNow()"],
        "test/a.bats": ["  s~kip", "  s~kip \"a\""],
        "A.Tests/B.cs": ["[Fact(S~kip = \"a\")]", "[Theory(DisplayName = \"a\", S~kip = \"b\")]", "[Ig~nore(\"a\")]", "[Test, Ig~nore(\"a\")]", "[Ig~nore]",
                         "[InlineData(1, S~kip = \"a\")]", "[Fact(DisplayName = \"a (b)\", S~kip = Why)]", "[Fact(S~kip ="],
        "ATests/C.fs": ["[<Fact(S~kip = \"a\")>]"],
        "spec/a_spec.rb": ["xi~t 'a' do", "xdes~cribe A do", "RSpec.xdes~cribe(A) do", "xi~t(name) do", "xcon~text(name) do", "xspe~cify(name) do", "  s~kip 'a'", "  s~kip", "  pend~ing(\"a\")", "fi~t 'a' do"],
        "tests/ATest.php": ["$this->markTestS~kipped('a');", "self::markTestIncom~plete('a');", "})->s~kip('a');", "})->o~nly();", "xi~t('a', function () {", "xdes~cribe('a', function () {",
                              "xcon~text('a', function () {", "fdes~cribe('a', function () {", "f~it('a', function () {", "fcon~text('a', function () {"],
        "src/a.test.kts": ["@Ig~nore"], "src/a.test.groovy": ["@Ig~nore"], "src/ATest.scala": ["@Ig~nore"], "src/a.test.vue": ["it.o~nly('a')"],
        "ATests/A.swift": ["throw XCTS~kip(\"a\")", "@Test(.dis~abled(\"a\")) func a() {}"],
        "test/a_test.exs": ["@tag :s~kip", "@moduletag s~kip: \"a\""],
    }

    def test_a_skipped_test_is_found_in_every_stack(self):
        files = {path: [line.replace("~", "") for line in lines] for path, lines in self.SKIPS.items()}
        self.assertEqual(self._gaps(files), sorted(f"review-preflight: broken-verification gap in {path}:{number}: {line.strip()}"
                                                   for path, lines in files.items() for number, line in enumerate(lines, 1)))

    def test_what_only_looks_like_a_skipped_test_is_no_gap(self):
        same = [line.replace("~", "") for lines in self.SKIPS.values() for line in lines]
        self.assertEqual(self._gaps({
            "src/a.ts": same, "docs/test-plan.md": same, "src/A.java": same, "app/a.rb": same,
            "src/a.test.ts": ["chart.fit('x')", "fit(model)", "it.each([1])('a', f)", "it.skipIf(ci)('a', f)", "this.skip(10)", "t.skip(1).take(2)", "useQuery(q, { skip: true })", "readonly('a')",
                              "expect(only('a'))", "it('runs only one', f)", "skip", "context.skip('a')"],
            "tests/test_a.py": ["model.fit('x')", "@pytest.mark.skipif(ci, reason='a')", "skip = 1"],
            # What turns a test off in one language is ordinary in another.
            "tests/test_b.py": ["fit('y ~ x', data)", "it.skip(4)", "@Ignore"],
            "src/ATest.kt": ["stream.use { it.skip(4) }", "it.only('a')", "fit('a')", 'model.fit("a")'], "a/tests/b.rs": ["it.skip(2);"], "a/b_test.go": ["it.skip(2)"],
            "tests/ATest.php": ["$image->fit('crop');", "Image::fit('crop');", "$fit('a');", "$query->skip(5);", "$rows->only('a');", "})->only(['id']);", "})->skip(5);"],
            "ATests/A.swift": ["@Test() func a() { b.disabled(true) }"], "features/a.feature": ["@ignored", "# @skip", "Given a tag @skip", "| @skip |", "mail a@skip.com"],
            "test/a_test.exs": ["@tag skip: false", "@tag :skipped"], "test/a.bats": ["skip_if_ci", "run skip", "skip () {"], "test_plan.md": same,
            "src/ATest.java": ["@DisabledOnOs(WINDOWS)", "@IgnoreExtraProperties", "// @Disabled was here", "@Test() void a() { b.enabled = false; }"],
            "A.Tests/B.cs": ["[Fact]", "[JsonIgnore]", "[IgnoreDataMember]", "query.Skip = 1;", "[Query(Skip = 10)]", "[Column(Skip = false)]", "[Fact(Skip = null)]", "[Fact(DisplayName = \"Skip\")]"],
            "spec/a_spec.rb": ["skip_before_action :a", "pending.each { }", "pending", "exit 'a'", "skip = 1", "fit = 'a'"],
        }), [])

    def test_a_long_line_is_searched_for_skips_in_no_time(self):
        with linear_time.quick(2):
            for part in ("it.", "it.a.", "[Fact(", "[a, ", "@Test(", "x", " ", "test", "it.skip.a."):
                for pattern in [*(skip for _, skip in rp._SKIP_TEST), rp._ANY_SKIP]:
                    pattern.search(part * 20000 + "!")

    def test_secret_detection_never_echoes_secret_value(self):
        fake_aws = "AKIA" + "IOSFODNN7EXAMPLE"
        fake_ghp = "ghp_" + "a1b2c3d4e5f6" * 3
        fake_key = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")

            write(root / "src/config.py", f'AWS = "{fake_aws}"\nGH = "{fake_ghp}"\nOK = os.environ["GITHUB_TOKEN"]\n')
            write(root / "keys/id.txt", f"{fake_key}\n")

            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 1, out)
            joined = "\n".join(json.loads(out)["problems"])
            self.assertIn("potential secret added", joined)
            self.assertIn("src/config.py", joined)
            self.assertIn("keys/id.txt", joined)
            for secret in (fake_aws, fake_ghp, fake_key):
                self.assertNotIn(secret, out)

    def secrets_in(self, lines):
        """The kinds of secret the check names for each of LINES, in a file of its own."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "a.txt", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            for n, line in enumerate(lines):
                write(root / f"src/f{n}.py", line + "\n")
            _, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
        for line in lines:
            self.assertNotIn(line, out)
        return [re.findall(rf"potential secret added in src/f{n}\.py: (.*?) \(remove and rotate\)", out)
                for n in range(len(lines))]

    # Joined here, so that no scanner takes this file for a leak.
    MIXED = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0"
    HEX = "0123456789abcdef" * 4
    TOKENS = (
        ("AWS access key ID", "ASIA" + "ABCDEFGHIJKLMNOP"),
        ("GitHub token", "ghs_" + MIXED[:36]), ("GitHub token", "ghu_" + MIXED[:36]), ("GitHub token", "ghr_" + MIXED[:36]),
        ("GitHub token", "ghs_" + "123456_ey" + "JhbGciOiJSUzI1NiJ9.ey" + "JpYXQiOjE3MH0.c2ln-bmF0dXJl_x"),
        ("GitLab token", "glpat-" + "a1B2-c3D4_e5F6g7H8i9"), ("GitLab token", "glpat-" + MIXED[:27] + ".01.0z1abcdef"),
        ("GitHub token", "gho_" + MIXED[:36]), ("private key block", "-----BEGIN " + "PGP PRIVATE KEY BLOCK-----"),
        ("npm token", "npm_" + MIXED[:36]), ("PyPI token", "pypi-" + "AgEIcHlwaS5vcmc" + MIXED + MIXED),
        ("OpenAI service or admin key", "sk-svcacct-" + MIXED), ("OpenAI service or admin key", "sk-admin-" + MIXED),
        ("Hugging Face token", "hf_" + "abcdefghijklmnopqrstuvwxyzABCDEFGH"),
        ("SendGrid API key", "SG." + MIXED[:22] + "." + MIXED + "u1V"),
        ("DigitalOcean token", "dop_v1_" + HEX), ("Databricks token", "dapi" + HEX[:32]),
        ("Shopify token", "shpat_" + HEX[:32]), ("Linear API key", "lin_api_" + MIXED),
        ("Slack token", "xapp-" + "1-A0123ABC-1234567890-" + HEX),
        ("Slack webhook URL", "https://hooks.slack.com/" + "services/T01ABCDEF/B01ABCDEF/" + MIXED[:24]),
        ("private key block", "-----BEGIN " + "ENCRYPTED PRIVATE KEY-----"),
    )

    def test_each_token_format_is_a_secret(self):
        cases = [(kind, shape % token) for kind, token in self.TOKENS
                 for shape in ('KEY = "%s"', "KEY=%s", "https://x:%s@example.com/")]
        for (kind, line), found in zip(cases, self.secrets_in([line for _, line in cases])):
            with self.subTest(kind=kind, line=line[:22]):
                self.assertEqual(found, [kind])

    def test_a_password_or_key_in_the_code_is_a_lead_that_hides_it(self):
        kind, key, word = "password or key in the code", self.MIXED[:24], "hunter" + "2222"
        cases = (  # name, line, the line as it is shown
            ("a.py", f'API_KEY = "{key}"', 'API_KEY = "[value]"'),
            ("a.py", f"client = Client(secret_key='{key}', region='x')", "client = Client(secret_key='[value]', region='x')"),
            ("a.py", f'password = "{word}"', 'password = "[value]"'),
            ("a.py", f'os.environ["DB_PASSWORD"] = "{word}"', 'os.environ["DB_PASSWORD"] = "[value]"'),
            ("a.ts", f"const jwtSecret: string = '{key}';", "const jwtSecret: string = '[value]';"),
            ("a.ts", f"  authToken: '{key}',", "authToken: '[value]',"),
            ("a.js", f'{{ "accessKey": "{key}", "password": "{word}" }}', '{ "accessKey": "[value]", "password": "[value]" }'),
            ("a.go", f'token := "{key}"', 'token := "[value]"'),
            ("a.rb", f"'secret' => '{key}'", "'secret' => '[value]'"),
            ("a.php", f"define('X', 1); $db_password = '{word}';", "define('X', 1); $db_password = '[value]';"),
            ("a.js", f"if (token === '{key}') return;", "if (token === '[value]') return;"),
            # The same value may stand in the line again.
            ("a.php", f"['password' => '{word}', 'password_confirmation' => '{word}']", "['password' => '[value]', 'password_confirmation' => '[value]']"),
            ("a.js", f"try {{ f({{password:'{word}', again: '{word}'}}) }} catch (e) {{}}", "try { f({password:'[value]', again: '[value]'}) } catch (e) {}"),
            ("a.py", f'api_key: Optional[str] = "{key}"', 'api_key: Optional[str] = "[value]"'),
            ("a.py", f'password: str | None = "{word}"', 'password: str | None = "[value]"'),
            ("a.ts", f"apiKey: string | undefined = '{key}';", "apiKey: string | undefined = '[value]';"),
            ("a.py", f'token = "{key[:16]}"', 'token = "[value]"'), ("a.py", f'token = "{key[:15]}"', None),
            ("a.py", f'password = "{key[:8]}"', 'password = "[value]"'), ("a.py", f'password = "{key[:7]}"', None),
            ("a.php", "'password' => 'required|string|min:8',", None), ("a.php", "'token' => 'nullable|string|size:64',", None),
            ("a.py", 'private_key = "~/.ssh/id_ed25519_deploy"', None), ("a.py", 'private_key = "C:/keys/id_rsa_2048.pem"', None),
            ("a.py", f'eval(x, password="{word}")', 'eval(x, password="[value]")'),
            (".env", f'SIGNING_KEY="{key}"', 'SIGNING_KEY="[value]"'),
            ("a.js", f"const secret = process.env.A || '{key}';", "const secret = process.env.A || '[value]';"),
            *((name, line, None) for name, line in (
                ("a.py", f'name = "{key}"'), ("a.py", 'password = "password"'), ("a.py", 'api_key = os.environ["API_KEY_2"]'), ("a.py", 'token = "abc123"'),
                ("a.py", f'API_KEY = "your-{key}"'), ("a.py", f'API_KEY = "test_{key}"'), ("a.py", 'secret = "changeme12345678"'), ("a.py", f'token = "{"x1" * 12}"'),
                ("a.ts", 'token: "auth.reset.token.expired2",'), ("a.ts", 'secret: "projects/a-1/secrets/db-2/versions/3",'), ("a.ts", 'const tokenUrl = "https://a.b/v1/token/abc12345";'),
                ("a.ts", 'token: "https://a.b/v1/token/abc12345",'), ("a.ts", "const token = `${a1}-abcdefgh12345678`;"), ("a.ts", 'password: "Enter 8 characters or more",'),
                ("a.ts", 'accessToken: "next-auth.session-token.v2",'), ("a.ts", 'refreshToken: "refreshTokenCookieV2",'),
                ("a.css", '--token: "a1";'), ("a.md", f'API_KEY = "{key}"'), ("tests/test_a.py", f'API_KEY = "{key}"'), ("a.py", f'# API_KEY = "{key}"'))))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "a.txt", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            for n, (name, line, _) in enumerate(cases):
                write(root / f"d{n}" / name, line + "\n")
            model, problems, code = rp.run("HEAD", root=root)
        self.assertEqual((problems, code), ([], 0))
        self.assertNotIn(word, json.dumps(model))
        found = {(lead["file"], lead["kind"]): lead["snippet"] for lead in model["security_hazards"]}
        for n, (name, line, shown) in enumerate(cases):
            with self.subTest(line=line):
                self.assertEqual(found.get((f"d{n}/{name}", kind)), shown)

    def test_a_key_in_the_code_is_found_in_linear_time(self):
        for text in ("token" * 40_000, 'token = "' * 20_000, "token" + " " * 200_000, "token: " + "a" * 200_000, "token:" + "a | " * 50_000, "".join(f"token='{n:06}abcdefghijkl' " for n in range(8000)), 'token="' + "a" * 200_000, 'token="' + "a1" * 100_000, 'secret = x || ' * 15_000):
            with self.subTest(text[:12]), linear_time.quick(1):
                rp._without_values(text)

    def test_a_placeholder_is_no_secret(self):
        lines = [f"KEY={prefix}{'X' * size}" for prefix, size in (
            ("AKIA", 16), ("ghp_", 36), ("npm_", 36), ("glpat-", 20), ("sk-ant-api03-", 40), ("hf_", 34))]
        lines.append("https://hooks.slack.com/" + "services/T00000000/B00000000/" + "X" * 24)
        self.assertEqual(self.secrets_in(lines), [[]] * len(lines))
        self.assertEqual(self.secrets_in(["A=ghp_" + "x" * 36 + " B=ghp_" + self.MIXED[:36]]), [["GitHub token"]])

    def test_a_placeholder_ends_in_eight_equal_characters(self):
        lines = ["KEY=ghp_" + self.MIXED[:36 - n] + "z" * n for n in (4, 7, 8)]
        self.assertEqual(self.secrets_in(lines), [["GitHub token"], ["GitHub token"], []])

    def test_one_kind_in_a_file_is_one_problem(self):
        self.assertEqual(self.secrets_in(["A = 1\nB = 'gho_" + self.MIXED[:36] + "'\nC = 'ghp_" + self.MIXED[:36] + "'"]),
                         [["GitHub token"]])

    def test_no_other_line_shows_a_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "a.txt", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            tokens = [token for _, token in self.TOKENS] + ["eyJ" + "a1" * 1500 + ".eyJ" + "b2" * 1500 + "." + "c3" * 60]
            for n, token in enumerate(tokens):
                write(root / f"src/a{n}.js", f'eval("{token}")\ntry {{ f("{token}") }} catch (e) {{}}\n// lea' f'n: skip {token}\n')
                write(root / f"tests/b{n}.test.js", "it.sk" f"ip('{token}')\n")
                write(root / f"web/c{n}.css", f"a {{ outline: none; /* {token} */ }}\n")
            for args in ([], ["--json"]):
                _, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), *args])
                for said in ("eval/exec", "empty catch", "broken-verification", "anti-pattern", "lacks trigger", "[GitHub token]"):
                    self.assertIn(said, out)
                for token in tokens:
                    self.assertNotIn(token[:30] if len(token) > 30 else token, out)

    def test_a_shown_line_ends_where_it_did_and_hides_whole_secrets(self):
        gh, jwt = "ghp_" + self.MIXED[:36], "eyJ" + "a1" * 20 + ".eyJ" + "b2" * 20 + "." + "c3" * 20
        begin, end = "-----BEGIN " + "EC PRIVATE KEY-----", "-----END " + "EC PRIVATE KEY-----"
        key = begin + "\\nMHcCAQEE" + self.MIXED + "\\n" + self.MIXED + "\\n"
        pgp = "-----BEGIN " + "PGP PRIVATE KEY BLOCK-----\\n\\n" + self.MIXED + "\\n-----END " + "PGP PRIVATE KEY BLOCK-----"
        slack = "xoxb-" + "12345678901-12345678901-" + self.MIXED[:24]
        plain = "0123456789" * 12
        for line, shown in (
                ("  " + plain, plain[:80]),
                (f'f("{gh}") {plain}', f'f("[GitHub token]") {plain}'[:80 - len(gh) + len("[GitHub token]")]),
                (f"{gh},{gh}", "[GitHub token],[GitHub token]"),
                (f'f("{jwt}", password="hunter2")', 'f("[JWT bearer token]'),
                (plain[:70] + " " + gh + " " + plain, plain[:70] + " [GitHub token]"),
                (plain[:80] + " " + gh, plain[:80]),
                (f'e("{key}{end}", 1)', 'e("[private key block]'),
                (f'e("{key}', 'e("[private key block]'),
                (f'e("{begin}{end}", 1)', 'e("[private key block]", 1)'),
                (f'e("{pgp}", 1)', 'e("[private key block]'),
                (f"{begin} {'ASIA' + 'ABCDEFGHIJKLMNOP'} {self.MIXED}{end}", "[private key block]"),
                (f"{slack},{gh}", "[Slack token],[GitHub token]"),
                (plain[:79] + " " + gh, plain[:79] + " "),
                (f"{slack}_x = 1", "[Slack token] = 1"),
                ("glpat-" + self.MIXED[:27] + ".01.0z1abcdef;", "[GitLab token];"),
                ("ghs_12_ey" + "Jhb.eyJ" + "b2" * 6 + ".c3", "[GitHub token]")):
            with self.subTest(shown):
                self.assertEqual(rp.shown(line), shown)

    def test_hostile_lines_are_read_quickly(self):
        for text in ("ghs_1_eyJa-", "ghs_1_eyJaaaaaaaaaa.a", "glpat-", "sk-admin-", "sk-", "a", "SG.", "xapp-1-A-1"):
            with self.subTest(text):
                with linear_time.quick(5):
                    rp.shown(text * (200000 // len(text)))

    def test_names_that_only_look_like_tokens(self):
        lines = ["npm_config_registry_and_a_long_variable_name", "npm_lifecycle_event", "hf_hub_download(repo_id)",
                 "dapi_" + self.HEX, "SG.Foo.bar", "ghs_token", "glpat-short", "my_ghs_" + self.MIXED[:36],
                 "sk-admin-panel", "sk-admin-dashboard-sidebar-toggle", "glpat-your-personal-access-token",
                 "glpat-xxxx-xxxx-xxxx-xxxx-xxxx", "https://hooks.slack.com/services", "BEGIN PRIVATE KEY",
                 "-----BEGIN " + "PGP PUBLIC KEY BLOCK-----", "-----BEGIN " + "PUBLIC KEY-----"]
        self.assertEqual(self.secrets_in(lines), [[]] * len(lines))

    def test_secret_detection_openai_google_stripe_jwt_no_echo(self):
        fake_openai = "sk-proj-" + "A1b2c3d4e5" * 3
        fake_google = "AIza" + "0123456789abcde" * 2 + "fghij"
        fake_stripe_sk = "sk_live_" + "a1B2c3D4e5" * 2 + "f6g7"
        fake_stripe_rk = "rk_live_" + "z9Y8x7W6v5" * 2 + "u4t3"
        fake_jwt = ("eyJ" + "hbGciOiJIUzI1NiJ9"
                    + ".eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0"
                    + "." + "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")

            write(root / "src/openai.py", f'KEY = "{fake_openai}"\n')
            write(root / "src/google.py", f'KEY = "{fake_google}"\n')
            write(root / "src/stripe_sk.py", f'KEY = "{fake_stripe_sk}"\n')
            write(root / "src/stripe_rk.py", f'KEY = "{fake_stripe_rk}"\n')
            write(root / "src/auth.py", f'TOKEN = "{fake_jwt}"\n')
            write(root / "src/clean.py", 'PLACEHOLDER = "sk-proj-short"\nKEY = os.environ["OPENAI_API_KEY"]\n')

            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 1, out)
            problems = json.loads(out)["problems"]
            joined = "\n".join(problems)
            for path, label in (
                ("src/openai.py", "OpenAI project API key"),
                ("src/google.py", "Google API key"),
                ("src/stripe_sk.py", "Stripe live secret key"),
                ("src/stripe_rk.py", "Stripe live secret key"),
                ("src/auth.py", "JWT bearer token"),
            ):
                self.assertIn(f"potential secret added in {path}: {label}", joined)
            self.assertNotIn("src/clean.py", joined)

            code_h, out_h = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root)])
            self.assertEqual(code_h, 1, out_h)
            for secret in (fake_openai, fake_google, fake_stripe_sk, fake_stripe_rk, fake_jwt):
                self.assertNotIn(secret, out)
                self.assertNotIn(secret, out_h)

    def _committed_problems(self, files, config=(), base_files=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            for rel, text in {"seed.txt": "seed\n", **(base_files or {})}.items():
                write(root / rel, text)
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            for key, value in config:
                git(root, "config", key, value)
            for rel, text in files.items():
                write(root / rel, text)
            git(root, "add", ".")
            git(root, "commit", "-m", "change")
            worktree = rp.run("HEAD~1", root=root)[1]
            self.assertEqual(rp.run("HEAD~1", root=root, committed_only=True)[1], worktree)
            return worktree

    def test_non_ascii_doc_is_not_a_stale_verification_code_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "docs/verification.md", "ok\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "verify")
            write(root / "docs/caf\u00e9.md", "note\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "doc")
            self.assertEqual(
                rp.run("HEAD~1", root=root, run_dir=root / "docs")[1], [])

    def test_scans_ignore_user_diff_config(self):
        key = "AKIA" + "ABCDEFGHIJKLMNOP"
        adr = "docs/adr/0001-x.md"
        for config in (("diff.mnemonicPrefix", "true"), ("diff.noprefix", "true"),
                       ("color.diff", "always"), ("diff.external", "true")):
            with self.subTest(config=config):
                self.assertEqual(
                    self._committed_problems(
                        {"s.py": f"k = '{key}'\n", adr: "# X\n\n## Decision\n\nNew.\n"},
                        [config],
                        {adr: "# X\n\n## Decision\n\nOld.\n"}),
                    [f"review-preflight: {adr} modifies existing ## Decision section"
                     " (ADRs are never rewritten — supersede instead)",
                     "review-preflight: potential secret added in s.py:"
                     " AWS access key ID (remove and rotate), line 1"])

    def test_scans_name_quoted_and_spaced_paths(self):
        key = "AKIA" + "ABCDEFGHIJKLMNOP"
        for rel in ("caf\u00e9.py", "my file.py", 'q"uo\\te.py', "tab\there.py"):
            with self.subTest(rel=rel):
                self.assertEqual(
                    self._committed_problems({rel: f"k = '{key}'\n"}),
                    [f"review-preflight: potential secret added in {rel}:"
                     " AWS access key ID (remove and rotate), line 1"])

    def test_added_line_that_looks_like_a_header_stays_content(self):
        key = "AKIA" + "ABCDEFGHIJKLMNOP"
        self.assertEqual(
            self._committed_problems({"s.py": f"++ b/other.py\nk = '{key}'\n"}),
            ["review-preflight: potential secret added in s.py:"
             " AWS access key ID (remove and rotate), line 2"])

    def test_spec_lint_runs_when_docs_spec_touched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")

            write(root / "docs/spec/app/demo.md", "# Demo\n\n## Requirements\n\n- REQ-001: unlinked\n")
            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 1, out)
            joined = "\n".join(json.loads(out)["problems"])
            self.assertIn("spec-lint:", joined)

            write(root / "tests/test_demo.py", "")
            write(
                root / "docs/spec/app/demo.md",
                "# Demo\n\n## Current shipped behavior\n\nWorks.\n\n"
                "## Invariants\n\nSafe.\n\n"
                "## Requirements\n\n- REQ-001: covered by `tests/test_demo.py`.\n",
            )
            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 0, out)

    def lean_problems(self, root, *args):
        _, out = cli_contract.capture(
            rp.main, ["main", "HEAD", "--root", str(root), "--json", *args])
        return [p.split("review-preflight: lean: marker in ")[1].split()[0]
                for p in json.loads(out)["problems"] if "lean:" in p]

    def test_lean_markers_are_found_below_the_repo_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            git(root, "checkout", "-q", "-b", "feat")
            write(root / "sub/a.py", "# lean: x\n# until y\n")
            write(root / "sub/sp \u00e9.py", "# lean: x\n# until y\n")
            write(root / "sub/b.py", "# lean: x\n")
            git(root, "add", ".")
            self.assertEqual(self.lean_problems(root / "sub"), ["sub/b.py"])
            git(root, "commit", "-m", "work")
            self.assertEqual(self.lean_problems(
                root / "sub", "--committed-only"), ["sub/b.py"])

    def test_only_the_added_lean_marker_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "a.py", "# lean: x\ny = 1\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            write(root / "a.py", "# lean: x\ny = 1\n# lean: x\n")
            write(root / "b.py", "\x0c# lean: x\n")
            self.assertEqual(self.lean_problems(root), ["a.py", "b.py"])
            git(root, "add", ".")
            self.assertEqual(self.lean_problems(root), ["a.py", "b.py"])

    def test_a_lean_marker_is_judged_whole(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            write(root / "old.py", "# until y\nx = 1\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            write(root / "a.py", "# lean: one lock\n# until it is slow\n")
            write(root / "old.py", "# lean: x\n# until y\nx = 1\n")
            write(root / "b.py", "x = 1  # lean: one lock\n")
            write(root / "c.py", 's = "# lean: one lock"\n')
            git(root, "add", "a.py", "old.py")
            code, out = cli_contract.capture(
                rp.main, ["main", "HEAD", "--root", str(root), "--json"])
        self.assertEqual(code, 1, out)
        self.assertEqual(
            [p for p in json.loads(out)["problems"] if "lean:" in p],
            ["review-preflight: lean: marker in b.py lacks trigger/upgrade"
             " clause: one lock"])

    def test_usage_error(self):
        for argv in ([], ["--unknown"], ["main", "--bogus"], ["main", "--root"],
                     ["main", "--root", ".", "--root", "."], ["main", "--run-dir"]):
            with self.subTest(argv=argv):
                code, out = cli_contract.capture(rp.main, argv)
                self.assertEqual(code, 2, out)
                self.assertIn("review-preflight: usage:", out)


class TestAProjectBelowTheTopOfItsRepo(Repo, unittest.TestCase):
    def setUp(self):
        self.root = self._repo()
        self.app = self.root / "packages/app"
        write(self.app / "src/a.py", "a = 1\n")
        write(self.app / "docs/features/f1/verification.md", "# Verified\n")
        write(self.app / "docs/standards.json", json.dumps(
            [{"id": i, "status": "enforced", "statement": "x", "domain": d} for i, d in (("S1", "pipeline"), ("S2", "eval"))]))
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "app")
        git(self.root, "checkout", "-qb", "feat")

    def check(self, name, problems, standards, root=None):
        """The result for one new file NAME, before and after its commit."""
        write(self.root / name, "x\n")
        for committed in (False, True):
            if committed:
                git(self.root, "add", ".")
                git(self.root, "commit", "-m", name)
            for relative in ("false", "true"):
                git(self.root, "config", "diff.relative", relative)
                for flags in ({}, {"committed_only": True}) if committed else ({},):
                    with self.subTest(name=name, committed=committed, relative=relative, **flags):
                        model, found, _code = rp.run("main", root=root or self.app, run_dir=Path("docs/features/f1"), **flags)
                        self.assertEqual([p.removeprefix("review-preflight: ") for p in found], problems)
                        self.assertEqual([s["id"] for s in model["standards"]], standards)

    def test_a_change_of_its_docs_is_no_change_of_code(self):
        self.check("packages/app/docs/notes.md", [], ["S1"])

    def test_its_specs_are_checked(self):
        self.check("packages/app/docs/spec/auth.md", ["spec-lint: docs/spec/auth.md: expected docs/spec/<product>/<capability>.md"], ["S1"])

    def test_its_evals_and_skills_go_by_their_folder(self):
        gap = "stale-verification gap: {} non-doc file(s) changed since docs/features/f1/verification.md was last committed"
        self.check("packages/app/evals/a.txt", [gap.format(1)], ["S2"])
        self.check("packages/app/skills/a.txt", [gap.format(2)], ["S1", "S2"])

    def test_a_folder_that_only_ends_like_docs_is_code(self):
        gap = "stale-verification gap: 1 non-doc file(s) changed since docs/features/f1/verification.md was last committed"
        self.check("packages/app/src/docs/spec/a.py", [gap], [])

    def test_a_domain_may_name_the_folder_of_the_project(self):
        write(self.app / "docs/standards.json", '[{"id": "S3", "status": "enforced", "statement": "x", "domain": "app"}]')
        git(self.root, "commit", "-qam", "standards")
        git(self.root, "branch", "-f", "main")
        write(self.app / "docs/standards.json", '[{"id": "S3", "status": "enforced", "statement": "y", "domain": "app"}]')
        self.assertEqual([s["id"] for s in rp.run("main", root=self.app)[0]["standards"]], ["S3"])

    def test_a_new_file_in_a_project_named_docs_keeps_its_own_name(self):
        site = self.root / "docs"
        write(site / "docs/features/f1/verification.md", "# Verified\n")
        write(site / "docs/standards.json", (self.app / "docs/standards.json").read_text(encoding="utf-8"))
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "site")
        git(self.root, "branch", "-f", "main")
        self.check("docs/docs/notes.md", [], ["S1"], root=site)
        self.check("docs/docs/spec/auth.md", ["spec-lint: docs/spec/auth.md: expected docs/spec/<product>/<capability>.md"], ["S1"], root=site)


class TestNothingToReview(Repo, unittest.TestCase):
    def test_a_range_that_changes_no_file_is_a_problem(self):
        root = self._repo()
        git(root, "branch", "old")
        nothing, start, left = ("review-preflight: nothing was checked: {} changes no file", "; is {} the commit that the work started from?",
                                "; uncommitted changes were not looked at")
        def check(expected, *args, **options):
            with self.subTest(args=args, options=options):
                model, problems, code = rp.run(*args, root=root, **options)
                self.assertEqual((problems, code, model["problems"]), (expected, 1 if expected else 0, expected))
        check([nothing.format("main...HEAD") + start.format("main")], "main")
        check([nothing.format("main...main") + start.format("main") + left], "main", "main")
        write(root / "notes.txt", "x")
        check([], "main")
        check([nothing.format("main...HEAD") + start.format("main") + left], "main", committed_only=True)
        git(root, "add", ".")
        git(root, "commit", "-m", "notes")
        check([], "old")
        check([], "old", "main")
        check([nothing.format("main...old") + start.format("main") + left], "main", "old")
        git(root, "revert", "--no-edit", "HEAD")
        check([nothing.format("old...HEAD")], "old")
        code, out = cli_contract.capture(rp.main, ["main", "--root", str(root)])
        self.assertEqual((code, out.splitlines()[-1]), (1, "review-preflight: 1 problem(s)"))


if __name__ == "__main__":
    unittest.main()
