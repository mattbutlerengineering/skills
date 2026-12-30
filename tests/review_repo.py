"""Shared by the review_preflight suites: a temp git repo and its files."""
import subprocess
import tempfile
from pathlib import Path

import git_repo


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def init_repo(root):
    git_repo.init(root, "-b", "main")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")


class Repo:
    """Mixin for a TestCase."""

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
