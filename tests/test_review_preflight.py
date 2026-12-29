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


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def init_repo(root):
    git_repo.init(root, "-b", "main")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")


class TestReviewPreflight(cli_contract.ReportContract,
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

    def _hazards(self, files, base=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            for path, text in {"README.md": "base\n", **(base or {})}.items():
                write(root / path, text)
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            for path, text in files.items():
                write(root / path, text)
            problems = rp.run("HEAD", root=root)[1]
        return [p.split(": ", 2)[2] for p in problems if "migration hazard" in p]

    def test_a_migration_is_read_by_statement(self):
        index, null = "CREATE INDEX without CONCURRENTLY", "ADD COLUMN NOT NULL without DEFAULT"
        rename, every = "RENAME breaks code that uses the old name", "DELETE FROM without WHERE"
        for sql, hazards in (
                ('CREATE UNIQUE INDEX "User_email_key" ON "User"("email");', [index]),
                ('CREATE UNIQUE INDEX "a"\nON "User"("email");', [index]),
                ('CREATE UNIQUE INDEX CONCURRENTLY "a" ON "User"("email");', []),
                ('CREATE INDEX\n  CONCURRENTLY IF NOT EXISTS a ON t (b);', []),
                ('CREATE INDEX a ON t (b); -- not CONCURRENTLY, the table is small', [index]),
                # A new table has no rows to lock or to fill.
                ('CREATE TABLE "User" (\n  "id" INT\n);\n\n-- CreateIndex\nCREATE UNIQUE INDEX "k" ON "User"("id");', []),
                ('create table if not exists public.t (a int);\ncreate index i on only "public"."t" (a);\nalter table t add column b int not null;', []),
                ('CREATE TABLE a (b int);\nCREATE INDEX i ON c (b);', [index]),
                ('CREATE TABLE x.t (b int);\nCREATE INDEX i ON y.t (b);\nCREATE INDEX j ON x.t (b);\nCREATE INDEX k ON t (b);', [index]),
                ('CREATE INDEX i ON a (b)\nCREATE INDEX j ON a (c)', [index] * 2),
                ('DELETE FROM a\nGO\nSELECT 1 WHERE 1\ngo\n', ["DELETE FROM without WHERE"]),
                ('ALTER TABLE t ALTER COLUMN type SET DEFAULT 1;', []),
                # A name or a text that says DEFAULT fills no row.
                ('ALTER TABLE t ADD COLUMN "default" BOOLEAN NOT NULL;', [null]),
                ('ALTER TABLE t ADD COLUMN IF NOT EXISTS serial TEXT NOT NULL;', [null]),
                ("ALTER TABLE t ADD COLUMN `sn` INT NOT NULL COMMENT 'Serial number';", [null]),
                ("ALTER TABLE t ADD COLUMN a TEXT NOT NULL\nCHECK (a IN ('default', 'pro'));", [null]),
                ("ALTER TABLE t ADD COLUMN `a` INT NOT NULL,\n    MODIFY `b` INT NOT NULL DEFAULT 1;", [null, "a column type change can rewrite the table"]),
                ("ALTER TABLE t ADD COLUMN a INT NOT NULL, CHANGE COLUMN b c INT DEFAULT 1;", [null, rename]),
                ("DO $$ BEGIN\nIF EXISTS (SELECT 1 FROM a WHERE b) THEN\nDELETE FROM c;\nEND IF; END $$;", [every]),
                ('WITH a AS (SELECT 1 FROM b WHERE c)\nDELETE FROM d USING a;', [every]),
                ('DELETE FROM a\nDELETE FROM b WHERE c;', [every]),
                ('DELETE FROM a\n--> statement-breakpoint\nUPDATE b SET c = 1 WHERE d;', [every]),
                ('/*!50000 DROP TABLE a */;', ["destructive DROP TABLE"]),
                ('ALTER TABLE a RENAME  CONSTRAINT b TO c;\nALTER TABLE a RENAME\nINDEX b TO c;\nALTER TABLE a RENAME KEY b TO c;', []),
                # The new table takes the old one's name only later.
                ('ALTER TABLE a RENAME TO a_old;\nCREATE TABLE a (b int);\nCREATE INDEX i ON a (b);', [rename]),
                ('CREATE INDEX i ON a (b);\nDROP TABLE a;\nCREATE TABLE a (b int);', [index, "destructive DROP TABLE"]),
                ('CREATE TABLE "new_T" (a int);\nALTER TABLE "new_T" RENAME TO "T";\nCREATE UNIQUE INDEX i ON "T"("a");', []),
                ("INSERT INTO a VALUES ('; WHERE');\nCREATE TABLE [dbo].[T] (a int);\nCREATE INDEX i ON dbo.t (a);", []),
                ('CREATE TABLE "new_T" (a int);\nDROP TABLE "T";\nALTER TABLE "new_T" RENAME TO "T";', ["destructive DROP TABLE"]),
                ('ALTER TABLE t ADD COLUMN a TEXT\n  NOT NULL;', [null]),
                ('ALTER TABLE t ADD COLUMN a TEXT\n  NOT NULL\n  DEFAULT 1;', []),
                ('ALTER TABLE t ADD COLUMN a INT NOT NULL, ADD COLUMN b INT NOT NULL DEFAULT 1;', [null]),
                ('ALTER TABLE t ADD COLUMN a INT, ALTER COLUMN b SET NOT NULL;', ["SET NOT NULL fails on rows that hold NULL"]),
                ('ALTER TABLE t ADD COLUMN "id" SERIAL NOT NULL;\nALTER TABLE t ADD COLUMN n INT NOT NULL GENERATED ALWAYS AS IDENTITY;', []),
                ('DELETE FROM a\nWHERE b = 1;', []),
                ('DELETE FROM a;\nDELETE FROM b WHERE c;', ["DELETE FROM without WHERE"]),
                ('-- no DROP TABLE here\n/* nor a\nDROP COLUMN */\nSELECT 1;', []),
                ("INSERT INTO a VALUES ('-- it''s; /*');\nDROP TABLE b;", ["destructive DROP TABLE"]),
                ("DO $$ BEGIN EXECUTE 'DROP TABLE a'; END $$;", ["destructive DROP TABLE"]),
                ('ALTER TABLE a DROP COLUMN b,\nDROP COLUMN c;', ["destructive DROP COLUMN"] * 2),
                ('ALTER TABLE "a" RENAME COLUMN "b" TO "c";', ["RENAME breaks code that uses the old name"]),
                ('ALTER TABLE a\nRENAME TO b;', ["RENAME breaks code that uses the old name"]),
                ('ALTER INDEX a RENAME TO b;\nALTER TABLE a RENAME CONSTRAINT b TO c;', []),
                ('ALTER TABLE "a" ALTER COLUMN "b" SET DATA TYPE BIGINT;', ["a column type change can rewrite the table"]),
                ('ALTER TABLE a ALTER b TYPE int USING b::int, ALTER c SET DEFAULT 1;', ["a column type change can rewrite the table"])):
            with self.subTest(sql=sql):
                self.assertEqual(self._hazards({"prisma/migrations/1_a/migration.sql": sql + "\n"}), hazards)

    def test_a_column_is_changed_without_the_word_column(self):
        null, drop = "ADD COLUMN NOT NULL without DEFAULT", "destructive DROP COLUMN"
        rename, kind = "RENAME breaks code that uses the old name", "a column type change can rewrite the table"
        for sql, hazards in (
                ("ALTER TABLE t ADD a INT NOT NULL;", [null]),
                ("ALTER TABLE `t`\n  ADD `a` INT NOT NULL,\n  ADD b INT NOT NULL DEFAULT 1,\n  ADD  c INT NOT NULL;", [null] * 2),
                ("ALTER TABLE [dbo].[t] ADD [a] BIT NOT NULL\nGO", [null]),
                ("ALTER TABLE t ADD (a INT NOT NULL);\nALTER TABLE t ADD(a INT NOT NULL);", [null] * 2),
                ("ALTER TABLE t ADD IF NOT EXISTS a INT NOT NULL;", [null]),
                ("ALTER TABLE t ADD a INT;\nALTER TABLE t ADD b INT NOT NULL DEFAULT 1;", []),
                # The database itself fills these.
                ("ALTER TABLE t ADD id INT NOT NULL AUTO_INCREMENT PRIMARY KEY;\nALTER TABLE t ADD id INT IDENTITY(1,1) NOT NULL;", []),
                ("ALTER TABLE t ADD COLUMN a INT AS (b + 1) STORED NOT NULL;\nALTER TABLE t ADD v ROWVERSION NOT NULL;", []),
                # What is added or dropped is no column.
                ("ALTER TABLE t ADD  CONSTRAINT c CHECK (a IS NOT NULL);\nALTER TABLE t ADD CHECK (a IS NOT NULL), ADD\nUNIQUE KEY k (a);", []),
                ("ALTER TABLE t DROP CONSTRAINT c, DROP  PRIMARY KEY, DROP INDEX i, DROP FOREIGN KEY f, DROP KEY k;", []),
                ("ALTER TABLE t ALTER COLUMN a DROP NOT NULL, ALTER b DROP DEFAULT, ALTER c ADD GENERATED ALWAYS AS IDENTITY;", []),
                ("ALTER TABLE t ALTER COLUMN a DROP NOT NULL, ADD PARTITION (PARTITION p VALUES LESS THAN (1));", []),
                ("ALTER TABLE t ADD (CONSTRAINT c CHECK (a IS NOT NULL));\nALTER TABLE t ALTER COLUMN a COMMENT 'x';", []),
                ("ALTER TABLE t DROP a;", [drop]),
                ('ALTER TABLE t DROP IF EXISTS "a", DROP  b, DROP COLUMN c;', [drop] * 3),
                ("ALTER TABLE t COMMENT 'one, drop it, add a not null, change b c';", []),
                ("ALTER TABLE t MODIFY a BIGINT;", [kind]),
                ("ALTER TABLE t MODIFY COLUMN a BIGINT, MODIFY b INT;", [kind]),
                ("ALTER TABLE t CHANGE a `A` BIGINT;", [kind]),
                ("ALTER TABLE t CHANGE COLUMN a b BIGINT;", [rename]),
                ("ALTER TABLE t ALTER COLUMN a NVARCHAR(50) NOT NULL;", [kind]),
                ("ALTER TABLE t ALTER COLUMN a RESTART WITH 1, ALTER COLUMN b SET STATISTICS 1, ALTER COLUMN c RESET (n_distinct);", []),
                ("RENAME TABLE a TO b;", [rename]),
                ("EXEC sp_rename 't.a', 'b', 'COLUMN';", [rename]),
                ("EXEC sp_rename N't.i', N'j', N'INDEX';", []),
                # The name of another table fills nothing.
                ("ALTER TABLE t ADD COLUMN a UUID NOT NULL REFERENCES identity.users(id);\nALTER TABLE t ADD a UUID NOT NULL REFERENCES identity (id);", [null] * 2),
                # SQL that is run from a text.
                ("DO $$ BEGIN EXECUTE 'ALTER TABLE t ADD COLUMN a INT NOT NULL, ALTER COLUMN b SET DEFAULT 1'; END $$;", [null]),
                ("SET @s = 'ALTER TABLE t ADD a INT NOT NULL, ADD b INT NOT NULL';", [null] * 2),
                # SQL Server needs no `;` before the next statement.
                ("ALTER TABLE t ADD a INT NULL\nALTER TABLE t ADD CONSTRAINT c CHECK (b IS NOT NULL)", []),
                ("ALTER TABLE t ADD a INT NULL\nCREATE TABLE u (id INT NOT NULL)", []),
                ("ALTER TABLE t ADD a INT NULL\n  END\nIF OBJECT_ID('x') IS NOT NULL PRINT 1", []),
                ("ALTER TABLE t ADD a INT NOT NULL\nALTER TABLE u ADD CONSTRAINT d DEFAULT 0 FOR b", [null]),
                ("ALTER TABLE t ADD COLUMN\n  IF NOT EXISTS a INT NOT NULL;\nALTER TABLE t ADD end INT NOT NULL;", [null] * 2),
                ("CREATE TABLE dbo.Tmp_t (a INT)\nGO\nEXECUTE sp_rename N'dbo.Tmp_t', N't', 'OBJECT'\nGO\nALTER TABLE t ADD b INT NOT NULL", []),
                ("CREATE TABLE t (a INT);\nEXEC sp_rename 't.a', 'b', 'COLUMN';\nEXEC sp_rename 'u.a', 'b', 'COLUMN';", [rename]),
                ("EXEC sp_rename 't.s', 'u', 'STATISTICS';\nALTER TABLE t ALTER COLUMN a NOT NULL, ALTER COLUMN b DEFAULT 1;", []),
                ("ALTER TABLE t ALTER COLUMN a RENAME TO b;", [rename]),
                ("ALTER TABLE t ADD FULLTEXT (a), ADD SPATIAL (b), ADD EXCLUDE (c WITH =), ADD PERIOD FOR SYSTEM_TIME (d, e), MODIFY PARTITION p;", []),
                ("ALTER TYPE t ADD ATTRIBUTE a INT, DROP a, MODIFY b INT, CHANGE c d INT;", []),
                # A new table has no rows and no users.
                ("CREATE TABLE t (a INT);\nALTER TABLE t ADD b INT NOT NULL, DROP a, MODIFY c INT, CHANGE d e INT, ALTER COLUMN f INT;\nRENAME TABLE t TO u;\nALTER TABLE u ADD g INT NOT NULL;", [])):
            with self.subTest(sql=sql):
                self.assertEqual(self._hazards({"migrations/1.sql": sql + "\n"}), hazards)
        self.assertEqual(self._hazards({"migrations/1.py": 'op.execute("ALTER TABLE t ADD a INT NOT NULL")\nop.add_column(x, add, drop)\n'}), [null])

    def test_a_column_that_may_hold_null_is_made_required(self):
        fails, null = "SET NOT NULL fails on rows that hold NULL", "ADD COLUMN NOT NULL without DEFAULT"
        for sql, hazards in (
                ('ALTER TABLE "User" ALTER COLUMN "email" SET NOT NULL;', [fails]),
                ("ALTER TABLE t ALTER a SET\nNOT NULL, ALTER COLUMN b SET NOT NULL;", [fails] * 2),
                ("UPDATE u SET a = 1 WHERE a IS NULL;\nALTER TABLE t ALTER COLUMN a SET NOT NULL;", [fails]),
                ("ALTER TABLE t ALTER COLUMN a SET NOT NULL;\nUPDATE t SET a = 1 WHERE a IS NULL;", [fails]),
                ("ALTER TABLE t ADD COLUMN a INT, ADD b INT;\nALTER TABLE t ALTER COLUMN a SET NOT NULL;", [fails]),
                ("ALTER TABLE t ADD COLUMN a INT DEFAULT 1;\nALTER TABLE t ALTER COLUMN b SET NOT NULL;\nALTER TABLE u ALTER COLUMN a SET NOT NULL;", [fails] * 2),
                # Its rows were filled or taken out first.
                ("UPDATE public.t SET a = 1 WHERE a IS NULL;\nALTER TABLE ONLY t ALTER COLUMN a SET NOT NULL;", []),
                ('DELETE FROM ONLY "t" WHERE a IS NULL;\nALTER TABLE t ALTER COLUMN a SET NOT NULL;', []),
                ('ALTER TABLE t ADD COLUMN IF NOT EXISTS "a" INT DEFAULT 1, ADD b INT GENERATED ALWAYS AS (1) STORED;\nALTER TABLE t ALTER a SET NOT NULL, ALTER b SET NOT NULL;', []),
                ("CREATE TABLE t (a INT);\nALTER TABLE t ALTER COLUMN a SET NOT NULL;", []),
                ("TRUNCATE t;\nALTER TABLE t ALTER COLUMN a SET NOT NULL;", ["destructive TRUNCATE"]),
                ("DO $$ BEGIN EXECUTE 'UPDATE t SET a = 1; ALTER TABLE t ALTER COLUMN a SET NOT NULL'; END $$;", []),
                ("DO $$ BEGIN EXECUTE 'ALTER TABLE t ALTER COLUMN a SET NOT NULL; UPDATE t SET a = 1'; END $$;", [fails]),
                ("ALTER TABLE t ADD (a INT DEFAULT 1);\nALTER TABLE t ALTER COLUMN a SET NOT NULL;", []),
                # Rows that were changed are still there.
                ("UPDATE t SET b = 1;\nALTER TABLE t ADD a INT NOT NULL;", [null]),
                ("ALTER TABLE t ALTER COLUMN a DROP NOT NULL, ALTER b SET DEFAULT 1;", [])):
            with self.subTest(sql=sql):
                self.assertEqual(self._hazards({"migrations/1.sql": sql + "\n"}), hazards)
        self.assertEqual(self._hazards({"migrations/1.py": 'op.execute("UPDATE t SET a = 1; ALTER TABLE t ALTER a SET NOT NULL")\nop.execute("ALTER TABLE u ALTER a SET NOT NULL")\n'}), [fails])

    def test_each_table_or_column_that_is_renamed_is_read(self):
        rename = "RENAME breaks code that uses the old name"
        new, null = "CREATE TABLE a (x INT);\n", "ADD COLUMN NOT NULL without DEFAULT"
        for sql, hazards in (
                (new + "RENAME TABLE a TO b, c TO d;", [rename]),
                (new + "RENAME TABLE c TO d, a TO b;\nALTER TABLE b ADD x INT NOT NULL;\nALTER TABLE d ADD x INT NOT NULL;", [rename, null]),
                (new + "CREATE TABLE c (x INT);\nRENAME TABLE `a` TO `b`,\n  c TO x.d;\nALTER TABLE d ADD x INT NOT NULL;", []),
                ("EXEC sp_rename 't.a', 'b', 'COLUMN'\nEXEC sp_rename 't.i', 'j', 'INDEX'", [rename]),
                ("EXEC sp_rename 't.i', 'j', 'INDEX'\nEXEC sp_rename 't.a', 'b', 'COLUMN'", [rename]),
                (new + "EXEC sp_rename 'a', 'b'\nEXEC sp_rename 'c', 'd'", [rename]),
                (new + "EXEC sp_rename @objname = N'dbo.a.x', @newname = N'y', @objtype = N'COLUMN'\nEXEC sp_rename @objname = 'a', @newname = 'b'", []),
                ("EXEC sp_rename @old, @new;", [rename]),
                (new + "CREATE TABLE b (x INT);\nRENAME TABLE a TO c, b TO a, c TO b;", []),
                (new + "EXEC sp_rename 'a.x', 'y', 'COLUMN';\nALTER TABLE y ADD x INT NOT NULL;", [null]),
                # A column named like a new table is one of its own table.
                (new + "EXEC sp_rename 'orders.a', 'b', 'COLUMN';\nALTER TABLE b ADD x INT NOT NULL;", [rename, null]),
                ("SELECT 'a', b TO c;", [])):
            with self.subTest(sql=sql):
                self.assertEqual(self._hazards({"migrations/1.sql": sql + "\n"}), hazards)

    def test_a_migration_that_is_not_sql_is_read_by_line(self):
        self.assertEqual(self._hazards({"migrations/1.py": 'op.execute("CREATE UNIQUE INDEX a ON t (b)")\nop.execute("DELETE FROM a")\n'}),
                         ["CREATE INDEX without CONCURRENTLY", "DELETE FROM without WHERE"])

    def test_a_migration_written_with_a_framework_is_read(self):
        column, table = "destructive DROP COLUMN", "destructive DROP TABLE"
        rename, kind = "RENAME breaks code that uses the old name", "a column type change can rewrite the table"
        null, fails = "ADD COLUMN NOT NULL without DEFAULT", "SET NOT NULL fails on rows that hold NULL"
        alembic = "def upgrade() -> None:\n    %s\n\n\ndef downgrade() -> None:\n    op.drop_column('t', 'z')\n\n    op.drop_table('u')\n"
        rails = "class A < ActiveRecord::Migration[7.1]\n  def change\n    %s\n  end\nend\n"
        for path, code, hazards in (
                ("alembic/versions/1.py", alembic % "op.drop_column('t', 'a')\n    op.drop_table('v')", [column, table]),
                ("alembic/versions/1.py", alembic % "with op.batch_alter_table('t') as batch_op:\n        batch_op.drop_column('a')\n        batch_op.drop_column('b')", [column] * 2),
                ("alembic/versions/1.py", alembic % "op.add_column('t', sa.Column('a', sa.String(length=9), nullable=False))", [null]),
                ("alembic/versions/1.py", alembic % "op.add_column('t', sa.Column('a', sa.String(), nullable=False, default='x'))", [null]),
                ("alembic/versions/1.py", alembic % "op.add_column('t', sa.Column('a', sa.DateTime(), server_default=sa.text('now()'), nullable=False))", []),
                ("alembic/versions/1.py", alembic % "op.add_column('t', sa.Column('a', sa.String(), nullable=True))\n    op.create_table('v', sa.Column('b', sa.Integer(), nullable=False))", []),
                ("alembic/versions/1.py", alembic % "op.alter_column('t', 'a',\n               existing_type=sa.VARCHAR(),\n               nullable=False)", [fails]),
                ("alembic/versions/1.py", alembic % "op.execute('UPDATE t SET a = 1')\n    op.alter_column('t', 'a', nullable=False)", []),
                ("alembic/versions/1.py", alembic % "op.alter_column('t', 'a', existing_type=sa.INTEGER(), type_=sa.BigInteger())\n    op.alter_column('t', 'a', new_column_name='b')", [rename, kind]),
                ("alembic/versions/1.py", alembic % "op.drop_constraint('c', 't', type_='foreignkey')\n    op.drop_index('i')\n    # op.drop_table('v')\n    drop_columns = 1", []),
                ("app/migrations/2.py", "operations = [\n    migrations.RemoveField(model_name='t', name='a'),\n    migrations.DeleteModel(name='U'),\n    migrations.RenameField('t', 'b', 'c'),\n    migrations.RemoveIndex('t', 'i'),\n]\n",
                 [column, table, rename]),
                ("db/migrate/1.rb", rails % "remove_column :t, :a, :string\n    drop_table :u\n    rename_column(:t, :b, :c)\n    change_column :t, :d, :bigint", [column, table, rename, kind]),
                ("db/migrate/1.rb", rails % "add_reference :t, :user, null: false, foreign_key: true\n    add_column :t, :b, :string, null: false, default: ''", [null]),
                ("db/migrate/1.rb", rails % "add_column :t, :a, :string,\n               null: false\n    change_column_default :t, :a, from: 1, to: 2", [null]),
                ("db/migrate/1.rb", rails % "create_table :t do |t|\n      t.string :a, null: false\n    end\n    add_reference :t, :user, null: false", []),
                ("db/migrate/1.rb", rails % "change_column_null :t, :a, false\n    change_column_null :t, :b, false, 0\n    change_column_null :t, :c, true", [fails]),
                ("db/migrate/1.rb", rails % "safety_assured { change_column_null :t, :a, false }\n    #drop_table :t", [fails]),
                ("db/migrate/1.rb", rails % "add_column :t, :a, :string, null: false, # new\n               default: ''", []),
                ("migrations/1.py", "def drop_column(table, name):\n    pass\n", []),
                ("migrations/1.py", "def drop_old(): op.drop_column('t', 'a')\n", [column]),
                ("db/migrate/1.rb", rails % "reversible do |dir|\n      dir.up { remove_column :t, :a }\n      dir.down { add_column :t, :a, :string }\n    end\n    remove_column :t, :b", [column] * 2),
                ("db/migrate/1.rb", rails % "reversible do |dir|\n      dir.down do\n        drop_table :u\n      end\n    end\n    change_table :t do |t|\n      t.remove :a\n    end", [column]),
                ("database/migrations/1.php", "public function up(): void\n{\n    Schema::table('t', function (Blueprint $table) {\n        $table->dropColumn('a');\n        $table->bigInteger('b')->change();\n    });\n"
                 "    Schema::rename('u', 'v');\n}\n\npublic function down(): void\n{\n    Schema::dropIfExists('t');\n}\n", [column, rename, kind]),
                ("migrations/1.js", "exports.up = (knex) => knex.schema.dropTable('u');\nexports.down = function (knex) {\n  return knex.schema.dropTable('t');\n};\n", [table]),
                ("migrations/1.js", "module.exports = {\n  async up(q, S) {\n    await q.addColumn('t', 'a', { type: S.STRING, allowNull: false });\n  },\n  async down(q) {\n    await q.removeColumn('t', 'a');\n  },\n};\n", [null]),
                ("src/migrations/1.ts", "  public async up(r: QueryRunner): Promise<void> {\n    await r.renameColumn('t', 'a', 'b');\n  }\n\n  public async down(\n    r: QueryRunner,\n  ): Promise<void> {\n    await r.dropTable('t');\n  }\n", [rename]),
                ("Data/Migrations/1.cs", "    protected override void Up(MigrationBuilder b)\n    {\n        b.DropColumn(name: \"A\", table: \"T\");\n    }\n\n    protected override void Down(MigrationBuilder b)\n    {\n        b.DropTable(name: \"T\");\n    }\n", [column])):
            with self.subTest(code=code):
                self.assertEqual(sorted(self._hazards({path: code})), sorted(hazards))

    def test_the_part_that_takes_a_migration_back_gives_no_lead(self):
        for path, up, down in (
                ("migrations/1.php", "    public function safeUp()\n    {\n        $this->dropColumn('t', 'a');\n    }\n", "    public function safeDown()\n    {\n        $this->dropTable('{{%t}}');\n    }\n"),
                ("db/migrations/1.rb", "  up do\n    drop_column :t, :a\n  end\n", "  down do\n    drop_table(:t)\n  end\n"),
                ("db/migrate/1.rb", "  def self.up\n    remove_column :t, :a\n  end\n", "  def self.down\n    execute <<-SQL\nSELECT 1;\nSQL\n    drop_table :t\n  end\n"),
                ("alembic/versions/1.py", "def upgrade_engine1() -> None:\n    op.drop_column('t', 'a')\n", "def downgrade_engine1() -> None:\n    op.drop_table('t')\n"),
                ("alembic/versions/1.py", "def upgrade():\n\top.drop_column('t', 'a')\n", "def downgrade():\n\top.execute(\"\"\"\nSELECT 1;\n\"\"\")\n\n\top.drop_table('t')\n"),
                ("migrations/1.py", "def migrate(migrator, database):\n    migrator.drop_column('t', 'a')\n", "def rollback(migrator, database):\n    migrator.drop_table('t')\n"),
                ("migrations/1.ts", "export const up = ({ context: q }) =>\n  q.removeColumn('t', 'a');\n", "export const down = ({ context: q }) =>\n  q.dropTable('t');\n"),
                ("migrations/1.ts", "export const up = async ({\n  context: q,\n}) => {\n  await q.removeColumn('t', 'a');\n};\n", "export const down = async ({\n  context: q,\n}: Args): Promise<void> => {\n  await q.dropTable('t');\n};\n"),
                ("migrations/1.js", "var up = function (k) {\n  return k.dropColumn('a');\n};\n", "var down = function (k) {\n  k.raw(`\nSELECT 1\n`);\n  return k.dropTable('t');\n};\n"),
                ("Migrations/1.cs", "    protected override void Up(MigrationBuilder b)\n    {\n        b.DropColumn(name: \"A\", table: \"T\");\n    }\n",
                 "    protected override void Down(MigrationBuilder b)\n    {\n        b.Sql(@\"\nSELECT 1\n\");\n        b.DropTable(\n            name: \"T\");\n    }\n"),
                ("migrations/1.php", "function up() {\n    Schema::dropColumns('t', 'a');\n}\n", "function down() {\n    DB::statement(<<<'SQL'\nSELECT 1\nSQL);\n    DB::statement('\nSELECT 1\n');\n    Schema::drop('t');\n}\n"),
                ("migrations/1.ts", "export async function up(q) {\n  await q.dropColumn('t', 'a');\n}\n", "export async function down(q) {\n  await q.query(`\nSELECT ${x.map((y) => `a`)}\n`);\n  await q.dropTable('t');\n}\n"),
                ("migrations/1.py", "def schema_upgrades():\n    op.drop_column('t', 'a')\n", "def schema_downgrades():\n    op.drop_table('t')\n"),
                ("migrations/1.py", "def drop_old():\n    op.drop_column('t', 'a')\n", "def downgrade():\n    op.drop_table('t')\n"),
                ("migrations/1.rs", "    async fn up(&self, m: &M) -> R {\n        m.drop_column (a).await\n    }\n", "    async fn down(&self, m: &M) -> R {\n        m.drop_table(a).await\n    }\n"),
                ("migrations/1.js", "  static async up(q) {\n    q.removeColumn('t', 'a');\n  }\n", "  static async down(q) { q.dropTable('t'); }\n")):
            for code in (up + "\n" + down, down + "\n" + up):
                with self.subTest(code=code):
                    self.assertEqual(self._hazards({path: code}), ["destructive DROP COLUMN"])

    def test_two_edited_places_of_a_migration_are_no_one_statement(self):
        base = "SELECT 1\n;\n" + "SELECT 2;\n" * 5
        self.assertEqual(self._hazards({"migrations/1.sql": "DELETE FROM a\n;\n" + "SELECT 2;\n" * 4 + "UPDATE a SET b = 1 WHERE c;\n"}, {"migrations/1.sql": base}),
                         ["DELETE FROM without WHERE"])

    def test_a_document_about_migrations_is_no_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "a.txt", "a\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")
            write(root / "docs/migrations/plan.md", "Never `DROP TABLE users`.\n")
            write(root / "db/migrations/README.MD", "CREATE INDEX i ON t (c);\n")
            write(root / "db/migrations/1.sql", "DROP TABLE users;\n")
            write(root / "db/migrations/2.mdx", "DROP TABLE users;\n")
            model, problems, _ = rp.run("main", root=root)
        self.assertEqual(problems, [f"review-preflight: migration hazard in db/migrations/{name}: destructive DROP TABLE" for name in ("1.sql", "2.mdx")])
        self.assertEqual(len(model["domains"]["Migrations"]), 4)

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
            code, out = cli_contract.capture(
                rp.main,
                ["main", "HEAD", "--root", str(root), "--run-dir", str(run_dir), "--committed-only", "--json"],
            )
            self.assertEqual(code, 0, out)

    ADR = ("# A\n\n- Status: accepted\n\n## Context\n\nWhy.\n\n## Decision\n\nUse a queue for all jobs.\n\n"
           "### Detail\n\nOne worker.\n\n## Consequences\n\nMore.\n")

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

    KEY = "AKIA" + "ABCDEFGHIJKLMNOP"

    def test_a_secret_is_found_in_any_text_file(self):
        key = self.KEY.encode()
        utf16 = f"caf\u00e9\r\n{self.KEY}\r\n"
        for why, data, found in (
                ("latin-1", b"# caf\xe9\n" + key + b"\n", True), ("utf-16 le", b"\xff\xfe" + utf16.encode("utf-16-le"), True),
                ("utf-16 be", b"\xfe\xff" + utf16.encode("utf-16-be"), True),
                ("utf-16 cyrillic", ("\u0436\u201c \n" + utf16).encode("utf-16"), True),
                ("utf-16 be cjk", b"\xfe\xff" + ("\u4e2d\u6587\n" + utf16).encode("utf-16-be"), True), ("marked -diff", key + b"\n", True),
                ("binary", b"\x89PNG\0\xff\xfe" + key + b"\n", False)):
            root = self.verified()
            git(root, "checkout", "-q", "--", ".")
            write(root / ".gitattributes", "*.lock -diff\n")
            git(root, "add", ".")
            git(root, "commit", "-qm", "attributes")
            git(root, "checkout", "-qb", "feat")
            name = "a b\u00e9.lock" if why == "marked -diff" else "conf.env"
            want = [f"review-preflight: potential secret added in {name}: AWS access key ID (remove and rotate)"] * found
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

    def test_an_untracked_file_whose_name_is_not_utf8_is_scanned(self):
        root = self.verified()
        with open(os.path.join(os.fsencode(root), b"caf\xe9.env"), "w") as out:
            out.write(self.KEY)
        self.assertEqual(rp.run("main", root=root)[1], [
            "review-preflight: potential secret added in caf\ufffd.env: AWS access key ID (remove and rotate)"])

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

    def preflight(self, where, *argv):
        with contextlib.chdir(where), contextlib.redirect_stderr(io.StringIO()):
            return cli_contract.capture(rp.main, ["main", *argv])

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
        code, out = self.preflight(deeper, "HEAD", "--run-dir", "docs/features/demo")
        self.assertEqual((code, "not checked" in out), (0, False), out)

    def test_the_users_log_settings_do_not_matter(self):
        root = self.verified()
        git(root, "checkout", "-q", "--", ".")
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
        write(root / "docs/features/demo/idea.md", "x\n")
        for flags in ((), ("--committed-only",)):
            git(root, "add", ".")
            git(root, "commit", "-qm", "gone", "--allow-empty")
            code, out = self.preflight(root, "HEAD", "--run-dir", "docs/features/demo", *flags)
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

    def _repo(self):
        """A repo with one file of UI and one standard, committed."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        init_repo(root)
        write(root / "app/web/a.tsx", '<a aria-label="x">\n<b/>\n')
        write(root / "docs/standards.json", '[{"id": "S1", "status": "enforced", "statement": "x"}]')
        git(root, "add", ".")
        git(root, "commit", "-m", "base")
        return root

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

    def test_a_migration_is_read_in_linear_time(self):
        for text in ("/*" * 100_000, "'" * 100_001, "--" * 100_000, "ADD COLUMN a NOT NULL, " * 20_000, "CREATE INDEX a " * 20_000, "ALTER TABLE a " * 20_000,
                     "ALTER a " * 40_000, "DROP" + " " * 200_000, "CREATE TABLE a" + "." * 200_000, "CREATE TABLE [ " * 20_000, "ADD COLUMN [ NOT NULL " * 20_000,
                     "CREATE TABLE \" " * 20_000, "DELETE FROM a " * 20_000,
                     "ALTER TABLE a" + ", ADD a INT NOT NULL" * 20_000, "ALTER TABLE a" + ", DROP a" * 40_000, "ALTER TABLE a CHANGE " * 20_000, "ALTER TABLE a" + "," * 200_000,
                     "ALTER TABLE a ADD" + " " * 200_000, "ALTER TABLE a ALTER COLUMN " * 20_000, "RENAME TABLE a TO " * 20_000, "sp_rename '" * 40_000, "sp_rename a" * 20_000,
                     "sp_rename 'a', 'b', " * 20_000, "RENAME TABLE a TO b" + ", a TO b" * 20_000, "ALTER TABLE a" + " ALTER a SET NOT NULL" * 20_000, "UPDATE a " * 20_000):
            with self.subTest(text[:20]), linear_time.quick(2):
                rp._migration_hazards([text], sql=True)
        for text in ("add_column(" * 5_000, "add_column a,\n" * 10_000, "add_column " * 10_000, "add_column(')" * 20_000, "alter_column((" * 5_000, "add_column :a," + "\n" * 50_000, "def down\n" * 20_000,
                     "change_column_null a" * 20_000, "create_table " * 20_000, " " * 200_000 + "down", "create_table a\n" * 20_000 + "add_reference :b, null: false\n" * 5_000, "async " * 40_000):
            with self.subTest(text[:20]), linear_time.quick(2):
                rp._migration_hazards([text], sql=False)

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
        self.assertEqual(self._gaps(files), sorted(f"review-preflight: broken-verification gap in {path}: {line.strip()}"
                                                   for path, lines in files.items() for line in lines))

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
                     " AWS access key ID (remove and rotate)"])

    def test_scans_name_quoted_and_spaced_paths(self):
        key = "AKIA" + "ABCDEFGHIJKLMNOP"
        for rel in ("caf\u00e9.py", "my file.py", 'q"uo\\te.py', "tab\there.py"):
            with self.subTest(rel=rel):
                self.assertEqual(
                    self._committed_problems({rel: f"k = '{key}'\n"}),
                    [f"review-preflight: potential secret added in {rel}:"
                     " AWS access key ID (remove and rotate)"])

    def test_added_line_that_looks_like_a_header_stays_content(self):
        key = "AKIA" + "ABCDEFGHIJKLMNOP"
        self.assertEqual(
            self._committed_problems({"s.py": f"++ b/other.py\nk = '{key}'\n"}),
            ["review-preflight: potential secret added in s.py:"
             " AWS access key ID (remove and rotate)"])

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

    def test_security_and_silent_failure_leads_skip_tests_and_docs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            write(root / "README.md", "base\n")
            git(root, "add", ".")
            git(root, "commit", "-m", "base")

            write(
                root / "src/worker.py",
                "import pickle, subprocess, yaml\n"
                "subprocess.run(cmd, shell=True)\n"
                "pickle.loads(raw)\n"
                "yaml.load(text)\n"
                "eval(expr)\n"
                "try:\n"
                "    do_work()\n"
                "except Exception: pass\n",
            )
            write(
                root / "src/view.tsx",
                "const x = <div dangerouslySetInnerHTML={{__html: s}} />;\n"
                "try { f(); } catch (err) {}\n",
            )
            write(
                root / "src/bare.py",
                "try:\n"
                "    g()\n"
                "except:\n"
                "    pass\n",
            )
            # Test and markdown files must NOT emit leads
            write(root / "tests/test_worker.py", "eval('1')\nexcept Exception: pass\n")
            write(root / "docs/notes.md", "subprocess.run(cmd, shell=True)\ncatch (e) {}\n")

            code, out = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root), "--json"])
            self.assertEqual(code, 0, out)
            data = json.loads(out)
            sec_kinds = {(i["file"], i["kind"]) for i in data["security_hazards"]}
            self.assertIn(("src/worker.py", "subprocess shell=True"), sec_kinds)
            self.assertIn(("src/worker.py", "pickle.loads deserialization"), sec_kinds)
            self.assertIn(("src/worker.py", "unsafe yaml.load without SafeLoader"), sec_kinds)
            self.assertIn(("src/worker.py", "dynamic eval/exec call"), sec_kinds)
            self.assertIn(("src/view.tsx", "dangerouslySetInnerHTML"), sec_kinds)
            self.assertFalse(any(f.startswith(("tests/", "docs/")) for f, _ in sec_kinds))

            sil_kinds = {(i["file"], i["kind"]) for i in data["silent_failures"]}
            self.assertIn(("src/worker.py", "except: pass"), sil_kinds)
            self.assertIn(("src/view.tsx", "empty catch block"), sil_kinds)
            self.assertIn(("src/bare.py", "bare except: pass"), sil_kinds)
            self.assertFalse(any(f.startswith(("tests/", "docs/")) for f, _ in sil_kinds))

            code_h, out_h = cli_contract.capture(rp.main, ["main", "HEAD", "--root", str(root)])
            self.assertEqual(code_h, 0, out_h)
            self.assertIn("review-preflight: security leads (5):", out_h)
            self.assertIn("review-preflight: silent-failure leads (3):", out_h)

    def _silent(self, files, before=()):
        """The (kind, snippet) of each silent-failure lead in FILES, a list of
        (name, text), when they are added to a repo that has those BEFORE."""
        root = self._repo()
        for number, (name, text) in enumerate(before):
            write(root / str(number) / name, text)
        git(root, "add", "-A")
        git(root, "commit", "--allow-empty", "-m", "before")
        for number, (name, text) in enumerate(files):
            write(root / str(number) / name, text)
        leads = rp.run("HEAD", root=root)[0]["silent_failures"]
        git(root, "add", "-A")
        self.assertCountEqual(rp.run("HEAD", root=root)[0]["silent_failures"], leads)
        return [[(lead["kind"], lead["snippet"]) for lead in leads if lead["file"] == f"{number}/{name}"]
                for number, (name, _) in enumerate(files)]

    def test_an_error_dropped_over_more_than_one_line_is_a_lead(self):
        block, passed, promise, rescue = "empty catch block", "except: pass", "empty promise catch", "rescue of any error into nothing"
        cases = (
                ("a.py", "try:\n    f()\nexcept Exception:\n    pass\n", (passed, "except Exception:")),
                ("a.py", "try:\r\n    f()\r\nexcept Exception:\r\n    pass\r\n", (passed, "except Exception:")),
                ("a.py", "except:\n  \n    pass\n", ("bare except: pass", "except:")),
                ("A.java", "} catch (E e) {\n" + "        \n" * 50 + "}\n", (block, "} catch (E e) {")),
                ("a.py", "except BaseException as err:  # noqa\n\n    pass  # fine\n", (passed, "except BaseException as err:  # noqa")),
                ("a.py", "except Exception as err: pass\n", (passed, "except Exception as err: pass")),
                ("a.py", "except Exception:\n    ...\n", (passed, "except Exception:")),
                ("a.py", "with contextlib.suppress(Exception):\n    f()\n", (passed, "with contextlib.suppress(Exception):")),
                ("a.py", "except FileNotFoundError:\n    pass\n", None),
                ("a.py", "except Exception:\n    # The cache is optional.\n    pass\n", None),
                ("a.py", "except Exception:\n    passed = False\n", None),
                ("a.py", "except Exception:\n    log.exception('x')\n", None),
                ("A.java", "} catch (IOException e) {\n}\n", (block, "} catch (IOException e) {")),
                ("a.cs", "    catch (Exception)\n    {\n    }\n", (block, "catch (Exception)")),
                ("a.cs", "    catch\n    {\n    }\n", (block, "catch")),
                ("a.php", "} catch (\\Exception $e) {\n\n}\n", (block, "} catch (\\Exception $e) {")),
                ("a.ts", "} catch {\n  // Not there yet.\n}\n", None),
                ("a.ts", "} catch (err) {\n  report(err);\n}\n", None),
                ("a.ts", "send().catch(() => {});\n", (promise, "send().catch(() => {});")),
                ("a.js", "send().catch(function (err) {\n});\n", (promise, "send().catch(function (err) {")),
                ("a.ts", "send().catch((_err: unknown) => {})\n", (promise, "send().catch((_err: unknown) => {})")),
                ("a.ts", "send().catch(() => ({}));\n", None),
                ("a.rb", "name = user.name rescue nil\n", (rescue, "name = user.name rescue nil")),
                ("a.rb", "rescue => e\nend\n", (rescue, "rescue => e")),
                ("a.rb", "rescue StandardError\n  nil\nend\n", (rescue, "rescue StandardError")),
                ("a.rb", "rescue NotFound\nend\n", None),
                ("a.rb", "rescue => e\n  log(e)\nend\n", None),
                ("a.txt", "except Exception:\n    pass\n", None),
                ("bin/deploy", "except Exception: pass\n", (passed, "except Exception: pass")),
                ("a.pyw", "with suppress(BaseException):\n", (passed, "with suppress(BaseException):")),
                ("a.py", "    # never use suppress(Exception) here\n", None),
                ("Gemfile", "rescue Exception\nend\n", (rescue, "rescue Exception")),
                ("a.rb", "  # never write x rescue nil\n", None),
                ("a.kt", "flow().catch { }.collect()\n", (block, "flow().catch { }.collect()")),
                ("a.swift", "p\n  .catch {\n  }\n", (block, ".catch {")),
                ("a.ts", "// nothing to catch\n{\n}\n", None),
                ("a.ts", " * p.catch(() => {})\n// p.catch(() => {})\np.catch(async $e => {})\n", (promise, "p.catch(async $e => {})")),
                ("a.ts", "p.catch((): void => {});\n", (promise, "p.catch((): void => {});")),
                ("a.js", "p.catch(function () {}.bind(this));\n", (promise, "p.catch(function () {}.bind(this));")),
                ("a.cc", "#define TRY(x) try { x; } catch (...) {}\n", (block, "#define TRY(x) try { x; } catch (...) {}")),
                ("a.cc", "#  define TRY(x) try { x; } catch (...) {}\n", (block, "#  define TRY(x) try { x; } catch (...) {}")),
                ("a.php", "#[Pure] function f() { try { g(); } catch (E $e) {} }\n",
                 (block, "#[Pure] function f() { try { g(); } catch (E $e) {} }")),
                ("a.js", "/* istanbul ignore next */ try { f() } catch (e) {}\n", (block, "/* istanbul ignore next */ try { f() } catch (e) {}")),
                ("a.js", "/** @license MIT */ !function(){try{a()}catch(e){}}()\n", (block, "/** @license MIT */ !function(){try{a()}catch(e){}}()")),
                ("a.js", " * the end */ try { f() } catch (e) {}\n", (block, "* the end */ try { f() } catch (e) {}")),
                ("a.js", " */ try { f() } catch (e) {}\n", (block, "*/ try { f() } catch (e) {}")),
                ("a.js", "// try { f() } catch (e) {}\n * try { f() } catch (e) {}\n", None),
                ("a.js", "p.catch (function () {});\n", (promise, "p.catch (function () {});")),
                ("a.js", "p.catch(function $noop() {});\n", (promise, "p.catch(function $noop() {});")),
                ("a.ts", "p.catch((e: Error): Promise<void> => {});\n", (promise, "p.catch((e: Error): Promise<void> => {});")),
                ("a.ts", "p.catch((): Promise<{}> => load());\np.catch((e): {} => report(e));\n", None),
                ("a.ts", "p.catch\n(e)\n{\n}\n", None))
        for (name, text, expected), found in zip(cases, self._silent([case[:2] for case in cases]), strict=True):
            with self.subTest(name=name, text=text):
                self.assertEqual(found, [expected] if expected else [])

    def test_a_silent_failure_needs_lines_that_are_next_to_each_other(self):
        rest = "".join(f"    x{n}()\n" for n in range(5))
        cases = (  # name, before, after, leads
            ("A.java", "} catch (A e) {\n" + rest + "  }\n", "} catch (B e) {\n" + rest + "}\n", []),
            ("a.py", "except A:\n" + rest + "x\n", "except Exception:\n" + rest + "pass\n", []),
            ("a.py", "except A:\n" + rest + "x\n", "except:\n" + rest + "pass\n", [("bare except:", "except:")]),
            # Only the rest of the block is new.
            ("a.py", "except Exception:\n    log()\n", "except Exception:\n    pass\n", []))
        found = self._silent([(name, after) for name, _, after, _ in cases], [(name, before) for name, before, _, _ in cases])
        self.assertEqual(found, [leads for *_, leads in cases])

    def test_a_security_lead_is_found_in_other_languages(self):
        tls, load, html, shell, sql, run = (
            "TLS verification disabled", "unsafe deserialization", "HTML written from code", "shell command from a string",
            "SQL built from strings", "dynamic eval/exec call")
        cases = (
            ("a.js", "const agent = new https.Agent({ rejectUnauthorized: false });", tls),
            ("a.ts", "process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0';", tls),
            ("a.js", "process.env['NODE_TLS_REJECT_UNAUTHORIZED'] = 0;", tls),
            ("a.sh", "export NODE_TLS_REJECT_UNAUTHORIZED=0", tls),
            ("a.go", "TLSClientConfig: &tls.Config{InsecureSkipVerify: true},", tls),
            ("a.go", "conf.InsecureSkipVerify = true", tls),
            ("a.rb", "http.verify_mode = OpenSSL::SSL::VERIFY_NONE", tls),
            ("a.php", "curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, false);", tls),
            ("a.py", "context.verify_mode = ssl.CERT_NONE", tls),
            ("a.py", "pool = PoolManager(cert_reqs='CERT_NONE')", tls),
            ("a.py", "context = ssl._create_unverified_context()", tls),
            ("a.rs", "let c = Client::builder().danger_accept_invalid_certs(true);", tls),
            ("a.py", "if context.verify_mode == ssl.CERT_NONE:", None),
            ("a.js", "rejectUnauthorized: true,", None),
            ("a.js", "strict: secure ? !!options.rejectUnauthorized : false,", None),
            ("a.py", "data = pickle.load(handle)", load),
            ("a.py", "data = yaml.load(text, Loader=yaml.Loader)", load),
            ("a.py", "data = yaml.load(text, Loader=yaml.SafeLoader)", None),
            ("a.js", "const data = yaml.load(text);", None),
            ("a.py", "data = yaml.load(text)", "unsafe yaml.load without SafeLoader"),
            ("a.rb", "data = Marshal.load(body)", load),
            ("a.php", "$data = unserialize($_COOKIE['x']);", load),
            ("a.php", "$data = unserialize($x, ['allowed_classes' => false]);", None),
            ("a.js", "node.innerHTML = name;", html),
            ("a.js", "node.innerHTML += `<b>${name}</b>`;", html),
            ("a.js", "node.innerHTML = '';", None),
            ("a.js", "node.innerHTML = '<b>fixed</b>';", None),
            ("a.js", "if (node.innerHTML == name) {}", None),
            ("a.js", "node.insertAdjacentHTML('beforeend', html);", html),
            ("a.vue", '<p v-html="text"></p>', html),
            ("a.svelte", "<p>{@html text}</p>", html),
            ("a.ts", "this.sanitizer.bypassSecurityTrustHtml(text)", html),
            ("a.py", "return mark_safe(text)", html),
            ("a.rb", "text.html_safe", html),
            ("a.py", "os.system(command)", shell),
            ("a.js", "spawn(name, args, { shell: true });", shell),
            ("a.js", "execSync(`git log ${ref}`);", shell),
            ("a.js", "execSync('git status');", None),
            ("a.php", "echo shell_exec($command);", shell),
            ("a.py", 'cur.execute(f"SELECT * FROM t WHERE id = {key}")', sql),
            ("a.py", 'cur.execute("SELECT * FROM t WHERE id = %s" % key)', sql),
            ("a.py", 'cur.execute("SELECT * FROM t WHERE id = {}".format(key))', sql),
            ("a.py", 'cur.execute("SELECT * FROM t WHERE id = %s", (key,))', None),
            ("a.py", 'cur.execute(f"SELECT 1")', None),
            ("a.ts", "db.query(`select * from t where id = ${id}`);", sql),
            ("a.ts", "db.query('select * from t where id = ' + id);", sql),
            ("a.ts", "db.query('select * from t where id = $1', [id]);", None),
            ("a.ts", "sql`select * from t where id = ${id}`;", None),
            ("a.ts", "prisma.$queryRawUnsafe(text);", sql),
            ("a.java", 'st.executeQuery("SELECT * FROM t WHERE id = " + id);', sql),
            ("a.ts", "client.query(`users/${id}`);", None),
            ("a.mjs", "eval(text);", run),
            ("a.js", "const f = new Function('a', text);", run),
            ("a.php", "eval($text);", run),
            ("a.js", """const el = document.querySelector(`select[name="${name}"]`);""", None),
            ("a.js", """document.querySelector('select[name="' + name + '"]')""", None),
            ("a.js", 'form.querySelectorAll("select " + cls)', None),
            ("a.tsx", "screen.queryByText(`Delete from ${name}`)", None),
            ("a.js", "cp.exec('create-react-app ' + name)", shell),
            ("a.js", "cp.exec(`create ${x}`)", shell),
            ("a.js", "child_process.exec('ls ' + folder, done);", shell),
            ("a.js", "require('child_process').exec(command);", shell),
            ("a.js", "require('node:child_process').exec(command);", shell),
            ("a.ts", "const { stdout } = await execAsync(`git log ${ref}`);", shell),
            ("a.ts", "await execPromise(command);", shell),
            ("a.js", "child_process.exec('git status', done);", None),
            ("a.js", "await execAsync('git status');", None),
            ("a.js", "const execAsync = promisify(exec);", None),
            ("a.js", "child_process.execFile('git', ['log', ref]);", None),
            ("a.js", "pattern.exec(text);", None),
            ("a.js", 'cp.exec("echo $HOME", done);', None),
            ("a.js", 'await execAsync("echo $HOME");', None),
            ("a.py", 'await asyncio.create_subprocess_shell("echo $HOME")', None),
            ("a.py", 'subprocess.run(["bash", "-c", r"ls \\d"])', None),
            ("a.py", 'subprocess.run(["bash", "-c", b"ls"])', None),
            ("a.py", 'subprocess.run(["bash", "-c", """ls"""])', None),
            ("a.py", 'subprocess.run(["bash", "-c", """', None),
            ("a.py", 'subprocess.run(["bash", "-c", f"""', shell),
            ("a.go", 'exec.Command("bash", "-c", `', None),
            ("Dockerfile", 'CMD ["/bin/sh", "-c", "a && \\', None),
            ("a.py", 'subprocess.run(["bash", "-c", "" + x])', shell),
            ("a.ts", 'await db.execAsync(`', None),
            ("a.ts", 'database.execAsync(schema);', None),
            ("a.ts", 'client.multi().get(k).execAsync();', None),
            ("a.ts", 'await execAsync();', None),
            ("a.ts", 'async execAsync(command: string) {', None),
            ("a.ts", 'public execAsync(command: string) {', None),
            ("a.js", 'async execAsync(command) {', None),
            ("a.ts", 'execAsync(command?: string): Promise<string>;', None),
            ("a.ts", 'await this.execAsync(command);', shell),
            ("a.py", "await asyncio.create_subprocess_shell(command)", shell),
            ("a.py", "async def create_subprocess_shell(command):", None),
            ("a.js", "async function execAsync(command) {", None),
            ("a.py", """check_output(["/bin/sh", "-c",""", None),
            ("a.py", "await asyncio.create_subprocess_shell('git status')", None),
            ("a.js", "spawn('sh', ['-c', command]);", shell),
            ("a.py", 'subprocess.run(["/bin/bash", "-c", f"ls {folder}"])', shell),
            ("a.py", 'subprocess.run(["bash", "-lc", "ls " + folder])', shell),
            ("a.go", 'exec.Command("sh", "-c", command)', shell),
            ("a.java", 'new ProcessBuilder("cmd.exe", "/c", command)', shell),
            ("a.go", 'exec.Command("sh", "-c", "echo $HOME")', None),
            ("a.js", "spawn('sh', ['-c', 'echo $HOME']);", None),
            ("a.js", "spawn('sh', ['build.sh', name]);", None),
            ("a.ts", "db.execute(sql.raw(text));", sql),
            ("a.ts", "Prisma.raw(`${column} DESC`)", sql),
            ("a.ts", "await sql.unsafe(text);", sql),
            ("a.js", "order: sequelize.literal(req.query.order)", sql),
            ("a.ts", "sql.raw('now()')", None),
            ("a.ts", "String.raw(text)", None),
            ("a.js", "[sequelize.literal(`(", None),
            ("a.ts", "await sql.unsafe(`", None),
            ("a.ts", "sql.raw(`CREATE TABLE", None),
            ("a.ts", 'Prisma.raw("a $b")', None),
            ("a.ts", "sql.raw(`a ${x}", sql),
            ("a.js", "function execSync(command) {", None),
            ("a.py", "def passthru(command):", None),
            # The statement is run on another line.
            ("a.py", 'query = f"SELECT * FROM t WHERE id = {key}"', sql),
            ("a.py", 'query = "SELECT * FROM t WHERE id = %s" % key', sql),
            ("a.py", 'return "DELETE FROM t WHERE id = {}".format(key)', sql),
            ("a.js", "const text = `UPDATE t SET a = 1 WHERE id = ${id}`;", sql),
            ("a.js", "let text = 'INSERT INTO t VALUES (' + id;", sql),
            ("a.go", 'q := fmt.Sprintf("SELECT * FROM t WHERE id = %s", id)', sql),
            ("a.java", 'String q = "SELECT * FROM t WHERE id = " + id;', sql),
            ("a.php", '$q = "SELECT * FROM t WHERE id = $id";', sql),
            ("a.java", 'String q = "SELECT * FROM t " +', None),
            ("a.java", 'String q = "SELECT * FROM t" + " WHERE id = ?";', None),
            ("a.py", 'q = "SELECT * FROM t" + f" WHERE id = {key}"', sql),
            ("a.py", 'query = "SELECT * FROM t WHERE id = %s"', None),
            ("a.py", 'query = f"SELECT * FROM t"', None),
            ("a.js", "const text = 'SELECT * FROM t WHERE id = $1';", None),
            ("a.js", 'const text = "SELECT * FROM t WHERE id = $id";', None),
            ("a.ts", "const rows = await sql`SELECT * FROM t WHERE id = ${id}`;", None),
            ("a.ts", "const query = Prisma.sql`DELETE FROM t WHERE id = ${id}`;", None),
            ("a.py", 'label = f"Select a file from {folder}"', None),
            ("a.js", "label = `Update ${name}`;", None),
            ("a.py", 'self.prepare_message("Create table " + name)', None),
            ("a.py", 'api.query_action(f"update {x}")', None),
            ("a.py", """cur.execute(f"SELECT '{{}}'")""", None),
            ("a.py", 'cur.execute(f"SELECT a FROM t WHERE " f"id={x}")', sql),
            ("a.py", 'cur.execute("SELECT a FROM t WHERE " f"id={x}")', sql),
            ("a.py", 'cur.execute(f"SELECT a FROM t WHERE " + x)', sql),
            ("a.py", 'cur.execute(query="SELECT a FROM t WHERE " + x)', sql),
            ("a.py", "cur.execute('''SELECT a FROM t WHERE id = %s''' % x)", sql),
            ("a.py", 'cur.executemany("INSERT INTO " + table + " VALUES (?)", rows)', sql),
            ("a.py", 'cur.execute("ALTER TABLE " + table)', sql),
            ("a.py", 'cur.execute("CREATE UNIQUE INDEX " + name)', sql),
            ("a.py", 'cur.execute("REPLACE INTO " + table)', sql),
            ("a.py", 'cur.execute("TRUNCATE TABLE " + table)', sql),
            ("a.go", 'db.Exec("DELETE FROM t WHERE id = " + id)', sql),
            ("a.go", 'db.QueryRowContext(r.Context(), "SELECT a FROM t WHERE id = "+id)', sql),
            ("a.php", '$pdo->exec("DELETE FROM t WHERE id = $id");', sql),
            ("a.php", '$pdo->prepare("SELECT a FROM $table");', sql),
            ("a.js", r"""el.innerHTML = "<a href=\"x\">y</a>";""", None),
            ("a.js", r"el.innerHTML = 'it\'s';", None),
            ("a.js", r"el.innerHTML = 'it\'s ' + name;", html),
            ("a.js", 'el.innerHTML = "US$5";', None),
            ("a.js", "el.innerHTML = '' /* cleared */;", None),
            ("a.js", "el.innerHTML = '' /* a */ + name;", html),
            ("a.js", "set([el.innerHTML = ''], 1)", None),
            ("a.js", "f(el.innerHTML = '', 1)", None),
            ("a.py", 'x = mark_safe("""<b>x</b>""")', None),
            ("a.py", "x = mark_safe('''<b>x</b>''')", None),
            ("a.py", "def mark_safe(text):", None),
            ("a.py", "os.system(r'clear')", None),
            ("a.py", 'os.system("""clear""")', None),
            ("a.rb", "Kernel::eval(text)", run),
            ("a.php", "public function &exec($sql)", None),
            ("a.js", "async function* exec(sql) {", None),
            ("a.js", "opts.rejectUnauthorized = false;", tls),
            ("a.json5", "'rejectUnauthorized': false,", tls),
            ("a.go", "\t\tInsecureSkipVerify:       true,", tls),
            ("a.php", "CURLOPT_SSL_VERIFYHOST    => 0,", tls),
            ("a.php", "curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, FALSE);", tls),
            ("a.rs", ".danger_accept_invalid_hostnames(true)", tls),
            ("a.py", "data = dill.loads(raw)", load),
            ("a.rb", "data = YAML.unsafe_load(text)", load),
            ("a.py", "data = yaml.load(text, Loader = UnsafeLoader)", load),
            ("a.php", "public function unserialize($data)", None),
            ("a.php", "$x = $this->serializer->unserialize($data);", None),
            ("a.js", "node.outerHTML = name", html),
            ("a.js", 'node.innerHTML = "<b>fixed</b>"', None),
            ("a.js", "node.innerHTML = `<b>fixed</b>`;", None),
            ("a.js", "node.innerHTML = '<b>' + name;", html),
            ("a.js", "list.forEach(el => { el.innerHTML = '' })", None),
            ("a.js", "list.forEach((el) => (el.innerHTML = ''));", None),
            ("a.js", "el.innerHTML = '' // clear", None),
            ("a.js", "document.write(text);", html),
            ("a.js", "document.writeln('<p>' + text);", html),
            ("a.js", "document.write('<p>hi</p>');", None),
            ("a.js", "node.insertAdjacentHTML('beforeend', '<br>');", None),
            ("a.py", 'return mark_safe("<b>x</b>")', None),
            ("a.py", "pipe = os.popen(f'ls {name}')", shell),
            ("a.py", 'os.system("clear")', None),
            ("a.php", "passthru($command);", shell),
            ("a.php", 'shell_exec("ls $name");', shell),
            ("a.js", "execSync('git log ' + ref)", shell),
            ("a.js", """execSync("git log " + ref, { encoding: 'utf8' })""", shell),
            ("a.js", "execSync(`git status`)", None),
            ("a.js", "const out = execSync(", None),
            ("a.py", 'cur.execute("""SELECT * FROM t WHERE id = %s""" % key)', sql),
            ("a.py", 'cur.execute(f"SELECT 1", {"a": 1})', None),
            ("a.py", "cur.execute(rf'delete from t where id = {key}')", sql),
            ("a.py", "session.execute('WITH a AS (SELECT 1) SELECT ' + name)", sql),
            ("a.ts", "db.query<User>(`update t set a = ${a}`);", sql),
            ("a.ts", "knex.raw(`insert into t values (${a})`);", sql),
            ("a.ts", "prisma.$executeRawUnsafe(text);", sql),
            ("a.ts", 'db.query("select * from t where id = $id", { $id: 1 });', None),
            ("a.go", 'rows, err := db.QueryContext(ctx, "SELECT * FROM t WHERE id = " + id)', sql),
            ("a.go", 'rows, err := db.Query(fmt.Sprintf("SELECT * FROM t WHERE id = %s", id))', sql),
            ("a.go", 'rows, err := db.Query("SELECT * FROM t WHERE id = $1", id)', None),
            ("a.java", 'con.prepareStatement("DROP TABLE " + name);', sql),
            ("a.php", '$pdo->query("SELECT * FROM t WHERE id = $id");', sql),
            ("a.php", "$pdo->query('SELECT * FROM t WHERE id = ' . $id);", sql),
            ("a.php", "$pdo->exec('SET NAMES utf8');", None),
            ("a.php", '$pdo->exec("CREATE TABLE t (id int)");', None),
            ("a.php", "$redis->eval($script, 1, 'k');", None),
            ("a.php", "Lua::eval($script);", None),
            ("a.php", "public function exec($sql)", None),
            ("a.rb", 'db.execute("SELECT * FROM t WHERE id = #{id}")', sql),
            ("a.rb", "def exec(*args)", None),
            ("a.rb", "eval(text)", run),
            ("a.js", "run = a ? b:eval(c)", run),
            *((f"a.{ext}", "eval(text)", run) for ext in ("cjs", "mts", "cts", "vue", "svelte", "tsx")),
            ("a.py", "# eval(text)", None),
            ("a.js", "// node.innerHTML = name;", None),
            ("a.py", "# os.system(command)", None),
            ("a.test.js", "node.innerHTML = name;", None),
            ("a.md", "node.innerHTML = name;", None))
        root = self._repo()
        for number, (name, line, _) in enumerate(cases):
            write(root / str(number) / name, line + "\n")
        found = rp.run("HEAD", root=root)[0]["security_hazards"]
        for number, (name, line, kind) in enumerate(cases):
            with self.subTest(name=name, line=line):
                self.assertEqual([lead["kind"] for lead in found if lead["file"] == f"{number}/{name}"], [kind] if kind else [])

    def test_a_weakened_sign_in_is_a_lead(self):
        token, csrf, page, guess, weak = (
            "token accepted without a check", "cross-site request check turned off", "template built from text",
            "secret from a guessable random", "password hashed with MD5 or SHA-1")
        cases = (
            ("a.py", 'jwt.decode(raw, key, options={"verify_signature": False})', token),
            ("a.py", "options = dict(verify_signature=False)", token),
            ("a.py", 'options["verify_exp"] = False', token),
            ("a.py", 'jwt.decode(raw, key, algorithms=["HS256", "none"])', token),
            ("a.js", "jwt.verify(raw, key, { algorithms: ['none'] })", token),
            ("a.js", "jwt.sign(data, '', { algorithm: 'none' })", token),
            ("a.js", 'const header = { alg: "none", typ: "JWT" };', token),
            ("a.js", "jwt.verify(raw, key, { ignoreExpiration: true })", token),
            ("a.rb", "JWT.decode raw, nil, false", token),
            ("a.rb", "JWT.decode(raw, nil, false)", token),
            ("a.go", "parsed, _, err := parser.ParseUnverified(raw, claims)", token),
            ("a.go", "return jwt.UnsafeAllowNoneSignatureType, nil", token),
            ("a.cs", "RequireSignedTokens = false,", token),
            ("a.cs", "ValidateLifetime = false", token),
            ("a.py", 'jwt.decode(raw, key, options={"verify_signature": True})', None),
            ("a.py", 'if header["alg"] == "none":', None),
            ("a.js", "if (header.alg === 'none') throw new Error();", None),
            ("a.js", "jwt.verify(raw, key, { algorithms: ['HS256'] })", None),
            ("a.py", 'jwt.encode(data, None, algorithm="none")', token),
            ("a.js", "animate({ algorithm: 'none' })", None),
            ("a.js", "jwt.verify(raw, key, { ignoreExpiration: false })", None),
            ("a.go", "func (p *Parser) ParseUnverified(raw string) error {", None),
            ("a.rb", "JWT.decode(raw, key, true, { algorithm: 'HS256' })", None),
            ("a.py", "@csrf_exempt", csrf),
            ("a.py", "path('hook/', csrf_exempt(hook)),", csrf),
            ("a.py", "WTF_CSRF_ENABLED = False", csrf),
            ("a.java", "http.csrf().disable()", csrf),
            ("a.java", "http.csrf(csrf -> csrf.disable())", csrf),
            ("a.java", ".csrf(AbstractHttpConfigurer::disable)", csrf),
            ("a.java", "http.csrf(c -> c.disable())", csrf),
            ("a.java", "http.csrf(CsrfConfigurer::disable)", csrf),
            ("a.py", "csrf.exempt(hook)", csrf),
            ("a.py", "@csrf.exempt", csrf),
            ("a.py", '@method_decorator(csrf_exempt, name="dispatch")', csrf),
            ("a.rb", "config.action_controller.allow_forgery_protection = false", csrf),
            ("a.cs", "[HttpPost, IgnoreAntiforgeryToken]", csrf),
            ("a.kt", "http { csrf { disable() } }", csrf),
            ("a.rb", "skip_before_action :verify_authenticity_token, only: :hook", csrf),
            ("a.rb", "skip_forgery_protection", csrf),
            ("a.cs", "[IgnoreAntiforgeryToken]", csrf),
            ("a.py", "from django.views.decorators.csrf import csrf_exempt", None),
            ("a.py", "WTF_CSRF_ENABLED = True", None),
            ("a.java", "http.csrf(Customizer.withDefaults())", None),
            ("a.rb", "before_action :verify_authenticity_token", None),
            ("a.py", "return render_template_string(text)", page),
            ("a.py", 'return render_template_string(f"<p>{name}</p>")', page),
            ("a.py", 'return render_template_string("<p>" + name)', page),
            ("a.py", 'return Template(f"Hi {name}").render()', page),
            ("a.py", 'return render_template_string("<p>{{ name }}</p>", name=name)', None),
            ("a.py", "return render_template_string(PAGE, name=name)", None),
            ("a.py", 'return render_template_string("""', None),
            ("a.py", "return render_template_string(", None),
            ("a.py", "from flask import render_template_string", None),
            ("a.py", "def render_template_string(source, **context):", None),
            ("a.py", 'return Template("Hi $name").substitute(name=name)', None),
            ("a.js", "const token = Math.random().toString(36).slice(2);", guess),
            ("a.ts", "const resetToken: string = Math.random().toString(36);", guess),
            ("a.js", "user.password = 'x' + Math.random();", guess),
            ("a.js", "{ apiKey: Math.random().toString(36) }", guess),
            ("a.py", "otp = random.randint(100000, 999999)", guess),
            ("a.py", 'session["reset_token"] = "".join(random.choices(string.ascii_letters, k=20))', guess),
            ("a.py", 'password = "".join(random.choice(chars) for _ in range(12))', guess),
            ("a.go", 'token := fmt.Sprintf("%d", rand.Intn(1000000))', guess),
            ("a.php", "$token = md5(uniqid());", guess),
            ("a.php", "$otp = rand(1000, 9999);", guess),
            ("a.js", "const key = Math.random();", None),
            ("a.js", "const tokenCount = Math.random() * 10;", None),
            ("a.py", "secret_number = random.randint(1, 100)", None),
            ("a.py", "tokens = random.sample(tokens, 5)", None),
            ("a.py", "token = random.choice(vocab)", None),
            ("a.py", "token = secrets.token_urlsafe()", None),
            ("a.py", "token = secrets.SystemRandom().randint(1, 9)", None),
            ("a.rb", "token = SecureRandom.hex", None),
            ("a.js", "const [token, setToken] = useState(() => Math.random());", guess),
            ("a.py", "if not csrf_token: time.sleep(random.random())", None),
            ("a.js", "const id = own ? token : Math.random();", None),
            ("a.py", 'headers = {"X-Token": token, "X-Trace": random.randint(1, 9)}', None),
            ("a.py", 'login(password="x"); time.sleep(random.random())', None),
            ("a.py", 'mask_token = "[MASK]" if random.random() < 0.8 else word', None),
            ("a.py", 'next_token = random.choice(["a", "b"])', None),
            ("a.js", "password += chars.charAt(Math.floor(Math.random() * chars.length));", guess),
            ("a.php", "$password .= $chars[rand(0, 61)];", guess),
            ("a.js", "const makeToken = () => Math.random();", guess),
            ("a.py", "self.session_id = random.getrandbits(64)", guess),
            ("a.py", "nonce = random.random()", guess),
            ("a.php", "$passwd = mt_rand();", guess),
            ("a.jsx", "<TokenRow token={token} key={Math.random()} />", None),
            ("a.jsx", '<Field label="Password:" key={Math.random()} />', None),
            ("a.js", "fetch(`/api?token=${token}&r=${Math.random()}`);", None),
            ("a.js", "img.src = '/captcha?token=' + token + '&_=' + Math.random();", None),
            ("a.ts", "const f = (token: string) => Math.random();", None),
            ("a.ts", "function f(token: string) { return Math.random(); }", None),
            ("a.ts", "tokens.map(token => Math.random());", None),
            ("a.js", "hotpink = Math.random();", None),
            ("a.js", "if (token === cache) delay = Math.random();", None),
            ("a.py", "digest = hashlib.md5(password.encode()).hexdigest()", weak),
            ("a.py", 'digest = hashlib.new("sha1", password)', weak),
            ("a.php", "if (md5($_POST['password']) === $row['hash']) {", weak),
            ("a.js", "crypto.createHash('md5').update(user.password).digest('hex')", weak),
            ("a.rb", "Digest::SHA1.hexdigest(password)", weak),
            ("a.py", "digest = hashlib.md5(body).hexdigest()", None),
            ("a.py", "def md5(password):", None),
            ("a.rb", "Digest::MD5.hexdigest(password)", weak),
            ("a.java", "String h = md5(user.password);", weak),
            ("a.java", "public static String md5(String password) {", None),
            ("a.java", "String md5(String salt, String password) {", None),
            ("a.cs", "static string Sha1(string password) {", None),
            ("a.ts", "md5(password: string): string {", None),
            ("a.kt", "fun md5(password: String): String {", None),
            ("a.go", "func (h Hasher) md5(password string) string {", None),
            ("a.rb", "def self.md5(password)", None),
            ("a.py", "bcrypt.hashpw(password, salt)", None),
            ("a.js", "etag = md5(body); check(password);", None),
            ("a.py", "# hashlib.md5(password)", None))
        root = self._repo()
        for number, (name, line, _) in enumerate(cases):
            write(root / str(number) / name, line + "\n")
        model, problems, code = rp.run("HEAD", root=root)
        self.assertEqual((problems, code), ([], 0))
        for number, (name, line, kind) in enumerate(cases):
            with self.subTest(name=name, line=line):
                self.assertEqual([lead["kind"] for lead in model["security_hazards"] if lead["file"] == f"{number}/{name}"], [kind] if kind else [])

    def test_a_value_of_the_request_that_picks_a_place_is_a_lead(self):
        go, fetch, path = "redirect to an address from the request", "address from the request is fetched", "file path from the request"
        cases = (
            ("a.js", "res.redirect(req.query.next);", go),
            ("a.js", "return res.redirect(302, req.query.next || '/');", go),
            ("a.js", "res.redirect(`${req.body.url}`);", go),
            ("a.js", "res.redirect(decodeURIComponent(req.query.next));", go),
            ("a.ts", "return NextResponse.redirect(new URL(searchParams.get('to')!));", go),
            ("a.ts", "return c.redirect(c.req.query('to'));", go),
            ("a.js", "ctx.redirect(ctx.query.to);", go),
            ("a.py", 'return redirect(request.args.get("next") or "/")', go),
            ("a.py", 'return HttpResponseRedirect(request.GET["next"])', go),
            ("a.py", 'return RedirectResponse(url=request.query_params["next"])', go),
            ("a.rb", "redirect_to params[:url]", go),
            ("a.rb", "redirect_to(params[:url], allow_other_host: true)", go),
            ("a.php", "header('Location: ' . $_GET['url']);", go),
            ("a.php", 'header("Location: $_GET[url]");', go),
            ("a.php", "return redirect($request->input('to'));", go),
            ("a.java", 'response.sendRedirect(request.getParameter("to"));', go),
            ("a.go", 'http.Redirect(w, r, r.URL.Query().Get("to"), http.StatusFound)', go),
            ("a.cs", 'return Redirect(Request.Query["to"]);', go),
            ("a.js", "res.redirect('/login?next=' + req.query.next);", None),
            ("a.js", "res.redirect(`/users/${req.params.id}`);", None),
            ("a.js", "res.redirect('https://' + req.headers.host + req.url);", None),
            ("a.js", "res.redirect(safe(req.query.next));", None),
            ("a.py", 'return redirect(url_for("a", page=request.args["page"]))', None),
            ("a.py", "return redirect(request.path)", None),
            ("a.rb", "redirect_to user_path(params[:id])", None),
            ("a.js", "// res.redirect(req.query.next);", None),
            ("a.py", 'return redirect(view, request.GET["id"])', None),
            ("a.py", 'with open(params["path"]) as f:', None),
            ("a.js", "const r = await fetch(req.query.url);", fetch),
            ("a.js", "axios.get(req.body.url)", fetch),
            ("a.py", 'requests.get(request.args["url"], timeout=5)', fetch),
            ("a.py", 'urllib.request.urlopen(request.form["url"])', fetch),
            ("a.php", "$page = file_get_contents($_GET['url']);", fetch),
            ("a.go", 'resp, err := http.Get(r.FormValue("url"))', fetch),
            ("a.rb", "Net::HTTP.get(URI(params[:url]))", fetch),
            ("a.py", "requests.get(URL, params=request.args)", None),
            ("a.js", "fetch(`https://api.example.com/${req.params.id}`)", None),
            ("a.js", "axios.post(URL, req.body)", None),
            ("a.js", "res.sendFile(path.join(DIR, req.params.name));", path),
            ("a.js", "fs.readFile('./files/' + req.query.name, done);", path),
            ("a.js", "const s = fs.createReadStream(`up/${req.params.id}`);", path),
            ("a.js", "res.download(req.query.file);", path),
            ("a.py", 'with open(os.path.join(DIR, request.args["f"])) as f:', path),
            ("a.py", 'return send_file(request.args["f"])', path),
            ("a.php", "include $_GET['page'];", path),
            ("a.php", "require_once('pages/' . $_GET['page'] . '.php');", path),
            ("a.php", "readfile($dir . $_GET['f']);", path),
            ("a.rb", "send_file Rails.root.join(params[:f])", path),
            ("a.rb", "File.read(params[:f])", path),
            ("a.go", 'data, err := os.ReadFile(r.URL.Query().Get("f"))', path),
            ("a.js", "res.sendFile(req.params.name, { root: DIR });", None),
            ("a.js", "fs.readFile(path.join(DIR, path.basename(req.params.name)), done);", None),
            ("a.py", 'open(os.path.join(DIR, secure_filename(request.files["f"].filename)), "wb")', None),
            ("a.py", 'open(PATH, "w").write(request.data)', None),
            ("a.py", 'Image.open(request.files["f"])', None),
            ("a.js", "fs.writeFile(FILE, req.body, done);", None),
            ("a.js", "const name = req.query.name;", None),
            ("a.ts", "return NextResponse.redirect(request.nextUrl.searchParams.get('next')!);", go),
            ("a.java", 'resp.sendRedirect(req.getParameter("url"));', go),
            ("a.go", 'c.Redirect(http.StatusFound, c.Query("url"))', go),
            ("a.go", 'http.Redirect(w, req, req.URL.Query().Get("to"), 302)', go),
            ("a.py", "return redirect(self.request.GET.get('next'))", go),
            ("a.cs", 'context.Response.Redirect(context.Request.Query["url"]);', go),
            ("a.py", 'return redirect(unquote(request.values["next"]))', go),
            ("a.php", "header('location: ' . $_COOKIE['to']);", go),
            ("a.js", "const r = await window.fetch(req.query.url);", fetch),
            ("a.js", "const r = await got(req.query.url);", fetch),
            ("a.py", 'httpx.get(request.query_params["url"])', fetch),
            ("a.go", 'data, _ := os.Open(filepath.Join(root, r.FormValue("f")))', path),
            ("a.py", 'open(os.path.join(root, request.args["f"]))', path),
            ("a.js", "fs.readFile(path.join(root, req.params.name), done);", path),
            ("a.rb", 'send_file "#{Rails.root}/files/#{params[:f]}"', path),
            ("a.js", "fs.unlinkSync(DIR + req.body.name);", path),
            ("a.py", 'return FileResponse(DIR / request.path_params["f"])', path),
            ("a.cs", 'var s = File.ReadAllText(Path.Combine(dir, Request.Query["f"]));', path),
            ("a.js", "const include = `x`; require(`./plugins/${req.params.name}`);", path),
            ("a.js", "fs.readFile(`${root}/${req.params.name}`, done);", path),
            ("a.py", """open(f"{root}/{request.args['f']}")""", path),
            ("a.js", "fs.readFile(path.join(process.cwd(), 'up', req.params.name), done);", path),
            ("a.py", 'open(os.path.join(os.getcwd(), request.args["f"]))', path),
            ("a.php", "include $request->input('page');", path),
            ("a.js", "res.download(req.query.f, 'x.pdf');", path),
            ("a.js", "res.download(path.join(DIR, req.params.f), 'x');", path),
            ("a.rb", "File.open(params[:user][:avatar].original_filename)", path),
            ("a.js", "fs.readFile(dir + name + req.params.x, done);", path),
            ("a.js", "globalThis.fetch(req.query.url);", fetch),
            # The method of something else, another word, or not the path.
            ("a.js", "res.download(FILE, req.query.name);", None),
            ("a.rb", "File.read(params[:user][:avatar].path)", None),
            ("a.rb", "send_file path, filename: params[:name]", None),
            ("a.js", "res.sendFile(req.params.n, { maxAge: 1, root });", None),
            ("a.js", "const x = open(); go(req.query.x);", None),
            ("a.js", "fs.unlink(old, () => log(req.params.id));", None),
            ("a.js", "fs.unlink(old, function() { next(req.params.id) });", None),
            ("a.py", 'open(FILE, "w").write(request.form["t"])', None),
            ("a.js", "const user = await client.users.fetch(req.params.id);", None),
            ("a.rb", "Rails.cache.fetch(params[:id]) { 1 }", None),
            ("a.js", "const open = req.query.open === '1';", None),
            ("a.js", "const include = req.query.include;", None),
            ("a.py", 'include = request.args.get("include", "")', None),
            ("a.js", 'res.status(400).json({ error: "Request must include req.body.email" });', None),
            ("a.html", '{% include "table.html" with sort=request.GET.sort %}', None),
            ("a.php", "@include('partials.filters', ['q' => $_GET['q']])", None),
            ("a.rb", "CSV.parse(File.read(params[:file].path))", None),
            ("a.rb", "File.open(params[:file].tempfile)", None),
            ("a.py", 'send_file(buf, as_attachment=True, download_name=request.args.get("name"))', None),
            ("a.py", 'FileResponse(path, filename=request.query_params["n"])', None),
            ("a.rb", "send_file @doc.path, disposition: params[:disposition]", None),
            ("a.js", "res.sendFile(req.params.name, { root });", None),
            ("a.py", 'open(safe_join(DIR, request.args["f"]))', None),
            ("a.go", 'os.Open(filepath.Join(dir, filepath.Base(r.FormValue("f"))))', None))
        root = self._repo()
        for number, (name, line, _) in enumerate(cases):
            write(root / str(number) / name, line + "\n")
        found = rp.run("HEAD", root=root)[0]["security_hazards"]
        for number, (name, line, kind) in enumerate(cases):
            with self.subTest(name=name, line=line):
                self.assertEqual([lead["kind"] for lead in found if lead["file"] == f"{number}/{name}"], [kind] if kind else [])

    def test_leads_are_found_in_linear_time(self):
        root = self._repo()
        for line in ("catch" + " " * 100_000, "catch(" * 20_000, ".catch(" * 20_000, "catch\n" * 20_000, "except Exception:" + "\n" * 100_000,
                     "rescue" + "\n" * 100_000, "rescue\n" * 20_000, "# rescue nil\n" * 20_000, ".query('" * 20_000,
                     ".query(`" + "select ${" * 20_000, '.execute(f"' * 20_000, ".innerHTML = '" * 20_000, "yaml.load(" * 20_000,
                     "unserialize(" * 20_000, "os.system('" * 20_000, "os.system('" + "\\'" * 50_000, ".query(\"select $" * 20_000, "insertAdjacentHTML(" * 20_000, ".query('select ' " * 20_000, "execSync(" + " " * 100_000, ".innerHTML =" + " " * 100_000, "shell" + " " * 100_000,
                     "algorithms=[" * 20_000, "alg: " * 20_000, "JWT.decode a, " * 20_000, "render_template_string('" * 20_000, "token=" * 20_000, "token: " + "a" * 200_000,
                     "random.choice(" * 20_000, "md5(" * 20_000, "createHash('md5').update(" * 20_000,
                     "redirect(" * 20_000, "redirect(a, " * 20_000, "fetch(" * 20_000, "open(" * 5_000, "include " * 5_000, "header('location:" * 10_000,
                     ".catch((" + "a" * 100_000, ".catch(" + " " * 100_000):
            write(root / "a.py", line)
            with self.subTest(line=line[:20]), linear_time.quick(2):
                rp.run("HEAD", root=root)

    def test_usage_error(self):
        for argv in ([], ["--unknown"], ["main", "--bogus"], ["main", "--root"],
                     ["main", "--root", ".", "--root", "."], ["main", "--run-dir"]):
            with self.subTest(argv=argv):
                code, out = cli_contract.capture(rp.main, argv)
                self.assertEqual(code, 2, out)
                self.assertIn("review-preflight: usage:", out)


if __name__ == "__main__":
    unittest.main()
