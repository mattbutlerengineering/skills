"""The shape the protocol gives for a new ADR, and the files shipped
instructions send an agent to.

The protocol named a template under `factory/` for a repo without its own;
ADR-0145 deleted it, so an agent writing a repo's first ADR had no shape."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import knowledge_plane  # noqa: E402
import trace  # noqa: E402

PROTOCOL = ROOT / "docs" / "pipeline-protocol.md"
SPAN = re.compile(r"`([^`\s]+)`")
# Named as retired where they stand (ADR-0145).
RETIRED = {("skills/implement-queue/references/work-orders.md", path)
           for path in ("tools/work_queue.py", "tools/budget_guard.py", "tools/factory")}


def section(text, heading):
    return text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]


class TestAdrShape(unittest.TestCase):
    def shape(self):
        # Indented, not fenced: its `## ` lines must not end the section for
        # a reader that splits on headings.
        text = section(PROTOCOL.read_text(encoding="utf-8"), "When to write an ADR")
        return "\n".join(line[4:] for line in text.splitlines() if line.startswith("    ") or not line).strip()

    def test_the_tools_read_the_status_and_date_of_the_shape(self):
        lines = self.shape().replace("YYYY-MM-DD", "2026-12-28").splitlines()
        record = knowledge_plane.adr_record(Path("0001-x.md"), lines)
        self.assertEqual((record["standing"], record["lineno"]), ("active", 3))
        self.assertEqual([m[1] for m in map(trace.ADR_DATE.match, lines) if m], ["2026-12-28"])
        self.assertTrue(record["title"].startswith("<The decision"))

    def test_the_skills_that_write_adrs_read_the_section(self):
        # Their step 1 reads only named sections, and this is not one of them.
        for name in ("architect", "implement"):
            with self.subTest(skill=name):
                text = " ".join((ROOT / f"skills/{name}/SKILL.md").read_text(encoding="utf-8").split())
                self.assertRegex(text, r'[Rr]ead the protocol\'s "When to write an ADR" section')

    def test_the_shape_has_one_owner(self):
        record = (ROOT / "skills/knowledge-base/references/record.md").read_text(encoding="utf-8")
        self.assertNotIn("- Status: accepted", record)
        self.assertIn("../../docs/pipeline-protocol.md", record)


class TestShippedPathsExist(unittest.TestCase):
    def test_every_plugin_path_a_shipped_instruction_names_exists(self):
        tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "skills/*.md"],
                                 capture_output=True, text=True, check=True).stdout.split()
        missing = []
        for doc in [*tracked, "docs/pipeline-protocol.md"]:
            for number, line in enumerate((ROOT / doc).read_text(encoding="utf-8").splitlines(), 1):
                for span in SPAN.findall(line):
                    path = span.split(":")[0].rstrip("/").removeprefix("../../")
                    if re.match(r"(?:skills|tools|factory|vendor|evals)/", path) and not re.search(r"[<>*{}$]|\.\.\.", path) \
                            and (doc, path) not in RETIRED and not (ROOT / path).exists():
                        missing.append(f"{doc}:{number}: {span}")
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
