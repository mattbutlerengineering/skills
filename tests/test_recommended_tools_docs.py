"""Pin docs/recommended-tools.md, catalog parity, and companion-tool notes."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUIDE = ROOT / "docs/recommended-tools.md"
AUTOMATE_CATALOG = ROOT / "skills/automate/references/recommended-tools.md"
SETUP = ROOT / "docs/setup.md"
README = ROOT / "README.md"
OPERATE = ROOT / "skills/operate/SKILL.md"
SHIP = ROOT / "skills/ship/SKILL.md"
HARNESS_NEEDS = ROOT / "skills/implement-queue/references/harness-needs.md"
IQ_SKILL = ROOT / "skills/implement-queue/SKILL.md"

_ROW_TOOL_RE = re.compile(r"^\|\s*\[`([^`]+)`\]\([^)]+\)")
_METRIC_RE = re.compile(r"goal:(?:speed|quality|autonomy)")


def _recommended_tools_and_rows(path):
    text = path.read_text(encoding="utf-8")
    rec_part, sep, _excl_part = text.partition("## Deliberately excluded")
    if not sep:
        raise AssertionError(f"{path} missing '## Deliberately excluded' section")
    tools = []
    rows = []
    for line in rec_part.splitlines():
        m = _ROW_TOOL_RE.match(line)
        if not m:
            continue
        tools.append(m.group(1))
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        rows.append((m.group(1), cells))
    return tools, rows


class RecommendedToolsDocsTest(unittest.TestCase):
    def test_guide_exists_and_is_linked_from_readme_and_setup(self):
        self.assertTrue(GUIDE.is_file())
        self.assertIn("docs/recommended-tools.md", README.read_text(encoding="utf-8"))
        self.assertIn("recommended-tools.md", SETUP.read_text(encoding="utf-8"))

    def test_guide_explains_why_benefit_and_exclusions(self):
        text = GUIDE.read_text(encoding="utf-8")
        self.assertIn("bare install", text.lower())
        self.assertIn("Why we add it", text)
        self.assertIn("Concrete benefit", text)
        self.assertIn("## Deliberately excluded", text)
        rec_part, sep, excl_part = text.partition("## Deliberately excluded")
        self.assertTrue(sep)
        for tool in (
            "context7", "codegraph", "ripwire", "playwright", "deepsec",
            "ccusage", "claude-code-action", "claude-squad", "claude-mem",
            "claude-reflect", "documentation-and-adrs", "archify", "graphify",
            "cc-safety-net", "gstack", "worktrunk", "sandcastle",
            "code-review", "pr-review-toolkit", "brooks-lint", "tdd-guard",
            "chrome-devtools-mcp", "playwright-cli", "promptfoo", "agentlint",
            "codeburn", "repomix", "i-have-adhd",
            "fastmcp", "ghostsecurity/skills", "cloudflare/security-audit-skill",
            "skylos", "modern-web-guidance", "hallmark", "ui-ux-pro-max", "gepa",
            "elephant-goldfish-model", "ratchet", "gitingest", "ts-morph",
            "ponytail", "agentskills",
            "hindsight", "agentmemory", "TokenEconomizer", "agent-browser",
            "claude-hud", "roundtable", "tokencost", "herdr-app",
            "orca", "CodexBar", "docling", "emilkowalski/skills", "crit",
            "open-code-review", "strix", "code-on-incus", "agent-desktop",
            "herdr", "t3code", "xerj",
        ):
            self.assertIn(tool, rec_part)
        self.assertNotIn("beads", rec_part)
        self.assertIn("beads", excl_part)

    def test_exclusions_parity(self):
        def _excluded_tokens(path):
            _rec, sep, excl = path.read_text(encoding="utf-8").partition("## Deliberately excluded")
            self.assertTrue(sep, path)
            return set(re.findall(r"^\|[^\n]*", excl, re.MULTILINE))

        # Compare exact backticked tool names in the first column of each exclusion row
        def _excl_names(path):
            _rec, sep, excl = path.read_text(encoding="utf-8").partition("## Deliberately excluded")
            self.assertTrue(sep, path)
            names = set()
            for line in excl.splitlines():
                if not line.startswith("| `"):
                    continue
                first_col = line.strip().strip("|").split("|", 1)[0]
                names.update(re.findall(r"`([^`]+)`", first_col))
            return names

        self.assertEqual(_excl_names(GUIDE), _excl_names(AUTOMATE_CATALOG))

    def test_both_catalogs_give_the_same_working_install(self):
        installs = {
            "context7": "`https://mcp.context7.com/mcp`",
            "claude-squad": "`brew install claude-squad`",
            "SkillSpector": "`pip install skillspector`",
            "docling": "`pip install docling`",
            "agentlint": "`pip install agentlint`",
            "graphify": "`pip install graphifyy`",
            "skylos": "`pip install skylos`",
            "deepsec": "`npx deepsec`",
            "cc-safety-net": "`npm install -g cc-safety-net`",
            "sandcastle": "`npm install -D @ai-hero/sandcastle`",
            "playwright-cli": "`npm install -g @playwright/cli`",
            "chrome-devtools-mcp": "`npx chrome-devtools-mcp@latest`",
            "open-code-review": "`npm install -g @alibaba-group/open-code-review`",
            "abtop": "`brew install abtop`",
            "worktrunk": "`brew install worktrunk`",
            "nono": "`brew install nono`",
            "crit": "`brew install crit`",
        }
        for path in (GUIDE, AUTOMATE_CATALOG):
            text = path.read_text(encoding="utf-8")
            rows = {row.split("`")[1]: row for row in text.splitlines()
                    if row.startswith("| [`")}
            for name, command in installs.items():
                self.assertIn(command, rows[name], path.name)
            for dead in ("context7.com/sse", "go install github.com/smtg-ai",
                         "no PyPI package"):
                self.assertNotIn(dead, text)
            self.assertIn("## Names that belong to someone else", text)

    def test_no_command_installs_a_name_someone_else_owns(self):
        sections = []
        for path in (GUIDE, AUTOMATE_CATALOG):
            text = path.read_text(encoding="utf-8")
            part = text.partition("## Names that belong to someone else")[2]
            sections.append(part.partition("\n## ")[0])
        self.assertEqual(*sections)
        npm, pypi = (set(re.findall(r"`([\w.-]+)`", part)) for part in
                     sections[0].partition("- On npm")[2].split("- On PyPI"))
        self.assertLessEqual({"claude-squad", "sandcastle", "graphify"}, npm)
        self.assertLessEqual({"claude-mem", "strix", "ratchet"}, pypi)
        npm_command = re.compile(
            r"(?:npx|npm (?:install|i|exec))((?: +-[\w-]+)*) +([@\w][\w@./-]*)")
        pip_command = re.compile(
            r"(?:pip3? install|uvx|uv tool install|pipx (?:install|run))"
            r"((?: +-[\w-]+)*) +['\"]?([\w.-]+)")
        pages = [GUIDE, *sorted((ROOT / "skills").rglob("*.md"))]
        for path in pages:
            text = path.read_text(encoding="utf-8")
            for command, owned in ((npm_command, npm), (pip_command, pypi)):
                for match in command.finditer(text):
                    name = match[2] if match[2].startswith("@") else match[2].split("@")[0]
                    self.assertNotIn(name, owned, f"{path}: {match[0]}")

    def test_catalog_parity_and_adr0135_schema(self):
        guide_tools, guide_rows = _recommended_tools_and_rows(GUIDE)
        auto_tools, _auto_rows = _recommended_tools_and_rows(AUTOMATE_CATALOG)
        self.assertEqual(
            set(guide_tools),
            set(auto_tools),
            f"catalog drift: only_in_guide={sorted(set(guide_tools) - set(auto_tools))}, "
            f"only_in_automate={sorted(set(auto_tools) - set(guide_tools))}",
        )
        for name, cells in guide_rows:
            self.assertGreaterEqual(len(cells), 5, f"{name}: expected 5 columns")
            self.assertTrue(cells[1], f"{name}: empty 'Why we add it' cell")
            self.assertRegex(
                cells[2],
                _METRIC_RE,
                f"{name}: 'Concrete benefit' cell missing ADR-0135 goal:* metric",
            )

    def test_remaining_actionable_skills_and_budgets(self):
        expected = {
            "skills/decompose/SKILL.md": ("colbymchenry/codegraph", "redhat-et/ripwire"),
            "skills/doctor/SKILL.md": ("mauhpr/agentlint", "itsthecsguy/ratchet", "NVIDIA/SkillSpector"),
            "skills/ux-patterns/SKILL.md": ("GoogleChrome/modern-web-guidance", "telemetry", "nextlevelbuilder/ui-ux-pro-max-skill"),
            "skills/ux-writing/SKILL.md": ("microsoft/playwright-mcp", "microsoft/playwright-cli"),
        }
        for rel, markers in expected.items():
            path = ROOT / rel
            text = path.read_text(encoding="utf-8")
            norm = " ".join(text.split())
            self.assertIn("## Optional companion tools", text, rel)
            self.assertIn("bare install", norm.lower(), rel)
            self.assertLessEqual(path.stat().st_size, 20_000, rel)
            for marker in markers:
                self.assertIn(marker, norm, f"{rel} missing {marker!r}")

    def test_delivery_skills_and_iq_size_budget(self):
        for path, markers in (
            (OPERATE, ("ccusage/ccusage", "graykode/abtop", "unobserved")),
            (SHIP, ("anthropics/claude-code-action", "resolving-merge-conflicts")),
            (HARNESS_NEEDS, ("smtg-ai/claude-squad", "anthropics/claude-code-action")),
        ):
            text = path.read_text(encoding="utf-8")
            self.assertIn("Optional companion tools", text, str(path))
            for marker in markers:
                self.assertIn(marker, text, f"{path} missing {marker!r}")
        self.assertLessEqual(IQ_SKILL.stat().st_size, 20_000)


if __name__ == "__main__":
    unittest.main()
