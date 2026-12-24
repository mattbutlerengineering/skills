"""Contract tests for the `improve` utility skill (#2544)."""
import json
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import eval_schema  # noqa: E402
import lint  # noqa: E402
import protocol  # noqa: E402
import svg_check  # noqa: E402
import trigger_eval  # noqa: E402

SLUG = "improve"
SKILL_DIR = ROOT / "skills" / SLUG
MANIFESTS = (
    ".claude-plugin/plugin.json",
    ".antigravity-plugin/plugin.json",
    ".codex-plugin/plugin.json",
)


class TestImproveTaxonomyAndManifests(unittest.TestCase):
    def test_registered_as_sorted_utility_skill_without_template(self):
        self.assertIn(SLUG, protocol.UTILITY_SKILLS)
        self.assertEqual(protocol.UTILITY_SKILLS, sorted(protocol.UTILITY_SKILLS))
        self.assertIn(SLUG, protocol.ALL_SKILLS)
        self.assertNotIn(SLUG, protocol.STAGES)
        self.assertNotIn(SLUG, protocol.MAINTENANCE_STAGES)
        self.assertFalse((SKILL_DIR / "TEMPLATE.md").exists())

    def test_readme_ledger_and_skill_map_register_skill(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertTrue(lint.names_slug(readme, SLUG))

        ledger = (ROOT / "LEDGER.md").read_text(encoding="utf-8")
        self.assertIn("| improve | draft | — | — |", ledger)

        svg_bytes = (ROOT / "docs/assets/skill-map.svg").read_bytes()
        tree = ET.fromstring(svg_bytes)
        visible = " ".join(
            "".join(el.itertext())
            for el in tree.iter()
            if el.tag.rpartition("}")[2] == "text"
        )
        self.assertTrue(lint.names_slug(visible, SLUG))

        report = svg_check.check(svg_bytes)
        self.assertIsNone(report.refusal)
        self.assertEqual(report.problems, [])

    def test_all_three_manifests_include_skill_and_stay_in_lockstep(self):
        loaded = [json.loads((ROOT / rel).read_text(encoding="utf-8")) for rel in MANIFESTS]
        for rel, data in zip(MANIFESTS, loaded):
            with self.subTest(manifest=rel):
                self.assertTrue(lint.names_slug(data["description"], SLUG))
        first = loaded[0]
        for rel, data in zip(MANIFESTS[1:], loaded[1:]):
            with self.subTest(manifest=rel):
                self.assertEqual(data["name"], first["name"])
                self.assertEqual(data["version"], first["version"])
                self.assertEqual(data["description"], first["description"])
                self.assertEqual(data["author"]["name"], first["author"]["name"])


class TestImproveFilesAndBudgets(unittest.TestCase):
    def test_skill_and_references_exist(self):
        self.assertTrue((SKILL_DIR / "SKILL.md").is_file())
        self.assertTrue((SKILL_DIR / "references/plan-format.md").is_file())
        self.assertTrue((SKILL_DIR / "references/execute-mode.md").is_file())

    def test_frontmatter_and_budgets(self):
        self.assertEqual(protocol.skill_frontmatter_problems(ROOT, SLUG), [])
        path = protocol.skill_path(ROOT, SLUG)
        fields = protocol.read_frontmatter(path)
        desc = fields["description"]
        self.assertLessEqual(len(desc), lint.DESCRIPTION_BUDGET)
        self.assertLessEqual(len(desc.encode("utf-8")), protocol.SKILL_DESCRIPTION_LIMIT)
        self.assertLess(len(path.read_bytes()), lint.SKILL_BODY_BUDGET)

    def test_portability_and_asset_lint_clean_for_skill(self):
        for name, checker in (
            ("portability", lint.check_harness_portability),
            ("assets", lint.check_skill_assets),
            ("unused", lint.check_unused_skill_assets),
        ):
            with self.subTest(checker=name):
                probs = [p for p in checker(ROOT) if f"skills/{SLUG}/" in p]
                self.assertEqual(probs, [])

    def test_body_reuses_assets_covers_modes_categories_clis_and_separation(self):
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        for reused in (
            "../audit/references/recon.md",
            "../audit/references/playbook.md",
            "tools/automate_scan.py",
            "tools/adr_status.py",
            "references/plan-format.md",
            "references/execute-mode.md",
        ):
            with self.subTest(reused=reused):
                self.assertIn(reused, text)
        for mode in ("improve quick", "improve <category>", "improve plan", "improve execute"):
            with self.subTest(mode=mode):
                self.assertIn(mode, text)
        for cat in (
            "correctness", "security", "perf", "tests", "debt",
            "deps", "dx", "docs", "direction", "inert", "unpinned",
        ):
            with self.subTest(category=cat):
                self.assertIn(cat, text)
        for cli_name in ("Claude Code", "Codex", "Antigravity", "OpenCode", "omp", "Grok"):
            with self.subTest(cli=cli_name):
                self.assertIn(cli_name, text)
        self.assertIn("shadcn/improve", text)
        self.assertIn("plans/*.md", text)
        self.assertIn("worktree", text)


class TestImproveRoutingEvals(unittest.TestCase):
    def test_routing_cases_cover_boundaries_and_offline_metrics_clean(self):
        cases, problems = eval_schema.load(
            ROOT / "evals/routing.json", protocol.ALL_SKILLS, label="evals/routing.json"
        )
        self.assertEqual(problems, [])

        mine = [c for c in cases if c["expected"] == SLUG]
        kinds = {c["kind"] for c in mine}
        self.assertTrue({"direct", "situational", "near-miss"}.issubset(kinds), kinds)
        ids = {c["id"] for c in mine}
        for neighbor in ("audit", "deepen", "decompose", "autorun", "implement-queue"):
            with self.subTest(neighbor=neighbor):
                self.assertTrue(
                    any(f"vs-{neighbor}" in cid for cid in ids),
                    f"missing near-miss vs {neighbor}: {sorted(ids)}",
                )

        descs = {
            s: protocol.read_frontmatter(protocol.skill_path(ROOT, s))["description"]
            for s in protocol.ALL_SKILLS
            if protocol.skill_path(ROOT, s).is_file()
        }
        report = "\n".join(trigger_eval.offline_report(mine, descs))
        self.assertIn("zero-overlap queries: 0", report)
        for line in report.splitlines():
            if line.strip().startswith("WARN"):
                self.assertNotIn(SLUG, line, f"similarity warning for {SLUG}: {line}")


if __name__ == "__main__":
    unittest.main()
