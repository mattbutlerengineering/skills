"""kb_harvest.py (issue #681): the knowledge-base skill's transcript
miner — check-failed -> fix -> check-passed arcs and recurring tool
errors from Claude Code session transcripts, proposed for review.

Every transcript here is synthetic: a fixture tree that mimics the
harness's JSONL shape (assistant tool_use, user tool_result) under a
temporary projects directory. No real session content is read or
copied by the suite.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import linear_time  # noqa: E402
import git_repo  # noqa: E402
import kb  # noqa: E402
import kb_harvest  # noqa: E402

REPO = "/work/acme.app"
DAY = 86400


class Session:
    """Builds one synthetic transcript, a JSONL record per line."""

    def __init__(self, sid="s1", cwd=REPO):
        self.sid, self.cwd, self.lines, self.n = sid, cwd, [], 0

    def _record(self, kind, content):
        self.lines.append(json.dumps({
            "type": kind, "sessionId": self.sid, "cwd": self.cwd,
            "timestamp": f"2026-10-01T00:00:{len(self.lines):02d}Z",
            "message": {"role": kind, "content": content}}))

    def tool(self, name, inputs, result, error=False):
        self.n += 1
        use_id = f"toolu_{self.n}"
        self._record("assistant", [{"type": "tool_use", "id": use_id,
                                    "name": name, "input": inputs}])
        item = {"type": "tool_result", "tool_use_id": use_id,
                "content": result}
        if error:
            item["is_error"] = True
        self._record("user", [item])
        return self

    def bash(self, command, result="ok", error=False):
        return self.tool("Bash", {"command": command}, result, error)

    def edit(self, path):
        return self.tool("Edit", {"file_path": path, "old_string": "a",
                                  "new_string": "b"}, "updated")

    def text(self):
        return "\n".join(self.lines) + "\n"


class Tree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.projects = Path(self._tmp.name) / "projects"
        self.slug = "-work-acme-app"
        self.dir = self.projects / self.slug
        self.dir.mkdir(parents=True)
        self.now = time.time()

    def save(self, session, name=None, age_days=0, where=None):
        path = (where or self.dir) / (name or f"{session.sid}.jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(session.text(), encoding="utf-8")
        stamp = self.now - age_days * DAY
        os.utime(path, (stamp, stamp))
        return path

    def harvest(self, **kwargs):
        return kb_harvest.harvest(REPO, self.projects, now=self.now,
                                  **kwargs)


class TestLocate(Tree):
    def test_slug_replaces_every_non_alphanumeric(self):
        self.assertEqual(kb_harvest.slug("/work/acme.app/x_y"),
                         "-work-acme-app-x-y")

    def test_legacy_slug_keeps_dots(self):
        self.assertEqual(kb_harvest.legacy_slug("/work/acme.app"),
                         "-work-acme.app")

    def test_finds_the_project_and_its_worktree_dirs(self):
        worktree = self.projects / f"{self.slug}--claude-worktrees-w1"
        worktree.mkdir()
        (self.projects / f"{self.slug}-other").mkdir()
        self.assertEqual(kb_harvest.project_dirs(REPO, self.projects),
                         [self.dir, worktree])

    def test_worktree_dirs_are_found_without_a_main_dir(self):
        # A repo worked only through worktrees has no main slug dir.
        self.dir.rmdir()
        worktree = self.projects / f"{self.slug}--claude-worktrees-w1"
        worktree.mkdir()
        self.assertEqual(kb_harvest.project_dirs(REPO, self.projects),
                         [worktree])

    def test_a_legacy_main_dir_beats_new_slug_worktrees(self):
        # #2285 stopped at the new slug's worktrees and never tried the
        # legacy slug's main dir, the interactive sessions.
        self.dir.rmdir()
        legacy = self.projects / "-work-acme.app"
        legacy.mkdir()
        (self.projects / f"{self.slug}--claude-worktrees-x").mkdir()
        self.assertEqual(kb_harvest.project_dirs(REPO, self.projects),
                         [legacy])

    def test_falls_back_to_the_legacy_slug(self):
        self.dir.rmdir()
        legacy = self.projects / "-work-acme.app"
        legacy.mkdir()
        self.assertEqual(kb_harvest.project_dirs(REPO, self.projects),
                         [legacy])

    def test_a_long_path_matches_its_truncated_prefix(self):
        long_repo = "/" + "a" * 230
        hashed = self.projects / (kb_harvest.slug(long_repo)[:200] + "-1x2y")
        hashed.mkdir()
        self.assertEqual(kb_harvest.project_dirs(long_repo, self.projects),
                         [hashed])

    def test_no_project_dir_is_one_problem(self):
        self.dir.rmdir()
        result, problems = self.harvest()
        self.assertIsNone(result)
        self.assertEqual(problems, [
            f"harvest: no Claude Code transcripts for {REPO} under"
            f" {self.projects} (looked for {self.slug})"])


def real_git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=Tester",
         "-c", "commit.gpgsign=false", *git_repo.NO_HOOKS, *args], cwd=cwd, check=True,
        capture_output=True, text=True)


class TestLinkedWorktree(Tree):
    """Issue #710: run from a linked worktree, harvest looked up the
    worktree's own slug and found no transcripts. It anchors at the main
    checkout, the parent of git's common dir."""

    def setUp(self):
        super().setUp()
        base = Path(self._tmp.name).resolve()
        self.main, self.linked = base / "main", base / "linked"
        git_repo.init(self.main, "-b", "main")
        real_git(self.main, "commit", "-q", "--allow-empty", "-m", "seed")
        real_git(self.main, "worktree", "add", "-q", str(self.linked))
        self.main_dir = self.projects / kb_harvest.slug(self.main)

    def test_finds_the_main_checkouts_transcripts(self):
        self.save(Session(cwd=str(self.main)), where=self.main_dir)
        result, problems = kb_harvest.harvest(self.linked, self.projects,
                                              now=self.now)
        self.assertEqual(problems, [])
        self.assertEqual(result["scanned"]["dirs"], [str(self.main_dir)])

    def test_the_problem_names_the_main_checkouts_slug(self):
        result, problems = kb_harvest.harvest(self.linked, self.projects,
                                              now=self.now)
        self.assertIsNone(result)
        self.assertEqual(problems, [
            f"harvest: no Claude Code transcripts for {self.linked} under"
            f" {self.projects} (looked for"
            f" {kb_harvest.slug(self.main)})"])


class TestSubmodule(Tree):
    """Issue #1862: in a submodule the common dir is
    <super>/.git/modules/<name>, whose parent is not a checkout; only a
    linked worktree maps to the common dir's parent."""

    def test_a_submodule_is_its_own_main_checkout(self):
        base = Path(self._tmp.name).resolve()
        lib, sup = base / "lib", base / "sup"
        git_repo.init(lib, "-b", "main")
        real_git(lib, "commit", "-q", "--allow-empty", "-m", "seed")
        git_repo.init(sup, "-b", "main")
        real_git(sup, "commit", "-q", "--allow-empty", "-m", "seed")
        real_git(sup, "-c", "protocol.file.allow=always", "submodule",
                 "add", "-q", str(lib), "sub")
        self.assertEqual(kb_harvest.main_checkout(sup / "sub"),
                         sup / "sub")


class TestSelect(Tree):
    def test_default_is_the_newest_top_level_session(self):
        self.save(Session("old"), age_days=2)
        newest = self.save(Session("new"))
        self.save(Session("agent"), name="agent-x.jsonl")
        self.assertEqual(kb_harvest.select(
            [self.dir], days=None, session=None, now=self.now), [newest])

    def test_without_a_main_dir_the_newest_worktree_session_wins(self):
        # project_dirs returns only worktree dirs, sorted by name, when a
        # repo has no main dir: the newest session is not in the first.
        first = self.projects / (self.slug + "--claude-worktrees-aaa")
        second = self.projects / (self.slug + "--claude-worktrees-bbb")
        self.save(Session("old"), age_days=2, where=first)
        newest = self.save(Session("new"), where=second)
        self.assertEqual(kb_harvest.select(
            [first, second], days=None, session=None, now=self.now),
            [newest])

    def test_a_main_dir_keeps_the_default_to_its_own_sessions(self):
        wt = self.projects / (self.slug + "--claude-worktrees-feat")
        mine = self.save(Session("main"), age_days=1)
        self.save(Session("wt"), where=wt)
        self.assertEqual(kb_harvest.select(
            [self.dir, wt], days=None, session=None, now=self.now), [mine])

    def test_days_takes_every_transcript_in_the_window(self):
        inside = self.save(Session("a"), age_days=1)
        nested = self.save(Session("b"), name="subagents/agent-b.jsonl",
                           where=self.dir / "a")
        self.save(Session("c"), age_days=9)
        self.assertEqual(kb_harvest.select(
            [self.dir], days=7, session=None, now=self.now),
            sorted([inside, nested]))

    def test_session_by_id(self):
        wanted = self.save(Session("abc"), age_days=3)
        self.save(Session("new"))
        self.assertEqual(kb_harvest.select(
            [self.dir], days=None, session="abc", now=self.now), [wanted])

    def test_a_session_path_is_scanned_once_however_many_dirs(self):
        path = self.save(Session("s1"))
        dirs = [self.dir, self.projects / "a", self.projects / "b"]
        self.assertEqual(kb_harvest.select(
            dirs, days=None, session=str(path), now=self.now), [path])

    def test_session_is_found_in_a_worktree_dir(self):
        # Issue #1995: --session only looked in the first dir.
        wt = self.projects / (self.slug + "--claude-worktrees-feat")
        wanted = self.save(Session("s-wt"), where=wt)
        self.assertEqual(kb_harvest.select(
            [self.dir, wt], days=None, session="s-wt", now=self.now),
            [wanted])
        result, problems = self.harvest(session="s-wt")
        self.assertEqual(problems, [])
        self.assertEqual(result["scanned"]["transcripts"], 1)

    def test_unknown_session_is_a_problem(self):
        self.save(Session("new"))
        result, problems = self.harvest(session="nope")
        self.assertEqual(problems, [
            f"harvest: no session transcript 'nope' in {self.dir}"])


class TestMine(Tree):
    def test_failed_edit_passed_is_an_arc(self):
        self.save(Session()
                  .bash("cd /work/acme.app && python3 -m unittest discover"
                        " tests", "Exit code 1\nFAILED (failures=1)",
                        error=True)
                  .edit(f"{REPO}/src/a.py")
                  .edit(f"{REPO}/tests/test_a.py")
                  .bash("python3 -m unittest discover tests -q", "OK"))
        result, problems = self.harvest()
        self.assertEqual(problems, [])
        self.assertEqual(result["arcs"], [{
            "check": "python3 -m unittest",
            "failure": "FAILED (failures=1)",
            "fixed_by": ["src/a.py", "tests/test_a.py"],
            "attempts": 1,
            "session": "s1",
            "failed_at": "2026-10-01T00:00:01Z",
            "passed_at": "2026-10-01T00:00:07Z",
        }])

    def test_a_retry_with_no_edit_between_is_not_an_arc(self):
        self.save(Session()
                  .bash("make check", "Exit code 2\nboom", error=True)
                  .bash("make check", "ok"))
        result, _ = self.harvest()
        self.assertEqual(result["arcs"], [])

    def test_a_file_that_a_shell_command_edits_is_a_fix(self):
        for command, files in (
                ("sed -i 's/a;b/c d/' src/a.py", ["src/a.py"]),
                ("sed -i -e 's/a/b/' -e 's/c/d/' src/a.py b.py", ["b.py", "src/a.py"]),
                ("sed -Ei.bak 's/a/b/' src/a.py", ["src/a.py"]),
                ("sed --in-place 's/a/b/' src/a.py", ["src/a.py"]),
                ("sed -i '' 's/a/b/' src/a.py", ["src/a.py"]),
                ("perl -pi -e 's/a/b/' src/a.py", ["src/a.py"]),
                ("cat > src/a.py <<'E'\nx = 1 > 0\nsed -i s/a/b/ no.py\nE", ["src/a.py"]),
                ("cat <<E >> 'my notes.md'\nx\nE\necho done", ["my notes.md"]),
                ("echo x >> .gitignore && git status", [".gitignore"]),
                ("printf 'a' > a.txt 2>/dev/null", ["a.txt"]),
                ("echo x | tee -a a.txt >/dev/null", ["a.txt"]),
                ("cd /work/acme.app/sub && sed -i s/a/b/ a.py", ["sub/a.py"]),
                (f"sed -i s/a/b/ {REPO}/src/a.py; ls", ["src/a.py"]),
                ("LC_ALL=C sed -i s/a/b/ a.py", ["a.py"]),
                ("python3 - <<'E'\np = 'src/a.py'; s = open(p).read()\nopen(p, 'w').write(s.replace('b.py', ''))\nE", ["src/a.py"]),
                ("python3 -c \"from pathlib import Path; Path('a.py').write_text('')\"", ["a.py"]),
                ("node -e \"fs.writeFileSync('a.js', '')\"", ["a.js"]),
                ("sed -i s/a/b/ src/a.py 2>/dev/null", ["src/a.py"]), ("sed -i s/a/b/ a.py > /dev/null 2>&1", ["a.py"]),
                ("sed -i s/a/b/ src/a.py # rename a", ["src/a.py"]), ("sed -i .bak 's/a/b/' a.py", ["a.py"]), ("sed -i -e's/a/b/' a.py", ["a.py"]),
                ("sed -i --expression=s/a/b/ a.py b.py", ["a.py", "b.py"]), ("sed -i -f x.sed a.py", ["a.py"]), ("/usr/bin/sed -i s/a/b/ ../acme.app/a.py", ["a.py"]),
                ("sed -i \\\n s/a/b/ a.py a.py", ["a.py"]), ("perl -0pi -e 's/a/b/' a.py", ["a.py"]), ("perl -i -pe 's/a/b/' a.py", ["a.py"]),
                ("python3 -c \"\nopen('a.py', 'w').write('')\n\"", ["a.py"]), ("python3 -c \"open('a.py', mode='a')\"", ["a.py"]),
                ("echo '\n(c) x > b' >> a.txt", ["a.txt"]), ("echo 2 > version", ["version"]), ("echo x >| a.txt", ["a.txt"]), ("echo x &> a.txt", ["a.txt"]),
                ("(cd sub && make); sed -i s/a/b/ a.py", ["a.py"]), ("X=$(cd sub && pwd); echo x > a.py", ["a.py"]), ("(cd sub && sed -i s/a/b/ a.py)", ["sub/a.py"]),
                ("for x in 1; do sed -i s/a/b/ a.py; done", ["a.py"]), ("cat > a.txt <<-E\n\tx\n\tE\necho x > b.txt", ["a.txt", "b.txt"]),
                ("cat > a.txt <<A; cat > b.txt <<B\nx\nA\ny\nB\necho x > c.txt", ["a.txt", "b.txt", "c.txt"]), ("cat > a.txt <<\\E-1\necho > b.txt\nE-1", ["a.txt"]),
                ("cat > a.txt <<E\n  E\necho x > b.txt\nE", ["a.txt"]),
                ("git commit -m \"$(cat <<'E'\nit's\nE\n)\" && python3 - <<'E'\nPath('a.py').write_text('1')\nE", ["a.py"]),
                ("{ cd sub; echo x > a.txt; }", ["sub/a.txt"]), ("CDPATH= cd sub && echo x > a.txt", ["sub/a.txt"]), ("cd sub; (cd b); echo x > a.txt", ["sub/a.txt"]),
                ("sed -Ei '' 's/a/b/' a.py", ["a.py"]), ("sed -e s/a/b/ -i .env", [".env"]), ("sudo tee a.txt <b.txt", ["a.txt"]),
                ("echo x &>> a.txt", ["a.txt"]), ("echo x 1> a#b.txt", ["a#b.txt"]), ("echo x > a\\ b.txt", ["a b.txt"]),
                ("python3 -c \"open('a.bin', 'wb')\"", ["a.bin"]), ("python3 -c \"Path('a.bin').write_bytes(b)\"", ["a.bin"]),
                ("node -e \"fs.appendFileSync('a.js', x)\"", ["a.js"]), ("ruby -e \"File.write('a.rb', x)\"", ["a.rb"]),
                # Nothing of the repository is edited.
                ("for d in a b; do cd $d; sed -i s/a/b/ a.py; cd -; done", []), ("cd p/* && echo x > a.txt", []), ("cd {a,b} && echo x > a.txt", []),
                ("cd `x` && echo x > a.txt", []), ("echo x > {a,b}.txt", []), ("echo x > src/token=abc123def", []), ("perl -Ilib -ne 1 a.py", []),
                ("sed -i s/a/b/ /tmp/x.txt 2>/dev/null", []), ("ls | tee /tmp/a.log 2>/dev/null", []), ("perl -Mstrict -ne 'print' a.py", []), ("perl -MList::Util=sum -ne 1 a.py", []),
                ("sed -i s/a/b/ src/*.py", []), ("echo x > `date`", []), ("echo x > ~/a.txt", []), ("cd - && echo x > a.txt", []), ("cd && echo x > a.txt", []), ("echo x >&2", []),
                ("echo x > /var/a", []), ("echo x > /private/tmp/a", []), ("python3 - <<'E'\nv = '1.2.3'; open(p, 'w')\nE", []), ("echo x > a?token=hunter22222x", []),
                ("sed -i .bak 's/OLD/password=hunter22x/' $F", []), ("# sed -i s/a/b/ a.py", []),
                ("sed -n 1,5p src/a.py", []), ("sed 's/a/b/' src/a.py > /tmp/a.py", []), ("cat src/a.py", []), ("cat a.py > /dev/null", []),
                ("echo x > /tmp/a.txt", []), ("echo x > $OUT/a.txt", []), ("echo 'a > b.py'", []), ("ls > a.txt", []), ("echo a 2>b.txt", []),
                ("python3 - <<'E'\nprint(open('a.py').read())\nE", []), ("git commit -m 'sed -i a b.py'", []), ("echo it's > a.txt", []),
                ("cat <<E\nsed -i s/a/b/ a.py", []), ("sed -i", []), ("tee", []), ("echo >", []), ("cd $X && sed -i s/a/b/", [])):
            with self.subTest(command=command):
                self.save(Session().bash("make check", "Exit code 2\nboom", error=True).bash(command).bash("make check", "ok"))
                self.assertEqual([arc["fixed_by"] for arc in self.harvest()[0]["arcs"]], [files] if files else [])

    def test_a_repository_in_a_scratch_folder_is_no_scratch_file(self):
        for command in ("sed -i s/a/b/ src/a.py", "cat > /tmp/repo/src/a.py <<E\nE"):
            self.assertEqual(kb_harvest.shell_edits(command, "/tmp/repo"), ["src/a.py"])

    def test_a_check_behind_an_edit_in_one_command_is_that_check(self):
        edit, heredoc = "sed -i s/a/b/ a.py", "cat > b.py <<'E'\nmake it; x\nE\n"
        for first, then, files in (
                ("make check", f"{edit} && make check", ["a.py"]), ("make check", f"{edit}; make check | tail -3", ["a.py"]), ("make check", heredoc + "make check", ["b.py"]),
                (f"{edit} && make check", f"{edit}; {heredoc}cd sub && CI=1 make check", ["a.py", "b.py"]),
                ("cd /work/acme.app && make check", f"cd /work/acme.app\n{edit}\nmake check\necho x > c.txt", ["a.py"]),
                ("make check", "python3 - <<'E'\np = 'a.py'; open(p, 'w')\nE\nmake check", ["a.py"]),
                ("python3 - <<'E'\nimport a\nE", f"{edit}\npython3 - <<'E'\nimport a\nE", ["a.py"]),
                ('node -e "f(\'it\')"', f'{heredoc}node -e "f(\'it\')"', ["b.py"]),
                ("make check", "(cd sub && sed -i s/a/b/ a.py); make check", ["sub/a.py"]), ("make check", "echo a; sed -i s/a/b/ a.py; echo b; make check", ["a.py"]),
                ("make check", "{ echo x > a.py; } && make check", ["a.py"]), ("make check", "echo x > a.py # it's\n\nmake check", ["a.py"]),
                ("make check", "echo x > a.py; set -e; make check", ["a.py"]), ("make check", "sed -i s/a/b/ a.py || true; make check", ["a.py"]),
                ("make check", "printf a; export A=1; sed -i s/a/b/ a.py; make check", ["a.py"]), ("make check", "echo x | tee a.py; make check", ["a.py"]),
                # Another check, or nothing was edited before it.
                ("make check", "for x in 1; do sed -i s/a/b/ a.py; done; make check", None), ("make check", "echo a; make check", None),
                ("make check", f"{edit} && make lint", None), ("make check", f"make check && {edit}", None), ("make check", "sed -n 1p a.py; make check", None),
                (f"{edit} && make check", "make check", None), ("python3 - <<'E'\nimport a\nE", f"{edit}\npython3 - <<'E'\nimport b\nE", None)):
            with self.subTest(first=first, then=then):
                self.save(Session().bash(first, "Exit code 2\nboom", error=True).bash(then, "ok"))
                self.assertEqual([arc["fixed_by"] for arc in self.harvest()[0]["arcs"]], [files] if files else [])

    def test_the_same_command_again_is_a_retry(self):
        for command in ("sed -i s/a/b/ a.py && make check", "cat > a.py <<'E'\nx\nE\npython3 a.py"):
            with self.subTest(command=command):
                self.save(Session().bash(command, "Exit code 2\nboom", error=True).bash(command, "ok"))
                self.assertEqual(self.harvest()[0]["arcs"], [])

    def test_an_edit_before_a_check_that_fails_again_counts(self):
        again = "sed -i s/a/b/ b.py && make check"
        for last, files in (("make check", ["b.py"]), ("sed -i s/a/b/ a.py && make check", ["a.py", "b.py"]), (again, ["b.py"])):
            with self.subTest(last=last):
                self.save(Session().bash("make check", "Exit code 2\nboom", error=True).bash(again, "Exit code 2\nboom", error=True).bash(last, "ok"))
                arc, = self.harvest()[0]["arcs"]
                self.assertEqual((arc["fixed_by"], arc["attempts"]), (files, 2))

    def test_a_command_that_only_edits_keeps_its_name(self):
        for command in ("sed -i s/a/b/ a.py", "cd x && sed -i s/a/b/ a.py", "sed -i s/a/b/ a.py; echo x > b.txt", "sed -i s/a/b/ 'a.py"):
            self.assertEqual(kb_harvest.check_key(command), "sed -i s/a/b/")

    def test_a_check_is_not_fixed_by_its_own_edit(self):
        script = "python3 - <<'E'\nopen('out.txt', 'w').write('')\nE"
        self.save(Session().bash(script, "Exit code 1\nboom", error=True).bash(script, "ok"))
        self.assertEqual(self.harvest()[0]["arcs"], [])
        # An edit after the check has passed is no fix of it either.
        self.save(Session().bash("make check", "Exit code 1\nboom", error=True).bash("make check; sed -i s/a/b/ a.py", "ok").bash("make check", "ok"))
        self.assertEqual(self.harvest()[0]["arcs"], [])

    def test_shell_edits_are_read_in_linear_time(self):
        for text in ("echo" + " > a" * 20_000, "sed -i" + " -e x" * 20_000, "cd a; echo > b;" * 5_000, "a\\" * 30_000, "echo '" * 10_001, "(" * 50_000, "# " * 30_000, "<<E " * 15_000,
                     "sed -i " * 10_000, "<<E\n" * 10_000, "sed -i 's/a/b/' a.py; " * 2_500, "echo > a.py\n" * 5_000, "echo x > a.py; cat " + "<<E " * 10_000, "python3 -c '" + "open(" * 20_000 + "'",
                     "python3 -c \"x='a.py';" + "write_text(" * 10_000 + "='a" * 10_000 + '"'):
            with self.subTest(text[:12]), linear_time.quick(1):
                kb_harvest.shell_edits(text, "/work")
            with self.subTest(text[:12], same_check=True), linear_time.quick(1):
                kb_harvest.same_check(text)

    def test_repeated_failures_count_as_attempts(self):
        self.save(Session()
                  .bash("make check", "Exit code 2\nlint: 3 problem(s)",
                        error=True)
                  .edit(f"{REPO}/a.py")
                  .bash("make check", "Exit code 2\nlint: 1 problem(s)",
                        error=True)
                  .edit(f"{REPO}/b.py")
                  .bash("make check", "ok"))
        arc, = self.harvest()[0]["arcs"]
        self.assertEqual((arc["check"], arc["attempts"], arc["fixed_by"],
                          arc["failure"]),
                         ("make check", 2, ["a.py", "b.py"],
                          "lint: 3 problem(s)"))

    def test_list_content_and_env_prefix_are_read(self):
        self.save(Session()
                  .bash("CI=1 npm test", [{"type": "text",
                                           "text": "Error: x broke"}],
                        error=True)
                  .edit("/elsewhere/z.ts")
                  .bash("npm test", [{"type": "text", "text": "pass"}]))
        arc, = self.harvest()[0]["arcs"]
        self.assertEqual((arc["check"], arc["failure"], arc["fixed_by"]),
                         ("npm test", "Error: x broke", ["/elsewhere/z.ts"]))

    def test_recurring_errors_cluster_across_sessions(self):
        for sid in ("s1", "s2"):
            self.save(Session(sid)
                      .bash("pnpm build", "Exit code 1\nmodule @x/core at"
                            f" line {len(sid) * 7} not built", error=True)
                      .bash("ls", "a b"), age_days=1)
        self.save(Session("s3").bash("pnpm lint", "Exit code 1\nonce",
                                     error=True), age_days=1)
        result, _ = self.harvest(days=7)
        self.assertEqual(result["recurring_errors"], [{
            "tool": "Bash", "error": "module @x/core at line N not built",
            "count": 2, "sessions": 2, "example": "pnpm build"}])

    def test_user_rejections_are_not_errors(self):
        for sid in ("s1", "s2"):
            self.save(Session(sid).bash(
                "rm -rf x", "The user doesn't want to proceed with this"
                " tool use.", error=True))
        result, _ = self.harvest(days=7)
        self.assertEqual(result["recurring_errors"], [])

    def test_classifier_denials_are_not_errors(self):
        # Issue #1989.
        denied = ("Permission for this action was denied by the Claude Code"
                  " auto mode classifier.")
        for sid in ("s1", "s2"):
            self.save(Session(sid).bash("rm -rf x", denied, error=True)
                      .bash("rm -rf x", "ok"))
        result, _ = self.harvest(days=7)
        self.assertEqual(result["recurring_errors"], [])
        self.assertEqual(result["arcs"], [])

    def test_a_safety_check_denial_is_not_an_error(self):
        denied = ("Permission for this command was denied by a built-in Claude"
                  " Code safety check, not by the user.")
        for sid in ("s1", "s2"):
            self.save(Session(sid).bash("rm -rf $x", denied, error=True)
                      .edit(f"{REPO}/a.py").bash("rm -rf $x", "ok"))
        result, _ = self.harvest(days=7)
        self.assertEqual((result["recurring_errors"], result["arcs"]), ([], []))

    def test_a_check_is_found_past_its_set_up(self):
        for command in ("D=$(mktemp -d) && make check", 'W="a b" make check', "S='x; y'; make check",
                        "D=$(cd $(dirname x) && pwd)\nmake check", "N=$((1+2)) make check",
                        "# first, a note; here\nset -e\ncd /work/acme.app\nmake check\nls",
                        "cd a &&\\\n make \\\n check", "A= B=$C make check", 'A="$(echo "x y")" make check',
                        "make check\nmake lint", "  make check  ",
                        "pwd\nmake check", "export A=1\nsource x; make check", "A=1; B=2|make check"):
            with self.subTest(command):
                self.assertEqual(kb_harvest.check_key(command), "make check")
        for command in ("cd a", "D=$(mktemp -d)", "D=$(mktemp -d"):
            with self.subTest(command):
                self.assertTrue(kb_harvest.check_key(command))

    def test_hostile_commands_are_read_quickly(self):
        for text in ("A=$()", "A=", "$(", "A=$(", '"', "A='", "# ", "; ", "(", "A=(()", "cd;", "cd ;", "sh -c ", "sh -", "pwd\n"):
            with self.subTest(text):
                with linear_time.quick(2):
                    kb_harvest.check_key(text * 20000)
                    kb_harvest.check_key("A=" + text * 20000 + '"')

    def test_another_script_that_passes_is_not_the_check_that_failed(self):
        for first, other in (("python3 - <<'E'\nimport a\nE", "python3 - <<'E'\nimport b\nE"),
                             ('python3 -c "import a"', 'python3 -c "import a.b"'),
                             ("cd x; node -e 'a(1)'", "cd x; node -e 'a(1) + b()'"),
                             ("bash -lc 'make a'", "bash -lc 'make a; b'"),
                             ("timeout 9 python3.12 -B -c 'a b'", "timeout 9 python3.12 -B -c 'a c'"),
                             ("while make a b; do c; done", "while make a b; do d; done"),
                             ("until make a b; do c; done", "until make a b; do d; done"),
                             ("case $A in x) c;; esac", "case $A in x) d;; esac"),
                             ("for f in a; do lint $f; done", "for f in b; do ls $f; done"),
                             ("if make a; then ls; fi", "if make a; then pwd; fi")):
            for then, count in ((first, 1), (other, 0)):
                with self.subTest(first=first, then=then):
                    self.save(Session().bash(first, "Exit code 1\nboom", error=True)
                              .edit(f"{REPO}/a.py").bash(then, "ok"))
                    self.assertEqual(len(self.harvest()[0]["arcs"]), count)

    def test_code_later_on_the_line_does_not_change_the_check(self):
        commit = """git commit -m "$(cat <<'E'\nNote %d\nE\n)\""""
        for first, then in ((commit % 1, commit % 2), ("make check", "make check && " + commit % 1), ("make check && " + commit % 1, "make check && " + commit % 2),
                            ("make check | grep -e 'FAIL'", "make check | tail"), ("make check | python3 -c 'a'", "make check"),
                            ("make check; python3 - <<'E'\na\nE", "make check"), ("make check\npython3 - <<'E'\na\nE", "make check"),
                            ("pytest -c 'a.ini' t", "pytest -c 'a.ini' t -k z"), ("git -c 'a=b' diff", "git -c 'a=b' diff --stat"),
                            ("cd a; node -e 'x'", "cd b && node -e 'x'")):
            with self.subTest(first=first, then=then):
                self.save(Session().bash(first, "Exit code 1\nboom", error=True).edit(f"{REPO}/a.py").bash(then, "ok"))
                self.assertEqual([a["check"] for a in self.harvest()[0]["arcs"]], [kb_harvest.check_key(then)])

    def test_a_field_of_another_type_hides_no_other_record(self):
        good = (Talk("s2").human("go").bash("make check", "Exit code 1\nerror: x", error=True).edit(f"{REPO}/a.py").bash("make check")
                .human("No, stop"))
        self.save(good, age_days=1)
        wanted = self.harvest(days=7)[0]
        whole = [json.loads(line) for line in Talk().say("a?").bash("x", [{"type": "text", "text": "Exit code 1\nerror: x"}], error=True)
                 .edit("a").human([{"type": "text", "text": "go"}]).lines]

        def places(value, at=()):
            yield at
            for key in value if isinstance(value, dict) else range(len(value)) if isinstance(value, list) else ():
                yield from places(value[key], (*at, key))

        for at in places(whole):
            for bad in (None, 5, "", [], {}, ["a", None], {"a": 1}):
                records = json.loads(json.dumps(whole))
                holder = records
                for key in at[:-1]:
                    holder = holder[key]
                if at:
                    holder[at[-1]] = bad
                with self.subTest(at=at, bad=bad):
                    broken = Talk()
                    broken.lines = [json.dumps(record) for record in records]
                    self.save(broken, age_days=1)
                    result, problems = self.harvest(days=7)
                    self.assertEqual(problems, [])
                    self.assertEqual([arc for arc in result["arcs"] if arc["session"] == "s2"], wanted["arcs"])
                    self.assertEqual([turn for turn in result["human_turns"] if turn["session"] == "s2"], wanted["human_turns"])
                    json.dumps(result)
                    kb_harvest.summary(result)

    def test_malformed_lines_are_counted_not_fatal(self):
        path = self.save(Session().bash("ls", "a"))
        path.write_text(path.read_text(encoding="utf-8") + "{not json\n",
                        encoding="utf-8")
        result, problems = self.harvest()
        self.assertEqual(problems, [])
        self.assertEqual(result["scanned"]["skipped_lines"], 1)
        self.assertEqual(result["scanned"]["transcripts"], 1)


class Talk(Session):
    """A transcript with human and agent text turns besides tool calls,
    the shape an interactive session has."""

    def _add(self, kind, content, **extra):
        self.lines.append(json.dumps({
            "type": kind, "sessionId": self.sid, "cwd": self.cwd,
            "timestamp": f"2026-10-01T00:00:{len(self.lines):02d}Z",
            "message": {"role": kind, "content": content}, **extra}))
        return self

    def human(self, text, **extra):
        return self._add("user", text, **extra)

    def say(self, text, **extra):
        return self._add("assistant", [{"type": "text", "text": text}],
                         **extra)

    def at(self, index):
        return f"2026-10-01T00:00:{index:02d}Z"


class TestHumanTurns(Tree):
    """Human corrections and answered questions, mined only from
    top-level interactive transcripts, under their own key."""

    def turns(self, talk, name=None, key="human_turns", **kwargs):
        self.save(talk, name=name)
        result, problems = self.harvest(**kwargs)
        self.assertEqual(problems, [])
        return result[key]

    def test_a_correction_after_an_agent_action(self):
        talk = (Talk().human("fix the build")
                .bash("make check", "ok")
                .human("No, don't run make check here; use run_tests.py."))
        self.assertEqual(self.turns(talk), [{
            "kind": "correction", "signal": "correction-wording",
            "human": "No, don't run make check here; use run_tests.py.",
            "agent": "Bash: make check",
            "session": "s1", "at": talk.at(3)}])

    def test_a_correction_typed_with_a_curly_apostrophe_or_please(self):
        for words in ("Don\u2019t do that.", "That\u2019s wrong.", "you shouldn\u02bct edit it", "Please don\u2019t touch it.",
                      "please, stop", "Please revert that.", "No, problems remain.", "No.\nProblem: it fails.", "no problems found is wrong",
                      "No worries, revert it.", "No problem, don't push yet."):
            with self.subTest(words=words):
                turn, = self.turns(Talk().human("start").say("Done.").human(words))
                self.assertEqual((turn["kind"], turn["human"]), ("correction", words.replace("\n", " ")))

    def test_no_problem_corrects_nothing(self):
        for words in ("No problem, go ahead", "no worries!", "No problem. Thanks", "No problem", "ok no problem"):
            for said in ("Done.", "Shall I push now?"):
                with self.subTest(words=words, said=said):
                    self.assertEqual(self.turns(Talk().human("start").say(said).human(words)), [])
        for words in ("No problem, but keep the old flag.", "Thanks, no.", "ok, no", "problem"):
            with self.subTest(words=words):
                turn, = self.turns(Talk().human("start").say("Shall I push now?").human(words))
                self.assertEqual((turn["kind"], turn["human"]), ("answer", words))

    def test_an_edit_is_named_by_its_path(self):
        talk = (Talk().human("tidy it").edit(f"{REPO}/src/a.py")
                .human("Revert that, it was right."))
        turn, = self.turns(talk)
        self.assertEqual((turn["kind"], turn["agent"]),
                         ("correction", "Edit: src/a.py"))

    def test_excerpts_are_capped(self):
        talk = (Talk().human("go").say("x" * 300)
                .human("Actually " + "y" * 300))
        turn, = self.turns(talk)
        self.assertLessEqual(len(turn["human"]), kb_harvest.EXCERPT)
        self.assertLessEqual(len(turn["agent"]), kb_harvest.EXCERPT)

    def test_an_answer_to_a_text_question(self):
        talk = (Talk().human("rename the flag")
                .say("I found two callers.\n\nShould I keep the old flag?")
                .human([{"type": "text",
                         "text": "Keep it, the CI scripts still pass it."}]))
        self.assertEqual(self.turns(talk), [{
            "kind": "answer", "signal": "after-agent-question",
            "human": "Keep it, the CI scripts still pass it.",
            "agent": "Should I keep the old flag?",
            "session": "s1", "at": talk.at(2)}])

    def test_an_answer_through_the_question_tool(self):
        talk = (Talk().human("ship it")
                .tool("AskUserQuestion",
                      {"questions": [{"question": "Which branch?"}]},
                      "User has answered your questions: release"))
        # #2319: filed apart from human_turns, in the same shape.
        self.assertEqual(self.turns(talk), [])
        self.assertEqual(self.turns(talk, key="question_answers"), [{
            "kind": "answer", "signal": "question-tool",
            "human": "User has answered your questions: release",
            "agent": "AskUserQuestion: Which branch?",
            "session": "s1", "at": talk.at(2)}])

    def test_the_question_tool_human_text_is_the_answer(self):
        # Issue #1990: the clipped wrapper hid the answer.
        question = "Which branch should the release be cut from? " * 4
        talk = (Talk().human("ship it")
                .tool("AskUserQuestion", {"questions": [{"question": "Q"}]},
                      f'Your questions have been answered: "{question}"='
                      '"release/2.x". You can now continue.'))
        turn, = self.turns(talk, key="question_answers")
        self.assertEqual(turn["human"], 'release/2.x". You can now continue.')

    def test_compaction_summaries_are_not_answers(self):
        # Issue #1988.
        summary = "This session is being continued from a previous " \
                  "conversation that ran out of context."
        talk = (Talk().human("go").say("Shall I continue?")
                .human(summary, isCompactSummary=True))
        self.assertEqual(self.turns(talk), [])
        talk = Talk().human("go").say("Shall I continue?")
        talk.lines.append(json.dumps({
            "type": "system", "subtype": "compact_boundary",
            "sessionId": "s1"}))
        talk.human(summary)
        self.assertEqual(self.turns(talk), [])
        talk = (Talk().human("go").say("Shall I continue?")
                .human("<command-name>/compact</command-name>")
                .human("Keep the old flag."))
        self.assertEqual(self.turns(talk), [])

    def test_a_question_tool_error_is_no_answer(self):
        talk = (Talk().human("ship it")
                .tool("AskUserQuestion",
                      {"questions": [{"question": "Which branch?"}]},
                      "Exit code 1\ntool failed", error=True))
        self.assertEqual(self.turns(talk), [])
        self.assertEqual(self.turns(talk, key="question_answers"), [])

    def test_approvals_are_not_answers(self):
        for reply in ("go ahead", "OK.", "Yes!", "sounds good"):
            with self.subTest(reply=reply):
                talk = (Talk().human("push it").say("Shall I push now?")
                        .human(reply))
                self.assertEqual(self.turns(talk), [])

    def test_a_plain_instruction_is_not_listed(self):
        talk = (Talk().human("add the test").say("Added the test.")
                .human("Now update the README too."))
        self.assertEqual(self.turns(talk), [])

    def test_meta_and_tagged_turns_are_skipped(self):
        talk = (Talk().human("start").say("Done.")
                .human("No, that is injected.", isMeta=True)
                .human("<command-name>/clear</command-name> no"))
        self.assertEqual(self.turns(talk), [])

    def test_injected_text_after_the_human_words_is_dropped(self):
        reminder = "<system-reminder>MEMORY-SENTINEL</system-reminder>"
        for content in (
                [{"type": "text", "text": "No, revert that."},
                 {"type": "text", "text": reminder}],
                f"No, revert that.\n{reminder}"):
            with self.subTest(content=content):
                talk = Talk().human("start").say("Done.").human(content)
                turn, = self.turns(talk)
                self.assertEqual((turn["kind"], turn["human"]),
                                 ("correction", "No, revert that."))

    def test_compound_approvals_are_not_answers(self):
        for reply in ("yes, go ahead", "Yes please, do it.", "ok thanks"):
            with self.subTest(reply=reply):
                talk = (Talk().human("push it").say("Shall I push now?")
                        .human(reply))
                self.assertEqual(self.turns(talk), [])
        talk = (Talk().human("push it").say("Shall I push now?")
                .human("Yes, but keep the old flag."))
        self.assertEqual([t["kind"] for t in self.turns(talk)], ["answer"])

    def test_two_human_turns_in_a_row_yield_at_most_one(self):
        talk = (Talk().human("start").say("Use the new parser?")
                .human("No, keep the old one.")
                .human("Wait, actually stop."))
        self.assertEqual(len(self.turns(talk)), 1)

    def test_an_autonomous_transcript_yields_none(self):
        talk = (Talk().human("Work the queue. Never ask.")
                .bash("make check", "Exit code 1\nboom", error=True)
                .edit(f"{REPO}/a.py").bash("make check", "ok"))
        self.assertEqual(self.turns(talk), [])

    def test_a_subagent_file_yields_none(self):
        talk = (Talk().human("start").bash("ls", "a")
                .human("No, do not list."))
        self.assertEqual(self.turns(talk, name="agent-x.jsonl", days=7), [])

    def test_sidechain_records_yield_none(self):
        talk = (Talk().human("start", isSidechain=True)
                .say("Should I stop?", isSidechain=True)
                .human("Stop, wrong file.", isSidechain=True))
        self.assertEqual(self.turns(talk), [])

    def test_existing_kinds_are_unchanged_and_the_key_is_empty(self):
        self.save(Session()
                  .bash("make check", "Exit code 2\nboom", error=True)
                  .edit(f"{REPO}/a.py")
                  .bash("make check", "ok"))
        result, problems = self.harvest()
        self.assertEqual(problems, [])
        self.assertEqual(sorted(result), ["arcs", "human_turns",
                                          "question_answers",
                                          "recurring_errors", "scanned"])
        self.assertEqual(result["human_turns"], [])
        self.assertEqual(result["question_answers"], [])
        self.assertEqual(result["scanned"], {
            "transcripts": 1, "skipped_lines": 0,
            "dirs": [str(self.dir)]})
        self.assertEqual(result["recurring_errors"], [])
        self.assertEqual([a["check"] for a in result["arcs"]],
                         ["make check"])

    def test_an_extra_positional_is_usage(self):
        # Issue #1994: the second path silently replaced the root.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = kb.main(["harvest", "a", "b", "--projects-dir",
                            str(self.projects)])
        self.assertEqual((code, out.getvalue()),
                         (2, kb_harvest.USAGE + "\n"))

    def test_main_prints_the_key(self):
        self.save(Talk().human("go").say("Keep it?").human("Drop it."))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = kb.main(["harvest", REPO, "--projects-dir",
                            str(self.projects)])
        self.assertEqual(code, 0)
        self.assertEqual([t["kind"] for t in json.loads(
            out.getvalue())["human_turns"]], ["answer"])


def memory_file(name, description="A lesson.", kind="project",
                nested=False, extra=""):
    """A fixture memory entry: frontmatter with name, description and a
    type, top-level or nested under metadata, then a body."""
    type_line = f"metadata:\n  type: {kind}" if nested else f"type: {kind}"
    return (f"---\nname: {name}\ndescription: {description}\n{type_line}\n"
            f"{extra}---\n\nBody written for the test.\n")


PAGES = ("cross-pr-merge-hazards", "manifest-regen", "pr-body-contract")


class TestSecrets(Tree):
    """A transcript holds what was typed, keys too; a harvest is read by
    others."""

    KEY = "ghp_" + "a1B2c3D4e5F6" * 3
    SHOWN = "[GitHub token]"

    def test_a_token_is_hidden_wherever_it_is_printed(self):
        key, folder = self.KEY, self.dir / "memory"
        for sid in ("s1", "s2"):
            self.save(Talk(sid).human("go").bash(f"deploy --with {key} --now", f"Exit code 1\nerror: bad key {key}", error=True)
                      .edit(f"{REPO}/a.py").bash(f"deploy --with {key} --now")
                      .human(f"No, use {key} there").tool("AskUserQuestion", {"questions": [{"question": f"Is {key} right?"}]}, f'"a"="use {key}"')
                      .say(f"Shall I use {key}?").human(f"the old one, {key}").bash(f"export A={key}").human(f"Don't export {key}"), age_days=1)
        folder.mkdir()
        (folder / "a.md").write_text(memory_file("A", f"The key is {key}."), encoding="utf-8")
        result, problems = self.harvest(days=7, memory=True)
        text = json.dumps(result)
        self.assertEqual(problems, [])
        self.assertNotIn(key[:12], text)
        error, = result["recurring_errors"]
        self.assertEqual((error["error"], error["example"]), (f"error: bad key {self.SHOWN}", f"deploy --with {self.SHOWN} --now"))
        self.assertEqual({(arc["check"], arc["failure"]) for arc in result["arcs"]}, {(f"deploy --with {self.SHOWN}", f"error: bad key {self.SHOWN}")})
        self.assertEqual([(t["human"], t["agent"]) for t in result["human_turns"][:3]],
                         [(f"No, use {self.SHOWN} there", f"Bash: deploy --with {self.SHOWN}"), (f"the old one, {self.SHOWN}", f"Shall I use {self.SHOWN}?"),
                          (f"Don't export {self.SHOWN}", f"Bash: export A={self.SHOWN}")])
        self.assertEqual((result["question_answers"][0]["human"], result["question_answers"][0]["agent"]),
                         (f'use {self.SHOWN}"', f"AskUserQuestion: Is {self.SHOWN} right?"))
        self.assertEqual(result["memory"]["candidates"][0]["description"], f"The key is {self.SHOWN}.")

    def test_a_token_that_the_cap_cuts_is_hidden(self):
        for before in range(kb_harvest.EXCERPT - 45, kb_harvest.EXCERPT + 5):
            with self.subTest(before=before):
                self.assertNotIn("ghp_", kb_harvest.cut("x" * (before - 1) + " " + self.KEY))

    def test_a_password_is_known_by_its_place(self):
        for text, shown in (
                ("psql postgres://me:hunter2@db/app", "psql postgres://me:[secret]@db/app"),
                ("curl -H 'Authorization: Bearer abc.def-123' x", "curl -H 'Authorization: Bearer [secret]' x"),
                ("API_TOKEN=abcd1234efgh make", "API_TOKEN=[secret] make"),
                ('DB_PASSWORD="abcd 1234" make', 'DB_PASSWORD="[secret]" make'),
                ("tool --password=s3cr3t-enough", "tool --password=[secret]"),
                ("tool --api-token s3cr3t-enough --now", "tool --api-token [secret] --now"),
                ("tool --password 's3cr3t enough' --now", "tool --password '[secret]' --now"),
                ("AWS_SECRET_ACCESS_KEY=abc/123+def456 make", "AWS_SECRET_ACCESS_KEY=[secret] make"),
                ("-H 'X-Api-Key: abc123def456' x", "-H 'X-Api-Key: [secret]' x"),
                ("Authorization: Basic dXNlcjpwYXNzMQ==", "Authorization: Basic [secret]"),
                ('{"password": "hunter2222", "a": 1}', '{"password": "[secret]", "a": 1}'),
                ("https://a.b/?token=abcd1234&c=1", "https://a.b/?token=[secret]&c=1"),
                ("curl -u me:hunter2 https://a.b", "curl -u me:[secret] https://a.b"),
                ("curl -u 'me:hunter2' https://a.b", "curl -u 'me:[secret]' https://a.b"),
                ("curl -sSu me:hunter2 https://a.b", "curl -sSu me:[secret] https://a.b"),
                ("curl --user me:hunter2 https://a.b", "curl --user me:[secret] https://a.b"),
                # What stands before one secret may hold another.
                ("curl -d 'a=b&password=hunter2222' -u me:hunter2 x", "curl -d 'a=b&password=[secret]' -u me:[secret] x"),
                ("curl -H 'X-Api-Key: abc123def456' -u me:hunter2 x", "curl -H 'X-Api-Key: [secret]' -u me:[secret] x"),
                ("curl -H 'Authorization: Bearer abc.def-123' -u me:hunter2", "curl -H 'Authorization: Bearer [secret]' -u me:[secret]"),
                ("curl -x http://a:pass99@proxy:80 -u me:hunter2", "curl -x http://a:[secret]@proxy:80 -u me:[secret]"),
                ('Authorization: Token token="abc12345"', 'Authorization: Token token="[secret]"'),
                ("a bearer abc123def", "a bearer [secret]"),
                ("passwd=hunter2222", "passwd=[secret]"),
                ('grep -n "secret=" a1.py --password "hunter2222"', 'grep -n "secret=" a1.py --password "[secret]"'),
                ("Authorization: ApiKey abcdefgh", "Authorization: ApiKey [secret]"),
                ("curl --user=me:hunter2 x", "curl --user=me:[secret] x"),
                (r'curl -d "{\"password\": \"hunter2222\"}"', r'curl -d "{\"password\": \"[secret]"}"'),
                *((text, text) for text in ("API_TOKEN=$TOKEN make", "Unexpected token = at 12", "max_tokens=1000", "http://localhost:3000/a@b", "KEY=", 'grep -rn "token=" src/auth2.py', 'print("token:", tok1234)', 'rg "Bearer " src/v2/client.ts "x"', 'f("token:")(tok1234)',
                                            "error: authorization: access denied", "Authorization: user cannot read", "password=hunter", 'password="hunter"', "api_key=os.environ['KEY_1234']", "token = parse(text1234)", "curl -u me https://a.b", "docker run -u 1000:1000 x",
                                            "git push -u origin a:b", "token count: 12345678", "python3 -u a.py x:y", "TOKEN=$(cat a1234567)",
                                            "git clone git@github.com:a/b", "PASSWORD=${A_1} make", "the bearer of news"))):
            with self.subTest(text=text):
                self.assertEqual(kb_harvest.cut(text), shown)

    def test_a_long_line_is_cut_quickly(self):
        for text in ("://a:" * 100_000, "Bearer " * 100_000, "TOKEN=" * 100_000, "--a-" * 100_000, " -u a" * 100_000, "secret_" * 100_000, "x" * 500_000, "-----BEGIN " * 50_000):
            with self.subTest(text=text[:10]), linear_time.quick(1):
                kb_harvest.cut(text)


class TestMemory(Tree):
    """Auto-memory entries as candidates, read only on request, paired
    with pages by file name, user scope never shown."""

    def setUp(self):
        super().setUp()
        self.repo = Path(self._tmp.name) / "repo"
        self.memory = self.dir / "memory"
        self.memory.mkdir()
        for slug in PAGES:
            (self.repo / "docs" / "kb").mkdir(parents=True, exist_ok=True)
            (self.repo / "docs" / "kb" / f"{slug}.md").write_text(
                f"---\nsummary: {slug}\n---\n", encoding="utf-8")
        self.pages = {slug: f"docs/kb/{slug}.md" for slug in PAGES}

    def remember(self, stem, text):
        path = self.memory / f"{stem}.md"
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def seed(self):
        self.remember("cross-pr-hazard-pairwise-merge-test", memory_file(
            "Cross-PR hazard", "Two green PRs can go red together."))
        self.remember("manifest-regen-stray-patch-files", memory_file(
            "Manifest regen", "Delete stray patch files first.",
            kind="feedback", nested=True))
        self.remember("pr-body-no-work-order-waiver", memory_file(
            "PR body waiver", "A PR body needs its waiver line.",
            kind="reference"))
        self.remember("gh-pr-edit-broken-use-rest", memory_file(
            "gh pr edit is broken", "Use the REST API to edit a PR body."))

    def harvest_memory(self, **kwargs):
        with mock.patch.object(kb_harvest, "main_checkout",
                               lambda root: Path(REPO)):
            return kb_harvest.harvest(self.repo, self.projects,
                                      now=self.now, memory=True, **kwargs)

    def test_memory_type_reads_one_scope(self):
        cases = {
            memory_file("a"): "project",
            memory_file("a", kind="feedback", nested=True): "feedback",
            memory_file("a", kind="reference"): "reference",
            memory_file("a", kind="user"): "user",
            "no frontmatter at all\n": None,
            "---\nname: a\ndescription: b\n---\n": None,
            memory_file("a", extra="metadata:\n  type: user\n"): None,
            memory_file("a", kind="secret"): None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(kb_harvest.memory_type(text), expected)

    def test_pair_by_shared_file_name_tokens(self):
        self.assertEqual(
            kb_harvest.pair("cross-pr-hazard-pairwise-merge-test", PAGES),
            ("cross-pr-merge-hazards", ["cross", "pr", "merge", "hazard"]))
        self.assertEqual(
            kb_harvest.pair("manifest-regen-stray-patch-files", PAGES),
            ("manifest-regen", ["manifest", "regen"]))
        self.assertEqual(
            kb_harvest.pair("pr-body-no-work-order-waiver", PAGES),
            ("pr-body-contract", ["pr", "body"]))
        self.assertEqual(
            kb_harvest.pair("gh-pr-edit-broken-use-rest", PAGES), (None, []))

    def test_a_tie_goes_to_the_first_slug_in_sorted_order(self):
        self.assertEqual(
            kb_harvest.pair("alpha-beta", ["alpha-beta-y", "alpha-beta-x"]),
            ("alpha-beta-x", ["alpha", "beta"]))

    def test_candidates_pair_three_and_leave_one_unpaired(self):
        self.seed()
        memory = kb_harvest.memory_candidates(self.memory, self.pages)
        self.assertEqual(memory["dir"], str(self.memory))
        self.assertEqual((memory["listed"], memory["user_scoped"],
                          memory["skipped"]), (4, 0, 0))
        self.assertEqual(
            [(c["file"], c["page"], c["shared"], c["type"])
             for c in memory["candidates"]],
            [("cross-pr-hazard-pairwise-merge-test.md",
              "docs/kb/cross-pr-merge-hazards.md",
              ["cross", "pr", "merge", "hazard"], "project"),
             ("gh-pr-edit-broken-use-rest.md", None, [], "project"),
             ("manifest-regen-stray-patch-files.md",
              "docs/kb/manifest-regen.md", ["manifest", "regen"],
              "feedback"),
             ("pr-body-no-work-order-waiver.md",
              "docs/kb/pr-body-contract.md", ["pr", "body"], "reference")])
        first = memory["candidates"][0]
        self.assertEqual((first["name"], first["description"]),
                         ("Cross-PR hazard",
                          "Two green PRs can go red together."))

    def test_user_scope_and_the_index_never_reach_the_output(self):
        self.seed()
        self.remember("owner-private-habit", memory_file(
            "Private", "SENTINEL-7Q personal detail", kind="user"))
        self.remember("MEMORY", "- INDEX-SENTINEL pointer line\n")
        result, problems = self.harvest_memory(kb_dir="docs/kb")
        self.assertEqual(problems, [])
        printed = json.dumps(result)
        for secret in ("owner-private-habit", "SENTINEL-7Q", "Private",
                       "MEMORY.md", "INDEX-SENTINEL"):
            self.assertNotIn(secret, printed)
        self.assertEqual(result["memory"]["user_scoped"], 1)
        self.assertEqual(result["memory"]["listed"], 4)

    def test_a_user_type_in_a_list_or_flow_map_is_skipped(self):
        for extra in ("tags:\n  - type: user\n",
                      "metadata: {type: user}\n"):
            with self.subTest(extra=extra):
                self.assertIsNone(kb_harvest.memory_type(
                    memory_file("a", kind="feedback", extra=extra)))

    def test_a_symlinked_entry_is_skipped_never_read(self):
        self.seed()
        index = self.remember("MEMORY", memory_file(
            "Index", "INDEX-SENTINEL", kind="feedback"))
        outside = Path(self._tmp.name) / "elsewhere.md"
        outside.write_text(memory_file("Out", "OUTSIDE-SENTINEL"),
                           encoding="utf-8")
        (self.memory / "alias.md").symlink_to(index)
        (self.memory / "outside.md").symlink_to(outside)
        memory = kb_harvest.memory_candidates(self.memory, self.pages)
        printed = json.dumps(memory)
        for secret in ("INDEX-SENTINEL", "OUTSIDE-SENTINEL", "alias",
                       "outside"):
            self.assertNotIn(secret, printed)
        self.assertEqual((memory["listed"], memory["user_scoped"],
                          memory["skipped"]), (4, 0, 2))

    def test_every_skip_reason_is_counted(self):
        self.seed()
        self.remember("no-block", "Just prose, no frontmatter.\n")
        self.remember("no-type", "---\nname: x\ndescription: y\n---\n")
        self.remember("two-types", memory_file(
            "x", extra="metadata:\n  type: feedback\n"))
        self.remember("unknown-type", memory_file("x", kind="secret"))
        self.remember("undecodable", b"---\ntype: project\n\xff\xfe\n---\n")
        self.remember("someone", memory_file("x", kind="user"))
        examined = len([p for p in self.memory.glob("*.md")
                        if p.name != "MEMORY.md"])
        memory = kb_harvest.memory_candidates(self.memory, self.pages)
        self.assertEqual((memory["listed"], memory["user_scoped"],
                          memory["skipped"]), (4, 1, 5))
        self.assertEqual(memory["listed"] + memory["user_scoped"]
                         + memory["skipped"], examined)

    def test_descriptions_are_capped(self):
        self.remember("long-lesson", memory_file("Long", "z" * 400))
        candidate, = kb_harvest.memory_candidates(
            self.memory, self.pages)["candidates"]
        self.assertLessEqual(len(candidate["description"]),
                             kb_harvest.EXCERPT)

    def test_harvest_pairs_with_the_kb_dir_it_is_given(self):
        self.seed()
        result, problems = self.harvest_memory(kb_dir="docs/kb")
        self.assertEqual(problems, [])
        self.assertEqual(
            sorted(c["page"] or "" for c in result["memory"]["candidates"]),
            ["", "docs/kb/cross-pr-merge-hazards.md",
             "docs/kb/manifest-regen.md", "docs/kb/pr-body-contract.md"])

    def test_no_kb_dir_leaves_every_candidate_unpaired(self):
        self.seed()
        result, problems = self.harvest_memory()
        self.assertEqual(problems, [])
        self.assertEqual({c["page"] for c in result["memory"]["candidates"]},
                         {None})

    def test_no_memory_directory_is_one_problem(self):
        self.memory.rmdir()
        result, problems = self.harvest_memory(kb_dir="docs/kb")
        self.assertIsNone(result)
        self.assertEqual(problems, [
            f"harvest: no memory directory at {self.memory}"])

    def test_without_the_flag_there_is_no_memory_key(self):
        self.seed()
        self.save(Session().bash("ls", "a"))
        result, _ = self.harvest()
        self.assertNotIn("memory", result)

    def test_harvest_writes_nothing(self):
        self.seed()
        self.remember("someone", memory_file("x", kind="user"))
        self.save(Talk().human("go").say("Keep it?").human("Drop it."))
        tree = Path(self._tmp.name)

        def snapshot():
            return {path: path.read_bytes() for path in tree.rglob("*")
                    if path.is_file()}

        before = snapshot()
        result, problems = self.harvest_memory(kb_dir="docs/kb")
        self.assertEqual(problems, [])
        self.assertEqual(snapshot(), before)

    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(
                kb_harvest, "main_checkout", lambda root: Path(REPO)):
            code = kb.main(argv)
        return code, out.getvalue()

    def test_kb_main_passes_the_page_directory(self):
        self.seed()
        code, out = self.run_main(["harvest", str(self.repo), "--memory",
                                   "--projects-dir", str(self.projects)])
        self.assertEqual(code, 0)
        self.assertEqual(
            sum(c["page"] is not None
                for c in json.loads(out)["memory"]["candidates"]), 3)

    def test_main_with_no_memory_directory_prints_no_json(self):
        self.memory.rmdir()
        code, out = self.run_main(["harvest", str(self.repo), "--memory",
                                   "--projects-dir", str(self.projects)])
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), [
            f"harvest: no memory directory at {self.memory}",
            "harvest: 1 problem(s)"])

    def test_usage_names_the_flag(self):
        code, out = self.run_main(["harvest", "--bogus"])
        self.assertEqual(code, 2)
        self.assertIn("[--memory]", out)

    def test_help_prints_usage_and_exits_zero(self):
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                self.assertEqual(self.run_main(["harvest", flag]),
                                 (0, kb_harvest.USAGE + "\n"))
                self.assertTrue(kb_harvest.USAGE.startswith(
                    "usage: python3 tools/kb.py harvest [root]"))


class TestMain(Tree):
    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = kb.main(argv)
        return code, out.getvalue()

    def test_harvest_prints_json(self):
        self.save(Session().bash("ls", "a"))
        code, out = self.run_main(["harvest", REPO, "--projects-dir",
                                   str(self.projects)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["arcs"], [])

    def test_an_unreadable_transcript_keeps_the_others_results(self):
        self.save(Session("good").bash("ls", "a"))
        (self.dir / "bad.jsonl").write_bytes(b'{"type": "caf\xc3')
        code, out = self.run_main(["harvest", REPO, "--days", "1",
                                   "--projects-dir", str(self.projects)])
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["scanned"]["transcripts"], 1)
        self.assertEqual(len(data["problems"]), 1)
        self.assertIn("bad.jsonl", data["problems"][0])

    def test_bad_days_is_a_problem(self):
        code, out = self.run_main(["harvest", REPO, "--days", "zero",
                                   "--projects-dir", str(self.projects)])
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), [
            "harvest: --days must be a positive whole number, got 'zero'",
            "harvest: 1 problem(s)"])

    def test_unicode_digit_days_is_a_problem_not_a_traceback(self):
        code, out = self.run_main(["harvest", REPO, "--days", "\u00b2",
                                   "--projects-dir", str(self.projects)])
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), [
            "harvest: --days must be a positive whole number, got '\u00b2'",
            "harvest: 1 problem(s)"])



WT = "/work/acme.app/.claude/worktrees"


class TestIssue2319(Tree):
    """Issue #2319: the harvest's output, read directly."""

    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = kb.main(argv)
        return code, out.getvalue()

    def test_the_example_keeps_the_failing_argument(self):
        command = (f"cd {REPO} && gh pr merge 12 --squash --delete-branch")
        for sid in ("s1", "s2"):
            self.save(Session(sid).bash(
                command, "Exit code 1\nfailed to delete local branch",
                error=True), age_days=1)
        group, = self.harvest(days=7)[0]["recurring_errors"]
        self.assertEqual(group["example"],
                         "gh pr merge 12 --squash --delete-branch")

    def test_a_long_example_is_capped(self):
        for sid in ("s1", "s2"):
            self.save(Session(sid).bash(
                "grep -n " + "x" * 300, "Exit code 2\nboom", error=True),
                age_days=1)
        group, = self.harvest(days=7)[0]["recurring_errors"]
        self.assertEqual(len(group["example"]), kb_harvest.EXCERPT)

    def test_an_example_names_its_worktree_as_the_error_does(self):
        for sid, tree in (("s1", "agent-a791373b3e117121f"),
                          ("s2", "agent-aecbc41883465d1f6")):
            self.save(Session(sid).bash(
                f"pnpm --dir {WT}/{tree}/apps/h build",
                f"Exit code 1\nno such dir {WT}/{tree}", error=True),
                age_days=1)
        group, = self.harvest(days=7)[0]["recurring_errors"]
        self.assertEqual(group["example"],
                         f"pnpm --dir {WT}/agent-<sha>/apps/h build")
        self.assertIn("agent-<sha>", group["error"])

    def test_an_arc_check_names_its_worktree_as_the_error_does(self):
        for sid, tree in (("s1", "agent-a791373b3e117121f"),
                          ("s2", "agent-aecbc41883465d1f6")):
            command = f"pnpm --dir {WT}/{tree}/apps/h test"
            self.save(Session(sid).bash(command, "Exit code 1\nboom",
                                        error=True)
                      .edit(f"{WT}/{tree}/apps/h/a.ts")
                      .bash(command, "ok"), age_days=1)
        checks = [arc["check"] for arc in self.harvest(days=7)[0]["arcs"]]
        self.assertEqual(checks, [f"pnpm --dir {WT}/agent-<sha>/apps/h"] * 2)

    def test_question_tool_answers_have_their_own_key(self):
        self.save(Talk().human("ship it")
                  .tool("AskUserQuestion",
                        {"questions": [{"question": "Which branch?"}]},
                        "User has answered your questions: release")
                  .say("Cutting it from main?")
                  .human("No, from release."))
        result, problems = self.harvest()
        self.assertEqual(problems, [])
        self.assertEqual([(t["kind"], t["signal"])
                          for t in result["human_turns"]],
                         [("correction", "correction-wording")])
        self.assertEqual([(t["kind"], t["signal"], t["agent"])
                          for t in result["question_answers"]],
                         [("answer", "question-tool",
                           "AskUserQuestion: Which branch?")])

    def summary_fixture(self):
        for sid in ("s1", "s2"):
            self.save(Session(sid)
                      .bash("pnpm build", "Exit code 1\nmodule x not built",
                            error=True)
                      .bash("make check", "Exit code 2\nlint: 1 problem(s)",
                            error=True)
                      .bash("make check", "Exit code 2\nlint: 1 problem(s)",
                            error=True)
                      .edit(f"{REPO}/a.py")
                      .bash("make check", "ok"), age_days=1)
        (self.projects / f"{self.slug}--claude-worktrees-w1").mkdir()
        self.save(Talk("s3").human("go")
                  .tool("AskUserQuestion",
                        {"questions": [{"question": "Which?"}]},
                        "User has answered your questions: a")
                  .say("Done.").human("No, revert that."), age_days=1)

    def test_summary_ranks_errors_and_checks_and_counts_dirs(self):
        self.summary_fixture()
        code, out = self.run_main(["harvest", REPO, "--days", "7",
                                   "--summary", "--projects-dir",
                                   str(self.projects)])
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), [
            "harvest: 3 transcript(s) in 2 project dir(s),"
            " 0 skipped line(s)",
            "recurring errors, most frequent first:",
            "  4 in 2 session(s): Bash: lint: N problem(s)"
            " (e.g. make check)",
            "  2 in 2 session(s): Bash: module x not built"
            " (e.g. pnpm build)",
            "checks with the most failed attempts before a pass:",
            "  4 attempt(s) over 2 arc(s): make check",
            "human turns: 1 correction(s), 0 free-text answer(s);"
            " 1 question-tool answer(s), listed apart",
            "harvest: 0 problem(s)"])

    def test_summary_says_none_when_there_is_nothing(self):
        self.save(Session().bash("ls", "a"))
        code, out = self.run_main(["harvest", REPO, "--summary",
                                   "--projects-dir", str(self.projects)])
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), [
            "harvest: 1 transcript(s) in 1 project dir(s),"
            " 0 skipped line(s)",
            "recurring errors, most frequent first:",
            "  none",
            "checks with the most failed attempts before a pass:",
            "  none",
            "human turns: 0 correction(s), 0 free-text answer(s);"
            " 0 question-tool answer(s), listed apart",
            "harvest: 0 problem(s)"])

    def test_summary_ends_with_an_unread_transcripts_problems(self):
        self.save(Session("good").bash("ls", "a"))
        (self.dir / "bad.jsonl").write_bytes(b'{"type": "caf\xc3')
        code, out = self.run_main(["harvest", REPO, "--days", "1",
                                   "--summary", "--projects-dir",
                                   str(self.projects)])
        self.assertEqual(code, 1)
        lines = out.splitlines()
        self.assertEqual(lines[0], "harvest: 1 transcript(s) in 1 project"
                                   " dir(s), 0 skipped line(s)")
        self.assertIn("bad.jsonl", lines[-2])
        self.assertEqual(lines[-1], "harvest: 1 problem(s)")

    def test_summary_lists_at_most_the_top_n(self):
        for n in range(kb_harvest.SUMMARY_TOP + 2):
            for sid in ("s1", "s2"):
                self.save(Session(f"{sid}-{n}").bash(
                    f"tool{n} run", f"Exit code 1\nerror kind {'q' * n}",
                    error=True), age_days=1)
        code, out = self.run_main(["harvest", REPO, "--days", "7",
                                   "--summary", "--projects-dir",
                                   str(self.projects)])
        listed = [line for line in out.splitlines()
                  if line.startswith("  2 in 2 session(s)")]
        self.assertEqual(len(listed), kb_harvest.SUMMARY_TOP)

    def test_usage_names_the_summary_flag(self):
        self.assertIn("[--summary]", kb_harvest.USAGE)
        self.assertIn("[--summary]", kb.USAGE)


if __name__ == "__main__":
    unittest.main()
