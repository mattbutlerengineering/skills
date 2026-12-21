"""Unit tests for tools/prisma_inspect.py."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli_contract  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
