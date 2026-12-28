"""No page a reader follows names a tool or workflow ADR-0145 deleted, or
a gate detector that went with it, as if it still ran."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADR = ROOT / "docs/adr/0145-retire-work-order-factory-subsystem.md"
# It says at its top that the tools it names are the consumer repo's own.
CONSUMER_PAGE = ROOT / "skills/implement-queue/references/work-orders.md"
DETECTOR = re.compile(r"\b[Dd]etectors? [A-Z]\b")


def retired_names():
    """A pattern for each file the ADR's Decision deletes, braces and `*`
    expanded, that is gone."""
    decision = ADR.read_text(encoding="utf-8").split("## Decision")[1].split("4. **Keep")[0]
    names = set()
    for prefix, group, suffix in re.findall(r"`([\w./*-]*)(?:\{([\w,-]+)\})?([\w./*-]*)`", decision):
        for middle in group.split(","):
            path = prefix + middle + suffix
            if re.search(r"\.(?:py|yml|html)$", path) and not any(ROOT.glob(path)):
                names.add(re.escape(Path(path).name).replace(r"\*", r"\w*"))
    return names


def stale(text):
    """[(line number, name)] for each retired check TEXT names, unless the
    line says it is a consumer repo's."""
    named = re.compile("|".join([DETECTOR.pattern, *(
        rf"(?<![\w.-]){name}\b" for name in sorted(retired_names()))]))
    return [(number, match[0]) for number, line in enumerate(text.splitlines(), 1)
            for match in named.finditer(line) if "consumer repo" not in line]


class TestRetiredChecks(unittest.TestCase):
    def test_no_shipped_or_on_demand_page_names_one(self):
        pages = [*ROOT.glob("skills/**/*.md"), *ROOT.glob("output-styles/*.md"),
                 *(ROOT / name for name in ("README.md", "docs/on-demand-tools.md", "docs/harnesses.md",
                                            "docs/pipeline-protocol.md"))]
        found = [f"{page.relative_to(ROOT).as_posix()}:{number}: {name}"
                 for page in pages if page != CONSUMER_PAGE
                 for number, name in stale(page.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])

    def test_the_names_come_from_the_adr(self):
        self.assertLessEqual({r"gates\.py", r"work_queue\.py", r"sweeps\.yml", r"dashboard\.html", r"conductor\w*\.py"},
                             retired_names())
        self.assertNotIn(r"lint\.py", retired_names())

    def test_what_counts_as_naming_one(self):
        self.assertEqual(stale("a\nGate detector C reads it.\n`tools/gates.py` too\nconductor_run.py"),
                         [(2, "detector C"), (3, "gates.py"), (4, "conductor_run.py")])
        self.assertEqual(stale("the consumer repo's `budget_guard.py`\nhuman-gates.py.bak\na drift detector a day"), [])


if __name__ == "__main__":
    unittest.main()
