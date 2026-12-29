"""Unit tests for tools/prisma_inspect.py."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linear_time  # noqa: E402
import cli_contract  # noqa: E402
import git_repo  # noqa: E402
import locked  # noqa: E402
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

    def prisma(self, *files, at="."):
        return prisma_inspect.inspect(self._plain(*files) / at)[0]["prisma"]

    def test_the_version_is_the_one_the_project_uses(self):
        def package(spec, name="prisma", section="devDependencies"):
            return "package.json", json.dumps({section: {name: spec}})

        installed = "node_modules/prisma/package.json", '{"version": "7.2.0"}'
        for expected, files in (
                (6, (package("^6.1.0"),)), (7, (package("7"),)), (6, (package("~v6.2"),)), (6, (package("npm:prisma@6.1.0"),)),
                (6, (package(">=6.0.0 <7.0.0"),)), (6, (package("6.x"),)), (6, (package("6.1.0 - 6.9.0"),)), (6, (package(" ^6.1 || ^6.4 "),)),
                (6, (package("<7"),)), (None, (package("^6.0.0 || ^7.0.0"),)), (None, (package(">=6"),)), (None, (package("latest"),)),
                (None, (package("*"),)), (None, (package("workspace:*"),)), (None, (package("github:x/prisma-2"),)), (None, ()),
                (7, (package("latest"), installed)), (7, (package("^6.0.0 || ^7.0.0"), installed)), (6, (package("^6.0.0"), installed)),
                (7, (installed,)),
                (6, (package("catalog:"), ("pnpm-workspace.yaml", "packages:\n  - a\ncatalog:\n  # note\n  react: ^19.0.0\n  'prisma': \"^6.3.0\" # x\n"))),
                (7, (package("catalog:new"), ("pnpm-workspace.yaml", "catalog:\n  prisma: ^6.0.0\ncatalogs:\n  old:\n    prisma: ^5.0.0\n  new:\n    prisma: ^7.0.0\n"))),
                (6, (package("catalog:default"), ("pnpm-workspace.yaml", "catalog:\n  prisma: ^6.0.0\n"))),
                (None, (package("catalog:gone"), ("pnpm-workspace.yaml", "catalog:\n  prisma: ^6.0.0\n"))),
                (None, (package("catalog:"),)),
                # The CLI runs the commands, wherever its version stands.
                (7, (("package.json", '{"devDependencies": {"@prisma/client": "^6.0.0"}, "dependencies": {"prisma": "^7.0.0"}}'),))):
            with self.subTest(files=files):
                found = self.prisma(*files)
                self.assertEqual(found["major"], expected)
                self.assertEqual(found["dialect"], {None: "unknown", 6: "prisma-5-6", 7: "prisma-7"}[expected])
                self.assertEqual(found["diff_flags"], {
                    None: None, 6: {"from_schema": "--from-schema-datamodel", "from_db": "--from-url"},
                    7: {"from_schema": "--from-schema", "from_db": "--from-config-datasource"}}[expected])

    def test_a_range_names_a_version_when_all_it_allows_share_the_flags(self):
        for major, specs in (
                (6, ("6.X", "~> 6.1", "^6.0.0 >=6.1.0", ">=6.x <7.x", ">= 6.1 < 7", "=6.1.0", "v6.1.0", "6.7.0-dev.1", "^6.0.0-integration-a.2", "6.1.0+b1",
                     "<7.0.0-0", "^5 || ^6", "^6 || ^5", ">=6.0.0 <7", "<=6.9", "npm:@x/prisma@6.1.0", "^6 || >8 <7", "6.1 - 6.2||5.1 - 5.2", "~6.1 || 6.9", "workspace:^6.1.0", "6.*.1")),
                (7, (">=7", ">=7.0.0", "^7.0.0 || >=7.1", "^7 >=7.1", "7.x", "~7.1", ">6")), (8, (">=8", ">7", "^8 || >=9")),
                (None, ("", "x", "6 - 7", ">6 <=6", "<7.0.10", ">=6.0.0 <7.0.1", "<8", "<=7", "<7.2.0", ">6.1", "^6 || *", "next", "6.1.0.2", ">8 <7", "a" * 300,
                        "link:../prisma", "file:./prisma-6.tgz", "patch:prisma@npm%3A6.1.0#x", "=" * 30000, " " * 30000 + "6"))):
            for spec in specs:
                with self.subTest(spec[:40]):
                    self.assertEqual(prisma_inspect._major(spec), major)

    def test_an_installed_copy_is_found_where_npm_puts_it(self):
        package = "packages/db/package.json", '{"dependencies": {"prisma": "latest"}}'
        for files, major in (
                ((("node_modules/prisma/package.json", '{"version": "7.1.0"}'), (".git/HEAD", "")), 7),
                ((("node_modules/prisma/package.json", '{"version": "7.1.0"}'),), None),
                ((("packages/db/node_modules/@prisma/client/package.json", '{"version": "6.1.0"}'),), 6),
                ((("packages/db/node_modules/prisma/package.json", '{"version": 7}'),), 7),
                ((("packages/db/node_modules/prisma/package.json", '{}'),), None)):
            with self.subTest(files=files):
                self.assertEqual(self.prisma(package, *files, at="packages/db")["major"], major)

    def test_a_catalog_entry_belongs_to_its_own_catalog(self):
        package = "package.json", '{"dependencies": {"prisma": "catalog:new"}}'
        for text, major in (("catalogs:\n  old:\n    prisma: ^6.0.0\n  new: &n\n    prisma: ^7.0.0\n", 7),
                            ("catalogs:\n  new:\n    react: 1.0.0\n  old: {\n    prisma: ^6.0.0,\n  }\n", None),
                            ("catalogs:\r\n  new:\r\n    prisma: ^7.0.0\r\n", 7), ("other:\n  new:\n    prisma: ^6.0.0\n", None), ("catalogs:\n  new:\n    prisma: ^7.0.0\nother:\n  new:\n    prisma: ^6.0.0\n", 7),
                            ("catalog: { prisma: ^6.0.0 }\n", None)):
            with self.subTest(text):
                self.assertEqual(self.prisma(package, ("pnpm-workspace.yaml", text))["major"], major)

    def test_a_joined_path_means_what_node_makes_of_it(self):
        for name, path, expected in (
                ("prisma.config.ts", 'path.join(__dirname, "/db/a.prisma")', "db/a.prisma"), ("prisma.config.ts", 'path.join("db", "/a.prisma")', "db/a.prisma"),
                (".config/prisma.ts", 'path.join(__dirname, "/../db/a.prisma")', "db/a.prisma"), (".config/prisma.ts", 'path.join("..", "db/a.prisma")', "db/a.prisma"),
                (".config/prisma.ts", 'path.resolve("db/a.prisma")', "db/a.prisma"), (".config/prisma.ts", 'path.resolve(__dirname, "../db", "a.prisma")', "db/a.prisma"),
                ("prisma.config.ts", 'path.resolve(__dirname, "db", "/x/a.prisma")', "/x/a.prisma"), ("prisma.config.ts", 'path.join("/", "x", "a.prisma")', "/x/a.prisma"),
                ("prisma.config.ts", 'path.join("db", __dirname)', None), ("prisma.config.ts", '"./db/a.prisma"', "db/a.prisma")):
            with self.subTest(name=name, path=path):
                self.assertEqual(prisma_inspect._config(self._plain((name, f"x({{ schema: {path} }})")))[1], expected)

    def test_a_path_with_an_unknown_part_leaves_the_default(self):
        for schema, moves in (('path.join(d, "schema.prisma")', 'path.join(d, "migrations")'), ('path.join("prisma", s)', 'path.join("prisma", m)'),
                              ('join("db" + x)', 'join(`a`)'), ("env.SCHEMA", "env.MOVES")):
            with self.subTest(schema):
                root = self._plain(("prisma.config.ts", f"x({{ schema: {schema}, migrations: {{ path: {moves} }} }})"), ("schema.prisma", ""),
                                   ("prisma/schema.prisma", f'url = "{self.LEAKS[0]}"'), ("prisma/migrations/bad/migration.sql", ""))
                model, problems = prisma_inspect.inspect(root)
                self.assertEqual(model["prisma"]["migrations_dir"], "prisma/migrations")
                self.assertEqual([p.split(": ")[1] for p in problems], ["prisma/migrations/bad", "prisma/schema.prisma:1"])

    def test_an_unknown_version_gets_no_flags_as_if_known(self):
        _, out = cli_contract.capture(prisma_inspect.main, [str(self._plain(("package.json", '{"dependencies": {"prisma": "latest"}}')))])
        self.assertIn("prisma-inspect: diff flags: Prisma version unknown (latest); 5-6: --from-schema-datamodel / --from-url;"
                      " 7: --from-schema / --from-config-datasource\n", out)
        self.assertIn("Prisma version unknown (not in package.json)", cli_contract.capture(prisma_inspect.main, [str(self._plain())])[1])

    def test_a_workspace_package_takes_after_its_repository(self):
        package = "packages/db/package.json", '{"devDependencies": {"prisma": "catalog:"}}'
        workspace = "pnpm-workspace.yaml", "catalog:\n  prisma: ^7.0.0\n"
        for manager, major, files in (
                ("pnpm", 7, (package, workspace, ("pnpm-lock.yaml", ""), (".git/HEAD", ""))),
                ("npm", None, (package, workspace, ("pnpm-lock.yaml", ""))),  # no repository: what stands above is not its own
                ("yarn", None, (package, ("yarn.lock", ""), (".git", "gitdir: x"))),
                ("npm", None, (package, ("packages/.git/HEAD", ""), ("pnpm-lock.yaml", ""))),
                ("npm", None, (package, ("package.json", '{"packageManager": "npm@10.1.0"}'), ("yarn.lock", ""), (".git/HEAD", ""))),
                ("bun", None, (package, ("packages/db/bun.lock", ""), ("yarn.lock", ""), (".git/HEAD", ""))),
                ("pnpm", None, (package, ("package.json", '{"packageManager": "pnpm@9.1.0"}'), ("package-lock.json", ""), (".git/HEAD", "")))):
            with self.subTest(files=files):
                found = self.prisma(*files, at="packages/db")
                self.assertEqual((found["package_manager"], found["major"]), (manager, major))

    def test_a_config_file_under_any_of_its_names_is_read(self):
        text = "export default defineConfig({ schema: '%sdb/a.prisma', migrations: { path: '%sdb/m' } })"
        for name, up in (("prisma.config.ts", ""), ("prisma.config.js", "./"), ("prisma.config.mts", ""), ("prisma.config.cjs", ""),
                         ("prisma7.config.ts", ""), ("prisma.config.cts", ""), (".config/prisma7.ts", "../"), (".config/prisma.config.ts", "../"), (".config/prisma.ts", "../"), (".config/prisma.mjs", "../")):
            with self.subTest(name):
                root = self._plain((name, text % (up, up)), ("db/a.prisma", f'url = "{self.LEAKS[0]}"'), ("db/m/x/migration.sql", ""))
                model, problems = prisma_inspect.inspect(root)
                self.assertEqual([model["prisma"][key] for key in ("config_path", "schema_path", "migrations_dir")], [name, "db/a.prisma", "db/m"])
                self.assertEqual(problems, ["prisma-inspect: db/m/x: directory name must match YYYYMMDDHHMMSS_snake_case",
                                            "prisma-inspect: db/a.prisma:1: possible hardcoded database URL with credentials"])

    def test_the_schema_is_shown_where_the_config_puts_it(self):
        config, default = "prisma.config.ts", ("prisma/schema.prisma", "")
        for schema, shown, files in (
                ("db/a.prisma", "schema=db/a.prisma config=prisma.config.ts", ((config, "x({ schema: './db/a.prisma' })"), default)),
                ("prisma/schema.prisma", "schema=prisma/schema.prisma config=prisma.config.ts", ((config, "x({ // schema: 'a'\n })"), default)),
                ("schema.prisma", "schema=schema.prisma config=prisma.config.ts", ((config, "x({})"), ("schema.prisma", ""))),
                (None, "schema=unknown config=prisma.config.ts", ((config, "x({ schema: env('A') })"), default)),
                (None, "schema=none config=prisma.config.ts", ((config, "x({})"),)),
                (None, "schema=unknown config=prisma.config.ts", ((config, "const schema = f(); x({ schema, a: 1 })"), default)),
                (None, "schema=unknown config=prisma.config.ts", ((config, "x({ a: 1, schema })"), default)),
                (None, "schema=unknown config=prisma.config.ts", ((config, """x({ "schema" : f() })"""), default)),
                ("db/a.prisma", "schema=db/a.prisma config=prisma.config.ts", ((config, """x({ "schema": 'db/a.prisma' })"""), default)),
                ("prisma/schema.prisma", "schema=prisma/schema.prisma config=prisma.config.ts", ((config, "x({ schemas: f(), myschema: 1 })"), default)),
                (None, "schema=unknown config=prisma.config.ts", ((config, 'x({ schema: f ? "prisma/schema" : "prisma/dev" })'), default)),
                ("prisma/schema.prisma", "schema=prisma/schema.prisma config=prisma.config.ts", ((config, """x({ "my-schema": "a", schemaless: "b" })"""), default)),
                ("prisma/schema.prisma", "schema=prisma/schema.prisma config=prisma.config.ts", ((config, "x({ myschema: 'a' })"), default)),
                ("b.prisma", "schema=b.prisma migrations", (("package.json", '{"dependencies": {"prisma": "^7.0.0"}, "prisma": {"schema": "b.prisma"}}'),)),
                # Prisma 7 reads no package.json; an older one does if the config names none.
                ("prisma/schema.prisma", "schema=prisma/schema.prisma config=prisma.config.ts",
                 ((config, "x({})"), default, ("package.json", '{"dependencies": {"prisma": "^7.0.0"}, "prisma": {"schema": "b.prisma"}}'))),
                ("b.prisma", "schema=b.prisma config=prisma.config.ts",
                 ((config, "x({})"), default, ("package.json", '{"dependencies": {"prisma": "^6.12.0"}, "prisma": {"schema": "b.prisma"}}'))),
                ("b.prisma", "schema=b.prisma config=prisma.config.ts",
                 ((config, "x({})"), default, ("package.json", '{"dependencies": {"prisma": "latest"}, "prisma": {"schema": "b.prisma"}}'))),
                ("db/a.prisma", "schema=db/a.prisma config=prisma.config.ts",
                 ((config, "x({ schema: 'db/a.prisma' })"), ("package.json", '{"dependencies": {"prisma": "^6.12.0"}, "prisma": {"schema": "b.prisma"}}'))),
                ("b.prisma", "schema=b.prisma migrations", (default, ("package.json", '{"prisma": {"schema": "b.prisma"}}')))):
            with self.subTest(files=files):
                root = self._plain(*files)
                model = prisma_inspect.inspect(root)[0]["prisma"]
                self.assertEqual((model["schema_path"], model["schema_unread"]), (schema, "=unknown" in shown))
                self.assertIn(shown, cli_contract.capture(prisma_inspect.main, [str(root)])[1])

    def test_a_comment_mark_in_a_string_starts_no_comment(self):
        for text in ("x({ seed: 'tsx seeds/*.ts', schema: 'db', migrations: { path: 'db/m', seed: 'tsx */x.ts' } })",
                     'x({ glob: "a/*", schema: "db", migrations: { path: "db/m" }, y: "b/*/c" })',
                     "x({ glob: `a\n/*`, schema: 'db', migrations: { path: 'db/m' } }) /* end */",
                     "x({ a: 'it\\'s /*', schema: 'db', migrations: { path: 'db/m' } }) /* end */",
                     "x({ a: 'see // this', schema: 'db', migrations: { path: 'db/m' } })",
                     "x({ // don't\n schema: 'db', migrations: { path: 'db/m' } })",
                     "x({ a: 1,// schema: 'old',\n schema: 'db',/* schema: 'old', */ migrations: { path: 'db/m' } })",
                     "x({ a: /^https?:\\/\\//.test(b), schema: 'db', migrations: { path: 'db/m' } })",
                     "x({ a: b.filter((n) => !/[/*]/.test(n)),\n schema: 'db', migrations: { path: 'db/m' } })",
                     "x({\n schema: 'db', migrations: { seed: c.replace(/'/g, '') + ' seeds/*.ts', path: 'db/m' } }) /* end */",
                     "x({ a: b.split( /[\"'`]//*  c */ ), schema: 'db', migrations: { path: 'db/m' } })",
                     "x({ a: `${b ? `s/*.ts` : ''}`,\n schema: 'db', migrations: { path: 'db/m' } })",
                     "x({ a: b / c, // d / e\n schema: 'db', migrations: { path: 'db/m' } })",
                     "/* schema: 'old'\n * migrations: { path: 'old' }\n */ x({ schema: 'db', migrations: { path: 'db/m' } })",
                     'x({ a: "say \\"hi\\" /*",\n schema: "db", migrations: { path: "db/m" } }) /* end */',
                     "// schema: 'old'\r\nx({ schema: 'db', migrations: { path: 'db/m' } })"):
            with self.subTest(text=text):
                root = self._plain(("prisma.config.ts", text))
                self.assertEqual(prisma_inspect._config(root)[1:], ("db", "db/m", True))
        for text in ("x({ url: 'http://a' }) /* schema: 'old' */", "x({}) // schema: 'old'", "x({ a: 'b' })// schema: 'old'"):
            with self.subTest(text=text):
                self.assertEqual(prisma_inspect._config(self._plain(("prisma.config.ts", text)))[1:], (None, None, False))

    def test_a_hostile_config_is_read_quickly(self):
        for text in ("/* ", " //", "'\\'", '"\\"', "`\\`", "/*/", "migrations: { ", "schema: join(", "=/[", "=/a", "= ", "=/\\\\"):
            root = self._plain(("prisma.config.ts", text * 60_000))
            with self.subTest(text=text), linear_time.quick(2):
                prisma_inspect._config(root)

    def test_a_path_joined_from_its_parts_is_read(self):
        for path in ('path.join("db", "schema")', "join('db/', 'schema',)", 'path.resolve(__dirname, "db", "schema")',
                     'path.join(import.meta.dirname, "db/schema")'):
            with self.subTest(path):
                root = self._plain(("prisma.config.ts", f'x({{ schema: {path}, migrations: {{ path: {path.replace("schema", "moves")} }} }})'),
                                   ("db/schema/a.prisma", f'url = "{self.LEAKS[0]}"'), ("db/moves/a.txt", ""))
                model, problems = prisma_inspect.inspect(root)
                self.assertEqual(model["prisma"]["migrations_dir"], "db/moves")
                self.assertEqual(problems, ["prisma-inspect: db/schema/a.prisma:1: possible hardcoded database URL with credentials"])

    def test_a_package_json_that_cannot_be_read_is_a_problem(self):
        problems = prisma_inspect.inspect(self._plain(("package.json", "{")))[1]
        self.assertEqual(len(problems), 1)
        self.assertIn("prisma-inspect: package.json is not valid JSON", problems[0])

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
        "postgresql://<user>:s3cret@db.example.com/x",
        "postgresql://app:a<b>c@db.example.com/x",
        "mongodb://app:s3cret@localhost,db.example.com/x",
        "sqlserver://db.example.com:1433;user=sa@srv;password=s3cret",
        "sqlserver://${{ env.HOST }};user=sa;password=s3cret",
        r"sqlserver://SQLPROD01\MAIN:1433;database=x;user=sa;password=s3cret",
        "sqlserver://db.example.com;password=s3cret",
        "sqlserver://db.example.com;user=sa;password={$tr0ng;pw}",
        "sqlserver://db.example.com;user=sa;password={;abc}",
        "sqlserver://db.example.com;user=sa;password={ my pw}",
        "mongodb://app:s3cret@localhost:27017,db.example.com/x",
        "postgresql://a:b@localhost:$PORT,postgres://app:s3cret@db.example.com/x",
        "sqlserver://db.example.com;user=sa; Password = s3cret",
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
                    "postgresql://db.example.com/x", "file:./dev.db",
                    "sqlserver://db.example.com:1433;user=sa@srv;password=${PW}", "sqlserver://db.example.com;user=sa;password={${PW}}",
                    "sqlserver://db.example.com;user=sa;password={PASSWORD}", "mongodb+srv://username:password@c0.mongodb.net/x",
                    "postgresql://app:your_password@db.example.com/x", "prisma://accelerate.prisma-data.net/?api_key=your_api_key",
                    "prisma://accelerate.prisma-data.net/?api_key=...", "postgresql://<user>:<password>@db.example.com/x",
                    "sqlserver://db.example.com;user=sa;password={<password>}", "sqlserver://db.example.com;user=sa;password={${PW}};encrypt=true",
                    "`prisma://accelerate.prisma-data.net/?api_key=<key>`", "(prisma://accelerate.prisma-data.net/?api_key=<key>).",
                    "prisma://accelerate.prisma-data.net/?api_key=API_KEY.", "(`sqlserver://db.example.com;user=sa;password=<password>`),",
                    "postgresql://<user>:password@db.example.com/x", "mysql://<username>:pass@db.example.com/x", "postgresql://User:Pass@db.example.com/x",
                    "postgresql://app:MY_PASSWORD@db.example.com/x", "postgresql://app:my-password@db.example.com/x"):
            for name in (".github/workflows/ci.yml", "prisma/schema.prisma"):
                with self.subTest(name=name, url=url):
                    self.assertEqual(self.leaks(name, f'url: "{url}"'), [])

    def test_a_flow_map_ends_a_url(self):
        lines = ("env: { URL: postgres://a:b@localhost:5432, NODE_ENV: test }", "env: {URL: postgres://a:b@postgres}",
                 "env: {URL: sqlserver://db.example.com;user=sa;password=<password>}",
                 "env: { URL: postgres://a:s3cret@db.example.com:5432, NODE_ENV: test }")
        self.assertEqual(self.leaks(".github/workflows/ci.yml", *lines), [4])

    def test_the_throwaway_database_of_a_ci_job_is_no_secret(self):
        for url in ("postgresql://postgres:postgres@localhost:5432/test", "postgres://postgres:postgres@postgres:5432/test",
                    "mysql://root:root@127.0.0.1:3306/test", "postgresql://a:b@[::1]:5432/x", "postgresql://a:b@host.docker.internal/x",
                    "sqlserver://localhost:1433;user=sa;password=Str0ng!", "mongodb://root:root@mongo/x",
                    "postgresql://a:b@localhost:${{ job.services.postgres.ports[5432] }}/x", "postgresql://a:b@localhost:$PORT/x",
                    "sqlserver://localhost:1433;user=sa;password=P@ssw0rd;trustServerCertificate=true", "mongodb://a:b@0.0.0.0/x",
                    r"sqlserver://localhost\SQLEXPRESS;user=sa;password=x1", "mongodb://a:b@mongo-1:27017,mongo-2:27017/x",
                    r"sqlserver://localhost\\SQLEXPRESS;user=sa;password=x1", "postgres://a:b@localhost:5432,", "mongodb://a:b@mongo}", "`mysql://a:b@db`)"):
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
                 "npx prisma@${{ env.V }} db push", "npx prisma@$V db push", "npx prisma@6.${{ matrix.v }} db push",
                 "npx prisma@6 migrate deploy", "npx prisma@${{ env.V }} migrate deploy", "npx my-prisma@6 db push", "npx prisma db pull")
        root = self._plain((".github/workflows/ci.yml", "\n".join(lines)))
        self.assertEqual([p.split(":")[2] for p in prisma_inspect.inspect(root)[1]], ["1", "2", "3", "4", "5", "6"])

    def test_a_long_password_is_found(self):
        for length, found in ((21, True), (1000, True), (1001, False)):
            with self.subTest(length=length):
                self.assertEqual(prisma_inspect._has_secret(f'url = "postgres://admin:{"x" * length}@db.example.com/a"'), found)
        self.assertTrue(prisma_inspect._has_secret(f'url = "prisma://accelerate.prisma-data.net/?api_key={"x" * 2000}"'))

    def test_a_hostile_line_is_read_quickly(self):
        for text in ("sqlserver://", "sqlserver://;", "sqlserver://a;" * 10, "prisma://a/?" * 10, "prisma://a/?api_key=<" * 10, "postgres://" + "a:" * 60, "sqlserver://a;password=", "prisma@", "prisma@${{", "prisma@" + "${{x}}" * 20, "postgres://a:b@,", "postgres://a:b@::", "prisma://?api_key", "mongodb://a:", "postgres://a:b@c,"):
            with self.subTest(text), linear_time.quick(3):
                prisma_inspect.inspect(self._plain((".github/workflows/ci.yml", text * 1500)))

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

    def test_a_project_below_a_root_without_one_is_named_not_passed(self):
        def problems(files, git=True, at="."):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                if git:
                    git_repo.init(root)
                for name in files:
                    (root / name).parent.mkdir(parents=True, exist_ok=True)
                    (root / name).write_text("generated/\n" if name == ".gitignore" else "{}\n" if name.endswith(".json") else "")
                return [p.removeprefix("prisma-inspect: ") for p in prisma_inspect.inspect(root / at)[1]]
        def named(folder):
            return f"no Prisma schema here, and the one in {folder} was not checked: run this on {folder} too"
        web, db = "apps/web/prisma/schema.prisma", "packages/db/prisma/schema.prisma"
        for git in (True, False):
            for files, found in (
                    (["package.json", "packages/db/package.json", db], [named("packages/db")]),
                    (["package.json", db], [named("packages/db")]),
                    (["package.json", "db/schema.prisma"], [named("db")]),
                    (["packages/db/prisma.config.ts", "packages/db/src/a.prisma", "packages/db/src/b.prisma"], [named("packages/db")]),
                    ([db, web], [named("apps/web"), named("packages/db")]),
                    (["package.json", "prisma/models.prisma"], ["prisma/models.prisma was not checked: no config or package.json names it as the schema"]),
                    (["package.json"], []), ([], []), (["node_modules/x/prisma/schema.prisma", "a/node_modules/x/schema.prisma"], []),
                    (["packages/db/prisma/._schema.prisma"], []), (["prisma/schema.prisma", db], []), (["prisma/migrations/0_init/migration.sql", db], [named("packages/db")]),
                    (["package.json", "prisma/schema/schema.prisma", "prisma/migrations/0_init/migration.sql"],
                     [named("prisma/schema")])):
                with self.subTest(files=files, git=git):
                    self.assertEqual([p for p in problems(files, git) if "untracked" not in p], found)
            self.assertEqual(problems(["packages/db/package.json", db], git, "packages/db"), [])
        self.assertEqual(problems([".gitignore", "a/generated/client/schema.prisma"]), [])
        for schema, at in (("packages/db/prisma/schema.prisma", "packages/db"), ("prisma/schema/schema.prisma", "prisma/schema")):
            root = self._plain((schema, 'url = "postgresql://admin:made-up@db.example.com/x"\n'), ("prisma/migrations/0_init/migration.sql", "a\n"))
            self.assertIn(named(at), prisma_inspect.inspect(root)[1][0])
            self.assertIn("hardcoded database URL", prisma_inspect.inspect(root / at)[1][0])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git_repo.init(root)
            write(root / "a/schema.prisma", "")
            write(root / "b/schema.prisma", "")
            self._git(root, "add", ".")
            (root / "a/schema.prisma").unlink()
            self.assertEqual(len(prisma_inspect.inspect(root)[1]), 1)
            for silent, lock in locked.both(root / "b"):
                with self.subTest(silent=silent), lock:
                    prisma_inspect.inspect(root)
        self.assertEqual(problems([f"p{n:02}/schema.prisma" for n in range(11)])[-1], "and 1 more Prisma project was not checked")
        many = problems([f"p{n:02}/schema.prisma" for n in range(12)])
        self.assertEqual((len(many), many[-1]), (11, "and 2 more Prisma projects were not checked"))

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
