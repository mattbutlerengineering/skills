"""Unit tests for tools/prisma_inspect.py."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
import git_repo  # noqa: E402
import prisma_inspect  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestPrismaInspect(unittest.TestCase):
    def test_detects_prisma7_and_hygiene_problems(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "package.json", json.dumps({"devDependencies": {"prisma": "^7.1.0"}}))
            write(root / "pnpm-lock.yaml", "lockfileVersion: 9\n")
            write(root / "prisma/schema.prisma",
                  'datasource db { url = "postgresql://admin:secret@localhost/db" }\n')
            (root / "prisma/migrations/bad-name").mkdir(parents=True)
            write(root / ".github/workflows/deploy.yml", "run: npx prisma migrate dev\n")
            code, out = cli_contract.capture(prisma_inspect.main, [str(root), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            self.assertEqual(data["prisma"]["dialect"], "prisma-7")
            self.assertEqual(data["prisma"]["package_manager"], "pnpm")
            self.assertEqual(data["prisma"]["diff_flags"]["from_schema"], "--from-schema")
            joined = "\n".join(data["problems"])
            self.assertIn("bad-name", joined)
            self.assertIn("unsafe Prisma command", joined)
            self.assertIn("hardcoded database URL", joined)
            self.assertNotIn("secret", joined)

    def test_detects_prisma6_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "package.json", json.dumps({"dependencies": {"@prisma/client": "6.5.0"}}))
            write(root / "prisma/migrations/20261201120000_init/migration.sql", "a\n")
            code, out = cli_contract.capture(prisma_inspect.main, [str(root), "--json"])
            self.assertEqual(code, 0, out)
            self.assertEqual(json.loads(out)["prisma"]["dialect"], "prisma-5-6")

    def _repo(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        git_repo.init(root, "-b", "main")
        self._git(root, "config", "user.email", "t@t")
        self._git(root, "config", "user.name", "t")
        write(root / "db caf\u00e9/prisma/migrations/20250101000000_init/migration.sql", "a\n")
        self._git(root, "add", ".")
        self._git(root, "commit", "-m", "first migration")
        return root

    def _git(self, root, *args):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    def test_new_migration_directory_is_reported_untracked(self):
        root = self._repo()
        write(root / "prisma/migrations/20250102000000_next/migration.sql", "b\n")
        self.assertEqual(prisma_inspect.inspect(root)[1], [
            "prisma-inspect: untracked migration file"
            " prisma/migrations/20250102000000_next/migration.sql"])

    def test_edited_migration_is_reported_under_a_quoted_path(self):
        root = self._repo()
        rel = "db caf\u00e9/prisma/migrations/20250101000000_init/migration.sql"
        write(root / rel, "edited\n")
        self.assertEqual(prisma_inspect.inspect(root)[1], [
            f"prisma-inspect: committed migration file {rel} has local"
            " modifications (never edit applied migrations)"])
        self._git(root, "commit", "-am", "edit")
        self.assertEqual(prisma_inspect.inspect(root, diff_base="HEAD~1")[1], [
            f"prisma-inspect: committed migration {rel} modified relative to"
            " HEAD~1 (add a new migration instead)"])

    def test_deleted_migration_is_a_problem(self):
        root = self._repo()
        rel = "db caf\u00e9/prisma/migrations/20250101000000_init/migration.sql"
        for step in (("rm", "-q", "--cached", rel), ("rm", "-qf", rel)):
            with self.subTest(step=step):
                self._git(root, "reset", "-q", "--hard")
                self._git(root, *step)
                self.assertIn(
                    f"prisma-inspect: committed migration file {rel} is"
                    " deleted (restore it; a database may have applied it)",
                    prisma_inspect.inspect(root)[1])
        self._git(root, "commit", "-m", "drop")
        self.assertEqual(prisma_inspect.inspect(root)[1], [])
        self.assertEqual(prisma_inspect.inspect(root, diff_base="HEAD~1")[1], [
            f"prisma-inspect: committed migration {rel} deleted relative to"
            " HEAD~1 (restore it; a database may have applied it)"])

    def test_a_deletion_below_the_repo_root_is_reported_once(self):
        root = self._repo() / "db caf\u00e9"
        (root / "prisma/migrations/20250101000000_init/migration.sql").unlink()
        problems = prisma_inspect.inspect(root)[1]
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("is deleted (restore it", problems[0])

    def test_only_this_projects_migrations_are_judged(self):
        root = self._repo()
        for rel in ("apps/a/package.json", "apps/a/how_to_migration.sql",
                    "apps/b/prisma/migrations/20250101000000_b/migration.sql"):
            write(root / rel, "{}")
        self._git(root, "add", ".")
        self._git(root, "commit", "-m", "apps")
        self._git(root, "rm", "-rq", "apps/b", "apps/a/how_to_migration.sql")
        app = root / "apps/a"
        self.assertEqual(prisma_inspect.inspect(app)[1], [])
        self._git(root, "commit", "-m", "drop")
        self.assertEqual(
            prisma_inspect.inspect(app, diff_base="HEAD~1")[1], [])

    def test_a_migration_new_on_the_branch_may_be_renamed(self):
        root = self._repo()
        old = "prisma/migrations/20250102000000_next"
        write(root / old / "migration.sql", "b\n")
        self._git(root, "add", ".")
        self._git(root, "commit", "-m", "next")
        self._git(root, "mv", old, "prisma/migrations/20250103000000_next")
        self.assertEqual(
            prisma_inspect.inspect(root, diff_base="HEAD~1")[1], [])
        self.assertEqual(len(prisma_inspect.inspect(root)[1]), 1)

    def test_a_new_migration_that_lost_its_sql_is_a_problem(self):
        root = self._repo()
        new = root / "prisma/migrations/20250102000000_next"
        write(new / "migration.sql", "b\n")
        self._git(root, "add", ".")
        self._git(root, "commit", "-m", "next")
        (new / "migration.sql").unlink()
        problems = prisma_inspect.inspect(root, diff_base="HEAD~1")[1]
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("20250102000000_next: no migration.sql", problems[0])

    def test_migrations_outside_the_given_root_are_judged(self):
        root = self._repo()
        rel = "db/migrations/20250101000000_a/migration.sql"
        write(root / rel, "a\n")
        write(root / "app/package.json", json.dumps(
            {"prisma": {"schema": "../db/schema.prisma"}}))
        self._git(root, "add", ".")
        self._git(root, "commit", "-m", "shared")
        write(root / rel, "edited\n")
        self.assertEqual(prisma_inspect.inspect(root / "app")[1], [
            f"prisma-inspect: committed migration file {rel} has local"
            " modifications (never edit applied migrations)"])
        self._git(root, "commit", "-am", "edit")
        self.assertEqual(len(prisma_inspect.inspect(
            root / "app", diff_base="HEAD~1")[1]), 1)

    def test_a_migration_in_conflict_is_a_problem(self):
        root = self._repo()
        rel = "prisma/migrations/20250102000000_next/migration.sql"
        for branch in ("one", "two"):
            self._git(root, "checkout", "-q", "-b", branch, "main")
            write(root / rel, f"{branch}\n")
            self._git(root, "add", ".")
            self._git(root, "commit", "-m", branch)
        subprocess.run(["git", "-C", str(root), "merge", "one"],
                       capture_output=True)
        self.assertEqual(prisma_inspect.inspect(root)[1], [
            f"prisma-inspect: migration file {rel} has a merge conflict"])

    def test_renamed_migration_reads_as_deleted(self):
        root = self._repo()
        old = "db caf\u00e9/prisma/migrations/20250101000000_init"
        self._git(root, "mv", old, old + "ial")
        self._git(root, "commit", "-m", "rename")
        problems = prisma_inspect.inspect(root, diff_base="HEAD~1")[1]
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("_init/migration.sql deleted relative to", problems[0])

    def test_a_staged_new_migration_may_still_change(self):
        root = self._repo()
        rel = "prisma/migrations/20250102000000_next/migration.sql"
        write(root / rel, "b\n")
        self._git(root, "add", ".")
        write(root / rel, "c\n")
        self.assertEqual(prisma_inspect.inspect(root)[1], [])

    def _plain(self, *files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, text in files:
            write(Path(tmp.name) / name, text)
        return Path(tmp.name)

    def test_a_baseline_directory_is_well_named(self):
        root = self._plain(*(
            (f"prisma/migrations/{name}/migration.sql", "a\n")
            for name in ("0_init", "0_initial_baseline",
                         "000000000000_squashed_migrations")))
        self.assertEqual(prisma_inspect.inspect(root)[1], [])

    def test_a_directory_without_its_sql_is_a_problem(self):
        root = self._plain(("prisma/migrations/20250101000000_a/notes", ""))
        self.assertEqual(prisma_inspect.inspect(root)[1], [
            "prisma-inspect: prisma/migrations/20250101000000_a: no"
            " migration.sql (Prisma stops with P3015; restore the file or"
            " remove the directory)"])

    def leaks(self, name, *lines):
        """The line numbers of the hardcoded URLs found in a file."""
        found = []
        for problem in prisma_inspect.inspect(self._plain((name, "\n".join(lines))))[1]:
            place, _, what = problem.removeprefix(f"prisma-inspect: {name}:").partition(": ")
            self.assertEqual(what, "possible hardcoded database URL with credentials")
            found.append(int(place))
        return found

    LEAKS = (
        "postgresql://app:s3cret@db.example.com:5432/x",
        "mysql://app:s3cret@10.0.0.4/x",
        "mongodb+srv://app:s3cret@c0.ab1cd.mongodb.net/x",
        "mongodb://app:s3cret@a.example.com,b.example.com/x",
        "sqlserver://db.example.com:1433;database=x;user=sa;password=s3cret;encrypt=true",
        "sqlserver://db.example.com;initial catalog=x;UID=sa;PWD={s3:cret;}",
        "prisma+postgres://accelerate.prisma-data.net/?api_key=eyJhbGciOi.J9-_x",
        "prisma://accelerate.prisma-data.net/?x=1&api_key=eyJhbGciOi",
        "postgresql://app:s3cret@/x?host=/cloudsql/p:r:i",
        "postgresql://app:s3cret@${{ env.HOST }}/x",
        "postgresql://app:s3cret-PASSWORD@db.example.com/x",
    )

    def test_a_url_with_credentials_is_a_problem_in_each_format(self):
        for url in self.LEAKS:
            for name, line in ((".github/workflows/ci.yml", f"  URL: {url}"), (".github/workflows/ci.yml", f"  URL: '{url}'"),
                               ("prisma/schema.prisma", f'  url = "{url}"'), ("prisma.config.ts", f'  url: "{url}",')):
                with self.subTest(name=name, line=line):
                    self.assertEqual(self.leaks(name, "", line), [2])

    def test_a_url_without_a_secret_is_no_problem(self):
        for url in ("postgresql://${{ secrets.USER }}:${{ secrets.PW }}@db.example.com/x", "postgresql://app:$PW@db.example.com/x",
                    "postgresql://USER:PASSWORD@db.example.com/x", "postgresql://user:password@db.example.com/x", "postgresql://app:__PASSWORD__@db.example.com/x",
                    "mongodb+srv://root:<password>@c0.mongodb.net/x", "postgresql://postgres:[YOUR-PASSWORD]@db.x.supabase.co/x",
                    "sqlserver://db.example.com;user=USER;password=PASSWORD", "sqlserver://db.example.com;user=sa;password=${PW}",
                    "sqlserver://db.example.com;integratedSecurity=true", "prisma://accelerate.prisma-data.net/?api_key=API_KEY",
                    "prisma+postgres://accelerate.prisma-data.net/?api_key=${KEY}", "prisma+postgres://localhost:51213/?api_key=eyJhbGciOi",
                    "postgresql://db.example.com/x", "file:./dev.db"):
            for name in (".github/workflows/ci.yml", "prisma/schema.prisma"):
                with self.subTest(name=name, url=url):
                    self.assertEqual(self.leaks(name, f'url: "{url}"'), [])

    def test_the_throwaway_database_of_a_ci_job_is_no_secret(self):
        for url in ("postgresql://postgres:postgres@localhost:5432/test", "postgres://postgres:postgres@postgres:5432/test",
                    "mysql://root:root@127.0.0.1:3306/test", "postgresql://a:b@[::1]:5432/x", "postgresql://a:b@host.docker.internal/x",
                    "sqlserver://localhost:1433;user=sa;password=Str0ng!", "mongodb://root:root@mongo/x"):
            with self.subTest(url):
                self.assertEqual(self.leaks(".github/workflows/ci.yml", f"URL: {url}", f"A: {self.LEAKS[0]}", f"B: {url} {self.LEAKS[1]}"), [2, 3])
                # In a schema it is what every deployment connects to.
                self.assertEqual(self.leaks("prisma/schema.prisma", f'url = "{url}"'), [1])

    def test_every_schema_file_is_read(self):
        leak = f'url = "{self.LEAKS[0]}"\n'
        config = "export default defineConfig({ schema: '%s' })"
        for expected, files in (
                (["prisma/schema.prisma"], (("prisma.config.ts", "x({})"), ("prisma/schema.prisma", leak))),
                (["db/a.prisma"], (("prisma.config.ts", config % "./db/a.prisma"), ("db/a.prisma", leak), ("prisma/schema.prisma", leak))),
                (["db/a.prisma", "db/m/b.prisma"], (("prisma.config.ts", config % "db"), ("db/a.prisma", leak), ("db/m/b.prisma", leak), ("db/c.txt", leak), ("db/node_modules/x/c.prisma", leak))),
                (["db/a.prisma"], (("package.json", '{"prisma": {"schema": "db/"}}'), ("db/a.prisma", leak))),
                (["prisma.config.ts", "schema.prisma"], (("prisma.config.ts", leak), ("schema.prisma", leak)))):
            with self.subTest(expected):
                self.assertEqual([p.split(": ")[1] for p in prisma_inspect.inspect(self._plain(*files))[1]], [f"{e}:1" for e in expected])

    def test_a_file_that_cannot_be_read_is_a_problem(self):
        for name in (".github/workflows/ci.yml", "prisma/schema.prisma", "prisma.config.ts"):
            root = self._plain((name, ""))
            (root / name).write_bytes(b"\xe9")
            with self.subTest(name):
                problems = prisma_inspect.inspect(root)[1]
                self.assertEqual([p.split(": ")[1] for p in problems], [f"cannot read {name}"])

    def test_an_unsafe_command_may_name_a_version(self):
        lines = ("npx prisma@6 db push", "pnpm dlx prisma@latest migrate dev", "npx 'prisma@^6.1.0' migrate reset --force",
                 "npx prisma@6 migrate deploy", "npx my-prisma@6 db push", "npx prisma db pull")
        root = self._plain((".github/workflows/ci.yml", "\n".join(lines)))
        self.assertEqual([p.split(":")[2] for p in prisma_inspect.inspect(root)[1]], ["1", "2", "3"])

    def test_a_commented_command_does_not_run(self):
        root = self._plain((".github/workflows/ci.yml", (
            "# prisma migrate dev\n- run: x # not prisma db push\n"
            "- run: a#b && prisma migrate reset\n"
            "- run: echo \"a # b\" && npx prisma migrate dev # why\n")))
        self.assertEqual(prisma_inspect.inspect(root)[1], [
            f"prisma-inspect: .github/workflows/ci.yml:{line}: unsafe Prisma"
            " command in CI/workflow (use migrate deploy)" for line in (3, 4)])

    def test_finds_the_migrations_directory(self):
        sql = "20250101000000_a/migration.sql"
        for expected, files in (
                ("db/moves", (("prisma.config.ts", (
                    "export default defineConfig({\n  schema: 'db/',\n"
                    "  migrations: {\n    seed: 'x',\n"
                    "    path: './db/moves',\n  },\n})\n")),)),
                ("prisma/migrations", (("prisma.config.ts", (
                    "// migrations: { path: 'db/other' }\n"
                    "/* schema: 'x/' */ y({ url: 'http://a' })\n")),)),
                ("prisma/migrations", (("prisma.config.ts", (
                    f"y({{ schema: '{'x' * 300}' }})\n")),)),
                ("db/migrations", (("prisma.config.ts",
                                    'x({ schema: "db/main.prisma" })\n'),)),
                ("db/migrations", (("package.json", json.dumps(
                    {"prisma": {"schema": "./db"}})), ("db/a.prisma", ""))),
                ("migrations", (("schema.prisma", ""),))):
            with self.subTest(files=files):
                root = self._plain(*files, (f"{expected}/{sql}", "a\n"))
                self.assertEqual(prisma_inspect.inspect(
                    root)[0]["prisma"]["migrations_dir"], expected)

    def test_unresolvable_diff_base_is_a_problem_not_a_clean_pass(self):
        root = self._repo()
        problems = prisma_inspect.inspect(root, diff_base="no-such-ref")[1]
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith(
            "prisma-inspect: cannot compare migrations with no-such-ref: "), problems)
        self.assertEqual(prisma_inspect.inspect(root)[1], [])


class TestBaseliningGuide(unittest.TestCase):
    """The guide's commands are pasted against production databases."""

    def setUp(self):
        self.text = (Path(__file__).resolve().parent.parent / "skills"
                     / "prisma-migrations" / "references"
                     / "baselining-guide.md").read_text(encoding="utf-8")

    def test_every_migration_marked_applied_is_one_the_guide_creates(self):
        made = set(re.findall(r"mkdir -p prisma/migrations/(\S+)", self.text))
        marked = set(re.findall(r"resolve --applied (\w+)", self.text))
        self.assertTrue(marked)
        self.assertEqual(marked - made, set())

    def test_the_ci_job_finds_every_migration_the_guide_creates(self):
        # The job picks its migration with `ls ... | grep baseline`.
        for name in re.findall(r"mkdir -p prisma/migrations/(\S+)", self.text):
            self.assertIn("baseline", name)

    def test_no_successful_migration_is_marked_rolled_back(self):
        # Prisma refuses with P3012: only a failed one can be.
        self.assertNotIn("--rolled-back", self.text)


if __name__ == "__main__":
    unittest.main()
