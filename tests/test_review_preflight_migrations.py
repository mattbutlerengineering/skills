"""The migration leads of tools/review_preflight.py: hazards in SQL and in the
calls of a framework."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import linear_time  # noqa: E402
import review_preflight as rp  # noqa: E402
from review_repo import git, init_repo, write  # noqa: E402


class TestMigrations(unittest.TestCase):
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
                ('CREATE UNLOGGED TABLE t (a int);\nCREATE INDEX i ON t (a);\nALTER TABLE t ADD b int NOT NULL;', []),
                ('CREATE TEMP TABLE t (a int);\nCREATE TEMPORARY TABLE IF NOT EXISTS u (a int);\nCREATE GLOBAL TEMPORARY TABLE v (a int);\n'
                 'CREATE INDEX i ON t (a);\nCREATE INDEX i ON u (a);\nCREATE INDEX i ON v (a);', []),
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
                ("TRUNCATE TABLE u, ONLY x.t RESTART IDENTITY;\nALTER TABLE t ALTER COLUMN a SET NOT NULL;\nALTER TABLE u ALTER COLUMN a SET NOT NULL;", ["destructive TRUNCATE"]),
                ("TRUNCATE u, v;\nALTER TABLE t ALTER COLUMN a SET NOT NULL;", ["destructive TRUNCATE", fails]),
                ("UPDATE u, t SET a = 1;\nALTER TABLE t ALTER COLUMN a SET NOT NULL;", [fails]),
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

    def test_an_index_that_a_framework_builds_is_read(self):
        index = "CREATE INDEX without CONCURRENTLY"
        alembic, rails = "def upgrade():\n    %s\n", "class A < ActiveRecord::Migration[7.1]\n  def change\n    %s\n  end\nend\n"
        django, sequelize = "operations = [\n    %s\n]\n", "module.exports = {\n  async up(q, S) {\n    %s\n  },\n};\n"
        for path, code, hazards in (
                ("db/migrate/1.rb", rails % "add_index :t, :a", [index]),
                ("db/migrate/1.rb", rails % "add_index(:t, [:a, :b], unique: true)\n    add_index 'u', :a,\n      name: 'i'", [index] * 2),
                ("db/migrate/1.rb", rails % "add_index :t, :a, algorithm: :concurrently", []),
                ("db/migrate/1.rb", rails % "add_index :t, :a,\n      unique: true,\n      algorithm: :concurrently", []),
                ("db/migrate/1.rb", rails % "create_table :t do |t|\n      t.index :a\n    end\n    add_index :t, :a", []),
                ("db/migrate/1.rb", rails % "remove_index :t, :a\n    # add_index :t, :a", []),
                ("alembic/versions/1.py", alembic % "op.create_index(op.f('ix_t_a'), 't', ['a'], unique=False)", [index]),
                ("alembic/versions/1.py", alembic % "op.create_index('i', 't', ['a'], postgresql_concurrently=True)", []),
                ("alembic/versions/1.py", alembic % "op.create_index('i', 't', ['a'], postgresql_concurrently=False)", [index]),
                ("alembic/versions/1.py", alembic % "op.create_table('t', sa.Column('a', sa.Integer()))\n    op.create_index(op.f('ix_t_a'), 't', ['a'])\n    op.create_index(\n        'i',\n        't', ['b'])", []),
                ("alembic/versions/1.py", alembic % "op.create_table('t', sa.Column('a', sa.Integer()))\n    op.create_index('t', 'u', ['a'])", [index]),
                ("app/migrations/2.py", django % "migrations.AddIndex(\n        model_name='t',\n        index=models.Index(fields=['a'], name='i'),\n    ),", [index]),
                ("app/migrations/2.py", django % "AddIndexConcurrently(model_name='t', index=models.Index(fields=['a'], name='i')),", []),
                ("app/migrations/1.py", django % "migrations.CreateModel(\n        name='Order',\n        fields=[],\n    ),\n    migrations.AddIndex(model_name='order', index=models.Index(fields=['a'], name='i')),", []),
                ("app/migrations/2.py", django % "migrations.SeparateDatabaseAndState(\n        state_operations=[migrations.AddIndex(model_name='t', index=models.Index(fields=['a'], name='i'))],\n"
                 "        database_operations=[migrations.RunSQL('CREATE INDEX CONCURRENTLY i ON t (a)')],\n    ),\n    migrations.AddIndex(model_name='u', index=models.Index(fields=['a'], name='j')),", [index]),
                ("app/migrations/2.py", django % "migrations.RunSQL(sql='CREATE INDEX CONCURRENTLY i ON t (a)', state_operations=[migrations.AddIndex('t', models.Index(fields=['a'], name='i'))]),", []),
                ("db/migrate/1.rb", rails % "add_index :t, [\n      :a,\n      :b\n    ], algorithm: :concurrently\n    add_index :u, %i[\n      a\n      b\n    ], unique: true, algorithm: :concurrently", []),
                ("db/migrate/1.rb", rails % "add_index :t, [\n      :a,\n      :b\n    ], unique: true\n    add_index :u, :a, algorithm: :concurrently", [index]),
                ("db/migrate/1.rb", rails % "create_table TABLE do |t|\n    end\n    add_index TABLE, :a\n    add_index OTHER, :a", [index]),
                ("alembic/versions/1.py", alembic % "op.create_table('T', sa.Column('a', sa.Integer()))\n    op.create_index('i', table_name='t', columns=['a'])\n    op.create_index(None, 't', ['a'])", []),
                ("alembic/versions/1.py", alembic % "op.create_table(TABLE, sa.Column('a', sa.Integer()))\n    op.create_index('i', TABLE, ['a'])\n    op.create_index('j', table_name='u', columns=['a'])", [index]),
                ("migrations/1.js", sequelize % "await q.createTable(TABLE_NAME, {});\n    await q.addIndex(TABLE_NAME, ['a']);\n    await q.addIndex(`u`, ['a']);", [index]),
                ("migrations/1.js", sequelize % "await q.createTable({ tableName: 't', schema: 's' }, {});\n    await q.addIndex({ tableName: 't', schema: 's' }, ['a']);", []),
                ("migrations/1.js", sequelize % "await q.createTable('t', {}, { schema: 's' });\n    await q.addIndex({ schema: 's', tableName: 't' }, ['a']);", []),
                ("migrations/1.js", "async function addIndex(q, t) {\n  await q.query('SELECT 1');\n}\n", []),
                # The table is the one before the arrow, which may be new.
                ("db/migrations/1.php", "$table = $this->table('t');\n$table->addColumn('a', 'string')->addIndex(['a'], ['unique' => true])->create();\n", []),
                ("migrations/1.js", sequelize % "await q.addIndex('t', ['a']);", [index]),
                ("migrations/1.js", sequelize % "await q.addIndex('t', ['a'], { concurrently: true });", []),
                ("migrations/1.js", sequelize % "await q.createTable('t', {});\n    await q.addIndex('t', ['a']);", [])):
            with self.subTest(code=code):
                self.assertEqual(self._hazards({path: code}), hazards)
        # The two may be in two edited places of one file.
        self.assertEqual(rp._migration_hazards(["    create_table :t do |t|\n", "    add_index :t, :a\n    add_index :u, :a\n"], sql=False), [index])

    def test_a_change_inside_the_block_of_a_table_is_read(self):
        """`change_table` of Rails and `alterTable` of Knex."""
        index, null, fails = "CREATE INDEX without CONCURRENTLY", "ADD COLUMN NOT NULL without DEFAULT", "SET NOT NULL fails on rows that hold NULL"
        column, kind, table = "destructive DROP COLUMN", "a column type change can rewrite the table", "destructive DROP TABLE"
        rails = "class A < ActiveRecord::Migration[7.1]\n  def change\n    %s\n  end\nend\n"
        knex = "exports.up = function (knex) {\n  return knex.schema%s;\n};\n\nexports.down = (knex) => knex.schema.alterTable('t', (t) => {\n  t.index('z');\n  t.dropColumn('a');\n});\n"
        for path, code, hazards in (
                ("db/migrate/1.rb", rails % "change_table :t do |t|\n      t.index :a\n      t.string :b, null: false\n      t.remove :c\n    end", [index, null, column]),
                ("db/migrate/1.rb", rails % "change_table(:t, bulk: true) do |table|\n      table.index [:a, :b],\n        unique: true\n      table.references :u, null: false,\n        foreign_key: true\n    end", [index, null]),
                ("db/migrate/1.rb", rails % "change_table(:t) { |t| t.column :a, :string, null: false }", [null]),
                ("db/migrate/1.rb", rails % "change_table :t do |t|\n      t.index :a, algorithm: :concurrently\n      t.string :b, null: false, default: ''\n      t.string :c\n      t.remove_index :d\n      t.change_null :e, true\n    end", []),
                ("db/migrate/1.rb", rails % "change_table :t do |t|\n      t.change_null :a, false\n      t.change_null :b, false, 0\n    end", [fails]),
                ("db/migrate/1.rb", rails % "execute 'UPDATE t SET a = 1'\n    change_table :t do |t|\n      t.change_null :a, false\n    end", []),
                ("db/migrate/1.rb", rails % "create_table :t do |t|\n      t.string :a, null: false\n      t.index :a\n    end\n    change_table :t do |t|\n      t.index :b\n    end", []),
                ("db/migrate/1.rb", rails % "change_table :t do |t|\n      t.string :a\n    end\n    create_table :u do |t|\n      t.string :b, null: false\n      t.index :b\n    end", []),
                ("db/migrate/1.rb", rails % "change_table :t do |t|\n      t.string :a\n      # t.index :a\n    end", []),
                ("migrations/1.js", knex % ".alterTable('t', (table) => {\n    table.string('a').notNullable();\n    table.index('a');\n    table.dropColumn('b');\n  })", [null, index, column]),
                ("migrations/1.js", knex % ".table('t', function (table) {\n    table\n      .integer('a')\n      .unsigned()\n      .notNullable();\n    table.unique(['a', 'b']);\n  })", [null, index]),
                ("migrations/1.ts", knex % "\n    .withSchema('s')\n    .alterTable('t', (t: Knex.AlterTableBuilder) => {\n      t.string('a').notNullable().defaultTo('');\n      t.string('b').nullable();\n      t.string('c');\n      t.dropIndex('d');\n    })", []),
                ("migrations/1.js", knex % ".alterTable('t', async t => { t.string('a').notNullable(); t.string('b').defaultTo('') })", [null]),
                ("migrations/1.js", knex % ".alterTable('t', t => {\n    t.string('a', 50).alter();\n    t.dropNullable('b');\n  })", [kind, fails]),
                ("migrations/1.js", knex % ".alterTable('t', t => {\n    t.string('a').notNullable().alter();\n  })", [fails, kind]),
                ("migrations/1.js", knex % "\n    .createTable('t', t => {\n      t.string('a').notNullable();\n      t.index('a');\n    })\n    .alterTable('t', t => {\n      t.index('b');\n    })\n    .dropTable('v')", [table]),
                ("migrations/1.js", knex % ".alterTable('t', t => {\n    t.string('a');\n  })\n  .createTable('u', t => {\n    t.string('b').notNullable();\n    t.index('b');\n  })", []),
                # What changes or removes a column adds none.
                ("db/migrate/1.rb", rails % "change_table :t do |t|\n      t.change :a, :string, null: false\n    end", [kind]),
                ("db/migrate/1.rb", rails % "change_table :t do |t|\n      t.remove :a, type: :string, null: false\n      t.remove_references :b, null: false\n    end", [column]),
                ("db/migrate/1.rb", rails % "change_table :t do |t|\n      t.string :a unless t.column_exists?(:a, :string, null: false)\n      t.string :changed, null: false\n    end", [null]),
                ("db/migrate/1.rb", rails % "change_table :t,\n      bulk: true do |t|\n      t.index :a\n    end", [index]),
                # The block ends where the chain goes on, wherever its last line begins.
                ("migrations/1.js", knex % ".alterTable('t', t => {\n      t.string('a');\n    })\n    .createTable('u', t => {\n      t.string('b').notNullable();\n      t.index('b');\n    })", []),
                ("migrations/1.js", knex % ".createTable('u', t => {\n      t.string('b').notNullable();\n    }).alterTable('u', t => { t.index('b'); }).alterTable('T', t => { t.index('b'); })", [index]),
                ("migrations/1.ts", knex % ".alterTable('t', (t: Knex.AlterTableBuilder): void => {\n    t.index('a');\n    t.string('b').notNull();\n  })", [index, null]),
                ("migrations/1.js", knex % ".table('t').where('a', 1)", [])):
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

    def test_a_migration_is_read_in_linear_time(self):
        for text in ("/*" * 100_000, "'" * 100_001, "--" * 100_000, "ADD COLUMN a NOT NULL, " * 20_000, "CREATE INDEX a " * 20_000, "ALTER TABLE a " * 20_000,
                     "ALTER a " * 40_000, "DROP" + " " * 200_000, "CREATE TABLE a" + "." * 200_000, "CREATE TABLE [ " * 20_000, "ADD COLUMN [ NOT NULL " * 20_000,
                     "CREATE TABLE \" " * 20_000, "DELETE FROM a " * 20_000,
                     "ALTER TABLE a" + ", ADD a INT NOT NULL" * 20_000, "ALTER TABLE a" + ", DROP a" * 40_000, "ALTER TABLE a CHANGE " * 20_000, "ALTER TABLE a" + "," * 200_000,
                     "ALTER TABLE a ADD" + " " * 200_000, "ALTER TABLE a ALTER COLUMN " * 20_000, "RENAME TABLE a TO " * 20_000, "sp_rename '" * 40_000, "sp_rename a" * 20_000,
                     "sp_rename 'a', 'b', " * 20_000, "RENAME TABLE a TO b" + ", a TO b" * 20_000, "ALTER TABLE a" + " ALTER a SET NOT NULL" * 20_000, "UPDATE a " * 20_000, "TRUNCATE a, " * 20_000, "TRUNCATE a" + ", a" * 60_000, "TRUNCATE a" + ", [TRUNCATE b,[x]" * 10_000):
            with self.subTest(text[:20]), linear_time.quick(2):
                rp._migration_hazards([text], sql=True)
        for text in ("add_column(" * 5_000, "add_column a,\n" * 10_000, "add_column " * 10_000, "add_column(')" * 20_000, "alter_column((" * 5_000, "add_column :a," + "\n" * 50_000, "def down\n" * 20_000,
                     "change_column_null a" * 20_000, "create_table " * 20_000, " " * 200_000 + "down", "create_table a\n" * 20_000 + "add_reference :b, null: false\n" * 5_000, "async " * 40_000, "op.create_index(op.f(" * 10_000, "addIndex((" * 10_000, "add_index :a, [" * 10_000, "state_operations=[" * 10_000, "state_operations=[]" * 10_000,
                     "a" + " " * 100_000, "change_table :a do |t|\n  t" + " " * 100_000, "x.table('a', function" + " " * 100_000,
                     "change_table :a do |t|\n" * 10_000, "change_table :a do |t|\n" + "  t.index :a, " * 10_000, "change_table :a do |t|\n" + "  t.string :a,\n" * 10_000, "change_table :a " + "do " * 40_000, "x.table('a', (" * 10_000,
                     "x.alterTable('a', t => {\n" + "  t.string('a')\n" * 10_000, "x.alterTable('a', t => {\n" * 10_000, "x.alterTable('a', t => { t.a(" * 5_000):
            with self.subTest(text[:20]), linear_time.quick(2):
                rp._migration_hazards([text], sql=False)


if __name__ == "__main__":
    unittest.main()
