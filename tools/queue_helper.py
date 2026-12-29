#!/usr/bin/env python3
"""queue-helper: deterministic helpers for implement-queue profiles, verdicts, CI, and batches.

Covers profile validation (deriving canonical keys/hooks from SKILL.md),
reviewer-comment parsing, update-branch parent checks, CI results, CI outcome
classification, the changed files a human must merge, and non-overlapping batch planning. Stdlib only, portable.
"""
import difflib
import json
import re
import sys
import unicodedata
from pathlib import Path

import cli
import knowledge_plane
import protocol

LABEL = "queue-helper"
USAGE = """queue-helper: usage:
  python3 tools/queue_helper.py check-profile [path] [--skill-root DIR] [--json]
  python3 tools/queue_helper.py parse-verdict [file|-] [--json]
  python3 tools/queue_helper.py check-update-branch <old-head> <new-head> <origin-main> [root]
  python3 tools/queue_helper.py ci-status <head-sha> [file|-] [--required NAME]...
  python3 tools/queue_helper.py classify-ci [file|-] [--json]
  python3 tools/queue_helper.py held-files [file|-] --count N [--profile PATH]
  python3 tools/queue_helper.py batch-plan [file|-] [--priorities p1,p2] [--max N] [--json]"""

_TABLE_ROW = re.compile(r"^\|\s*`([a-z][a-z0-9_-]*)`\s*\|", re.MULTILINE)
_SLUG = re.compile(r"[a-z][a-z0-9_-]*")
# SKILL.md's two profile tables, a key's row, and a value its meaning names.
_PROFILE_TABLES = re.compile(r"Frontmatter keys \(all optional\):(.*?)Hooks \(each(.*?)\*\*Cloud sessions\.\*\*", re.S)
_KEY_ROW = re.compile(r"^\|\s*`([a-z][a-z0-9_-]*)`\s*\|\s*([^|]*?)\s*\|(.*)\|\s*$", re.MULTILINE)
# What a gate path is made of, and the ways `gate_paths` gets written.
_GLOB = re.compile(r"(\*\*/|\*\*|\*|\?|\{(?:(?!\.\.)[\w.@+~%=,-])*\})")
_NO_PATTERN = {"default", "defaults", "all", "any", "true", "false", "yes", "no", "on", "off"}
_PLAIN = re.compile(r"(?:(?!\.\.)[\w.@+/~%=-])*")
_MARKED = re.compile(r"([^\W_])([^\w\x00-\x7f]+)")
_INVISIBLE = re.compile("[\u034f\u17b4\u17b5\u180b-\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef]")
_GATE_PATHS = re.compile(r"gate[a-z]*[\W_]{0,3}paths?", re.IGNORECASE)
_GATE_PATHS_KEY = re.compile(r"""^[ "'{]*gate[_-]?paths?["']?\s*[:=]""", re.MULTILINE | re.IGNORECASE)
_COMMENTS = re.compile(r"(?:<!--(?:(?!-->).)*(?:-->|$)\s*)+")
_NAMED_VALUE = re.compile(r"`([\w-]+)`: ")
# The comment's header lines, bare or in the Markdown people add: a bullet,
# bold, code marks.
_MARKS = r"[*_`]{0,6}"
_HEAD_SHA = re.compile(rf"Head{_MARKS}:{_MARKS}\s*{_MARKS}([0-9a-f]{{7,40}})\b", re.IGNORECASE)
_REV_VERDICT = re.compile(
    rf"reviewer[- ]verdict{_MARKS}:{_MARKS}\s*{_MARKS}(pass|flag|error)\b(?!\s*(?:[|/]|or\b))"
    rf"(?:{_MARKS}\s*\(score\s+([0-9]+(?:\.[0-9]+)?)/10\))?", re.IGNORECASE)
_SPEC_VERDICT = re.compile(
    rf"specialist[- ]verdict\s*(?:\([^()]*\))?{_MARKS}:{_MARKS}\s*{_MARKS}(pass|block)(?:ed)?\b", re.IGNORECASE)
_BULLET = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+")
# All that may follow a verdict on a line with a bullet or emphasis, such as
# the reviewer's name; more makes it a finding that quotes the marker.
_VERDICT_END = re.compile(r"(?:ed)?[*_`]*\s*(?:\([\w-]+(?:(?: and | & |, | )[\w-]+)?\)|[\u2014\u2013-] ?[\w-]+(?: [\w-]+)?)?[*_`.]*\s*")
# Where a verdict comment's header lines end: its first heading or finding.
_HEADER_END = re.compile(r"[ \t]*(?:#{1,6}\s|\*\*|[-*+]\s|\d+[.)]\s|```|~~~|>)")
# The sections of a verdict comment, under any heading or none.
_SECTION = re.compile(r"[*_]*(issues|findings|resolutions|deferred)\b[*_:]*\s*(?:\([^()]*\))?[*_:#\s]*", re.IGNORECASE)
_OTHER_SECTION = re.compile(r"[*_]*(?:resolutions|deferred)\b", re.IGNORECASE)
_FENCE = re.compile(r"\s*(?:`{3,}[^`]*|~{3,}.*)")
_LONG = 300  # no heading, nor a verdict with a bullet or bold, is longer
_NO_ISSUES = ("none", "no issues", "no issues found", "n/a", "nothing")
# `Depends on: #1, #2`, and the ways people write it: the words; one issue,
# whose groups are the repo and number of a link, of a bare URL and of
# `owner/name#1`; what stands between two issues; the end of a line that names
# no more; and the start of a list item.
_DEPENDS_ON = re.compile(
    r"(?<!not )(?<!n['\u2019]t )(?<!longer )(?<![^\W_])(?:(?P<plain>(?:Depends|Dependent)[ -](?:up)?on|Blocked[ -](?:by|on|until))"
    r"|(?<!never )(?<!else )(?<!nothing )(?<!even )(?<!or )(?<!no )(?<!reverse )(?<!downstream )(?:Requires|Needs|Dependenc(?:y|ies)|Pre-?req(?:uisite)?s?"
    r"|(?<!without )(?<!instead of )Wait(?:s|ing)[ -](?:on|for)|(?P<when>After|Once)))(?![^\W_])[*_:| \t]*(?:-[ \t]*)?(?:both[ \t]+)?", re.IGNORECASE)
# `the parser (`, in `Depends on the parser (#1)`, and what may stand before
# it: inside a sentence, `when it is blocked by a bot (#1)`, it is a story.
_OPENS = re.compile(r"(?:^|[.!?][ \t])[^\w\n]{0,20}(?:x\][ \t])?(?:(?:this|it)[ \t](?:issue[ \t])?(?:is[ \t])?)?\Z", re.IGNORECASE | re.MULTILINE)
_BY_NAME = re.compile(r"([^.,;:()\n]{1,80})\(")
# After an issue in a `Dependencies` list, that it is the one to wait.
_WAITS_FOR_THIS = re.compile(r"[^#\n]{0,80}\b(?:depends on|blocked by|waiting on|waits for|requires|needs) this(?: issue| one)?[ \t).,;]*(?:\n|\Z)", re.IGNORECASE)
# What `After #1` and `Once #1` wait for; `after #1 merged` tells what was.
_DONE = re.compile(r"[ \t]+(?:lands?|merges?|ships?|closes?|(?:is|are|has|have)[ \t]+(?:been[ \t]+)?(?:closed|landed|merged|shipped|done|finished|fixed|resolved|released|completed?))\b", re.IGNORECASE)
# Other words that hold this issue back: until #1; until #1 is done; and
# `Do #1 first`.
_HELD = re.compile(
    r"(?<![^\W_])(?:"
    r"(?P<until>(?:(?:on )?hold(?: off)?|wait(?:s|ing)?|(?:(?:do|must|should|can) ?not|(?:don|can|mustn|shouldn)['\u2019]?t) (?:be )?(?:start(?:ed)?|begin|merged?|land(?:ed)?|ship(?:ped)?)(?: this| it)?) (?:until|before)"
    r"|(?:must|should|has to|needs to|can only) (?:be )?(?:start(?:ed)?|begin|merged?|land(?:ed)?|ship(?:ped)?|go) after"
    r"|(?:(?<=\A)|(?<=\n)|(?<=[:.] )|(?<=\*\*)|(?<=[-*] ))(?:pending|required(?=:|\*\*:|:\*\*)))"
    r"|(?P<when>(?<!\w )(?:when|as soon as))"
    r"|(?:need|do|merge|land|ship|finish))(?:[:*]{1,3})? ", re.IGNORECASE)
# What says that this is not so, in the clause that such words are in, or
# strikes them out.
_DENIED = re.compile(r"(?:\b(?:not|cannot|never|no|nor|neither|none|nothing|whether|without|instead of|rather than|nobody|avoid|unnecessary|(?<!no )(?<!without )doubt)|n['\u2019]t)\b(?!-| (?:forget|doubt)\b)"
                     r"(?![^\n]*(?:[.,;:!?()|\u2013\u2014\u2026]| (?:--?|/) | \w[^*\n]*\*\*|\b(?:and|but|so|as|since|while|when|because|until|unless|before)\b))|(?<![^\s(*-])~~(?!\s)[^~\n]*\Z", re.IGNORECASE)
_FIRST = re.compile(r",? first\b", re.IGNORECASE)
_GOES_FIRST = re.compile(r" (?:(?:must|should|has to|have to|needs? to) (?:be )?(?:land(?:ed)?|merged?|ship(?:ped)?|closed?|done|finish(?:ed)?|go|come) (?:first\b|before this\b)"
                         r"|(?:blocks?|(?:is|are) blocking) this(?: issue| one| ticket| task)?[ \t]*(?:[.,;:!)\n]|\Z))", re.IGNORECASE)
_ISSUE_URL = r"https://github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/([0-9]{1,18})"
_ISSUE_REF = re.compile(
    rf"(?:(?:issues?|PRs?|pull requests?|tickets?)[ \t]+)?{_MARKS}(?:\[[^\[\]\n]{{0,300}}\]\({_ISSUE_URL}[^)\s]*\)|<?{_ISSUE_URL}[^\s,;)>\]]*>?"
    rf"|\[?(?:([\w.-]+/[\w.-]+)?#|GH-)([0-9]{{1,18}})(?:\]\([^)\n]*\)|\])?){_MARKS}", re.IGNORECASE)
_REF_NEXT = re.compile(r"(?:[ \t]*\([^()\n]*\))?(?:\s*[,;/+&]\s*(?:(?:and\b|or\b|&)\s*)?|\s*\b(?:and|or)\s+|[ \t]+)", re.IGNORECASE)
_REFS_END = re.compile(r"[ \t]*(?:\([^()\n]*\))?[*_:| \t]*(?:\n|\Z)")
_NO_ITEM = re.compile(r"[*_]*(?:none|nothing|no|n/a)\b(?!-)", re.IGNORECASE)
_LIST_ITEM = re.compile(r"([ \t]*)(?:[-*+]|\d+[.)])(?:[ \t]+(?:\[[ xX]\][ \t]+)?|(?=\n))")
# A backticked path, with an optional :line, :line-line or #L suffix. A name
# with no slash counts only when it looks like a file, not `os.path`.
_SUFFIX = (r"\.(?:md|py|js|mjs|cjs|jsx|ts|tsx|json|ya?ml|toml|lock|cfg|ini|txt|sh"
           r"|html|css|scss|sql|prisma|go|mod|rs|rb|java|kt|swift|cs|php|vue|svelte)")
_FILE_PATH_RE = re.compile(
    r"`(?:\./)?("
    r"[\w.@+()\[\]-]+(?:/[\w.@+()\[\]-]+)+/?"
    r"|[\w.@+-]+/"
    rf"|[\w.-]+{_SUFFIX}"
    r"|Makefile|Dockerfile|Gemfile"
    r")(?::[0-9]+(?:-[0-9]+)?|#L[0-9]+(?:-L[0-9]+)?)?`")
# The other ways to name a file, each with a suffix above: between code marks
# with more after it or a wildcard in it, in a link to GitHub, and in prose,
# where a command that runs a file changes none.
_FILE_NAME = re.compile(rf"(?:\./|/)?((?:[\w.@+()\[\]-]+/)*[\w.()\[\]-]+{_SUFFIX})(?:[:#].*)?", re.S)
_FILE_PATTERN = re.compile(r"(?:\./|/)?((?:[\w.@+()\[\]-]+/)+)(?:\*\*(?:/[\w.*?/-]*)?|[\w.-]*[*?][\w.*?-]*)")
_BLOB = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/(?:blob|edit)/[\w.-]+/([^\s()<>#?]+)")
_NO_PROSE = re.compile(r"`[^`\n]*`|\bhttps?://[^\s)>]+|^[ \t]*\$ .*"
                       r"|\b(?:python[\d.]*|node|deno|bash|sh|ruby|go(?= run )|uv|npx|tsx|pytest|jest|vitest)"
                       r"(?: +(?:-m +[\w.]+|--?\w\S*|run|python[\d.]*|node|tsx|jest|vitest|pytest)(?= ))* +\S+", re.M)
_PROSE_PATH = re.compile(
    r"(?<![\w/.@:$\\+-])(?:\./|/)?([\w.+-]+(?:/(?:[\w.@+-]+|\([\w.-]+\)|\[[\w.-]+\]))*/[\w.-]+" + _SUFFIX + r")(?![\w/-]|\.\w)")

# Not inside a path or a name: `src/network.ts` is no network failure.
_ENV_PATTERNS = re.compile(
    r"(?:(?<![\w/.-])|(?<=SSL/))(?:timed? ?out|rate[- ]limit(?:ed|ing)?|"
    r"(?:HTTP(?:/[\d.]+)?|status(?: code)?|error)[: ]+(?:429|5\d\d)|"
    r"50[234] (?:Bad Gateway|Service|Gateway)|"
    r"network(?:-related)?|ECONNRESET|ETIMEDOUT|TLS|DNS|registry unavailable|"
    r"runner lost|permission denied|resource not accessible|missing token|"
    r"could not resolve host|service unavailable)(?![\w/-]|\.\w)",
    re.IGNORECASE,
)
_LOCAL_HOST = r"(?:localhost|127\.|0\.0\.0\.0)"  # the app under test, not the network
# An outage by name, which outweighs the words below that end any failed step.
# A status code counts only as the tool that met it words it: the app under test may answer 503 too.
_OUTAGE = re.compile(
    r"(?<![\w/.-])(?:ECONNRESET|ETIMEDOUT|EAI_AGAIN|npm (?:ERR!|error) code ECONNREFUSED|could not resolve host|"
    r"temporary failure (?:in name resolution|resolving)|connection reset by peer|RPC failed|GnuTLS recv error|TLS handshake timeout|"
    r"dial tcp\b.{0,200}i/o timeout|no space left on device|toomanyrequests|pull rate limit|"
    r"50[234]\s+(?:Bad Gateway|Service|Gateway)|returned error: (?:429|50[234])|"
    r"\[remote rejected\].{0,200}\(Internal Server Error\)|runner has received a shutdown signal|"
    r"runner(?:: [\w. -]{1,100})? lost communication|not acquired by Runner|"
    r"GitHub Actions has encountered an internal error|couldn't respond to your request in time|API rate limit exceeded for|"
    r"Failed to download action .{0,300}does not indicate success: (?:429|5\d\d)|Failed request: \((?:429|5\d\d)\)|"
    r"resolve action download info\. Error: (?:Service Unavailable|Internal Server Error)|"
    r"gh: .{0,200}\(HTTP (?:429|50[234])\)|HTTP (?:429|50[234])(?=: .{0,60}\(https://api\.github\.com/)|"
    r"unexpected HTTP status: 5\d\d|unexpected error occurred: .{0,300}Request failed \W{0,3}5\d\d|ERR_PNPM_FETCH_(?:429|5\d\d)|"
    r"Received status code (?:429|50[234]) from server|transfer artifact .{0,300}status code: (?:429|50[234]), reason|"
    r"Download failed: server returned code 5\d\d|Connection failed \[IP|"
    r"from daemon: .{0,300}request canceled while waiting for connection|fatal: early EOF|E: Failed to fetch https?://"
    rf"(?!{_LOCAL_HOST})\S{{1,300}}\s{{1,9}}Connection timed out \[IP|"
    r"\[\d+\] (?:Timeout was reached|Error in the HTTP2 framing layer|Could(?: not|n't) connect to server \(Failed to connect to (?:static|index)\.crates\.io(?: port|:443)|SSL connect error(?!.{0,200}(?:wrong version|alert))|"
    r"Failure when receiving data from the peer(?! \((?:CONNECT tunnel|Received HTTP code)))|"
    r"unable to access 'https://"
    rf"(?!{_LOCAL_HOST})"
    r"([\w.-]{1,253})(?::\d{1,5})?/[^'\n]{0,300}': (?:Failed to connect to \1 port|"
    r"(?:Open|Libre)SSL SSL_\w{1,20}(?!.{0,200}\balert\b)|Empty reply from server|The requested URL returned error: 500|"
    r"Recv failure: Connection timed out|gnutls_handshake\(\) failed: (?:The TLS connection was non-properly terminated|Error in the pull function))|"
    r"connect to host github\.com port 22: Connection timed out|failed to connect to github\.com port|"
    rf"transfer (?:artifact|metadata) (?!.{{0,300}}\(https?://{_LOCAL_HOST}).{{0,300}}: "
    r"(?:Connection reset|(?:Read|Connect) timed out|Connect to .{1,200} failed: Connection timed out)|"
    r"Failed to \w{1,40}: Unable to make request: (?:ENOTFOUND|ECONNREFUSED)|Failed to make request after \d+ attempts: Request timeout|Our services aren't available right now|"
    r"pip\._vendor\.urllib3\.exceptions\.(?:(?:ReadTimeout|Protocol)Error|IncompleteRead)|unexpected error occurred: .{0,300}ESOCKETTIMEDOUT|RemoteFetcher::FetchError: Net::(?:Open|Read)Timeout|"
    r"Could not reach host \S{1,200}\. Check your network|"
    r"npm (?:ERR!|error) (?:code ENOTFOUND|network socket hang up))(?![\w/-]|\.\w)", re.IGNORECASE)
# A failure in the code under test, as its tool reports it. `Attempt 3/3 failed`
# counts no failures; `Attempt 1/3 failed` counts none either, but more came after it.
_PATCH_PATTERNS = re.compile(
    r"\b(?:AssertionError|FAIL(?=:)|(?:Type|Syntax|Name|Import|ModuleNotFound|Key|Value|Attribute|Index|Reference|Range)Error|"
    r"FAIL(?=[ \t]+\S*[/.])|test timed out|tests? failed|could not compile|(?<!attempt )(?!(?<=attempt (\d)/)\1 )(?!(?<=attempt (\d) of )\2 )[1-9]\d* (?:tests? )?(?:failing|failed|failures?)|"
    r"Failures: *[1-9]\d*|[1-9]\d* problems? \([1-9]|Found [1-9]\d* errors?\b(?! \(\d+ fixed, 0 remaining)|panicked at|panic(?=:)|"
    r"waiting for expect|error\[E\d+|(?<!\d:)(?<!\d)\d+:\d+:? +error|"
    r"compile error|compilation error|type error|error (?:TS|CS)\d+|expected .{1,200} got|"
    r"[1-9]\d* files? would be reformatted|code style issues|module not found|coverage threshold|merge conflict in|cannot find module|Cannot install with|lockfile (?:needs to be updated|had changes|is not up to date))\b"
    r"|\b[1-9]\d* problem\(s\)|\w:\d+: error:|\.\w{1,5}:\d+:\d+: (?!warning|note|info|hint|help|remark)\S|\bFailed: +[1-9]|^[ \t]{0,20}not ok \d|^Failures:[ \t\r]{0,9}\n\s{0,20}1\)",
    re.IGNORECASE | re.MULTILINE)
# What says that the outage on this line, or one of the two above, was tried
# again. In a sentence, `attempt 3 of 3` may tell of the try that failed last.
_RETRIED = re.compile(
    r"\b(?:will retry|retrying|retries left|before retry|trying again|(?:tries|1 try) remaining|have been ignored|will try again|attempt \d+ failed|"
    r"(?:retry|try|attempt)[ #]{1,2}(\d+) ?(?:/|of) ?(?!\1\b)\d+)\b"
    r"|^[^\w\n]{0,20}(?:retry in \d+ ?s\w*|(?:retry|try|(?:retry )?attempt)[ #]{1,2}\d+(?: ?(?:/|of) ?\d+)?)[^\w\n]{0,20}$", re.IGNORECASE | re.MULTILINE)
# A tool that warns goes on, so what it warns of mostly did not end the step.
_WARNING = re.compile(r"\s{0,20}(?:##\[warning\]|::warning\b|(?:npm[ \t])?\[?warn(?:ing)?(?:\]?[:\s]|\[\d)|W:[ \t]).*", re.IGNORECASE)
# This may be missing because it was not downloaded.
_MISSING = re.compile(r"\b(?:cannot find module|module not found|ModuleNotFoundError|ImportError)\b", re.IGNORECASE)
_STEP_END = re.compile(r"##\[error\]|Process completed with exit code \d")
_STEP_START = re.compile(r"##\[group\]Run ")
# The time, after the job and step in what `gh run view --log` prints.
_STAMP = re.compile(r"^(?:[^\t\n]*\t[^\t\n]*\t)?\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?", re.MULTILINE)
_NEAR_END = 20  # lines; an outage that ends a step is among its last
_FAILED = re.compile(r"\b(?<!BUILD )FAILED\b")  # Gradle and others say BUILD FAILED of an outage too
# How a failed step ends whatever the cause, so weaker than a named outage.
_ENDED = re.compile(r"\b(?<!\b0 )(?:failed|exit code 1)\b", re.IGNORECASE)


def _canonical_profile_schema(skill_root):
    """({key: (default, the values its row names)}, [hook], problems)"""
    skill_md = Path(skill_root) / "skills" / "implement-queue" / "SKILL.md"
    text, prob = cli.read_file(skill_md, str(skill_md), str)
    if prob or not text:
        return None, None, [f"{LABEL}: cannot read {skill_md}"]
    tables = _PROFILE_TABLES.search(text)
    if not tables:
        return None, None, [f"{LABEL}: cannot find the key and hook tables in {skill_md}"]
    keys = {name: (default, _NAMED_VALUE.findall(meaning))
            for name, default, meaning in _KEY_ROW.findall(tables[1])}
    return keys, _TABLE_ROW.findall(tables[2]), []


def _meant(name, known, likeness=0.88):
    """The one of KNOWN that NAME was meant as, else None."""
    if len(name) > _LONG:
        return None
    slug = re.sub(r"[\W_]+", "-", name.partition("(")[0].lower()).strip("-").removesuffix("-hook")
    slugs = {one.replace("_", "-"): one for one in known}
    near = difflib.get_close_matches(slug, slugs, 1, likeness)
    return slugs[near[0]] if near else None


def _named_keys(text, fields, keys):
    """Those of FIELDS, read from the profile TEXT, that its writer may have
    meant as keys, and of these the ones surely meant: a comment is none, nor
    a list entry unless it is close to one of KEYS; `goal:speed`, with no
    space, may be an entry that lost its indent."""
    spaced = {line.split(":", 1)[0].strip() for line in text.splitlines() if re.match(r"[^:]*:(?:\s|$)", line)}
    named = sorted(key for key in fields if not key.startswith("#")
                   and (not key.startswith("-") or key in spaced and _meant(key, keys)))
    return named, [key for key in named if key in spaced or _meant(key, keys)]


def _setting_problems(text, body, keys):
    """What is wrong with the settings of the profile TEXT, whose BODY is
    the lines after its frontmatter."""
    fields, problems = protocol.parse_frontmatter(text) or {}, []
    named, sure = _named_keys(text, fields, keys)
    for key in (key for key in named if key not in keys):
        meant = _meant(key, keys)
        problems.append(f"unknown frontmatter key {key!r} (ignored{f'; write {meant!r}' if meant else ''})")
    for key in (key for key in protocol.repeated_keys(text) if key in sure):
        problems.append(f"`{key}` is set more than once: keep one")
    for key, (default, values) in keys.items():
        value = fields.get(key)
        if value is None:
            continue
        if values:
            wanted = None if value in values else " or ".join(f"`{one}`" for one in values)
        else:
            wanted = "a whole number above 0" if default.strip("`").isdigit() \
                and not re.fullmatch(r"0*[1-9]\d*", str(value)) else None
        if wanted:
            shown = f"{key}: {value}" if value else f"{key}:"
            problems.append(f"`{shown}` is not {wanted} (default {default} applies)")
    for _, line, fence in knowledge_plane.fenced(body):
        heading = protocol.HEADING.match(line) if fence is None else None
        if heading and len(heading[1]) > 1:
            break  # `# ...` may be a title, or a comment among the settings
        key = line.split(":", 1)[0].rstrip() if fence is None and ":" in line else None
        if key in keys and key not in fields:
            problems.append(f"`{key}` is set outside the frontmatter, so it is ignored: the file must open"
                            " with `---` and the settings must end with `---`")
    return named, problems


def _hook_sections(body):
    """[(level, title, whether anything is under it, the `##` heading it is
    under)] for BODY's headings."""
    found, holding = [], []  # HOLDING: the sections the next line is under
    for _, line, fence in knowledge_plane.fenced(body):
        if line is None:
            break
        heading = protocol.HEADING.match(line) if fence is None else None
        if heading:
            holding = [section for section in holding if section[0] < len(heading[1])]
        shown = line.strip()
        if shown and not _COMMENTS.fullmatch(shown):
            for section in holding:
                section[2] = True
        if heading:
            found.append([len(heading[1]), re.sub(r"(?<!\s)\s+#+\s*$", "", heading[2].rstrip()), False,
                          next((title for level, title, *_ in holding if level == 2), None)])
            holding.append(found[-1])
    return found


def check_profile(profile_path, skill_root=None):
    """(the profile as data, problems). The settings and headings to correct
    come first, then the hooks it lacks, which only keep their default."""
    skill_root = Path(skill_root) if skill_root else Path(__file__).resolve().parent.parent
    keys, hooks, probs = _canonical_profile_schema(skill_root)
    if probs:
        return None, probs
    path = Path(profile_path)
    text, prob = cli.read_file(path, str(path), str)
    if prob or text is None:
        return None, [f"{LABEL}: missing or unreadable profile {path}"]
    lines = text.splitlines()
    end = protocol.frontmatter_end(lines)
    body = protocol.drop_commented_lines(lines[0 if end is None else end + 1:])
    found_keys, problems = _setting_problems(text, body, keys)
    sections = _hook_sections(body)
    found = list(dict.fromkeys(title for level, title, *_ in sections if level == 2 and _SLUG.fullmatch(title)))
    for level, title, _, above in sections:
        apart = above is not None and "hook" not in above.lower()
        meant = None if (level == 2 and title in hooks) or (level > 2 and apart) else _meant(title, hooks, 0.88 if level == 2 else 1)
        if meant and (level == 2 or meant not in found):
            problems.append(f"unknown hook section '{'#' * level} {title}' (ignored; write '## {meant}')")
        elif level == 2 and _SLUG.fullmatch(title) and title not in hooks:
            problems.append(f"unknown hook section '## {title}' (ignored)")
    for hook in (h for h in found if h in hooks):
        filled = [has for level, title, has, _ in sections if (level, title) == (2, hook)]
        if len(filled) > 1:
            problems.append(f"hook section '## {hook}' is written more than once: keep one")
        elif not filled[0]:
            problems.append(f"hook section '## {hook}' is empty")
    missing_hooks = [h for h in hooks if h not in found]
    problems += [f"missing hook section '## {h}'" for h in missing_hooks]
    return {
        "path": str(path),
        "keys": found_keys,
        "hooks": found,
        "missing_hooks": missing_hooks,
        "unknown_keys": sorted(set(found_keys) - keys.keys()),
        "unknown_hooks": sorted(set(found) - set(hooks)),
    }, [f"{LABEL}: {problem}" for problem in problems]


def _fold(text):
    """TEXT in each form that names are compared in: only lower case; with an
    accent as one character, not two (macOS may write two); and with letters
    that differ in case by more than one character alike (\u00df and SS)."""
    return (text.lower(), unicodedata.normalize("NFC", text).lower(),
            unicodedata.normalize("NFC", unicodedata.normalize("NFD", text).casefold()))


def _glob(pattern):
    """The parts of PATTERN, plain names and wildcards in turn, for each form
    _fold gives, else None when it holds anything the message in held_files
    does not name."""
    globs = [_glob_parts(text) for text in _fold(pattern.removeprefix("./").strip("/"))]
    return None if None in globs else globs


def _marks_as_letters(match):
    """A letter and the combining marks on it, no letters to `re`, as so
    many letters. A character that is no mark, or shows nothing, stays."""
    return match[1] + "".join("x" if unicodedata.category(char)[0] == "M" and not _INVISIBLE.match(char) else char
                              for char in match[2])


def _glob_parts(text):
    if {"", "."} & set(text.split("/")) or text in _NO_PATTERN:
        return None  # it would match nothing
    parts, at = [], 0
    letters = _MARKED.sub(_marks_as_letters, text)
    for part in _GLOB.split(letters):
        if not (_GLOB.fullmatch(part) or _PLAIN.fullmatch(part)):
            return None
        parts += [text[at:at + len(part)]] if part else []
        at += len(part)
    return parts


def _glob_matches(globs, path):
    """True when PATTERN, as _glob gives it, matches PATH in any form."""
    return any(_parts_match(*pair) for pair in {(tuple(parts), name) for parts, name in zip(globs, _fold(path))})


def _parts_match(parts, path):
    """True when the pattern PARTS match PATH or a directory above it. A
    pattern with no `/` matches at any depth: when in doubt a file is held.
    It follows every place a part can end at once, so none is slow."""
    starts = [0] + [at + 1 for at, char in enumerate(path) if char == "/"]
    ends = {0} if any("/" in part for part in parts) else set(starts)
    for part in parts:
        if not ends:
            return False
        if part == "**/":
            ends |= {at for at in starts if at > min(ends)}
        elif part == "**":
            ends = set(range(min(ends), len(path) + 1))
        elif part == "*":
            reached, ends = ends, set()
            for at in range(min(reached), len(path) + 1):
                if at in reached or (at - 1 in ends and path[at - 1] != "/"):
                    ends.add(at)
        elif part == "?":
            ends = {at + 1 for at in ends if at < len(path) and path[at] != "/"}
        else:
            names = part[1:-1].split(",") if part.startswith("{") else [part]
            ends = {at + len(name) for name in names for at in ends if path.startswith(name, at)}
    return any(at == len(path) or path[at] == "/" for at in ends)


def _json_pages(text):
    """The JSON values that TEXT holds one after the other, as `gh api
    --paginate` prints them; [None] when it holds anything else."""
    pages, at, text = [], 0, text.strip()
    try:
        while at < len(text):
            page, at = json.JSONDecoder().raw_decode(text, at)
            pages.append(page)
            at += len(text[at:]) - len(text[at:].lstrip())
    except (ValueError, RecursionError):
        return [None]
    return pages


def ci_status(text, head, required=()):
    """(the line to print, exit code) for the CI of the commit HEAD: 0 green,
    1 not green, 2 when TEXT, the REST pages of its check runs and of its
    combined commit status, does not tell. Green needs a success, nothing red
    or pending, and a success of every REQUIRED name."""
    no_answer = f"{LABEL}: this is not the REST answer for the checks of a commit", 2
    kinds = {"check_runs": ("check runs", {}, []), "statuses": ("commit statuses", {}, [])}
    for page in _json_pages(text):
        key = [key for key in kinds if isinstance(page, dict) and isinstance(page.get(key), list)]
        if len(key) != 1 or type(page.get("total_count")) is not int:
            return no_answer
        kind, found, totals = kinds[key[0]]
        totals.append(page["total_count"])
        shas = [page.get("sha")] if key == ["statuses"] else []
        for row in page[key[0]]:
            if not isinstance(row, dict):
                return no_answer
            if key == ["statuses"]:
                name, state = row.get("context"), row.get("state")
            else:
                name, state = row.get("name"), row.get("conclusion") if row.get("status") == "completed" else "pending"
                shas.append(row.get("head_sha"))
            if not (state and isinstance(state, str) and isinstance(name, str) and type(row.get("id")) is int):
                return no_answer
            if row["id"] in found:
                return f"{LABEL}: the same result is listed twice, so another may be missing: read both again", 2
            found[row["id"]] = name, state
        for sha in shas:
            if sha != head:
                return f"{LABEL}: a result is of another commit, {sha}", 2
    for kind, found, totals in kinds.values():
        if not totals:
            return f"{LABEL}: the {kind} are not in the input", 2
        if len(set(totals)) > 1:
            return f"{LABEL}: the pages of the {kind} are not of one moment: read both again", 2
        if len(found) != totals[0]:
            return f"{LABEL}: the list has {len(found)} of {totals[0]} {kind}", 2
    runs, statuses = (list(found.values()) for _, found, _ in kinds.values())
    results = runs + statuses
    red = [f"{name}: {state}" for name, state in results
           if state not in ("success", "pending") and (name in required or state not in ("skipped", "neutral"))]
    pending = [name for name, state in results if state == "pending"]
    missing = [name for name in required if name not in dict(results)]
    if not (results and any(state == "success" for _, state in results)):
        missing = missing or ["nothing succeeded" if results else "nothing ran"]
    if red:
        verdict = f"red ({', '.join(red)})"
    elif pending:
        verdict = f"pending ({', '.join(pending + [name for name in missing if name in required])})"
    elif missing:
        verdict = f"missing ({', '.join(missing)})"
    else:
        return f"ci-status: green ({len(runs)} check run(s), {len(statuses)} commit status(es))", 0
    return "ci-status: " + "".join(char if char.isprintable() else " " for char in verdict), 1


def _changed_files(text, count):
    """(every path in TEXT, the pages of the REST list of a PR's files, whose
    entries must number COUNT; problem). Nothing else is read: another
    tool's words would pass for a path that no pattern matches."""
    entries = [entry for page in _json_pages(text) for entry in (page if isinstance(page, list) else [page])]
    paths, seen = [], set()
    for entry in entries if text.strip() else [None]:
        name, old, status = ([entry.get(key) for key in ("filename", "previous_filename", "status")]
                             if isinstance(entry, dict) else (None, None, None))
        if not isinstance(name, str) or not name or not isinstance(status, str) or not isinstance(old, str | None):
            return None, "the changed files are not the REST list of a PR's files"
        if status in ("renamed", "copied") and not old:
            return None, f"{name} was {status}, but its old path is not listed"
        if name in seen:
            return None, f"{name} is listed twice, so the list may lack another file"
        seen.add(name)
        paths += [old, name] if old else [name]
    if len(entries) != count:
        return None, f"the list has {len(entries)} of the PR's {count} changed files"
    return paths, None if paths else "the list of changed files is empty"


def _unread_gate_paths(profile, keys, patterns):
    """True when PROFILE speaks of gate paths in its settings other than as
    the key PATTERNS were read from, or as a key below them."""
    lines = profile.splitlines()
    end = protocol.frontmatter_end(lines)
    settings, body = (lines, []) if end is None else (lines[1:end], lines[end + 1:])
    spoken = [line for line in (re.sub(r"(?:^|\s)#.*", "", line) for line in settings) if _GATE_PATHS.search(line)]
    read = [line for line in spoken if patterns and line.startswith("gate_paths:")]
    fields = protocol.parse_frontmatter(profile) or {}
    return (len(read) < len(spoken) or any(_GATE_PATHS_KEY.match(line) for line in body)
            or any(key not in keys and not key.startswith("#") and _meant(key, keys) == "gate_paths" for key in fields))


def held_files(text, profile_path, count):
    """(what to print, exit code): 0 when no file a PR changes is one that
    `gate_paths` leaves to a human, in the profile at PROFILE_PATH or, with
    none, in the skill's defaults; 1 naming each that is; 2 when that cannot
    be told, which holds the PR too."""
    paths, problem = _changed_files(text, count)
    if problem:
        return [f"{LABEL}: {problem}"], 2
    keys, _, problems = _canonical_profile_schema(Path(__file__).resolve().parent.parent)
    if problems:
        return problems, 2
    profile = ""
    if profile_path is not None:
        profile, unread = cli.read_file(Path(profile_path), str(profile_path), str)
        if unread or profile is None:
            return [f"{LABEL}: missing or unreadable profile {profile_path}"], 2
    patterns, source = protocol.frontmatter_list(profile, "gate_paths"), " from the profile"
    if _unread_gate_paths(profile, keys, patterns):
        return [f"{LABEL}: the profile writes `gate_paths` where it cannot be read, or empty: run check-profile"], 2
    if not patterns:
        default = f"---\ngate_paths: {keys['gate_paths'][0].strip('`')}\n---\n"
        patterns, source = protocol.frontmatter_list(default, "gate_paths"), ""
    gates = {pattern: _glob(pattern) for pattern in patterns}
    bad = next((pattern for pattern, globs in gates.items() if globs is None), None)
    if bad is not None:
        return [f"{LABEL}: cannot read the gate path {bad!r}: write plain names, `*`, `**`,"
                " `?` (any one character) and `{a,b}`"], 2
    held = []
    for path in dict.fromkeys(paths):
        matched = next((pattern for pattern, globs in gates.items() if _glob_matches(globs, path)), None)
        if matched:
            held.append(f"gate-paths: human ({path} matches {matched})")
    named = f"{'' if source else 'the '}{len(gates)}{source and ' pattern(s)' or ' default pattern(s)'}{source}"
    return (held, 1) if held else ([f"gate-paths: clear ({len(paths)} path(s), {named})"], 0)


def _repo_profile():
    """(the queue profile of the checkout around the working directory, None
    when it has none; problem)"""
    top = cli.checkout()
    if top is None:
        return None, f"{LABEL}: not in a git checkout: run it in the PR's repo, or pass --profile"
    profile = top / ".claude" / "implement-queue.md"
    return (profile if profile.exists() or profile.is_symlink() else None), None


def _header_matches(text):
    """[(pattern, match)] for the header lines of a verdict comment."""
    def read(line):
        """(the match a line starts with, whether it has a bullet or bold)"""
        bullet = _BULLET.match(line)
        body = line[bullet.end() if bullet else 0:].lstrip(" \t*_`")
        patterns = (_SPEC_VERDICT,) if bullet else (_HEAD_SHA, _REV_VERDICT, _SPEC_VERDICT)
        match = next(((p, m) for p in patterns if (m := p.match(body))), None)
        return match, bullet, body

    found, lines = [], text.splitlines()
    for line, below in zip(lines, [*lines[1:], ""]):
        match, bullet, body = read(line)
        if match and match[0] is not _HEAD_SHA and body != line.lstrip():
            # A finding that quotes the marker says more, or wraps.
            wraps = bullet and below.strip() and not _HEADER_END.match(below) and not read(below)[0]
            if wraps or len(line) > _LONG or not _VERDICT_END.fullmatch(body, match[1].end()):
                match = None
        if match:
            found.append(match)
        elif _HEADER_END.match(line):
            break
    return found


def _issues(text):
    """The findings under a comment's Issues heading, each whole."""
    issues, level, fence, gap = [], 0, False, True
    for line in text.splitlines():
        if fence and line[:1].strip() and not _FENCE.fullmatch(line):
            fence = False  # a line that leaves the item leaves its fence too
        heading = None if fence else protocol.HEADING.match(line)
        depth, title = (len(heading[1]), heading[2]) if heading else (7, line)
        titled = heading or line.startswith(("*", "_")) or line.rstrip().endswith((":", ")")) or gap
        section = _SECTION.fullmatch(title) if titled and not fence and len(line) <= _LONG else None
        other = not fence and _OTHER_SECTION.match(title) and (
            section or heading or re.fullmatch(r"\*\*[^*]+\*\*:?\s*(?:\([^()]*\))?\s*", line))
        if other:
            section, level = True, 0
        elif section or (heading and re.match(r"issues\b", title, re.IGNORECASE)):
            opens = not section or section[1].lower() in ("issues", "findings")
            level = min(level or depth, depth) if opens else 0  # a subheading leaves the outer one in charge
        elif heading and depth <= level:
            level = 0
        if section or heading or not level or (not fence and not line.strip("-*_ \t")):
            gap = True  # a heading, a blank line or a horizontal rule
            continue
        marker = None if fence else _BULLET.match(line)
        if _FENCE.fullmatch(line, marker.end() if marker else 0):
            fence = not fence
        if marker:
            issues.append([line[marker.end():].strip()])
        elif line.strip() and issues and (fence or not gap or line[0].isspace()):
            issues[-1].append(line.strip())
        else:
            gap = True  # a paragraph that is no finding
            continue
        gap = False
    issues = [" ".join(lines) for lines in issues]
    return [] if len(issues) == 1 and issues[0].lower().rstrip(".") in _NO_ISSUES else issues


def parse_verdict(text):
    """A verdict comment as data. Two reviewer verdicts give the worse one,
    so a comment that says both never reads as a pass."""
    found = _header_matches(text)
    head = next((m[1] for p, m in found if p is _HEAD_SHA), None)
    verdicts = [(m[1].lower(), m[2]) for p, m in found if p is _REV_VERDICT]
    verdict, score = max(verdicts, key=lambda v: ("pass", "flag", "error").index(v[0]), default=(None, None))
    specialists = [m[1].lower() for p, m in found if p is _SPEC_VERDICT]
    result = {
        "head": head,
        "reviewer_verdict": verdict,
        "score": float(score) if score else None,
        "specialist_verdicts": specialists,
        "blocked": "block" in specialists,
        "issues": _issues(text),
    }
    if not result["issues"] and (verdict == "flag" or result["blocked"]):
        result["note"] = "it flags or blocks but no list of issues was found: read the comment for them"
    return result


def check_update_branch(old_head, new_head, origin_main, root=".", git=None):
    """(problems, exit code) for NEW_HEAD as the merge that an update of the
    branch makes: OLD_HEAD, then a commit of main, and exactly what git makes of
    the two."""
    git = git or cli.runner("git")
    try:
        out = git(["-C", str(root), "rev-list", "--parents", "-n", "1", new_head]).stdout.strip()
    except cli.CLI_FAILURES as err:
        return [f"{LABEL}: git rev-list failed: {cli.detail(err)}"], 2
    parts = out.split()
    if len(parts) != 3:
        return [f"{LABEL}: {new_head} has {max(len(parts) - 1, 0)} parent(s), expected 2 ([old-head, origin-main-commit])"], 1
    _, p1, p2 = parts
    try:
        old_full = git(["-C", str(root), "rev-parse", old_head]).stdout.strip()
    except cli.CLI_FAILURES as err:
        return [f"{LABEL}: git rev-parse {old_head} failed: {cli.detail(err)}"], 2
    if p1 != old_full:
        return [f"{LABEL}: first parent {p1} does not match old-head {old_full}"], 1
    try:
        git(["-C", str(root), "merge-base", "--is-ancestor", p2, origin_main])
    except cli.CLI_FAILURES:
        return [f"{LABEL}: second parent {p2} is not an ancestor of {origin_main}"], 1
    try:
        plain = git(["-C", str(root), "merge-tree", "--write-tree", "--no-messages", p1, p2]).stdout.strip()
        held = git(["-C", str(root), "rev-parse", f"{new_head}^{{tree}}"]).stdout.strip()
    except cli.CLI_FAILURES as err:
        if getattr(err, "returncode", None) == 1:
            return [f"{LABEL}: the parents of {new_head} conflict, so someone chose what it holds"], 1
        return [f"{LABEL}: git merge-tree failed (it needs git 2.38 or later and the history of both parents): {cli.detail(err)}"], 2
    if plain != held:
        return [f"{LABEL}: {new_head} holds changes that a plain merge of its two parents does not"], 1
    return [], 0


def classify_ci(text):
    text = _STAMP.sub("", re.sub(r"\x1b\[[0-9;]*m", "", text))  # colours hide word boundaries
    warned = [line for line in text.splitlines() if _WARNING.fullmatch(line)]
    lines = [line for line in text.splitlines() if line.strip()]
    end = max((at for at, line in enumerate(lines) if _STEP_END.search(line)), default=len(lines) - 1)
    lines = lines[max(end - _NEAR_END, 0):end + 1]
    lines = lines[max((at for at, line in enumerate(lines) if _STEP_START.search(line)), default=0):]
    outage = any(_OUTAGE.search(line) and not _WARNING.fullmatch(line) and not _RETRIED.search("\n".join(lines[at:at + 3]))
                 for at, line in enumerate(lines))
    env_hit = outage or any(_ENV_PATTERNS.search(line) for line in text.splitlines() if not _WARNING.fullmatch(line))
    # The words that end any failed step do not say whether that is why.
    unknown = not env_hit and any(_OUTAGE.search(line) or _ENV_PATTERNS.search(line) for line in warned)
    patch_hit = bool(_PATCH_PATTERNS.search(_MISSING.sub("", text) if unknown else text) or _FAILED.search(text)
                     or (not outage and not unknown and _ENDED.search(text)))
    if env_hit and not patch_hit:
        return {"classification": "environment", "reason": "matched transient/environment failure signals only"}
    if patch_hit and not env_hit:
        return {"classification": "patch", "reason": "matched test/lint/compile failure signals only"}
    if env_hit and patch_hit:
        return {"classification": "ambiguous", "reason": "matched both environment and patch signals (fail closed)"}
    return {"classification": "ambiguous", "reason": "no decisive failure signal matched (fail closed)"}


def _path_overlap(files, claimed):
    """The paths in FILES that CLAIMED also touches; `src/pay/` touches
    everything below it."""
    def touches(a, b):
        return a == b or (a.endswith("/") and b.startswith(a)) or (b.endswith("/") and a.startswith(b))
    return sorted(f for f in files if any(touches(f, c) for c in claimed))


def _named_files(code):
    """The files that CODE, the text between two code marks, names; for a
    pattern such as `src/*.py` or `src/**`, the directory it is in."""
    if "{" in code:
        head, _, rest = code.partition("{")
        names, _, tail = rest.partition("}")
        codes = [f"{head}{name.strip()}{tail}" for name in names.split(",")] if len(code) <= _LONG else []
    else:
        codes = code.split(",")
    found = set()
    for one in codes:
        one = one.strip().replace("\\", "/")
        name = _FILE_NAME.fullmatch(one) or _FILE_PATTERN.fullmatch(one)
        if name:
            found.add(name[1])
    return found


def _files(body):
    """The paths BODY names, as the files the issue is to change."""
    found = set(_FILE_PATH_RE.findall(body))
    text = "\n".join(line for _, line, fence in knowledge_plane.fenced(body.splitlines()) if fence is None and line)
    found.update(path for path in (link.rstrip(".,;:!*_'\"") for link in _BLOB.findall(text)) if _FILE_NAME.fullmatch(path))
    for other in _NO_PROSE.findall(text):
        if other.startswith("`"):
            found |= _named_files(other.strip("`"))
    return found | set(_PROSE_PATH.findall(_NO_PROSE.sub(" ", text)))


def _refs_at(text, at):
    """([(the repo of a link, the repo in `owner/name#1`, number)] of the
    issues TEXT names from AT on, where they end)"""
    refs, ref = [], _ISSUE_REF.match(text, at)
    while ref:
        refs.append((ref[1] or ref[3], ref[5], int(ref[2] or ref[4] or ref[6])))
        at = ref.end()
        between = _REF_NEXT.match(text, at)
        ref = between and _ISSUE_REF.match(text, between.end())
    return refs, at


def _closing_ref(line, at):
    """The issue in the brackets that close the list item LINE, whose text
    starts at AT: `The parser (#2)` or `[The parser](<link>)`."""
    text = line.rstrip(" \t.")
    start = text.rfind("(", at) + 1
    if not start or not text.endswith(")") or _NO_ITEM.match(line, at):
        return []
    refs, end = _refs_at(text, start)
    return refs if end == len(text) - 1 else []


def _listed_refs(body, at, indent, named, read, plain=True):
    """The refs in the list, or on the one line, that starts at AT, below the
    words `Depends on`. INDENT is that of the list item the words are in, None
    when they are in none: an item beside it counts only when it opens with a
    ref. So does every item when the words' own line NAMED one. READ holds
    where the items read before start, so that none is read twice. Below words
    that are not PLAIN, such as `Dependencies`, the list ends at the first item
    that opens with no ref: `Blocks:` and its own list may follow."""
    refs, listed, empty = [], False, False
    while at < len(body) and at not in read:
        start, end = at, body.find("\n", at) + 1 or len(body)
        line, item = body[at:end].rstrip(), _LIST_ITEM.match(body, at, end)
        found, stop = [], at
        if item:
            read.add(start)
        if item and not body[item.end():end].strip():
            line, empty = "", True  # it may be on the next line
        elif item:
            found, stop = _refs_at(body, item.end())
            if not found and indent is not None and len(item[1]) <= indent:
                break
            if not found and not plain:
                read.discard(start)  # `Depends on:` in the item above may read it
                break
            if not plain and _WAITS_FOR_THIS.match(body, stop):
                found = []
            elif not found and not named:
                found = _closing_ref(line, item.end() - start)
            listed, empty = True, False
        elif line and (empty or not (listed and line[0].isspace())):
            if empty or not (listed or named or refs):
                found, stop = _refs_at(body, start + len(line) - len(line.lstrip()))
                empty = False
            if not found:
                break
        refs += found
        at = body.find("\n", max(stop, end - 1)) + 1 or len(body)
    return refs


def _is_denied(body, at):
    """Whether the clause of BODY that goes on at AT says no before it, or
    is struck out."""
    return bool(_DENIED.search(body[max(body.rfind("\n", 0, at) + 1, at - 80):at]))


def _dependencies(body, own_repo):
    """The numbers of the issues BODY says it depends on, in OWN_REPO. When
    that is None, a link is taken to be in it, and `owner/name#1` is not."""
    body, refs = re.sub(r"[^\S\n]", " ", body.replace("\r\n", "\n")), []
    read = set()
    for words in _DEPENDS_ON.finditer(body):
        found, at = _refs_at(body, words.end())
        if words["when"]:
            refs += found if _DONE.match(body, at) else []
            continue
        name = not found and words["plain"] and _OPENS.search(body, max(words.start() - 60, 0), words.start()) and _BY_NAME.match(body, at)
        if name and not _NO_ITEM.match(name[1].lstrip()):
            more, end = _refs_at(body, name.end())
            if body[end:end + 1] == ")":
                found, at = more, end + 1
        refs += found
        line_end = _REFS_END.match(body, at)
        if line_end:
            item = _LIST_ITEM.match(body, body.rfind("\n", 0, words.start()) + 1)
            refs += _listed_refs(body, line_end.end(), len(item[1]) if item else None, bool(found), read, words["plain"])
    for words in _HELD.finditer(body):
        found, at = _refs_at(body, words.end())
        if words["until"] or (_DONE if words["when"] else _FIRST).match(body, at):
            refs += [] if _is_denied(body, words.start()) else found
    for words in _GOES_FIRST.finditer(body):
        start = max(words.start() - 200, 0)
        before = body[start:words.start()]
        ref = _ISSUE_REF.search(before)
        while ref:
            found, at = _refs_at(before, ref.start())
            refs += found if at == len(before) and not _is_denied(body, start + ref.start()) else []
            ref = _ISSUE_REF.search(before, at)
    own = (own_repo or "").lower()
    return list(dict.fromkeys(number for link, name, number in refs
                              if (not link or not own or link.lower() == own) and (not name or name.lower() == own)))


def batch_plan(issues, priorities=(), max_items=3):
    open_nums = {i.get("number") for i in issues if isinstance(i.get("number"), int)}
    prio_map = {p.strip().lower(): idx for idx, p in enumerate(priorities) if p.strip()}

    def prio_key(issue):
        labels = [
            str(lb.get("name") if isinstance(lb, dict) else lb).lower()
            for lb in issue.get("labels") or []
        ]
        rank = min((prio_map.get(lb, len(prio_map)) for lb in labels), default=len(prio_map))
        return (rank, issue.get("number", 0))

    ordered = sorted(issues, key=prio_key)
    selected = []
    skipped = []
    claimed_files = set()
    for issue in ordered:
        num = issue.get("number")
        body = str(issue.get("body") or "")
        own = re.match(_ISSUE_URL, str(issue.get("url"))) or re.match(_ISSUE_URL, str(issue.get("html_url")))
        # One order of all the work may stand in each of its issues.
        deps = [d for d in _dependencies(body, own and own[1]) if d != num]
        open_deps = [d for d in deps if d in open_nums]
        if open_deps:
            skipped.append({"number": num, "reason": f"blocked by open dep(s): {open_deps}"})
            continue
        files = _files(body)
        overlap = _path_overlap(files, claimed_files)
        if overlap:
            skipped.append({"number": num, "reason": f"file overlap: {overlap}"})
            continue
        if len(selected) >= max_items:
            skipped.append({"number": num, "reason": f"batch full (max {max_items})"})
            continue
        selected.append({"number": num, "title": issue.get("title", ""), "files": sorted(files),
                         "unverified_deps": sorted(set(deps))})
        claimed_files.update(files)
    return {"selected": selected, "skipped": skipped}


def _read_input(arg, errors="strict"):
    """(text, problem) of the file ARG or, for "-", of stdin. Both are read
    as UTF-8, which gh and git write: Python's own choice for a pipe on
    Windows is an older code page, in which a name that is not ASCII matches
    no gate path."""
    piped = not arg or arg == "-"
    try:
        if not piped and (errors == "strict" or not Path(arg).is_file()):
            return cli.read_file(arg, arg, str)
        data = sys.stdin.buffer.read() if piped else Path(arg).read_bytes()
        text = data.decode("utf-8-sig", errors)
    except (OSError, UnicodeDecodeError) as err:
        return None, f"cannot read {'stdin' if piped else arg}: {err}"
    return text.replace("\r\n", "\n").replace("\r", "\n"), None


def main(argv):
    """`python3 tools/queue_helper.py <subcommand> ...` — deterministic implement-queue helpers."""
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0 if argv else 2
    cmd, rest = argv[0], list(argv[1:])
    as_json = "--json" in rest
    if as_json:
        rest.remove("--json")

    if cmd == "check-profile":
        skill_root = None
        if "--skill-root" in rest:
            i = rest.index("--skill-root")
            if i + 1 >= len(rest):
                print(USAGE)
                return 2
            skill_root = rest[i + 1]
            del rest[i:i + 2]
        if len(rest) > 1:
            print(USAGE)
            return 2
        name = ".claude/implement-queue.md"
        profile_path = rest[0] if rest else str(Path(cli.project_root(name)) / name)
        model, problems = check_profile(profile_path, skill_root=skill_root)
        if as_json and model is not None:
            model["problems"] = problems
            print(json.dumps(model, indent=2))
            return 1 if problems else 0
        return cli.report(LABEL, problems)

    if cmd == "parse-verdict":
        if len(rest) > 1:
            print(USAGE)
            return 2
        text, prob = _read_input(rest[0] if rest else "-")
        if prob or text is None:
            print(f"{LABEL}: {prob or 'no input'}")
            return 2
        result = parse_verdict(text)
        print(json.dumps(result, indent=2))
        return 0

    if cmd == "check-update-branch":
        if len(rest) not in (3, 4):
            print(USAGE)
            return 2
        old_h, new_h, origin_m = rest[0], rest[1], rest[2]
        root = rest[3] if len(rest) == 4 else "."
        problems, code = check_update_branch(old_h, new_h, origin_m, root=root)
        if code == 2:
            for p in problems:
                print(p)
            return 2
        return cli.report(LABEL, problems)

    if cmd == "ci-status":
        required = []
        while "--required" in rest[:-1]:
            i = rest.index("--required")
            required.append(rest[i + 1])
            del rest[i:i + 2]
        if len(rest) not in (1, 2) or any(arg.startswith("--") for arg in rest) or not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", rest[0]):
            print(USAGE)
            return 2
        text, prob = _read_input(rest[1] if len(rest) > 1 else "-")
        if prob or text is None:
            print(f"{LABEL}: {prob or f'no file {rest[1]}'}")
            return 2
        line, code = ci_status(text, rest[0], required)
        print(line)
        return code

    if cmd == "classify-ci":
        if len(rest) > 1:
            print(USAGE)
            return 2
        text, prob = _read_input(rest[0] if rest else "-", errors="replace")
        if prob or text is None:
            print(f"{LABEL}: {prob or 'no input'}")
            return 2
        result = classify_ci(text)
        if as_json:
            print(json.dumps(result, indent=2))
        else:
            print(f"{LABEL}: {result['classification']} — {result['reason']}")
        return 0

    if cmd == "held-files":
        options = {"--profile": None, "--count": ""}
        for name in options:
            if name in rest[:-1]:
                i = rest.index(name)
                options[name] = rest[i + 1]
                del rest[i:i + 2]
        if len(rest) > 1 or any(arg.startswith("--") for arg in rest) or not re.fullmatch("[0-9]+", options["--count"]):
            print(USAGE)
            return 2
        profile, prob = (options["--profile"], None) if options["--profile"] else _repo_profile()
        if prob:
            print(prob)
            return 2
        text, prob = _read_input(rest[0] if rest else "-")
        if prob or text is None:
            print(f"{LABEL}: {prob or 'no input'}")
            return 2
        lines, code = held_files(text, profile, int(options["--count"]))
        print("\n".join(lines))
        return code

    if cmd == "batch-plan":
        priorities = ()
        max_items = 3
        if "--priorities" in rest:
            i = rest.index("--priorities")
            if i + 1 >= len(rest):
                print(USAGE)
                return 2
            priorities = tuple(rest[i + 1].split(","))
            del rest[i:i + 2]
        if "--max" in rest:
            i = rest.index("--max")
            if i + 1 >= len(rest) or not rest[i + 1].isdigit():
                print(USAGE)
                return 2
            max_items = int(rest[i + 1])
            del rest[i:i + 2]
        if len(rest) > 1:
            print(USAGE)
            return 2
        text, prob = _read_input(rest[0] if rest else "-")
        if prob or text is None:
            print(f"{LABEL}: {prob or 'no input'}")
            return 2
        try:
            issues = json.loads(text)
        except ValueError as err:
            print(f"{LABEL}: invalid JSON input: {err}")
            return 2
        if not isinstance(issues, list) or not all(isinstance(i, dict) for i in issues):
            print(f"{LABEL}: expected a JSON list of issues")
            return 2
        print(json.dumps(batch_plan(issues, priorities=priorities, max_items=max_items), indent=2))
        return 0

    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
