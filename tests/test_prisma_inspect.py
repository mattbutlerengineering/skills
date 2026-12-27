"""Unit tests for tools/prisma_inspect.py."""
import json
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
            (root / "prisma/migrations/20261201120000_init").mkdir(parents=True)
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

    def test_unresolvable_diff_base_is_a_problem_not_a_clean_pass(self):
        root = self._repo()
        problems = prisma_inspect.inspect(root, diff_base="no-such-ref")[1]
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith(
            "prisma-inspect: cannot compare migrations with no-such-ref: "), problems)
        self.assertEqual(prisma_inspect.inspect(root)[1], [])


if __name__ == "__main__":
    unittest.main()
