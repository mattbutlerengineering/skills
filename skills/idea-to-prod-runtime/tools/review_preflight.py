#!/usr/bin/env python3
"""review-preflight: deterministic pre-pass for the review skill over a git diff.

Classifies domain passes, checks ADR Decision immutability, filters
docs/standards.json, flags cross-language skipped tests and stale
verification gaps, detects high-confidence secret literals without echoing
values, validates docs/spec/ via spec_lint, checks lean: markers, and scans
Interface and Migrations diffs. Includes staged, unstaged, and untracked
working-tree changes by default when head is HEAD (pass --committed-only
for base...head only). Stdlib only, portable.
"""
import codecs
import json
import os
import re
import sys
from bisect import bisect_right
from collections import Counter
from itertools import accumulate
from pathlib import Path

import cli
import fast_path
import knowledge_plane as kp
import lean_markers
import spec_lint

LABEL = "review-preflight"
# A file no diff shows is read whole; past this it is only named.
HIDDEN_LIMIT = 20_000_000
# The lines with the same secret or lead that are named in one line of output.
LINES_SHOWN = 5
_UTF16 = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
USAGE = (f"{LABEL}: usage: python3 tools/review_preflight.py <base> [head]"
         " [--root DIR] [--run-dir DIR] [--committed-only] [--json]")

_PAYMENTS_TOKENS = (
    "payment", "stripe", "checkout", "billing", "invoice", "charge",
    "refund", "deposit", "payout", "subscription", "webhook",
)
_MIGRATION_MARKERS = (
    "migrations/", "migrate/", "alembic/versions/",
    "schema.prisma", "db/schema.rb", "structure.sql",
)
_DEP_NAMES = {
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "bun.lock", "bun.lockb", "pyproject.toml", "poetry.lock", "uv.lock",
    "go.mod", "go.sum", "cargo.toml", "cargo.lock", "gemfile", "gemfile.lock",
    "pom.xml", "build.gradle", "build.gradle.kts", "libs.versions.toml",
    "composer.json", "composer.lock", "packages.lock.json",
}
_UI_EXTS = (
    ".tsx", ".jsx", ".vue", ".svelte", ".astro", ".css", ".scss", ".sass",
    ".less", ".html", ".htm", ".erb", ".hbs", ".ejs", ".njk", ".twig",
    ".liquid", ".jinja", ".jinja2", ".pug", ".cshtml", ".razor",
)
_TEST_FILE = re.compile(r"(?:^|/)(?:test_[^/]+|[^/]+_test\.[^/]+|[^/]+\.(?:test|spec)\.[^/]+)$")
# What turns a test off, by language: `it.skip(4)` is a skipped test in
# JavaScript and a stream moved on in Kotlin.
_BDD_SKIP = r"\bx(?:it|describe|test|context|specify)\(|(?<![.\w])f(?:it|describe|context)\(\s*@?\""
_SKIP_LINES = {
    "pyi?|pyx|ipynb": r"@unittest\.skip\b|@unittest\.expectedFailure\b|\.skipTest\(|\bSkipTest\("
    r"|@pytest\.mark\.(?:skip|xfail)\b|\bpytest\.(?:skip|xfail)\(|except\s+AssertionError\b",
    # Jest, Vitest, Mocha, Playwright: `only` skips every other test.
    "[cm]?[jt]sx?|vue|svelte|coffee":
    r"\b(?:it|test|describe|suite|specify)(?:\.\w{1,20}){0,2}\.(?:skip|fixme|only)(?:\.\w{1,20}){0,2}[(<`]"
    r"|\bcontext\.only\(|\b(?:this|t)\.skip\((?!\s*\d)|\bx(?:it|describe|test|context|specify)(?:\.each)?[(<`]"
    r"|(?<![.\w])f(?:it|describe|context)(?:\(\s*['\"`]|\.each[(<`])",
    "java|kts?|groovy|scala": rf"^\s*@(?:Disabled|Ignore)\b|^\s*@Test\([^)]{{0,300}}\benabled\s*=\s*false\b|{_BDD_SKIP}",
    "cs|fs|vb": r"^\s*\[<?\w{1,40}\(.{0,300}?\bSkip\s*=\s*(?:$|(?!\d|false\b|null\b)[^\s=])|^\s*\[(?:\w{1,40},\s?){0,3}Ignore[(\]]",
    "php": r"\bmarkTest(?:Skipped|Incomplete)\(|^\s*\}\)->(?:skip\((?!\s*\d)|only\(\))|\bx(?:it|describe|context)\("
    r"|(?<![\w>:$])f(?:it|describe|context)\(\s*['\"]",
    "swift|mm?": rf"\bXCTSkip\(|^\s*@Test\([^)]{{0,300}}\.disabled\(|{_BDD_SKIP}",
    "exs?": r"^\s*@(?:module|describe)?tag\s+(?::skip\b|skip:(?!\s*false))",
    "go": r"\bt\.Skip(?:f|Now)?\(",
    "rs": r"#\[ignore\b",
}
# A file of no language here is searched for every marker above.
_ANY_SKIP = re.compile("|".join(_SKIP_LINES.values()))
# These are too short to look for elsewhere.
_SKIP_LINES |= {
    "rb": r"^\s*(?:[xf](?:it|describe|context|specify|feature|scenario)[ (]+['\"A-Z:]|skip\s*$|(?:skip|pending)[ (]+['\"])"
    r"|\bx(?:it|describe|context|specify)\(",
    "bats": r"^\s*skip(?:\s*$|\s+[^\s(])",
    "feature": r"^\s*(?:@\S+\s+)*@(?i:ignore|disabled|skip)\b",
}
_SKIP_TEST = tuple((re.compile(rf"\.(?:{ext})$", re.I), re.compile(line)) for ext, line in _SKIP_LINES.items())
_SECRET_PATTERNS = (
    (re.compile(r"\bA[KS]IA[0-9A-Z]{16}\b"), "AWS access key ID"),
    # An app's ghs_ token may be `ghs_<app id>_<JWT>` since April 2026.
    (re.compile(r"\bgh[oprsu]_[A-Za-z0-9]{36}\b|\bghs_[A-Za-z0-9]{1,20}_eyJ[\w-]{1,4000}\.[\w-]+\.[\w-]+"), "GitHub token"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "GitHub fine-grained token"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b"), "Anthropic API key"),
    (re.compile(r"\bsk-proj-[A-Za-z0-9_-]{20,}\b"), "OpenAI project API key"),
    # A lowercase word list (`sk-admin-dashboard-sidebar-toggle`) is no key.
    (re.compile(r"\bsk-(?:svcacct|admin)-(?=[a-z_-]{0,60}[A-Z0-9])[A-Za-z0-9_-]{20,}\b"), "OpenAI service or admin key"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "Google API key"),
    (re.compile(r"\b[sr]k_live_[0-9A-Za-z]{20,}\b"), "Stripe live secret key"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}\b"), "JWT bearer token"),
    (re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY(?: BLOCK)?-----"), "private key block"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b|\bxapp-\d-[A-Z0-9]+-\d+-[a-z0-9]{20,}\b"), "Slack token"),
    (re.compile(r"\bhooks\.slack\.com/services/T\w+/B\w+/[A-Za-z0-9]{24}\b"), "Slack webhook URL"),
    (re.compile(r"\bglpat-(?=[a-z_-]{0,60}[A-Z0-9])[A-Za-z0-9_-]{20,}(?:\.[a-z0-9]+)*"), "GitLab token"),
    (re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"), "npm token"),
    (re.compile(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}"), "PyPI token"),
    (re.compile(r"\bhf_[A-Za-z]{34}\b"), "Hugging Face token"),
    (re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])"), "SendGrid API key"),
    (re.compile(r"\bdop_v1_[a-f0-9]{64}\b"), "DigitalOcean token"),
    (re.compile(r"\bdapi[a-f0-9]{32}\b"), "Databricks token"),
    (re.compile(r"\bshpat_[a-fA-F0-9]{32}\b"), "Shopify token"),
    (re.compile(r"\blin_api_[A-Za-z0-9]{40}\b"), "Linear API key"),
)
# A text in quotes that a name such as `api_key` or `password` stands for.
_NAMED_VALUE = re.compile(
    r"""((?P<password>pass(?:word|wd|phrase))|secret|token|(?:api|access|secret|private|auth|encryption|signing)[_-]?key)"""
    r"""["']?\]?[ \t]{0,20}(?::[ \t]?[\w\[\].|?& \t]{1,40}(?==))?(?:=>|:=|={1,3}|:)[ \t]{0,20}(?:[\w.]{1,60}[ \t]?(?:\|\||\?\?|\bor\b)[ \t]?)?[bru]?"""
    r"""(?P<quote>["'])(?P<value>[^\s"'`$<>{}\\()]{8,200})(?P=quote)""", re.IGNORECASE)
# One that only shows where the value goes, or that is itself a name or a path.
_NO_VALUE = re.compile(r"example|change.?me|your|placeholder|dummy|sample|fake|mock|redacted|test|(.)\1{5}|(..)\2{3}|^https?:|^(?:~|[a-z]:)?[./]|^\w+\|\w+[|:]"
                       r"|^[a-z]+(?:[_.:/-][a-z]+)+\d{0,3}$|^(?:[a-z]+[_.:/-])+(?:[a-z0-9]{1,8}[_.:/-])*[a-z0-9]{1,8}$|^[A-Za-z]+[Vv]?\d$", re.IGNORECASE)
# What to hide after a match: the rest of its word, or of a key block.
_SECRET_REST = re.compile(r"[\w-]*")
_KEY_REST = re.compile(r".*?(?:-----END[\w ]*-----|\Z)", re.DOTALL)
# The end of a made-up token, as in `ghp_xxxxxxxx`.
_PLACEHOLDER = re.compile(r"([A-Za-z0-9])\1{7}$")
_INTERFACE_DROPPED = (
    "aria-label", "alt=", ":focus-visible", "outline", "tabindex",
    "prefers-reduced-motion", "margin-inline", "padding-inline",
    "inset-inline", "border-inline", "lang=", "dir=", "var(--",
)
# What belongs to a signal after its name: a value, a declaration, a feature.
_VALUE = r"""(?:"[^"]*"|'[^']*'|\{[^{}\n]*\}|[^\s>"'{]*)"""
_SIGNAL_REST = {
    # With its rules, if they are on the same line.
    ":focus-visible": r"(?:[^{}\n]{0,200}\{[^{}\n]*\})?",
    "prefers-reduced-motion": r"[^)\n]*(?:\)[^{\n]{0,200}\{[^\S\n]*\S.*)?",
    "var(--": r"[\w-]*",
    "outline": r"""[\w-]*(?:["']?\s*:[^;}\n]*)?""",
    "alt=": _VALUE, "lang=": _VALUE, "dir=": _VALUE,
    "aria-label": rf"""[\w-]*[\]"']?(?:\s*[=:]\s*{_VALUE})?""", "tabindex": rf"""[\w-]*[\]"']?(?:\s*[=:]\s*{_VALUE})?""",
}
_SIGNAL = {sig: re.compile(re.escape(sig) + _SIGNAL_REST.get(sig, r"[\w-]*")) for sig in _INTERFACE_DROPPED}
_WORD_END = re.compile(r"""[\s;{}<>(),"'`]""")
_INTERFACE_ADDED_BAD = re.compile(r"outline\s*:\s*(?:none|0)\b|tabindex\s*=\s*[\"'][1-9]", re.IGNORECASE)
_MIGRATION_BAD = (
    (re.compile(r"\bDROP\s+TABLE\b", re.IGNORECASE), "destructive DROP TABLE"),
    (re.compile(r"\bDROP\s+COLUMN\b", re.IGNORECASE), "destructive DROP COLUMN"),
    (re.compile(r"\bTRUNCATE\b", re.IGNORECASE), "destructive TRUNCATE"),
    (re.compile(r"\bON\s+DELETE\s+CASCADE\b", re.IGNORECASE), "ON DELETE CASCADE"),
)
_NAME = r"""(?:[\w$]+|"[^"]{0,200}"|`[^`]{0,200}`|\[[^\]]{0,200}\])"""
_TABLE = rf"({_NAME}(?:\.{_NAME}){{0,3}})"
_CREATE_TABLE = re.compile(rf"\bCREATE\s+(?:UNLOGGED\s+|(?:(?:GLOBAL|LOCAL)\s+)?TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{_TABLE}", re.IGNORECASE)
_ALTER_TABLE = re.compile(rf"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{_TABLE}", re.IGNORECASE)
_CREATE_INDEX = re.compile(r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b(?!\s+CONCURRENTLY\b)", re.IGNORECASE)
_INDEXED = re.compile(rf"\bON\s+(?:ONLY\s+)?{_TABLE}", re.IGNORECASE)
# In an ALTER TABLE, the word COLUMN may be left out, but not before these.
_NO_COLUMN = (r"(?!\s*(?:\(\s*)?(?:COLUMN|CONSTRAINT|PRIMARY|UNIQUE|FOREIGN|CHECK|(?:FULLTEXT\s+|SPATIAL\s+)?(?:INDEX|KEY)|FULLTEXT|SPATIAL|EXCLUDE|DEFAULT"
              r"|PARTITION|PERIOD\s+FOR|SYSTEM\s+VERSIONING)\b)(?=[\s(])")
_CHANGE_OF = rf"(?:\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{_NAME}(?:\.{_NAME}){{0,3}}\s*|,\s*)\b"
_ADD_COLUMN = re.compile(rf"\bADD\s+COLUMN\b|(?P<short>{_CHANGE_OF}ADD\b{_NO_COLUMN})", re.IGNORECASE)
_DROP_SHORT = re.compile(rf"{_CHANGE_OF}DROP\b{_NO_COLUMN}", re.IGNORECASE)
# MySQL's own ways to give a column a new type or name.
_MODIFY = re.compile(rf"{_CHANGE_OF}MODIFY\b(?!\s+(?:PARTITION|CONSTRAINT)\b)", re.IGNORECASE)
_CHANGE = re.compile(rf"{_CHANGE_OF}CHANGE\s+(?:COLUMN\s+)?({_NAME})\s+({_NAME})", re.IGNORECASE)
_RENAME_TABLES = re.compile(r"\bRENAME\s+TABLE\b", re.IGNORECASE)
_RENAMED_TABLE = re.compile(rf"(?:\bRENAME\s+TABLE\s+|,\s*){_TABLE}\s+TO\s+{_TABLE}", re.IGNORECASE)
# SQL Server's; the kind of thing is its last argument.
_SP_RENAME = re.compile(r"\bsp_rename\b(?!(?:(?!\bsp_rename\b)[^;]){0,600}'(?:INDEX|STATISTICS)')(?:\s+(?:@objname\s*=\s*)?N?'([^']{1,400})'"
                        r"\s*,\s*(?:@newname\s*=\s*)?N?'([^']{1,200})'(\s*,\s*(?:@objtype\s*=\s*)?N?'COLUMN')?)?", re.IGNORECASE)
_SET_NOT_NULL = re.compile(rf"\bALTER\s+(?:COLUMN\s+)?({_NAME})\s+SET\s+NOT\s+NULL\b", re.IGNORECASE)
_ROWS_CHANGED = re.compile(rf"\b(?:UPDATE|DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?)\s+(?:ONLY\s+)?{_TABLE}", re.IGNORECASE)
_ALSO_TRUNCATED = re.compile(rf"\s*(?:\*\s*)?,\s*(?:ONLY\s+)?{_TABLE}", re.IGNORECASE)
# SQL Server needs no `;` before the next statement.
_NEXT_CHANGE = re.compile(r",\s*(?:ADD|ALTER|CHANGE|DROP|MODIFY|RENAME)\b|\n[ \t]*(?:ALTER|CREATE|DROP|DECLARE|EXEC|EXECUTE|UPDATE|INSERT|DELETE|BEGIN|END"
                          r"|IF(?!\s+NOT\s+EXISTS\s+[\w\"`\[]))\b", re.IGNORECASE)
_NOT_NULL = re.compile(r"\bNOT\s+NULL\b", re.IGNORECASE)
# A name or a text in quotes that says DEFAULT fills nothing.
_QUOTED = re.compile(r"""'[^']*'|"[^"]*"|`[^`]*`|\[[^\]]{0,200}\]""")
_COLUMN_NAME = re.compile(r"\A\s*(?:\(\s*)?(?:IF\s+NOT\s+EXISTS\s+)?[\w$]+", re.IGNORECASE)
_ADDED_NAME = re.compile(rf"\A\s*(?:\(\s*)?(?:IF\s+NOT\s+EXISTS\s+)?({_NAME})", re.IGNORECASE)
# What fills the column in the rows that are there.
_FILLED = re.compile(r"\b(?:(?:DEFAULT|GENERATED|(?:SMALL|BIG)?SERIAL|AUTO_?INCREMENT|IDENTITY(?!\s*(?:\.|\(\s*[a-z_']))|ROWVERSION)\b|AS\s*\()", re.IGNORECASE)
_RENAME = re.compile(r"\bRENAME\b(?!\s+(?:CONSTRAINT|INDEX|KEY)\b)", re.IGNORECASE)
_RENAME_TABLE = re.compile(rf"\bRENAME\s+TO\s+{_TABLE}", re.IGNORECASE)
# SQL Server has no word TYPE.
_NEW_TYPE = re.compile(rf"""\bALTER\s+(?:COLUMN\s+)?(?!COLUMN\b)(?:\w+|"[^"]*")\s+(?:SET\s+DATA\s+)?TYPE\b"""
                       rf"""|\bALTER\s+COLUMN\s+{_NAME}\s+(?!(?:SET|DROP|ADD|TYPE|RESTART|RESET|COMMENT|RENAME|NOT|DEFAULT|UNSET)\b)[A-Za-z\[]""", re.IGNORECASE)
_DELETE = re.compile(r"\bDELETE\s+FROM\b", re.IGNORECASE)
_WHERE = re.compile(r"\bWHERE\b", re.IGNORECASE)
# The same changes in the words of Alembic, Django, Rails, Laravel, Knex,
# Sequelize, TypeORM and Entity Framework.
_CODE_CHANGES = (
    (re.compile(r"\b(?:drop_columns?|dropColumns?|DropColumn|remove_(?:columns?|reference|belongs_to|timestamps)|removeColumn|t\.remove)(?:\(| (?!=))"
                r"|\bmigrations\.RemoveField\("), "destructive DROP COLUMN"),
    (re.compile(r"\b(?:drop_(?:join_)?table|dropTable(?:IfExists)?|DropTable)(?:\(| (?!=))|\bmigrations\.DeleteModel\(|\bSchema::drop(?:IfExists)?\("),
     "destructive DROP TABLE"),
    (re.compile(r"\b(?:rename_(?:column|table)|[rR]ename(?:Column|Table)|t\.rename)(?:\(| (?!=))|\bmigrations\.Rename(?:Field|Model)\(|\bSchema::rename\("),
     "RENAME breaks code that uses the old name"),
    (re.compile(r"\b(?:change_column|changeColumn|t\.change)(?:\(| (?!=))|->change\(\)|\.AlterColumn<"), "a column type change can rewrite the table"),
)
_CODE_CALL = re.compile(r"\b(?:(?P<add>add_(?:column|reference|belongs_to)|addColumn)|(?P<alter>alter_column)|(?P<null>change_column_null)"
                        r"|(?P<index>add_index|(?<!->)(?<!function )addIndex|(?<=\bop\.)create_index|(?<=\bmigrations\.)AddIndex))(?=[ (])")
# The arguments of a call without brackets, which may go on after a comma.
_CODE_ARGS = re.compile(r"(?:[^\n]{0,600},[ \t]{0,40}(?:#[^\n]{0,200})?\n){0,9}[^\n]{0,600}")
_CODE_NAME = re.compile(r"""[ (]\s{0,99}[:'"]{1,2}([\w.]+)""")
# A table is a name in quotes, a constant or Sequelize's `{ tableName: 't' }`.
_CODE_TABLE = r"""[ (]\s{0,99}(?:\{[^{}]{0,200}?\btableName:\s{0,9})?[:'"`]{0,2}([\w.]+)"""
_CODE_NEW_TABLE = re.compile(rf"""\b(?:create_table|createTable){_CODE_TABLE}|\bmigrations\.CreateModel\(\s{{0,99}}name\s?=\s?['"]([\w.]+)""")
_CODE_INDEXED = re.compile(_CODE_TABLE)
# Alembic and Django name the table of an index, or Alembic has it second.
_CODE_INDEXED_BY_NAME = re.compile(r"""\b(?:table|model)_name\s?=\s?['"]?([\w.]+)""")
_CODE_INDEXED_SECOND = re.compile(r"""\([^,]{1,300},\s{0,99}['"]?([\w.]+)""")
# The arguments of an index without brackets: a list goes on over lines.
_CODE_INDEX_ARGS = re.compile(r"(?:\[[^\]]{0,600}\]|\\\n|,[ \t]{0,40}(?:#[^\n]{0,200})?\n|[^\n])*")
# The block that changes a table: `change_table` of Rails, `alterTable` of Knex.
_CODE_BLOCK = re.compile(rf"""\bchange_table{_CODE_TABLE}(?:[^\n|]|,\n){{0,200}}(?:\bdo|\{{)[ \t]?\|[ \t]?(\w+)[ \t]?\|"""
                         r"""|\.(?:alterTable|table)\(\s{0,99}['"`]?([\w.]+)['"`]?,\s{0,99}(?:async\s{1,9})?(?:function\s{0,9}\w{0,40}\s{0,9})?\(?\s{0,9}(\w+)(?:\s?:[^\n()=]{1,80})?\s{0,9}(?:\)(?:\s?:\s?[\w.<>]{1,60})?)?\s{0,9}(?:=>|\{)""")
_CODE_BLOCK_KEPT = re.compile(r"\s*\.\s?(?:change|remove|column_exists)")
_CODE_BLOCK_NOT_NULL = re.compile(r"\bnull:\s*false\b|\.notNull(?:able)?\(")
_CODE_BLOCK_FILLED = re.compile(r"\bdefault:|\.defaultTo\(")
_CODE_BLOCK_ALTERED = re.compile(r"\.alter\(")
_CODE_BLOCK_INDEX = re.compile(r"\.(?:index|unique)\b")
# What Django only notes, as another operation does it in the database.
_CODE_STATE = re.compile(r"\bstate_operations\s?=\s?(?=\[)")
_SQUARE = re.compile(r"[\[\]]")
_CODE_CONCURRENT = re.compile(r"concurrently\b(?!\s?[:=]\s?false)", re.IGNORECASE)
_CODE_NOT_NULL = re.compile(r"\bnull:\s*false\b|\bnullable\s*=\s*False\b|\ballowNull:\s*false\b")
# The `default=` of SQLAlchemy is not one of the database.
_CODE_FILLED = re.compile(r"\b(?:default:|defaultValue:|server_default\s*=|(?:Identity|Computed)\()")
_CODE_NULL_REFUSED = re.compile(r",\s*false\s*\)?\s*\}?\s*(?:#[^\n]*)?\Z")
_CODE_ROWS_CHANGED = re.compile(r"\bUPDATE\s+[\w\"`\[]|\bupdate_all\b|(?:\.|->)update\(", re.IGNORECASE)
# The part that takes the migration back.
_CODE_DOWN = re.compile(r"[ \t]*(?:(?:(?:export|public|protected|private|static|override|async|const|let|var|function|fn|def|void)[ \t]+)*"
                        r"(?:(?:self\.|safe)?down|(?:\w{1,60}_)?downgrades?(?:_\w*)?|rollback)\b[ \t]*(?:[(=:;]|$)"
                        r"|(?:module\.)?exports\.down\b|(?:\w+\.)?down\b[ \t]*(?:do\b|\{))", re.IGNORECASE)
# A string of more than one line, whose own lines may begin at column 0.
_CODE_QUOTES = ('"""', "\'\'\'", "`")
_CODE_HEREDOC = re.compile(r"""<<[-~<]["']?([A-Z_]\w*)""")
# The last line of a signature: `}) => {`.
_CODE_SIGNATURE_END = re.compile(r"\}\s*[):].*\{\s*\Z")
# A helper that is named like a change is none.
_CODE_HELPER = re.compile(r"(?<![ \t])([ \t]*def[ \t]+)(?:add|alter|change|drop|remove|rename)_\w*")
# SQL Server ends a batch with a line that says GO.
_STATEMENT_END = re.compile(r";|^[ \t]*GO[ \t]*$", re.IGNORECASE | re.MULTILINE)
_SQL_QUOTE_OR_COMMENT = re.compile(r"""'[^']*'|"[^"]*"|--[^\n]*|/\*.*?(?:\*/|\Z)""", re.DOTALL)
# The scans parse patch text, so pin its shape against user config
# (diff.noprefix, diff.mnemonicPrefix, color.diff, diff.external, ...):
# an unrecognized header would otherwise read as a clean diff.
_PATCH_DIFF = ("diff", "-U0", "--inter-hunk-context=0", "--no-color",
               "--no-ext-diff", "--no-textconv",
               "--src-prefix=a/", "--dst-prefix=b/")
_C_ESCAPE = re.compile(rb"\\([0-7]{3}|.)")
_C_ESCAPE_CHARS = {b"a": b"\a", b"b": b"\b", b"t": b"\t", b"n": b"\n",
                   b"v": b"\v", b"f": b"\f", b"r": b"\r"}
_SOURCE_SKIP_EXTS = (".md", ".rst", ".txt", ".json", ".yaml", ".yml", ".toml", ".lock")
_JS_EXTS = (".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte")
_CODE_EXEC_EXTS = (".py", ".php", ".rb", *_JS_EXTS)
_PY_YAML = "unsafe yaml.load without SafeLoader"
_SPACE = r"[ \t]{0,40}"
# A function that is called, not the method of another name or its definition.
_NO_METHOD = r"(?:(?<=\bKernel::)|(?<![.\w])(?<!->)(?<!::)(?<!def )(?<!function )(?<!function &)(?<!function\* ))"
# All of a value or of an argument is text without a value in it, such as the
# `$name` that PHP puts into double quotes.
_FIXED = (r"[ \t]{0,40}r?(?:\"\"\"(?:(?!\"\"\")[^\n]){0,1000}\"\"\"|\'\'\'(?:(?!\'\'\')[^\n]){0,1000}\'\'\'|'(?:[^'\\\n]|\\.){0,1000}'"
          r"|\"(?:[^\"\\$\n]|\\.|\$(?![A-Za-z_{])){0,1000}\"|`(?:[^`\\$\n]|\\.|\$(?!\{)){0,1000}`)"
          r"[ \t]{0,40}(?:/\*[^*\n]{0,200}\*/[ \t]{0,40})?(?:[;,)}\]]|//|$)")
_STATEMENT = (r"[ \t]?(?:select|with|insert|update|delete[ \t]from|replace[ \t]into"
              r"|(?:create|drop|alter|truncate)[ \t](?:unique[ \t]|temp(?:orary)?[ \t])?(?:table|index|view|database|schema|user|role))[ \t]")
# Text in quotes that no value is put into, where `$NAME` is one of the shell.
# It may go on over the next lines.
_FIXED_COMMAND = (r"""(?:(?:[rb]{1,2})?(?:\"\"\"(?:(?!\"\"\")[^\n]){0,1000}(?:\"\"\"|$)|\'\'\'(?:(?!\'\'\')[^\n]){0,1000}(?:\'\'\'|$)"""
                  r"""|"(?:[^"\\\n]|\\.){0,1000}(?:"|\\$)|'(?:[^'\\\n]|\\.){0,1000}(?:'|\\$))|`(?:[^`\\$\n]|\\.|\$(?!\{)){0,1000}(?:`|$))[ \t]{0,40}(?:[,)}\]]|$)""")
# A value that whoever sends the request picks. Not a header: a page that is
# opened by a link sets none.
_FROM_REQUEST = (r"(?:\b(?:req|request|ctx|ctx\.request|c\.req)\.(?:query|params?|body)\b|\bsearchParams\.get\(|\brequest\.(?:args|form|values|GET|POST|json|files|query_params|path_params)\b|\brequest\.get_json\("
                 r"|\bparams\[:|\$_(?:GET|POST|REQUEST|COOKIE)\[|\$request->(?:input|get|query|post)\(|\b(?:req|request)\.getParameter\(|\b(?:r|req)\.(?:URL\.Query\(\)|(?:Post)?FormValue\()"
                 r"|\bRequest\.(?:Query|Form)\[|\bc\.(?:Query|Param|PostForm)\()")
# It is the start of the address, so it picks the host too.
_AS_ADDRESS = rf"(?:url=)?(?:[`\"'](?:[$#]\{{|\{{?(?=\$(?:_|request->)))|(?:new URL|URI(?:\.parse)?|decodeURIComponent|unquote|String|str)\(){{0,2}}(?:\w{{1,20}}\.){{0,2}}{_FROM_REQUEST}"
# A name in capitals is a constant.
_CONSTANT = r"(?:\w{1,40}\.)?[A-Z][A-Z0-9_]{0,60}\b(?![.(\[])"
_SECURITY_HAZARDS = (
    (re.compile(r"\bsubprocess\.[^(]+\([^)]*shell\s*=\s*True\b"), "subprocess shell=True"),
    (re.compile(r"\bpickle\.loads\s*\("), "pickle.loads deserialization"),
    (re.compile(r"\byaml\.load\s*\((?![^)]*(?:SafeLoader|CSafeLoader|Loader\s*=))"), _PY_YAML),
    (re.compile(r"\bdangerouslySetInnerHTML\b"), "dangerouslySetInnerHTML"),
    (re.compile(r"\bverify\s*=\s*False\b"), "TLS verification disabled (verify=False)"),
    (re.compile(rf"\b(?:rejectUnauthorized['\"]?(?::|{_SPACE}=){_SPACE}false|InsecureSkipVerify{_SPACE}[:=]{_SPACE}true)\b"
                rf"|\bNODE_TLS_REJECT_UNAUTHORIZED['\"\]]{{0,2}}{_SPACE}[:=]{_SPACE}['\"]?0"
                rf"|\bCURLOPT_SSL_VERIFY(?:PEER|HOST){_SPACE}(?:,|=>){_SPACE}(?:(?i:false)|0)\b|\b_create_unverified_context\b"
                rf"|\b(?:verify_mode|cert_reqs){_SPACE}[:=]{_SPACE}['\"]?(?:ssl\.CERT_|CERT_|OpenSSL::SSL::VERIFY_)NONE\b"
                r"|\bdanger_accept_invalid_(?:certs|hostnames)\(true\)"), "TLS verification disabled"),
    (re.compile(r"\b(?:pickle\.load|(?:cPickle|dill|cloudpickle)\.loads?|Marshal\.load|YAML\.unsafe_load)[ \t]?\("
                rf"|{_NO_METHOD}unserialize\((?![^;\n]{{0,200}}\ballowed_classes\b)"
                rf"|\byaml\.load\([^)\n]{{0,200}}\bLoader{_SPACE}={_SPACE}(?:yaml\.)?(?:Unsafe)?Loader\b"), "unsafe deserialization"),
    (re.compile(rf"\.(?:inner|outer)HTML[ \t]?\+?=(?!=)(?!{_FIXED})|\bv-html[ \t]?=|\{{@html\b|\bbypassSecurityTrust\w{{1,20}}\("
                rf"|\b(?:document\.write(?:ln)?|(?<!def )mark_safe)\((?!{_FIXED})|\.insertAdjacentHTML\((?![^,\n]{{0,40}},{_FIXED})|\.html_safe\b"),
     "HTML written from code"),
    (re.compile(r"\bshell:[ \t]?true\b"
                rf"|(?<!def )(?<!function )\b(?:os\.system|os\.popen|execSync|shell_exec|passthru)\((?!{_FIXED}|\s*$)"
                # Not the method of a database client, or its definition.
                r"|(?:(?<!def )\bcreate_subprocess_shell|(?<!function )(?<!async )(?<!(?<!\bthis)\.)\b(?:execAsync|execPromise)(?!\(\w{1,40}\??:)"
                rf"|\b(?:child_process|childProcess|cp)(?:['\"]\))?\.exec)\((?!{_FIXED}|{_FIXED_COMMAND}|\s*\)|\s*$)"
                r"|['\"](?:(?:/usr)?/bin/)?(?:(?:ba|z|da)?sh['\"],[ \t]?\[?[ \t]?['\"]-[a-z]{0,3}c|cmd(?:\.exe)?['\"],[ \t]?\[?[ \t]?['\"]/[cC])['\"],"
                rf"[ \t]?(?!{_FIXED_COMMAND}|\s|$)"), "shell command from a string"),
    # A statement in quotes with a value put into it, or something added to it.
    (re.compile(r"\$(?:query|execute)RawUnsafe\(|(?:\.|->)(?:execute(?:Query|Update|many|script)?|query(?:Rowx?|Rows|One|x|Context|RowContext)?"
                r"|prepare(?:Statement|Context)?|raw|exec(?:Context)?)(?:<[^()\n]{0,80}>)?\([ \t]?(?:[\w.()]{1,40},[ \t]?|\w{1,20}=)?"
                r"(?:(?P<python>r?fr?)|(?P<go>fmt\.Sprintf\())?(?P<quote>\"\"\"|\'\'\'|[\"'`])"
                rf"{_STATEMENT}(?(go)|(?:(?!(?P=quote))[^\n]){{0,1000}}"
                r"(?:(?(python)(?<!\{)\{(?!\{)|[$#]\{)|(?P=quote)[ \t]?(?:\+|%[ \t(]|\.format\(|\.[ \t]?\$|r?f[\"'])))"
                rf"|->(?:query|exec|prepare)\([ \t]?\"{_STATEMENT}[^\"\n]{{0,1000}}\$[a-z_]",
                re.I), "SQL built from strings"),
    (re.compile(rf"\b(?:(?:sql|Prisma)\.(?:raw|unsafe)|[sS]equelize\.literal)\((?!{_FIXED}|{_FIXED_COMMAND}|\s*$)"), "SQL built from strings"),
    # The calls of more libraries. `$1` in a statement is no value put into it,
    # and FromSqlInterpolated makes a parameter of each.
    (re.compile(r"(?:\b(?:(?:Sql|Npgsql|MySql|S(?:qlite|QLite)|Oracle|OleDb|Odbc)Command|(?:FromSql|ExecuteSql|SqlQuery)Raw(?:Async)?|(?<!@)(?:Query|Execute)(?:Single|First|Multiple|Scalar|Reader)?(?:OrDefault)?(?:Async)?"
                r"|create(?:Native|SQL)?Query|queryFor(?:Object|List|Map|RowSet)|executeQuery|executeUpdate|rawQuery|execSQL|find_by_sql|exec_query|select_all|(?:mysqli|pg)_query|DB::(?:select|statement|insert|update|delete|unprepared))"
                r"(?:<[^()\n]{0,80}>)?[ \t]?\([ \t]?(?:\$[\w>-]{1,40},[ \t]?)?|\bCommandText[ \t]?=[ \t]?)"
                rf"(?:(?:\$@?|@\$)\"(?i:{_STATEMENT})(?:[^\"\n]|\"\"){{0,1000}}(?<!\{{)\{{(?!\{{|nameof\()"
                rf"|@?(?P<quote>\"\"\"|[\"'])(?i:{_STATEMENT}|[ \t]?from[ \t])(?:(?!(?P=quote))[^\n]|(?P=quote)[ \t]?\+[ \t]?(?:{_CONSTANT}[ \t]?\+[ \t]?)?(?P=quote)){{0,1000}}"
                rf"(?:\$\{{(?!{_CONSTANT}\}})|#\{{|'[%_]{{0,2}}\{{?\$[A-Za-z_][^\n]|(?P=quote)[ \t]?(?:\+(?![ \t]*(?:$|@?[\"'`]|{_CONSTANT}))|\.[ \t]?\$)))"
                # Not the text() of a page or a picture: the statement is in capitals.
                r"|(?:(?<![.\w])|\bsa\.|\bsqlalchemy\.)text\([ \t]?(?:(?P<python>r?fr?))?(?P<mark>\"\"\"|\'\'\'|[\"'])"
                r"(?=[ \t]?(?:SELECT[ \t][^\n]{0,1000}[ \t]FROM|INSERT[ \t]INTO|UPDATE[ \t][^\n]{0,1000}[ \t]SET|DELETE[ \t]FROM)[ \t])(?:(?!(?P=mark))[^\n]){0,1000}"
                r"(?:(?(python)(?<!\{)\{(?!\{)|(?!))|(?P=mark)[ \t]?(?:\+(?![ \t]*(?:$|[\"']))|%[ \t(]|\.format\())"), "SQL built from strings"),
    (re.compile(r"\bgetRuntime\(\)\.exec\([ \t]?(?:String\.format\(|\"[^\"\n]{0,1000}(?:\"[ \t]?\+|\$[a-z_{]))"), "shell command from a string"),
    (re.compile(r"\btempfile\.mktemp\("), "temporary file name another program can take"),
    # The answer names whoever asks as allowed, which `*` does not do for a
    # request with cookies.
    (re.compile(r"\bAccess-Control-Allow-Origin\b[^\n;]{0,60}?(?:\b(?:req|request|r|ctx|c\.req|ctx\.request)\.(?:headers?|get|getHeader|Header\.Get|headers\.get)[.(\[]{1,2}[ \t]?['\"]?origin\b|\$_SERVER\[\\?['\"]HTTP_ORIGIN|\$http_origin)"
                r"|\bcors\([ \t]?\{(?=[^{}\n]{0,200}\bcredentials:[ \t]?true\b)[^{}\n]{0,200}\borigin:[ \t]?true\b", re.I), "any site allowed to read answers"),
    # One that is kept to be run later. In capitals, or it may be a sentence.
    (re.compile(r"(?:=|\breturn\b)[ \t]?\(?(?:(?P<python>r?fr?)|(?P<go>fmt\.Sprintf\())?(?P<quote>\"\"\"|\'\'\'|[\"'`])"
                r"(?=[ \t]?(?:SELECT[ \t][^\n]{0,1000}[ \t]FROM|INSERT[ \t]INTO|UPDATE[ \t][^\n]{0,1000}[ \t]SET|DELETE[ \t]FROM)[ \t])"
                r"(?(go)(?:(?!(?P=quote))[^\n]){0,1000}%[sdvq]|(?:(?!(?P=quote))[^\n]){0,1000}"
                r"(?:(?(python)(?<!\{)\{(?!\{)|[$#]\{)|(?P=quote)[ \t]?(?:\+(?![ \t]*(?:$|[\"'`]))|%[ \t(]|\.format\(|\.[ \t]?\$|r?f[\"'])))"
                r"|^[ \t]*(?:\$[\w>\[\]'-]{1,80}[ \t]?\.?=|return)[ \t]?\"(?:SELECT[ \t][^\"\n]{0,1000}[ \t]FROM|INSERT[ \t]INTO|UPDATE[ \t][^\"\n]{0,1000}[ \t]SET|DELETE[ \t]FROM)"
                r"[ \t][^\"\n]{0,1000}\$[a-z_]"), "SQL built from strings"),
    # A test such as `alg == "none"` refuses such a token.
    (re.compile(rf"""\b(?:verify_(?:signature|exp)|RequireSignedTokens|ValidateLifetime)['"]?\]?{_SPACE}(?::|=>|=){_SPACE}[Ff]alse\b"""
                rf"""|(?:\b(?:alg|algorithms)|\bjwt\.(?:sign|encode)\([^\n]{{0,200}}\balgorithm)['"]?\]?{_SPACE}(?::|=>|=){_SPACE}(?:\[[^\]\n]{{0,200}})?['"][Nn]one['"]"""
                rf"""|\bignoreExpiration['"]?{_SPACE}[:=]{_SPACE}true\b|\.ParseUnverified\(|\bUnsafeAllowNoneSignatureType\b"""
                r"|\bJWT\.decode[ (][^,\n]{1,100},[^,\n]{1,100},[ \t]?false\b"), "token accepted without a check"),
    (re.compile(rf"@csrf[._]exempt\b|@method_decorator\(csrf_exempt\b|\ballow_forgery_protection{_SPACE}={_SPACE}false\b|(?<!def )\bcsrf_exempt\(|\bWTF_CSRF_ENABLED['\"]?\]?{_SPACE}[:=]{_SPACE}False\b|\bcsrf(?:\(\))?\.(?:disable|exempt)\("
                r"|\bcsrf\(\w{1,40}(?:::|[ \t]?[-=]>[ \t]?\w{1,40}\.)disable\b|\bcsrf[ \t]?\{[ \t]?(?:it\.)?disable\(|\bskip_before_action[ (]:verify_authenticity_token\b"
                r"|\bskip_forgery_protection\b|[\[,][ \t]?IgnoreAntiforgeryToken\b"), "cross-site request check turned off"),
    # A name in capitals is a constant.
    (re.compile(rf"(?<!def )\brender_template_string\((?!{_FIXED}|{_FIXED_COMMAND}|[ \t]?[A-Z][A-Z0-9_]{{0,60}}[ \t]?[,)]|\s*$)"
                r"|\bTemplate\(r?f['\"]"), "template built from text"),
    # The random number is part of what the name is given, not of a condition.
    (re.compile(rf"""(?<!\bif )(?<!\bnot )(?<!\bwhile )(?<!\? )\b\w{{0,40}}(?:token|secret|password|passwd|nonce|(?<![a-z])otp|session_?id|api_?key)['"]?\]?{_SPACE}(?::[ \t]?\w{{1,20}}[ \t]?(?==))?(?::=|(?:[+.]|\|\||\?\?)?=(?!>[^\n]{{0,120}}(?:\bMath\.|(?-i:\bRandom)(?:\(|\.(?:Shared\.)?next)))|:)(?!=)(?![ \t]?[\w.|\[\]?]{{1,40}}\))"""
                r"(?:(?!['\"}][ \t]\w{1,30}=[{$]|&\w{1,20}=)[^\n;,<]|\([ \t]?['\"][^'\"\n]{0,40}['\"],){0,120}?(?:\bMath\.random\(|\brandom\.(?:randint|randrange|random|getrandbits|randbytes)\("
                r"|\brandom\.(?:choices?|sample)\([^\n]{0,60}?(?:string\.|ascii|digits|letters|alphabet|chars|['\"]\w{10})"
                r"|\brand\.Int(?:n|31n?|63n?|32n|64n)\(|\bThreadLocalRandom\.current\(\)\.next|\bRandom\([^()\n]{0,40}\)\.next|(?-i:\bRandom)\.(?:Shared\.)?(?:next|rand\()|(?<![\w.:>])(?:mt_rand|rand|uniqid)\()(?!\)[ \t]?[<>])", re.I), "secret from a guessable random"),
    (re.compile(r"(?:(?<!def )(?<!function )(?<!func )(?<!def self\.)\b(?:md5|sha1)\((?!\w{1,30}[ \t]\w{1,30}[ \t]?[,)]|\w{1,30}\??:)|\b(?:hashlib\.new|crypto\.hash|(?<![.>:])hash)\(['\"](?:md5|sha1)['\"],"
                r"|\bDigestUtils\.(?:md5|sha1?)(?:Digest)?(?:As)?(?:Hex)?\(|\b(?:md5|sha1)\.(?:Sum|HashData|convert)\(|\b(?:md5|sha1)\w{0,30}(?:(?:\.Create)?\(\))?\.ComputeHash\("
                r"|\bcreateHash\(['\"](?:md5|sha1)['\"]\)\.update\(|\bDigest::(?:MD5|SHA1)\.\w{1,20}[ (])[^;\n]{0,60}?passw", re.I),
     "password hashed with MD5 or SHA-1"),
    (re.compile(rf"\b(?:(?:[rR]edirect(?:_to|Response)?|sendRedirect|HttpResponse(?:Permanent)?Redirect|RedirectResponse|redirect\(\)->(?:to|away)|Redirect::(?:to|away))(?:\(|(?<=_to) )[ \t]?(?:(?:\d{{3}}|http\.Status\w{{1,30}}),[ \t]?|w,[ \t]?(?:r|req),[ \t]?)?{_AS_ADDRESS}"
                rf"|header\([ \t]?['\"][lL]ocation:[ \t]?(?:['\"][ \t]?\.[ \t]?|\{{)?{_FROM_REQUEST})"), "redirect to an address from the request"),
    (re.compile(r"\b(?:(?:(?<![.\w])|(?<=\bwindow\.)|(?<=\bglobalThis\.)|(?<=\bundici\.))fetch|undici\.request|(?<![.\w])https?\.(?:get|request)|axios(?:\.(?:get|post|put|request|head))?|got(?:\.(?:get|post))?|requests\.(?:get|post|put|head)|httpx\.(?:get|post)|urlopen|http\.Get|file_get_contents"
                rf"|curl_init|Net::HTTP\.get(?:_response)?|URI\.open|Http::(?:\w{{1,30}}\([^()\n]{{0,60}}\)->){{0,4}}(?:get|post|put|patch|head|delete))\([ \t]?{_AS_ADDRESS}|\b(?:HTTParty|Faraday|RestClient)\.(?:get|post|put|head)[ (][ \t]?{_AS_ADDRESS}"
                # The address after something else.
                rf"|\baxios(?:\.request)?\([ \t]?\{{[^{{}}\n]{{0,200}}?\burl:[ \t]?{_AS_ADDRESS}|\b(?:requests|httpx)\.request\((?:['\"]\w{{1,10}}['\"]|[\w.]{{1,40}}),[ \t]?{_AS_ADDRESS}"
                rf"|\bcurl_setopt\([^,\n]{{1,40}},[ \t]?CURLOPT_URL,[ \t]?{_AS_ADDRESS}"), "address from the request is fetched"),
    # What takes the folders out of the name, or keeps it below one, is in
    # between; or the value is the name of a download. The server itself picks
    # the path of an upload.
    (re.compile(rf"(?:{_NO_METHOD}(?:open(?=\()|fopen|readfile|(?:include|require)(?:_once)?(?=[^\n,;]{{0,160}}\$(?:[_{{]|request->))|send_file|FileResponse)|\b(?:sendFile|readFile(?:Sync)?|createReadStream|unlink(?:Sync)?|os\.(?:Open|ReadFile)|http\.ServeFile|c\.File|(?:c\.FileAttachment|response\(\)->(?:download|file)|Storage::(?:disk\([^()\n]{{0,40}}\)->)?(?:get|download|delete))"
                # A comma before any value of the request: it is the name or a header.
                r"(?=\((?!(?:(?!\$request->|\$_|\bc\.(?:Query|Param|PostForm)\()[^,()\n]|\((?:(?!\$request->|\$_|\bc\.(?:Query|Param|PostForm)\()[^()\n]){0,60}\)){1,100},))"
                rf"|new File(?:(?:In|Out)putStream|Reader|Writer)?(?=\([^;\n]{{0,200}}\.getParameter\()(?![^;\n]{{0,200}}(?:\)\.getName\(|\(['\"]append['\"]))"
                rf"|File\.(?:read|open|ReadAllText|ReadAllBytes))|\.download(?!\((?!(?:req|request|ctx)\.)[\w.]{{1,60}},))[ (](?![^\n]{{0,200}}(?:\broot:|,[ \t]?\{{(?:[^{{}}\n]{{0,80}},)? ?root ?[,}}]))(?:(?!basename|\bpath\.Base\(|filepath\.Base|secure_filename|safe_join|\b[gG]et(?:File)?Name\((?!\))|name[:=]|as_attachment=|disposition:)(?:(?<=\w)(?<!function)\(\)|[^\n;)])){{0,120}}?"
                rf"{_FROM_REQUEST}(?!(?:\w{{1,40}}\]\[:)?\w{{1,40}}\]\.(?:path|tempfile)\b)"),
     "file path from the request"),
)
_EVAL_EXEC_RE = re.compile(rf"{_NO_METHOD}(?:eval|exec)\s*\(|\bnew[ \t]Function\(")
_SILENT_EXCEPT_PASS_RE = re.compile(r"^\s*except\s*:\s*pass\b")
_BARE_EXCEPT_RE = re.compile(r"^\s*except\s*:\s*(?:#.*)?$")
_PASS_ONLY_RE = re.compile(r"^\s*pass\s*(?:#.*)?$")
_GAP = r"\s{0,200}"
# Ways to drop any error, searched in added lines that follow each other. A
# comment inside says why, so such a block is not one of them.
_SILENT_BLOCKS = (
    (re.compile(rf"^[ \t]*except[ \t]+(?:Base)?Exception(?:[ \t]+as[ \t]+\w+)?[ \t]*:(?:[ \t]*#[^\n]*)?{_GAP}(?:pass\b|\.\.\.)"
                r"|\bsuppress\((?:Base)?Exception\)", re.M), "except: pass"),
    # `flow.catch { }` is Kotlin and Swift.
    (re.compile(rf"(?:(?<!\.)\bcatch\b{_GAP}(?:\([^()\n]{{0,300}}\){_GAP})?|\.catch{_GAP})\{{{_GAP}\}}"), "empty catch block"),
    (re.compile(rf"\.catch[ \t]?\({_GAP}(?:async\b{_GAP})?(?:function\b[ \w$]{{0,80}})?(?:\([^()\n]{{0,200}}\)|[\w$]{{1,80}})"
                rf"(?::[ \t]?(?:void|any|undefined|Promise<void>))?{_GAP}(?:=>{_GAP})?\{{{_GAP}\}}"), "empty promise catch"),
    (re.compile(rf"\brescue[ \t]+nil\b|^[ \t]*rescue(?:[ \t]+(?:StandardError|Exception))?(?:[ \t]*=>[ \t]*\w+)?[ \t]*\n{_GAP}(?:nil{_GAP})?end\b", re.M),
     "rescue of any error into nothing"),
)
# Not `/* why */ f()`, `#  define` or `#[Pure] function f()`, which hold code.
_COMMENT_LINE = re.compile(r"\s*(?://|#(?=\s)(?!\s*define\b)|\*\s(?!.*\*/))")


def shown(text, limit=80):
    """The first LIMIT characters of a line of text, each secret that starts
    in them replaced by its kind. The cut is made in the line as it was, so
    that hiding a secret brings no other text into view."""
    text, out, at = text.strip(), "", 0
    for start, end, kind in sorted((*found.span(), kind) for pat, kind in _SECRET_PATTERNS
                                   for found in pat.finditer(text)):
        if start >= limit:
            break
        if start >= at:
            out += f"{text[at:start]}[{kind}]"
        at = max(at, _SECRET_REST.match(text, end).end())
        if text.startswith("-----BEGIN", start):
            at = _KEY_REST.match(text, end).end()
    return out + text[at:limit]


def _without_values(text):
    """TEXT with each password or key that is written into it left out, also
    where the same one stands again in the part that a snippet can show."""
    values = set()

    def hide(m):
        value = m["value"]
        if (_NO_VALUE.search(value) or not (re.search(r"\d", value) and re.search(r"[A-Za-z]", value))
                or len(value) < 16 and not m["password"]):
            return m[0]
        values.add(value)
        return f"{m[0][:m.start('value') - m.start()]}[value]{m['quote']}"
    text = _NAMED_VALUE.sub(hide, text)
    start, rest = text[:3000], text[3000:]
    for value in sorted(values, key=len, reverse=True):
        start = start.replace(value, "[value]")
    return start + rest


def classify_domains(paths):
    """Return {pass_name: [matching paths]} for Payments, Migrations, Dependencies, Interface."""
    found = {"Payments": [], "Migrations": [], "Dependencies": [], "Interface": []}
    for path in paths:
        low = path.lower()
        name = low.rsplit("/", 1)[-1]
        if any(tok in low for tok in _PAYMENTS_TOKENS):
            found["Payments"].append(path)
        if (any(m in low for m in _MIGRATION_MARKERS) or low.endswith(".sql")
                or "liquibase" in low):
            found["Migrations"].append(path)
        if (name in _DEP_NAMES or name.startswith(("requirements", "pipfile"))
                or low.endswith(".csproj")):
            found["Dependencies"].append(path)
        if low.endswith(_UI_EXTS) and not low.endswith((".min.css", ".min.html")):
            found["Interface"].append(path)
    return {k: v for k, v in found.items() if v}


def _collect_changes(root, base, head, include_worktree, git, raw):
    """Return (paths, untracked, full_diff, error_problem)."""
    def patch(*revisions):
        # Read as bytes, since a lone carriage return would come as the end of
        # a line there, and what follows it as a line that git wrote.
        return raw(["-C", str(root), *_PATCH_DIFF, "-M", *revisions]).decode("utf-8", "replace").replace("\r\n", "\n")

    if not include_worktree:
        paths, prob = fast_path.changed_paths(lambda args: git(["-C", str(root), *args]), base, head)
        if prob:
            return None, None, None, prob.replace("fast-path:", f"{LABEL}:", 1)
        try:
            full_diff = patch(f"{base}...{head}")
        except cli.CLI_FAILURES as err:
            return None, None, None, f"{LABEL}: git diff failed: {cli.detail(err)}"
        return paths, [], full_diff, None

    try:
        merge_base = git(["-C", str(root), "merge-base", base, "HEAD"]).stdout.strip() or base
    except cli.CLI_FAILURES as err:
        return None, None, None, f"{LABEL}: git merge-base {base} HEAD failed: {cli.detail(err)}"

    try:
        tracked_out = git(["-C", str(root), "diff", "--name-only", "--no-renames", "-z", merge_base]).stdout
        untracked_out = git(["-C", str(root), "ls-files", "--others", "--exclude-standard", "-z"]).stdout
        full_diff = patch(merge_base)
    except cli.CLI_FAILURES as err:
        return None, None, None, f"{LABEL}: git diff failed: {cli.detail(err)}"

    tracked = [p for p in tracked_out.split("\0") if p]
    untracked = [p for p in untracked_out.split("\0") if p]
    paths = sorted(set(tracked + untracked))
    return paths, untracked, full_diff, None


# A heading that only names the section; `## Decision: use X` decides.
_BARE_DECISION = re.compile(r"##\s+decisions?(?:\s+outcome)?\W*", re.IGNORECASE)


def _decisions(text):
    """The lines of each `## Decision…` section of an ADR that says
    something, its heading first and blank lines left out."""
    found, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().lower().startswith("decision")
            if inside:
                found.append([])
        if inside and line.strip():
            found[-1].append(line.rstrip())
    return [section for section in found if len(section) > 1 or not _BARE_DECISION.fullmatch(section[0])]


def _check_adr_rewrites(root, base, head, include_worktree, untracked, raw):
    """A problem for each ADR of the base that lost a Decision section, word
    for word: edited, also under a new name, or gone. What is added beside
    those sections rewrites nothing."""
    def now(rel):
        return text_of((Path(root) / rel).read_bytes() if include_worktree else shown(head, rel))

    def shown(ref, rel):
        return raw(["-C", str(root), "show", f"{ref}:./{rel}"])

    def text_of(data):
        text = _text(data)
        if text is None:
            raise OSError("not a text file")
        return text

    def is_adr(rel):
        return Path(rel).parts[:2] == ("docs", "adr") and kp.adr_file_number(Path(rel).name)

    def held(text, places):
        """True when an ADR in PLACES is TEXT, or has each of its decisions.
        One that cannot be read counts only when no other does."""
        wanted, unread = _decisions(text), None
        for rel in places:
            try:
                new = now(rel)
            except failures as err:
                unread = unread or err
                continue
            there = _decisions(new)
            if new == text or wanted and all(section in there for section in wanted):
                return True
        if unread:
            raise unread
        return False

    never = "(ADRs are never rewritten — supersede instead)"
    failures = (OSError, UnicodeDecodeError, *cli.CLI_FAILURES)
    try:
        fork = raw(["-C", str(root), "merge-base", base, head]).decode().strip()
        fields = iter(os.fsdecode(raw(["-C", str(root), "diff", "--name-status", "-z", "-M", "--relative", fork,
                                       *([] if include_worktree else [head])])).split("\0"))
    except failures as err:
        return [f"{LABEL}: ADR check failed: {cli.detail(err)}"]
    changed, added = [], [rel for rel in untracked if is_adr(rel)]
    for status in fields:
        if not status:
            break
        old = next(fields)
        new = next(fields) if status[0] in "RC" else old
        if new != old or status[0] == "A":
            added += [new] if is_adr(new) else []
        if status[0] not in "AC" and is_adr(old):
            changed.append((old, None if status[0] == "D" else new))
    problems = []
    for old, new in changed:
        try:
            text = text_of(shown(fork, old))
            # An edited ADR answers for itself; one that left its name may
            # stand in any new file, whichever git took for its copy.
            places = [new] if new == old else [*([new] if new else []), *added]
            if (new and not _decisions(text)) or held(text, places):
                continue
            problems.append(f"{LABEL}: {new} modifies existing ## Decision section {never}" if new
                            else f"{LABEL}: {old} is removed {never}")
        except failures as err:
            problems.append(f"{LABEL}: {old} cannot be compared: {cli.detail(err)}")
    return problems


def _words(text):
    return set(re.findall(r"[^\W_]+", text.lower()))


def _is_everything(domain):
    """Whether DOMAIN, in lower case, is a way to write `all`, such as `**`."""
    words = _words(domain)
    return "all" in words and words <= {"all", "files", "code", "paths", "changes", "domains"} or (
        "*" in domain and not domain.strip("*/."))


# A status that says on purpose that an entry does not hold.
_NOT_IN_FORCE = {"deprecated", "retired", "superseded", "draft", "proposed", "disabled", "off"}


def _load_standards(root, paths, own):
    """(standards that apply to PATHS, those of other domains, entries left
    out, why nothing could be read or None). A standard applies when it names
    no domain or all of them, or when a path holds every word of one of its
    domains, which are a list or a text with commas, `|`, `;` or ` / `. A repo
    without docs/standards.json has none. OWN holds the names of PATHS from ROOT."""
    rel = "docs/standards.json"
    text, problem = cli.read_file(Path(root) / rel, rel, str)
    if text is None:
        closed = kp.refused(Path(root) / "docs", listing=False)
        return [], [], [], problem or (f"cannot read {rel}: {closed}" if closed else None)
    try:
        data = json.loads(text.removeprefix("\ufeff"))
    except (ValueError, RecursionError) as err:
        return [], [], [], f"{rel} is not valid JSON: {err}"
    if isinstance(data, dict):
        data = data.get("standards")
    if not isinstance(data, list):
        return [], [], [], f'{rel} is not a list, and has no "standards" list'
    touched = [_words(path) for path in paths]
    # The domains of this pipeline go by folder.
    if any(path.startswith(("skills/", "docs/")) for path in own):
        touched.append({"pipeline", "docs"})
    if any(path.startswith("evals/") for path in own):
        touched.append({"eval"})
    applies, others, left_out = [], [], []
    for number, item in enumerate(data, 1):
        entry = item if isinstance(item, dict) else {}
        name = entry.get("id") or entry.get("slug")
        status = str(entry.get("status", "")).lower()
        if status not in ("enforced", "advisory"):
            if status not in _NOT_IN_FORCE:
                left_out.append((" ".join(str(name or "").split()) or f"entry {number}")[:80])
            continue
        given = entry.get("domain")
        given = given if isinstance(given, list) else [given or ""]
        domains = [part.strip().lower() for domain in given for part in re.split(r"[,|;]| / ", str(domain)) if part.strip()] or ["all"]
        wanted = [words for words in map(_words, domains) if words]
        fits = any(map(_is_everything, domains)) or any(need <= words for need in wanted for words in touched)
        (applies if fits else others).append({
            "id": name,
            "status": status,
            "domain": ", ".join(domains),
            "statement": entry.get("statement") or entry.get("text", ""),
        })
    return applies, others, left_out, None


def _header_path(field):
    """The path in a `--- `/`+++ ` header field, without its a/ or b/ prefix.

    git C-quotes a name holding non-ASCII, quote or control bytes, and ends
    a name that holds a space with a tab."""
    field = field.removesuffix("\t")
    if field.startswith('"'):
        def unescape(match):
            code = match.group(1)
            if len(code) == 3:
                return bytes([int(code, 8)])
            return _C_ESCAPE_CHARS.get(code, code)
        field = _C_ESCAPE.sub(unescape, field[1:-1].encode("utf-8")).decode("utf-8", "replace")
    return field[2:]


def _scan_diff(diff_text, sign):
    """Yield (current_file, line_text, hunk number, line number) for each hunk line starting with sign ("+" or "-").

    Headers are read only outside hunks, so a content line that looks like
    one (`++ b/x` added) stays content. A line with carriage returns in it is
    yielded in the parts between them."""
    cur, in_hunk, header, hunk, number = None, False, sign * 3 + " ", 0, 0
    place = re.compile(rf" [{sign}](\d+)")
    for line in diff_text.split("\n"):
        if line.startswith("diff --git "):
            cur, in_hunk = None, False
        elif line.startswith("@@ "):
            in_hunk = True
            hunk += 1
            number = int(place.search(line)[1])
        elif in_hunk:
            if line.startswith(sign):
                for text in line[1:].split("\r"):
                    yield cur, text, hunk, number
                number += 1
        elif line.startswith(header):
            cur = _header_path(line[4:])


def _text(data):
    """The text of a file's bytes, None for a binary file: UTF-16 by its byte
    order mark, else UTF-8, else, with no NUL in it, Latin-1."""
    if data.startswith(_UTF16):
        text = data.decode("utf-16", "replace")
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            if b"\0" in data:
                return None
            text = data.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _printable(text):
    """TEXT that may name a file whose name is not UTF-8."""
    return os.fsencode(text).decode("utf-8", "replace")


def _hidden_lines(root, base, head, include_worktree, untracked, raw):
    """([(file path, added line, line number)], [why a file was not read]) of the text
    files a diff says nothing of: UTF-16, which git takes for binary, and
    files marked `-diff`; and of those whose name is not UTF-8. RAW runs git
    and returns its bytes."""
    in_repo = ["-C", str(root)]
    found, unread = [], []

    def blobs(ref, rels):
        """{path: (size, reader)} of the regular files among RELS in REF."""
        files = {}
        for at in range(0, len(rels), 200):
            for entry in raw([*in_repo, "--literal-pathspecs", "ls-tree", "-l", "-z", "--full-tree", ref, "--",
                              *rels[at:at + 200]]).split(b"\0"):
                facts, _, name = entry.partition(b"\t")
                if facts.startswith(b"100"):
                    _, _, sha, size = facts.split()
                    files[os.fsdecode(name)] = (int(size), lambda sha=sha: raw([*in_repo, "cat-file", "blob", sha.decode()]))
        return files

    def on_disk(path):
        if path.is_symlink() or not path.is_file():
            return None
        return path.stat().st_size, path.read_bytes

    def lines(file):
        """{number: line} of the lines of FILE that say something, None when
        it is too large."""
        size, read = file or (0, bytes)
        if size > HIDDEN_LIMIT:
            return None
        return {number: line for number, line in enumerate((_text(read()) or "").split("\n"), 1) if line.strip()}

    def scan(name, now, before=lambda: None):
        added = lines(now)
        if added is None:
            unread.append(f"secrets not scanned: {_printable(name)} is over {HIDDEN_LIMIT} bytes")
        elif added:
            known = lines(before())
            if known is None:
                unread.append(f"secrets not scanned: {_printable(name)} was over {HIDDEN_LIMIT} bytes before")
            else:
                known = set(known.values())
                found.extend((_printable(name), line, number) for number, line in added.items() if line not in known)

    fork = raw([*in_repo, "merge-base", base, head]).decode().strip()
    # Without the filter, a file only taken out of git is listed and is on disk.
    fields = iter(os.fsdecode(raw([
        *in_repo, "diff", "--numstat", "-z", "-M", "--diff-filter=d", "--no-relative", fork,
        *([] if include_worktree else [head])])).split("\0"))
    renamed = {}
    for field in fields:
        if not field:
            break
        added, _, name = field.split("\t", 2)
        old, new = (name, name) if name else (next(fields), next(fields))  # a rename: two names follow
        if added == "-":
            renamed[new] = old
    if renamed and include_worktree:
        top = Path(os.fsdecode(raw([*in_repo, "rev-parse", "--show-toplevel"]).rstrip(b"\n")))
        files = {new: on_disk(top / new) for new in renamed}
    else:
        files = blobs(head, list(renamed))
    for new, file in files.items():
        scan(new, file, lambda old=renamed[new]: blobs(fork, [old]).get(old))
    for rel in untracked:
        if _is_utf16(Path(root) / rel):
            scan(rel, on_disk(Path(root) / rel))
    if any("\ufffd" in rel for rel in untracked):
        for rel in os.fsdecode(raw([*in_repo, "ls-files", "--others", "--exclude-standard", "-z"])).split("\0"):
            if rel and _printable(rel) != rel:
                scan(rel, on_disk(Path(root) / rel))
    return found, unread


def _is_utf16(path):
    if not path.is_file():
        return False
    try:
        with open(path, "rb") as file:
            return file.read(2) in _UTF16
    except OSError:
        return False


def _skips_a_test(path, line):
    """True when LINE of a test file at PATH turns a test off."""
    if path.lower().endswith(_SOURCE_SKIP_EXTS) or not (
            _TEST_FILE.search(path) or spec_lint.CODE_TEST_PATH.search(path)):
        return False
    skip = next((skip for name, skip in _SKIP_TEST if name.search(path)), _ANY_SKIP)
    return bool(skip.search(line))


def _own_copy(path):
    """The folder around PATH that `npx skills add` puts this plugin's tools
    in, whose patterns match themselves, or None."""
    folders = path.split("/")[:-1]
    if lean_markers.OWN_COPY not in folders:
        return None
    return "/".join(folders[:folders.index(lean_markers.OWN_COPY) + 1])


def _iter_added_lines(root, diff_text, untracked, unread):
    """Yield (file_path, line_text, hunk number, line number) across tracked
    diff additions and untracked text files, whose hunk is 0: the lines of one
    hunk in a file follow each other. Why one was not read is added to
    UNREAD."""
    yield from _scan_diff(diff_text, "+")
    for rel in untracked:
        p = Path(root) / rel
        if not p.is_file():
            continue
        try:
            text = None if _is_utf16(p) else _text(p.read_bytes())  # else _hidden_lines has it
        except OSError as err:
            unread.append(f"not scanned: {rel} cannot be read: {err}")
            continue
        if text is None:
            continue
        for number, line in enumerate(text.split("\n"), 1):  # as _scan_diff splits a diff
            yield rel, line, 0, number


def _bare(line):
    return line.replace("\ufeff", "").strip()


def _uncommented(text):
    """TEXT without `//` lines and without `/*` and `<!--` comments. One with
    no end runs on into lines that did not change; a `/*` right after a word,
    a quote or the like is none, as in `image/*`."""
    text = re.sub(r"(?m)^[ \t]*//.*", "", text)
    for start, end in (("/*", "*/"), ("<!--", "-->")):
        first, *rest = text.split(start)
        kept = [first]
        for part in rest:
            if end in part:
                kept.append(part.split(end, 1)[1])
            elif start == "<!--" or kept[-1][-1:] in ("", "{", "}", ";", ">") or kept[-1][-1:].isspace():
                break
            else:
                kept.append(start + part)
        text = "".join(kept)
    return text


def _table_name(name):
    """(table, schema or "") of a table's NAME, as two spellings compare."""
    schema, _, table = re.sub(r'["`\[\]]', "", name).lower().rpartition(".")
    return table, schema


def _add_tables(tables, names):
    """Put the tables of NAMES into TABLES, {table: schemas}."""
    for name in names:
        table, schema = _table_name(name)
        tables.setdefault(table, set()).add(schema)


def _rows_changed(text, end=None):
    """The names of the tables whose rows TEXT changes before END."""
    end = len(text) if end is None else end
    names, at = [], 0
    while match := _ROWS_CHANGED.search(text, at, end):
        truncated = match[0][:8].upper() == "TRUNCATE"
        while match:
            names.append(match[1])
            at = match.end()
            match = truncated and _ALSO_TRUNCATED.match(text, match.end(), end)
    return names


def _is_new(match, new):
    """Whether the table that MATCH names is one of NEW, {table: schemas}. One
    written without its schema is taken for the one of that name."""
    table, schema = _table_name(match[1]) if match and match[1] else ("", "")
    schemas = new.get(table, ())
    return schema in schemas or bool(schemas) and (not schema or "" in schemas)


def _sql_text(match):
    """What stands for a quote or a comment of SQL while it is split: a `;` in
    quotes ends no statement, a `,` there comes before no other change of the
    table, and Drizzle's breakpoint ends a statement."""
    text = match[0]
    if text[0] in "'\"":
        text = text.replace(";", " ")
        return text if _ALTER_TABLE.search(text) else text.replace(",", " ")  # SQL that is run from a text
    if text.startswith("/*!"):  # MySQL runs this
        return text[3:].removesuffix("*/")
    return ";" if text.startswith("--> statement-breakpoint") else " "


def _forward(block):
    """The lines of BLOCK, of a migration in code, without comments and
    without the part that takes the migration back, which ends at a line that
    is indented no more than its first one."""
    kept, down, until, braces = [], None, None, False
    for line in block.split("\n"):
        text = line.strip()
        if until:
            if text.startswith(until) or until in _CODE_QUOTES and text.count(until) % 2:
                until = None
            continue
        if not text or text[0] == "#" or _COMMENT_LINE.match(line):
            continue
        indent = len(line) - len(line.lstrip())
        if down is None or not (indent > down or text[0] in "{)" or _CODE_SIGNATURE_END.match(text) or braces and text[0] != "}"):
            down, braces = indent if _CODE_DOWN.match(line) else None, False
        if down is None:
            kept.append(_CODE_HELPER.sub(r"\1", line))
            continue
        # Between braces a string may begin at column 0; only `}` ends them.
        braces = braces or indent <= down and text[-1] == "{"
        heredoc = _CODE_HEREDOC.search(line)
        until = heredoc[1] if heredoc else next((quote for quote in _CODE_QUOTES if line.count(quote) % 2), None)
    return "\n".join(kept)


def _call_text(text, at):
    """The arguments of the call whose name ends at AT of TEXT."""
    if text[at] == "(":
        depth = 0
        for mark in re.finditer(r"[()]", text[at:at + 600]):
            depth += 1 if mark[0] == "(" else -1
            if not depth:
                return text[at:at + mark.end()]
    return _CODE_ARGS.match(text, at)[0]


def _state_spans(text):
    """(start, end) of each `state_operations=[...]` of TEXT."""
    spans, at = [], 0
    while state := _CODE_STATE.search(text, at):
        depth, at = 0, len(text)
        for mark in _SQUARE.finditer(text, state.end()):
            depth += 1 if mark[0] == "[" else -1
            if not depth:
                at = mark.end()
                break
        spans.append((state.start(), at))
    return spans


def _block_hazards(text, new, changed):
    """The hazards in TEXT that stand inside the block of a table. NEW are the
    tables that the migration makes, CHANGED where rows are first changed."""
    found, at = [], 0
    while block := _CODE_BLOCK.search(text, at):
        at = block.end()
        table, name = (block[1], block[2]) if block[1] else (block[3], block[4])
        # It ends at the line that is indented no more than its first one, or
        # where the chain or the migration goes on to another table.
        first = text[text.rfind("\n", 0, block.start()) + 1:block.start() + 1]
        end = re.compile(rf"\n[ \t]{{0,{len(first) - len(first.lstrip())}}}(?![ \t])|\.(?:createTable|alterTable|table)\(|\b(?:create|change)_table\b").search(text, at)
        inside = text[at:end.start() if end else len(text)]
        at += len(inside)
        if table.lower() in new:
            continue
        for call in re.split(rf"\b{name}(?=\s{{0,99}}\.\s?\w)", inside)[1:]:
            required, altered = _CODE_BLOCK_NOT_NULL.search(call), _CODE_BLOCK_ALTERED.search(call)
            if _CODE_BLOCK_INDEX.search(call) and not _CODE_CONCURRENT.search(call):
                found.append("CREATE INDEX without CONCURRENTLY")
            if altered:
                found.append("a column type change can rewrite the table")
            refused = (re.match(r"\s*\.(?:dropNullable\(|change_null\b)", call)
                       and not re.search(r",\s*(?:true\b|false\s*,)", call)) or required and altered
            if refused:
                found += [] if changed and changed.start() < block.start() else ["SET NOT NULL fails on rows that hold NULL"]
            elif required and not _CODE_BLOCK_FILLED.search(call) and not _CODE_BLOCK_KEPT.match(call):
                found.append("ADD COLUMN NOT NULL without DEFAULT")
    return found


def _code_hazards(text, new):
    """The hazards in TEXT, the forward part of a migration in code, that it
    writes as calls. NEW are the tables that the migration makes."""
    found = [label for pattern, label in _CODE_CHANGES for _ in pattern.findall(text)]
    states = _state_spans(text)
    changed = _CODE_ROWS_CHANGED.search(text)
    found += _block_hazards(text, new, changed)
    for call in _CODE_CALL.finditer(text):
        args = _call_text(text, call.end())
        table = _CODE_NAME.match(args)
        if call["index"]:
            while states and states[0][1] <= call.start():
                states.pop(0)
            if states and states[0][0] < call.start():
                continue
            if text[call.end()] == " ":
                args = _CODE_INDEX_ARGS.match(text[call.end():call.end() + 1200])[0]
            table = (_CODE_INDEXED.match(args) if call["index"] in ("add_index", "addIndex")
                     else _CODE_INDEXED_BY_NAME.search(args) or _CODE_INDEXED_SECOND.match(args))
            if not _CODE_CONCURRENT.search(args) and not (table and table[1].lower() in new):
                found.append("CREATE INDEX without CONCURRENTLY")
            continue
        refused = _CODE_NULL_REFUSED.search(args) if call["null"] else _CODE_NOT_NULL.search(args)
        if call["alter"]:
            found += [label for word, label in (("new_column_name", "RENAME breaks code that uses the old name"), ("type_", "a column type change can rewrite the table"))
                      if re.search(rf"\b{word}\s*=", args)]
        if not refused or table and table[1].lower() in new:
            continue
        if call["add"]:
            found += [] if _CODE_FILLED.search(args) else ["ADD COLUMN NOT NULL without DEFAULT"]
        elif not changed or changed.start() > call.start():
            found.append("SET NOT NULL fails on rows that hold NULL")
    return found


def _migration_hazards(blocks, sql):
    """The hazards in BLOCKS, the runs of added lines of one migration. SQL is
    read by statement, without its comments; other code line by line, and
    then for the calls of a framework."""
    code = [] if sql else [_forward(block) for block in blocks]
    created = {(name or model).lower() for text in code for name, model in _CODE_NEW_TABLE.findall(text)}
    found = [label for text in code for label in _code_hazards(text, created)]
    new = {}  # the tables made so far, which have no rows and no users yet
    changed_rows = {}  # those whose rows were changed so far
    filled = set()  # (table, column) of the columns added with a value
    for text in (text for block in blocks for text in (
            _STATEMENT_END.split(_SQL_QUOTE_OR_COMMENT.sub(_sql_text, block)) if sql else block.split("\n"))):
        for pattern, label in _MIGRATION_BAD:
            found += [label] * len(pattern.findall(text))
        found += ["CREATE INDEX without CONCURRENTLY" for index in _CREATE_INDEX.split(text)[1:]
                  if not _is_new(_INDEXED.search(index), new)]
        found += ["DELETE FROM without WHERE" for rows in _DELETE.split(text)[1:] if not _WHERE.search(rows)]
        table = _ALTER_TABLE.search(text)
        made = _CREATE_TABLE.findall(text) if sql else []
        _add_tables(changed_rows, _rows_changed(text, table.start() if table else None))
        if _is_new(table, new):
            made += _RENAME_TABLE.findall(text)
        else:
            added = [match for match in _ADD_COLUMN.finditer(text) if table or not match["short"]]
            for match, end in zip(added, [match.start() for match in added[1:]] + [len(text)]):
                column = _NEXT_CHANGE.split(text[match.end():end], maxsplit=1)[0]
                name = _ADDED_NAME.match(column)
                column = _COLUMN_NAME.sub("", _QUOTED.sub("''", column))
                if _FILLED.search(column):
                    if table and name:
                        filled.add((_table_name(table[1])[0], _table_name(name[1])[0]))
                elif _NOT_NULL.search(column):
                    found.append("ADD COLUMN NOT NULL without DEFAULT")
            if table and not _is_new(table, changed_rows):
                found += ["SET NOT NULL fails on rows that hold NULL" for column in _SET_NOT_NULL.findall(text)
                          if (_table_name(table[1])[0], _table_name(column)[0]) not in filled]
            found += ["destructive DROP COLUMN"] * len(_DROP_SHORT.findall(text) if table else ())
            changed = [_table_name(old) == _table_name(name) for old, name in _CHANGE.findall(text)] if table else []
            old_name = bool(table and _RENAME.search(text)) or False in changed
            for renamed in [*(_RENAMED_TABLE.finditer(text) if _RENAME_TABLES.search(text) else ()), *_SP_RENAME.finditer(text)]:
                column = renamed.lastindex == 3
                if not _is_new(("", (renamed[1] or "").rpartition(".")[0]) if column else renamed, new):
                    old_name = True
                elif not column:
                    _add_tables(new, [renamed[2]])
            if old_name:
                found.append("RENAME breaks code that uses the old name")
            if table and (_NEW_TYPE.search(text) or _MODIFY.search(text) or True in changed):
                found.append("a column type change can rewrite the table")
        _add_tables(new, made)
        _add_tables(changed_rows, _rows_changed(text))
    return found


def _signals(texts):
    """Counter of (signal, its text) in TEXTS, each read by itself. The text
    is the word it stands in and its value, so that `alt="a"` is not
    `alt=""`, nor `.a:focus-visible` that of `.b`."""
    found = Counter()
    for sig, pattern in _SIGNAL.items():
        for text in map(str.lower, texts):
            for match in pattern.finditer(text) if sig in text else ():
                before = _WORD_END.split(text[max(0, match.start() - 80):match.start()])[-1]
                found[sig, before + "".join(match[0].split())] += 1
    return found


def _changes(diff_text):
    """Yield (current_file, removed lines, added lines) for each run of
    changed lines, which ends at a line that did not change."""
    cur, in_hunk, header, removed, added = None, False, "-" * 3 + " ", [], []
    for line in diff_text.split("\n"):
        if in_hunk and line[:1] in ("-", "+", "\\"):
            if line[0] != "\\":
                (removed if line[0] == "-" else added).extend(line[1:].split("\r"))
            continue
        if removed:
            yield cur, removed, added
        removed, added = [], []
        if line.startswith("diff --git "):
            cur, in_hunk = None, False
        elif line.startswith("@@ "):
            in_hunk = True
        elif not in_hunk and line.startswith(header):
            cur = _header_path(line[4:])
    if removed:
        yield cur, removed, added


def _dropped_signals(root, diff_text, ui_set, include_worktree, unread, raw):
    """A problem for each removed line that held an accessibility signal
    which the lines in its place, comments aside, do not hold as it was. A
    file taken out of git may still be on disk, as it was: there, the line
    must be gone from the file. Why one was not compared is added to UNREAD."""
    found = []
    for fpath, removed, added in _changes(diff_text) if ui_set else ():
        if fpath not in ui_set:
            continue
        after = _uncommented("\n".join(added))
        # A value may begin on the line below its name.
        lost = _signals(removed) - (_signals([after]) | _signals(after.split("\n")))
        for text in removed if lost else ():
            dropped = next((sig for sig, whole in _signals([text]) if (sig, whole) in lost), None)
            if dropped:
                found.append((fpath, text, dropped))
    kept = {}
    if found and include_worktree:
        top = Path(os.fsdecode(raw(["-C", str(root), "rev-parse", "--show-toplevel"]).rstrip(b"\n")))
        tracked = set(os.fsdecode(raw(["-C", str(root), "ls-files", "-z", "--full-name", ":/"])).split("\0"))
        for fpath in sorted({fpath for fpath, _, _ in found} - tracked):
            try:
                data = (top / fpath).read_bytes() if (top / fpath).is_file() else b""
            except OSError as err:
                unread.append(f"removed interface signals not checked: {fpath} cannot be read: {err}")
                kept[fpath] = None
                continue
            # The diff is read as UTF-8, whatever the file is.
            texts = (_text(data) or "", data.decode("utf-8", "replace"))
            kept[fpath] = {_bare(line) for text in texts for line in text.split("\n")}
    return [f"{LABEL}: interface signal removed in {fpath}: '{dropped}'" for fpath, text, dropped in found
            if fpath not in kept or kept[fpath] is not None and _bare(text) not in kept[fpath]]


def _check_lean_markers(root, head, include_worktree, untracked, lean_lines, git):
    """A problem for each `lean:` marker opened on one of LEAN_LINES, {file:
    added lines}, that names no trigger. Read from the whole file, since a
    marker can run on into lines the diff did not add."""
    if not lean_lines:
        return []
    try:
        # A diff names files from the repo root, ls-files from ROOT.
        top = Path(git(["-C", str(root), "rev-parse", "--show-toplevel"]).stdout.rstrip("\n"))
    except cli.CLI_FAILURES:
        top = Path(root)
    problems = []
    for rel, added in sorted(lean_lines.items()):
        try:
            if include_worktree:
                text = ((Path(root) if rel in untracked else top) / rel).read_text(encoding="utf-8")
            else:
                text = git(["-C", str(root), "show", f"{head}:{rel}"]).stdout
        except (OSError, UnicodeDecodeError, *cli.CLI_FAILURES):
            text = "\n".join(added)
        lines = text.split("\n")
        for lineno, marker, has_trigger in lean_markers.markers_in(text):
            if not has_trigger and lines[lineno - 1] in added:
                added.remove(lines[lineno - 1])
                problems.append(
                    f"{LABEL}: lean: marker in {rel} lacks trigger/upgrade clause: {shown(marker)}")
    return problems


def _check_stale_verification(root, run_dir, head, include_worktree, untracked, git, place=""):
    """(problems, why the check had nothing to read or None). RUN_DIR is
    looked for from the working directory, then from ROOT, which stands at PLACE."""
    if run_dir is None:
        return [], None
    if not str(run_dir):
        return [f"{LABEL}: --run-dir '' is not a folder"], None
    top = Path(root).resolve()

    def on_head(path):
        """True when the revision under review holds PATH."""
        return bool(path.is_relative_to(top) and git(
            ["-C", str(root), "ls-tree", head, "--", path.relative_to(top).as_posix()]).stdout.strip())

    try:
        # A branch that is not checked out has its run in git only.
        folders = [Path(os.path.realpath(path)) for path in (run_dir, top / run_dir)]
        folders.sort(key=lambda path: not path.is_relative_to(top))
        folder = next((path for path in folders if path.is_dir()), None) or next(
            (path for path in folders if head != "HEAD" and not path.exists() and on_head(path)), None)
        if folder is None:
            return [f"{LABEL}: --run-dir {run_dir} is not a folder"], None
        ver_path = (folder / "verification.md").resolve()
        if not ver_path.is_relative_to(top):
            return [f"{LABEL}: --run-dir {run_dir} is outside {root}"], None
        rel_ver = ver_path.relative_to(top).as_posix()
        committed = on_head(ver_path)
        on_disk = head == "HEAD" and ver_path.is_file()
        if not committed or (include_worktree and not on_disk):
            missing = "is not committed yet" if on_disk else "does not exist"
            return [], f"stale-verification not checked: {rel_ver} {missing}"
        # rev-list, not log: the user's log settings do not reach it.
        verified = git(["-C", str(root), "--literal-pathspecs", "rev-list", "-n", "1", head, "--", rel_ver]).stdout.strip()
        diff_args = [verified] if include_worktree else [f"{verified}..{head}"]
        later = git(["-C", str(root), "diff", "--name-only", "-z", *diff_args]).stdout
        # A shallow clone ends at a commit without parents, which seems to have
        # added every file: the real commit may be older.
        end = len(git(["-C", str(root), "rev-list", "--no-walk", "--parents", verified]).stdout.split()) == 1
        cut_off = end and git(["-C", str(root), "rev-parse", "--is-shallow-repository"]).stdout.strip() == "true"
    except cli.CLI_FAILURES as err:
        return [f"{LABEL}: stale-verification check failed: {cli.detail(err)}"], None
    code_changes = {p for p in later.split("\0") if p and not p.removeprefix(place).startswith("docs/")}
    if include_worktree:  # git names these from ROOT
        code_changes.update(p for p in untracked if not p.startswith("docs/"))
    if code_changes:
        return [
            f"{LABEL}: stale-verification gap: {len(code_changes)} non-doc file(s) changed since {rel_ver} was last committed"
        ], None
    if cut_off:
        return [], f"stale-verification not checked: this shallow clone may not reach the commit of {rel_ver}"
    return [], None


def _nothing_changed(root, base, head, include_worktree, git):
    """The problem that a range without a change is: an empty list cannot be
    told from a wrong base, and a review of nothing is no pass."""
    text = f"{LABEL}: nothing was checked: {base}...{head} changes no file"
    try:
        if not git(["-C", str(root), "rev-list", "-n", "1", f"{base}..{head}"]).stdout.strip():
            text += f"; is {base} the commit that the work started from?"
    except cli.CLI_FAILURES:
        pass
    return text + ("" if include_worktree else "; uncommitted changes were not looked at")


def run(base, head="HEAD", root=".", run_dir=None, committed_only=False, git=None):
    """(model, problems, exit_code)."""
    root = Path(root).resolve()
    given = git
    raw = (lambda args: given(args).stdout.encode("utf-8")) if given else cli.bytes_runner("git")
    git = git or cli.runner("git", errors="replace")
    include_worktree = (head == "HEAD" and not committed_only)
    paths, untracked, full_diff, err_prob = _collect_changes(
        root, base, head, include_worktree, git, raw
    )
    if err_prob:
        return None, [err_prob], 2

    domains = classify_domains(paths)
    ui_set = {path for path in domains.get("Interface", ()) if not _own_copy(path)}
    # A document in a folder of migrations runs no SQL.
    mig_set = {path for path in domains.get("Migrations", ()) if not path.lower().endswith(".md")}
    try:
        hidden, unread = _hidden_lines(root, base, head, include_worktree, untracked, raw)
        dropped = _dropped_signals(root, full_diff, ui_set, include_worktree, unread, raw)
    except (OSError, *cli.CLI_FAILURES) as err:
        return None, [f"{LABEL}: git diff failed: {cli.detail(err)}"], 2

    place = cli.place(root, git)  # an untracked file is named from ROOT, not from the top
    own = {*untracked, *(p.removeprefix(place) for p in {*paths}.difference(untracked))}
    standards, other_standards, left_out, no_standards = _load_standards(root, paths, own)
    if left_out:
        unread.append(f"standards not checked: {len(left_out)} without the status enforced or advisory: "
                      f"{', '.join(left_out[:10])}{f' and {len(left_out) - 10} more' if len(left_out) > 10 else ''}")
    problems = [f"{LABEL}: standards not checked: {no_standards}"] if no_standards else []
    if not paths:
        problems.append(_nothing_changed(root, base, head, include_worktree, git))
    problems.extend(map(_printable, _check_adr_rewrites(root, base, head, include_worktree, untracked, raw)))
    stale, not_checked = _check_stale_verification(root, run_dir, head, include_worktree, untracked, git, place)
    problems.extend(stale)

    if any(p.startswith("docs/spec/") for p in own):
        for p in spec_lint.check_specs(root):
            problems.append(f"{LABEL}: {p}")

    own_copies = list(filter(None, map(_own_copy, paths)))
    if own_copies:
        # A name made to break the line must not hide it.
        where = "".join(c if c.isprintable() else " " for c in ", ".join(sorted(set(own_copies))))
        unread.append(f"searched for secrets only: {len(own_copies)} changed file(s) in {where}, "
                      "as an installed copy of this plugin")
    secrets = {}  # {(file, kind): [its problem, the lines]}
    security_hazards = []
    migration_blocks = {}
    silent_failures = []
    leads = {}
    pending_bare_except = None
    lead_blocks = {}
    lean_lines = {}

    def _add_lead(target, fpath, number, kind, snippet):
        """One lead for each kind in a file, that says where the others are."""
        if (fpath, kind) not in leads:
            target.append({"file": fpath, "kind": kind, "snippet": shown(_without_values(snippet)), "line": number})
        leads.setdefault((fpath, kind), set()).add(number)

    def _scan_secrets(fpath, text, number):
        for pat, kind in _SECRET_PATTERNS:
            if any(not _PLACEHOLDER.search(found[0]) for found in pat.finditer(text)):
                if (fpath, kind) not in secrets:
                    secrets[fpath, kind] = [len(problems), []]
                    problems.append(f"{LABEL}: potential secret added in {fpath}: {kind} (remove and rotate)")
                if number not in secrets[fpath, kind][1][-1:]:
                    secrets[fpath, kind][1].append(number)

    # Often generated, so only a secret is worth reporting there.
    for fpath, text, number in hidden:
        _scan_secrets(fpath, text, number)

    for fpath, text, hunk, number in _iter_added_lines(root, full_diff, untracked, unread):
        if not text or text.isspace():
            continue
        if fpath and _own_copy(fpath):
            _scan_secrets(fpath, text, number)
            continue
        if fpath and _skips_a_test(fpath, text):
            problems.append(f"{LABEL}: broken-verification gap in {fpath}:{number}: {shown(text)}")
        if fpath and not fpath.endswith(".md") and "lean:" in text.lower():
            lean_lines.setdefault(fpath, []).append(text)
        if fpath:
            _scan_secrets(fpath, text, number)
            low_path = fpath.lower()
            is_lead_source = (
                not _TEST_FILE.search(fpath)
                and not low_path.endswith(_SOURCE_SKIP_EXTS)
            )
            if is_lead_source:
                stripped = text.strip()
                lead_blocks.setdefault((fpath, hunk), []).append((number, text))
                if pending_bare_except is not None and pending_bare_except[0] == (fpath, hunk):
                    if _PASS_ONLY_RE.match(text):
                        _add_lead(silent_failures, fpath, pending_bare_except[2], "bare except: pass", pending_bare_except[1])
                    else:
                        _add_lead(silent_failures, fpath, pending_bare_except[2], "bare except:", pending_bare_except[1])
                    pending_bare_except = None
                elif pending_bare_except is not None:
                    _add_lead(silent_failures, pending_bare_except[0][0], pending_bare_except[2], "bare except:", pending_bare_except[1])
                    pending_bare_except = None
                comment = bool(_COMMENT_LINE.match(text))
                for pat, kind in _SECURITY_HAZARDS if not comment else ():
                    # The yaml.load of JavaScript is safe.
                    if pat.search(text) and not (kind == _PY_YAML and low_path.endswith(_JS_EXTS)):
                        _add_lead(security_hazards, fpath, number, kind, stripped)
                if not comment and _without_values(stripped) != stripped:
                    _add_lead(security_hazards, fpath, number, "password or key in the code", stripped)
                if not comment and low_path.endswith(_CODE_EXEC_EXTS) and _EVAL_EXEC_RE.search(text):
                    _add_lead(security_hazards, fpath, number, "dynamic eval/exec call", stripped)
                if _SILENT_EXCEPT_PASS_RE.match(text):
                    _add_lead(silent_failures, fpath, number, "except: pass", stripped)
                elif _BARE_EXCEPT_RE.match(text):
                    pending_bare_except = ((fpath, hunk), stripped, number)
        if fpath in ui_set and _INTERFACE_ADDED_BAD.search(text):
            problems.append(f"{LABEL}: interface anti-pattern added in {fpath}:{number}: {shown(text)}")
        if fpath in mig_set:
            migration_blocks.setdefault(fpath, {}).setdefault(hunk, []).append(text)
    if pending_bare_except is not None:
        _add_lead(silent_failures, pending_bare_except[0][0], pending_bare_except[2], "bare except:", pending_bare_except[1])
    for fpath, hunks in migration_blocks.items():
        blocks = ["\n".join(lines) for lines in hunks.values()]
        problems += [f"{LABEL}: migration hazard in {fpath}: {label}"
                     for label in _migration_hazards(blocks, sql=fpath.lower().endswith(".sql"))]
    for (fpath, _), lines in lead_blocks.items():
        block = "\n".join([*(text for _, text in lines), ""])
        starts = list(accumulate((len(text) + 1 for _, text in lines), initial=0))
        for pat, kind in _SILENT_BLOCKS:
            for at in sorted({bisect_right(starts, found.start()) - 1 for found in pat.finditer(block)}):
                number, text = lines[at]
                if not _COMMENT_LINE.match(text):
                    _add_lead(silent_failures, fpath, number, kind, text)

    for at, numbers in secrets.values():
        problems[at] += f", {_lines(numbers)}"
    for lead in security_hazards + silent_failures:
        lead["also"] = sorted(leads[lead["file"], lead["kind"]] - {lead["line"]})

    problems.extend(_check_lean_markers(
        root, head, include_worktree, untracked, lean_lines, git))

    problems.extend(dropped)

    model = {
        "base": base,
        "head": head,
        "changed_files": len(paths),
        "domains": domains,
        "standards": standards,
        "other_standards": other_standards,
        "security_hazards": security_hazards,
        "silent_failures": silent_failures,
        "not_checked": [*([not_checked] if not_checked else []), *unread],
        "problems": problems,
    }
    return model, problems, (1 if problems else 0)


def _parse_args(argv):
    as_json = False
    committed_only = False
    root = None
    run_dir = None
    positional = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--json":
            as_json = True
        elif arg == "--committed-only":
            committed_only = True
        elif arg == "--root":
            if root is not None or i + 1 >= len(argv):
                return None
            root = argv[i + 1]
            i += 1
        elif arg == "--run-dir":
            if run_dir is not None or i + 1 >= len(argv):
                return None
            run_dir = argv[i + 1]
            i += 1
        elif arg.startswith("-"):
            return None
        else:
            positional.append(arg)
        i += 1
    if len(positional) not in (1, 2):
        return None
    base = positional[0]
    head = positional[1] if len(positional) == 2 else "HEAD"
    return (base, head, root or cli.project_root("docs"), run_dir, committed_only, as_json)


def _lines(numbers):
    more = len(numbers) - LINES_SHOWN
    return f"line {', '.join(map(str, numbers[:LINES_SHOWN]))}{f' and {more} more' if more > 0 else ''}"


def _print_leads(name, leads):
    if leads:
        print(f"{LABEL}: {name} leads ({len(leads)}):")
    for lead in leads:
        others = f" (also {_lines(lead['also'])})" if lead["also"] else ""
        print(f"  {lead['file']}:{lead['line']}: {lead['kind']} — {lead['snippet']}{others}")


def main(argv):
    """`python3 tools/review_preflight.py <base> [head] [--root DIR] [--run-dir DIR] [--committed-only] [--json]`."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    parsed = _parse_args(argv)
    if parsed is None:
        print(USAGE)
        return 2
    base, head, root, run_dir, committed_only, as_json = parsed
    model, problems, code = run(base, head, root=root, run_dir=run_dir, committed_only=committed_only)
    if code == 2:
        for p in problems:
            print(p)
        return 2
    if as_json:
        print(json.dumps(model, indent=2))
        return code
    print(f"{LABEL}: {model['changed_files']} file(s) changed ({base}...{head})")
    if model["domains"]:
        print(f"{LABEL}: domain passes: {', '.join(f'{k} ({len(v)})' for k, v in model['domains'].items())}")
    else:
        print(f"{LABEL}: domain passes: none")
    if model["standards"]:
        print(f"{LABEL}: active standards: {len(model['standards'])}")
        for s in model["standards"]:
            print(f"  [{s['status']}] {s['id']}: {s['statement']}")
    if model["other_standards"]:
        counts = Counter(s["domain"] for s in model["other_standards"])
        print(f"{LABEL}: standards of other domains, for you to judge: {', '.join(f'{d} ({n})' for d, n in sorted(counts.items()))}")
    _print_leads("security", model["security_hazards"])
    _print_leads("silent-failure", model["silent_failures"])
    for line in model["not_checked"]:
        print(f"{LABEL}: {line}")
    return cli.report(LABEL, problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
