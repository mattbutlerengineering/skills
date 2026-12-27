"""skills/prisma-migrations/assets/migration-script.sh reads the verdict from
`prisma migrate status` output: an output that is neither up to date nor
pending is an error (exit 2), never a clean dry run (#1884)."""
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parent.parent / "skills"
          / "prisma-migrations" / "assets" / "migration-script.sh")


REFERENCES = SCRIPT.parent.parent / "references"


def run_script(status_output, *args, url="postgres://x"):
    with tempfile.TemporaryDirectory() as tmp:
        npx = Path(tmp) / "npx"
        npx.write_text("#!/bin/sh\ncat <<'EOF'\n" + status_output
                       + "\nEOF\nexit 1\n", encoding="utf-8")
        npx.chmod(npx.stat().st_mode | stat.S_IEXEC)
        dump = Path(tmp) / "pg_dump"
        dump.write_text('#!/bin/sh\necho "dump of $1"\n', encoding="utf-8")
        dump.chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}",
               "DATABASE_URL": url}
        done = subprocess.run(["bash", str(SCRIPT), *args], env=env, cwd=tmp,
                              capture_output=True, text=True)
        done.backups = [p.read_text(encoding="utf-8").strip()
                        for p in Path(tmp).glob("backup_*")]
        return done


class TestMigrationScriptStatus(unittest.TestCase):
    def test_an_unreachable_database_is_exit_two_on_a_dry_run(self):
        done = run_script("Error: P1001: Can't reach database server",
                          "--dry-run")
        self.assertEqual(done.returncode, 2, done.stdout)
        self.assertIn("Error checking migration status", done.stdout)
        self.assertNotIn("Dry run complete", done.stdout)

    def test_pending_migrations_are_a_clean_dry_run(self):
        done = run_script("Following migration have not yet been applied:\n"
                          "20260101_init", "--dry-run")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("Dry run complete", done.stdout)

    def test_an_up_to_date_database_is_exit_zero(self):
        done = run_script("Database schema is up to date!", "--dry-run")
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_a_backup_url_has_none_of_prismas_own_parameters(self):
        # pg_dump: invalid URI query parameter: "schema"
        pending = "Following migration have not yet been applied:"
        for url, plain in (
                ("postgres://h/d?schema=public", "postgres://h/d"),
                ("postgres://h/d?schema=a&sslmode=require", "postgres://h/d?sslmode=require"),
                ("postgres://h/d?sslmode=require&connection_limit=1&pgbouncer=true",
                 "postgres://h/d?sslmode=require"),
                ("postgres://h/d?pool_timeout=0&connect_timeout=9&schema=a&sslmode=x",
                 "postgres://h/d?connect_timeout=9&sslmode=x"),
                ("postgres://h/d?sslmode=require&supa=base-pooler.x&uselibpqcompat=true",
                 "postgres://h/d?sslmode=require"),
                ("postgres://u:p%3F@h/schema=1", "postgres://u:p%3F@h/schema=1")):
            with self.subTest(url=url):
                done = run_script(pending, "--backup", url=url)
                self.assertEqual(done.backups, [f"dump of {plain}"], done.stdout)

    def test_a_backup_is_restored_into_a_new_database(self):
        done = run_script("Following migration have not yet been applied:", "--backup")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertNotIn('psql "$DATABASE_URL" <', done.stdout)
        self.assertIn("new, empty database", done.stdout)
        self.assertIn("ON_ERROR_STOP=1", done.stdout)


class TestGuides(unittest.TestCase):
    def test_the_compose_database_keeps_its_data(self):
        text = (REFERENCES / "ci-cd-patterns.md").read_text(encoding="utf-8")
        self.assertIn(":/var/lib/postgresql/data", text)

    def test_a_plain_build_never_migrates(self):
        # `npm run build` runs on laptops and in CI, on whatever DATABASE_URL.
        text = (REFERENCES / "ci-cd-patterns.md").read_text(encoding="utf-8")
        self.assertNotRegex(text, r'"(?:vercel-)?build": "[^"]*migrate')

    def test_the_shadow_database_role_may_create_databases(self):
        text = (REFERENCES / "troubleshooting.md").read_text(encoding="utf-8")
        # CREATE on a database allows schemas in it, not new databases.
        self.assertNotIn("GRANT CREATE ON DATABASE", text)
        self.assertIn("CREATEDB", text)
        self.assertIn("shadowDatabaseUrl", text)


if __name__ == "__main__":
    unittest.main()
