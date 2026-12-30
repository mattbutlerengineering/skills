"""The pipeline protocol's executable knowledge, in one place.

docs/pipeline-protocol.md is the spec; this module is its one
implementation. It owns the stage/skill taxonomy, the artifact tables
(product/feature and maintenance, ADR-0025), artifact-frontmatter
reading and where a file's frontmatter ends (ADR-0118), the skill-file contract (path shape and frontmatter rules,
ADR-0052), the UX conditional, the re-entry conditional, the Ship
outcome (ADR-0101), the checkbox rule, the Operate population
(ADR-0102), delivery completion at Ship (ADR-0147), the retro
short-circuit, and next-stage derivation (ADR-0021).
Tools — the structural lint, the trigger-eval runner — are thin
callers.
"""
import re
from pathlib import Path

STAGES = ["idea", "prd", "ux-design", "architect", "decompose",
          "implement", "verify", "review", "ship", "operate"]
# Maintenance runs enter at a capture step (ADR-0025). Capture is a
# stage skill — it owns defect.md and the router routes to it — but it
# sits outside the product/feature spine, so it is listed separately.
MAINTENANCE_STAGES = ["capture"]
# implement's artifact is code itself; every other stage ships a template
TEMPLATED_STAGES = [s for s in STAGES + MAINTENANCE_STAGES
                    if s != "implement"]
# Utility skills act on work surrounding the pipeline (ADR-0023); they
# have no stage artifact and the router never routes to them, but they are
# full skills for install, lint, ledger, and trigger-eval purposes.
UTILITY_SKILLS = ["animated-diagram", "assembly-line", "audit",
                  "automate", "autorun",
                  "deepen", "doctor",
                  "house-voice", "implement-queue", "improve", "knowledge-base",
                  "launch-demo", "lean", "pipeline-board",
                  "polish", "prisma-migrations", "ux-patterns",
                  "ux-writing", "writing-skills"]
ALL_SKILLS = ["next"] + STAGES + MAINTENANCE_STAGES + UTILITY_SKILLS

# (stage, artifact) rows in pipeline order; implement and the UX
# conditional are handled specially below.
STAGE_ARTIFACTS = [
    ("idea", "idea.md"),
    ("prd", "prd.md"),
    ("ux-design", "ux.md"),
    ("architect", "architecture.md"),
    ("decompose", "breakdown.md"),
    ("implement", "breakdown.md"),
    ("verify", "verification.md"),
    ("review", "review.md"),
    ("ship", "release.md"),
    ("operate", "retro.md"),
]

# (stage, artifact) rows for a maintenance run (ADR-0025), in pipeline
# order. Capture replaces the idea-through-decompose front; re-entry
# depth recorded in defect.md decides whether the architect and decompose
# rows participate; implement's checkboxes live where the
# breakdown-placement rule puts them (see _maintenance_breakdown).
# Verify onward matches the main table — verify is never skippable.
MAINTENANCE_STAGE_ARTIFACTS = [
    ("capture", "defect.md"),
    ("architect", "architecture.md"),
    ("decompose", "breakdown.md"),
    ("implement", "breakdown.md"),
    ("verify", "verification.md"),
    ("review", "review.md"),
    ("ship", "release.md"),
    ("operate", "retro.md"),
]

# Every artifact filename that marks a run dir as *a run at all* — the
# protocol's active-run rule ("at least one artifact") over both
# orientation tables. "code" never appears: implement's artifact is the
# breakdown's checkboxes, already covered by decompose's row.
RUN_ARTIFACTS = sorted({artifact for _, artifact
                        in STAGE_ARTIFACTS + MAINTENANCE_STAGE_ARTIFACTS})

# The one frontmatter fence (ADR-0118): `---` at column 0, trailing
# whitespace allowed. `\s*` also absorbs a kept line end, so lines from
# splitlines() and from splitlines(keepends=True) give one answer.
_FENCE = re.compile(r"^---\s*$")
# Bullet-and-whitespace shape aligned with knowledge_plane.ROW (the
# dispatch-plane row grammar) so completion counting and dispatch agree
# about the same line; separate owner by design — this seam stays
# factory-agnostic and captures the checked state.
# Matched one line at a time, with the same trailing whitespace ROW
# demands: a box glued to its text, or a bullet wrapped onto the next
# line, is a row to neither reader.
_CHECKBOX = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s")
# The fence rule (CommonMark's, as knowledge_plane.fenced reads it): a
# box inside a fenced block is quoted — a template, a defect's evidence —
# not a work item. A copy, because this seam must not import that one;
# change them together.
_FENCE_OPEN = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE = re.compile(r"^\s*(`{3,}|~{3,})[ \t]*$")


def frontmatter_end(lines):
    """The index of the line that closes the frontmatter block opening
    LINES, else None (ADR-0118). The block is lines[1:end] and the body
    lines[end + 1:]. None when LINES is empty, its first line is not a
    fence (an indented opener included), or no later line closes it;
    the first closing fence wins, so an empty block ends at 1."""
    # A UTF-8 BOM (Windows editors) opens the first line without being
    # part of the fence.
    if not lines or not _FENCE.match(lines[0].removeprefix("\ufeff")):
        return None
    for index in range(1, len(lines)):
        if _FENCE.match(lines[index]):
            return index
    return None


def read_frontmatter(path):
    """Parse a `key: value` frontmatter block into a dict.

    Single error contract: returns None when the file has no frontmatter
    block; a present-but-fieldless block is an empty dict. Callers decide
    what a missing block means for them. Values may be `|` literal block
    scalars (following indented lines joined with newlines), or, under a
    key with an empty value, a one-level `key: value` map read as a dict
    (see _nested_map). The block
    is the one frontmatter_end bounds; CRLF files split like LF ones.
    """
    return parse_frontmatter(path.read_text(encoding="utf-8"))


def parse_frontmatter(text, raw=False):
    """read_frontmatter's parse of text a caller already read (ADR-0094:
    parse_run reads prd.md once, guarded, and parses its frontmatter
    from that text). A plain scalar loses one matching pair of
    surrounding quotes (#1954) and a trailing `# comment` unless `raw`,
    which the skill-description check needs: a quoted description is the
    defect it reports."""
    lines = text.splitlines()
    end = frontmatter_end(lines)
    if end is None:
        return None
    fields = {}
    key = None
    block_lines = None
    nested_lines = None
    for line in lines[1:end]:
        if block_lines is not None and (line.startswith("  ") or not line.strip()):
            block_lines.append(line[2:])
            continue
        if nested_lines is not None and (line[:1].isspace() or not line.strip()):
            nested_lines.append(line)
            continue
        if key is not None and block_lines is not None:
            fields[key] = "\n".join(block_lines).rstrip("\n")
        if key is not None and nested_lines is not None:
            fields[key] = _nested_map(nested_lines)
        key = None
        block_lines = None
        nested_lines = None
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        if not raw:
            value = _uncomment(value)
        if value == "|":
            block_lines = []
        else:
            fields[key] = value if raw else _unquote(value)
            if value == "":
                nested_lines = []
    if key is not None and block_lines is not None:
        fields[key] = "\n".join(block_lines).rstrip("\n")
    if key is not None and nested_lines is not None:
        fields[key] = _nested_map(nested_lines)
    return fields


# A YAML comment: `#` at the start or after a space. It must also be
# followed by one, so a value naming an issue (`#419`) is kept whole.
_COMMENT = re.compile(r"(?:^|(?<![ \t])[ \t]+)#(?:[ \t].*)?$")
_QUOTED = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'(?!'))(.*)$""")


def _uncomment(value):
    """VALUE without a trailing `# comment`. A `#` inside quotes is text,
    and a flow list, a block marker or a quote that never closes is left
    as written."""
    if value[:1] in ("[", "{", "|", ">"):
        return value
    if value[:1] in ("'", '"'):
        quoted = _QUOTED.match(value)
        rest = _COMMENT.match(quoted[2]) if quoted else None
        return quoted[1] if rest else value
    return _COMMENT.split(value, maxsplit=1)[0]


def _unquote(value):
    """VALUE without one matching pair of surrounding quotes
    (`"not-applicable"` is not-applicable); anything else as it was."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1].strip()
    return value


def _nested_map(lines):
    """The value of a key whose own value is empty, from the indented
    lines under it (#1777): those lines belong to that key and never set
    a top-level field. A one-level `key: value` block — its first line
    an entry, every entry at that line's indent — reads as a dict; any
    other block (a `- item` list, no lines at all) keeps the empty value
    the key always had."""
    body = [line for line in lines if line.strip()]
    if not body:
        return ""
    first = body[0]
    indent = len(first) - len(first.lstrip())
    if first.lstrip().startswith("-") or ":" not in first:
        return ""
    entries = {}
    for line in body:
        if len(line) - len(line.lstrip()) == indent and ":" in line:
            name, value = (part.strip() for part in line.split(":", 1))
            entries[name] = _uncomment(value)
    return entries


_FIELD = re.compile(r"\s*([A-Za-z_][\w-]*)\s*:(?=\s|$)")
_ITEM_MARKER = re.compile(r"-(?:\s+|$|(?![\d-]))|[*+\u2022]\s+|\d+[.)]\s+")
_BLOCK_SCALAR = re.compile(r"[|>][+-]?\d?[+-]?")
_NO_ITEMS = {"none", "null", "~", "n/a"}
# What closes a quote that is open at the start of a line.
_CLOSES = {'"': re.compile(r'(?:[^"\\]|\\.)*"'), "'": re.compile(r"(?:[^']|'')*'(?!')")}


def frontmatter_list(text, key):
    """The items of the frontmatter field KEY, in any form people write a
    list: `- item` lines, `[a, b]`, a `|` block (one item a line), or a
    single value. [] when it is absent, empty or `none`. Invalid YAML and a
    repeated key are read too: an item may come back rough, never dropped.
    (parse_frontmatter reads a `- item` list as empty.)"""
    lines = text.splitlines()
    end = frontmatter_end(lines)
    named = re.compile(rf"\s*{re.escape(key)}\s*:(.*)")
    items, value, body, depth = [], None, [], 0
    holds = None  # the indent of a field above whose value is the lines under it
    for line in lines[1:end] if end else []:
        if not line.strip():
            continue
        indent = _indent(line)
        ours = named.match(line)
        if ours and indent > (depth if value is not None else holds if holds is not None else indent):
            ours = None  # text of the field it sits in
        field = _FIELD.match(line)
        # A capitalised `Note: ...` is a sentence that wrapped, not a field.
        ends = ours or (field and field[1][0].islower()
                        and (value is None or indent <= depth))
        if ends and value is not None:
            items += _field_items(value, body)
            value = None
        if ours:
            value, body, depth, holds = ours[1].strip(), [], indent, None
        elif value is not None:
            body.append(line)
        elif field and (holds is None or indent <= holds):
            rest = _uncomment(line[field.end():].strip())
            holds = indent if not rest or _BLOCK_SCALAR.fullmatch(rest) else None
    if value is not None:
        items += _field_items(value, body)
    if len(items) == 1 and items[0].lower().rstrip(".") in _NO_ITEMS:
        return []
    return [item for item in items if item]


def _field_items(value, body):
    """The items of one field: VALUE on its own line, BODY the lines under it."""
    bare = _uncomment(value)
    if _BLOCK_SCALAR.fullmatch(bare):
        if bare[0] == "|":
            return [line.strip() for line in body]
        return [" ".join(line.strip() for line in body)]
    if not bare:
        value = ""
        while body and re.match(r"\s*#(?:\s|$)", body[0]):
            body = body[1:]
        if body and body[0].lstrip().startswith("["):
            value, body = body[0].strip(), body[1:]
    elif _ITEM_MARKER.match(value):  # `key: - a`, level with the items under it
        level = body[0][:len(body[0]) - len(body[0].lstrip())] if body else ""
        value, body = "", [level + value, *body]
    if value[:1] == "[":
        items, rest = _flow_items(value)
        if rest is None:
            items, rest = _flow_items("\n".join([value, *body]))
            body = [line for line in (rest or "").splitlines() if line.strip()]
        elif _uncomment(rest.strip()):  # `[P1] text`: a value, not a list
            return _block_items(body, value)
        return [_scalar(item) for item in items] + _block_items(body)
    return _block_items(body, value)


def _quote_after(line, quote, opens):
    """The quote still open after LINE: QUOTE was open before it, or LINE
    OPENS an entry and may start with one."""
    if opens and line[:1] in _CLOSES:
        quote, line = line[0], line[1:]
    return quote if quote and not _CLOSES[quote].match(line) else None


def _block_items(body, value=""):
    """One string per entry, VALUE the first. An entry opens at a list
    marker no deeper than the first one, or, in a block that starts with
    one, at a `key: value` line no deeper than that; every other line
    continues the one above. Comment lines go, unless a quote is open."""
    items = [[value]] if value else []
    quote = _quote_after(value, None, True)
    fields = (_indent(body[0]) if not value and body and _FIELD.match(body[0]) else -1)
    depth = None
    for line in body:
        text = line.strip()
        folded = bool(items) and _BLOCK_SCALAR.fullmatch(items[-1][0])
        if not quote and not folded and re.match(r"#(?:\s|$)", text):
            continue
        marker = None if quote else _ITEM_MARKER.match(text)
        opens = True
        if marker and (depth is None or _indent(line) <= depth or items[-1][0].endswith(":")):
            depth = _indent(line)
            text = text[marker.end():]
        elif items and (quote or _indent(line) > fields or not _FIELD.match(text)):
            opens = False
        if opens:
            items.append([text])
        else:
            items[-1].append(text)
        quote = _quote_after(text, quote, opens)
    return [_join(item) for item in items]


def _join(lines):
    """The text of one entry written over LINES."""
    if _BLOCK_SCALAR.fullmatch(_uncomment(lines[0])):
        return " ".join(lines[1:])
    quote, at = _quote_after(lines[0], None, True), 1
    while quote and at < len(lines):
        quote = _quote_after(lines[at], quote, False)
        at += 1
    if quote or lines[0][:1] not in _CLOSES:
        at = 0
    head = [_scalar(" ".join(lines[:at]))] if at else []
    tail = lines if quote else [_COMMENT.split(line, maxsplit=1)[0] for line in lines[at:]]
    return " ".join(" ".join([*head, *tail]).split())


def _flow_items(value):
    """(items, rest) of a `[a, "b, c"]` list: split at each comma outside
    quotes and inner brackets, comments dropped. REST is the text after the
    bracket that closes it, or None when nothing does."""
    items, item, depth, quote, at = [], "", 0, None, 1
    while at < len(value):
        char = value[at]
        if quote == '"' and char == "\\":
            char = value[at:at + 2]
        elif quote:
            quote = None if char == quote else quote
        elif char in "\"'" and (not item.strip() or char == value[at - 1] == "'"):
            quote = char  # an item's first, or the second of a doubled ''
        elif char == "#" and value[at - 1].isspace() and value[at + 1:at + 2].strip() == "":
            at = value.find("\n", at)
            if at < 0:
                break
            continue
        elif char in "[{":
            depth += 1
        elif char in "]}" and depth:
            depth -= 1
        elif char == "]":
            return [*items, item], value[at + 1:]
        elif char == "," and not depth:
            items.append(item)
            item, char = "", ""
        item += char
        at += len(char) or 1
    return [*items, item], None


def _scalar(item):
    """ITEM on one line, without its comment and quotes, its quote escapes
    undone."""
    item = " ".join(item.split())
    quoted = _QUOTED.match(item)
    if not quoted:
        return _uncomment(item)
    if quoted[2] and not _COMMENT.match(quoted[2]):
        return item
    inner = quoted[1][1:-1]
    return (inner.replace("''", "'") if item[0] == "'"
            else re.sub(r'\\(["\\])', r"\1", inner))


# Pi (oh-my-pi) caps a skill description at 1024 chars; a longer one
# loads on Claude but silently drops the skill on omp (ADR-0027).
SKILL_DESCRIPTION_LIMIT = 1024
# YAML 1.2 indicator characters, plus the reserved backtick: a plain
# scalar may not begin with one. With `: ` and ` #` (which end a plain
# scalar mid-line) these are the shapes under which a strict YAML loader
# reads a description differently from read_frontmatter's plain
# `key: value` split — and may drop the skill outright (PRD-0007).
_YAML_INDICATORS = "-?:,[]{}#&*!|>'\"%@`"


def skill_path(root, slug):
    """skills/<slug>/SKILL.md under a plugin root — the one place the
    skill-file path shape lives (ADR-0052)."""
    return Path(root) / "skills" / slug / "SKILL.md"


def _bare_scalar_problems(label, description):
    """The three shapes that stop a description being one bare YAML
    scalar, as problem strings in a fixed order (contains `: `, contains
    ` #`, starts with an indicator). Substring tests only — no YAML
    parser. [] for a bare scalar, and for a missing description, whose
    own string has already fired."""
    if not description:
        return []
    prefix = f"{label} description is not a bare YAML scalar: "
    return (
        ([prefix + "contains ': '"] if ": " in description else [])
        + ([prefix + "contains ' #'"] if " #" in description else [])
        + ([prefix + f"starts with {description[0]!r}"]
           if description[0] in _YAML_INDICATORS else [])
    )


def repeated_keys(text):
    """The top-level frontmatter keys TEXT writes more than once, in
    first-repeat order. parse_frontmatter keeps the last; a strict YAML
    loader rejects the file, so the plain split and the loader differ."""
    lines = text.splitlines()
    end = frontmatter_end(lines)
    seen, repeated = set(), []
    for line in lines[1:end] if end is not None else []:
        if line[:1].isspace() or ":" not in line:
            continue
        key = line.split(":", 1)[0].strip()
        if key in seen and key not in repeated:
            repeated.append(key)
        seen.add(key)
    return repeated


def skill_file_frontmatter_problems(path, slug, label=None):
    """Problem strings for one SKILL.md file at PATH — the single error
    contract behind lint's skill checker, doctor, and the trigger-eval
    loader (ADR-0052): the file exists, has a frontmatter block, its
    name matches the slug, and its description is present, within Pi's
    limit, and one bare YAML scalar (so a strict loader reads what the
    plain split read). [] when conformant."""
    path = Path(path)
    label = label or f"skills/{slug}/SKILL.md"
    if not path.is_file():
        return [f"missing {label}"]
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        return [f"{label} cannot be read: {err}"]
    fields = parse_frontmatter(text, raw=True)
    if fields is None:
        return [f"{label} has no frontmatter block"]
    description = fields.get("description")
    name = fields.get("name")
    repeats = [f"{label} frontmatter repeats the key {key!r}"
               for key in repeated_keys(text)]
    if isinstance(name, str):
        name = _unquote(name)
    if isinstance(description, dict):
        return ([f"{label} frontmatter name is {name!r}, "
                 f"expected {slug!r}"]
                if name != slug else []) + [
            f"{label} description is not a bare YAML scalar: it is a "
            "nested map"] + repeats
    return (
        ([f"{label} frontmatter name is {name!r}, "
          f"expected {slug!r}"]
         if name != slug else [])
        + repeats
        + ([f"{label} frontmatter has no description"]
           if not description else [])
        + ([f"{label} description exceeds Pi's "
            f"{SKILL_DESCRIPTION_LIMIT}-char limit"]
           if description
           and len(description) > SKILL_DESCRIPTION_LIMIT else [])
        + _bare_scalar_problems(label, description)
    )


def skill_frontmatter_problems(root, slug):
    """Problem strings for skills/<slug>/SKILL.md under plugin ROOT."""
    return skill_file_frontmatter_problems(
        skill_path(root, slug), slug, f"skills/{slug}/SKILL.md")


def _ux_skipped(run_dir):
    """UX Design is skipped only when prd.md records ux: not-applicable.
    A missing prd.md or missing ux: field means the decision hasn't been
    made, so the stage still counts as pending."""
    prd = run_dir / "prd.md"
    if not prd.is_file():
        return False
    return (read_frontmatter(prd) or {}).get("ux") == "not-applicable"


# What Ship actually reached, recorded in release.md frontmatter
# (ADR-0101). `released` and `rolled-back` are reached outcomes — the
# ship skill's failed ship whose rollback plan ran is a complete
# release.md. `prepared` is a prepare-and-stop release waiting on the
# pull request its `pending-merge:` names, written back to `released`
# once that merges.
SHIP_OUTCOMES = ("released", "rolled-back", "prepared")
_SHIP_REACHED = SHIP_OUTCOMES[:2]


def _ship_reached(run_dir):
    """Ship is complete when release.md records an outcome the stage
    actually reached (ADR-0101): `outcome: released` or `rolled-back`.
    `prepared` — and any value outside SHIP_OUTCOMES, which fails
    closed — leaves the stage pending, so a run never reaches Operate
    over a release artifact that disagrees with production. A
    release.md with no `outcome:` field predates the field and still
    counts: every release written before ADR-0101 would otherwise fall
    back to Ship."""
    release = run_dir / "release.md"
    if not release.is_file():
        return False
    outcome = (read_frontmatter(release) or {}).get("outcome")
    return outcome is None or outcome in _SHIP_REACHED


def checkbox_progress(path):
    """(checked, total) counts of the file's checkboxes under this
    seam's own grammar; a missing file counts (0, 0)."""
    path = Path(path)
    if not path.is_file():
        return (0, 0)
    boxes = checkboxes(path.read_text(encoding="utf-8"))
    return (sum(1 for box in boxes if box in "xX"), len(boxes))


def checkboxes(text):
    """The state (`x`, `X` or a space) of each checkbox in TEXT. One in a
    fenced code block or an HTML comment is not a work item."""
    lines = _unfenced(drop_commented_lines(text.splitlines(True)))
    return [match.group(1) for match in map(_CHECKBOX.match, lines) if match]


def _fence_after(line, fence):
    """The marker of the fenced block open after LINE, else None; FENCE is
    the one open before it."""
    if fence is not None:
        close = _FENCE_CLOSE.match(line)
        closes = (close and close.group(1)[0] == fence[0]
                  and len(close.group(1)) >= len(fence))
        return None if closes else fence
    opened = _FENCE_OPEN.match(line)
    if opened and not (opened.group(1)[0] == "`" and "`" in opened.group(2)):
        return opened.group(1)
    return None


def _unfenced(lines):
    """The lines outside every fenced code block; an unclosed fence
    swallows the rest, as knowledge_plane.unfenced does."""
    fence = None
    for line in lines:
        before, fence = fence, _fence_after(line, fence)
        if before is None and fence is None:
            yield line


HEADING = re.compile(r" {0,3}(#{1,6})\s+(.*)")


def drop_commented_lines(lines):
    """LINES with each one a comment has commented out blanked, so the
    numbering holds. When in doubt a line stays: hiding open work would let
    a stage pass, so a comment counts only where Markdown hides it
    (_comment_end)."""
    lines, fence, at = list(lines), None, 0
    while at < len(lines):
        before, fence = fence, _fence_after(lines[at], fence)
        end = _comment_end(lines, at) if before is None and fence is None else at
        lines[at + 1:end + 1] = [""] * (end - at)
        at = end + 1
    return lines


def _indent(line):
    """The columns LINE is indented, a tab reaching the next multiple of 4
    as Markdown counts it."""
    return len(line[:len(line) - len(line.lstrip(" \t"))].expandtabs(4))


def _comment_end(lines, at):
    """The index of the line closing the comment that starts lines[at], or
    AT itself when it hides no further line: the comment does not start its
    line, another one opens before it closes, or a line in it is indented
    less, which ends the list item it sits in."""
    text = lines[at].lstrip(" \t")
    if not text.startswith("<!--") or "-->" in text:
        return at
    indent = _indent(lines[at])
    for index in range(at + 1, len(lines)):
        line = lines[index]
        inside, close, _rest = line.partition("-->")
        if "<!--" in inside or (line.strip() and _indent(line) < indent):
            return at
        if close:
            return index
    return at


def _all_boxes_checked(path):
    """Every checkbox in the file is checked. Zero checkboxes counts as
    incomplete — no checkboxes is no evidence of implementation, and the
    breakdown (wherever the run keeps it) always emits them."""
    checked, total = checkbox_progress(path)
    return total > 0 and checked == total


# Operate's population line (ADR-0102): how many people the retro
# actually observed, from a named source, in retro.md frontmatter. `0`
# is a valid count — it changes the retro's verdict vocabulary, never
# its validity.
RETRO_POPULATION_FIELDS = ("users-observed", "signal-source")
_COUNT = re.compile(r"[0-9]+")


def _retro_populated(run_dir):
    """Operate is complete when retro.md carries its population line
    (ADR-0102): `users-observed:` a count of zero or more and
    `signal-source:` naming where it came from. A placeholder, a
    negative or non-integer count, or either field without the other
    leaves the stage pending. A retro.md with neither field predates
    the line and still counts, as every retro written before ADR-0102
    does — otherwise every finished run would reopen as active."""
    retro = run_dir / "retro.md"
    if not retro.is_file():
        return False
    fields = read_frontmatter(retro) or {}
    count = fields.get("users-observed")
    source = fields.get("signal-source")
    if count is None and source is None:
        return True
    return (isinstance(count, str) and _COUNT.fullmatch(count) is not None
            and isinstance(source, str) and bool(source)
            and not _is_placeholder(source))


def _is_placeholder(value):
    """A template slot left unfilled: `<...>`, as TEMPLATE.md writes it."""
    return value.startswith("<") and value.endswith(">")


def run_ref(root, run_dir):
    """The protocol run-ref for a run directory: docs/ is the product
    run; docs/features/<slug> and docs/fixes/<slug> carry their scale
    in the parent name."""
    rel = Path(run_dir).relative_to(Path(root))
    if rel == Path("docs"):
        return "product"
    scale = "feature" if rel.parent.name == "features" else "maintenance"
    return f"{scale}:{rel.name}"


def is_maintenance_run(run_dir):
    """A maintenance run is recognized without a manifest: it lives under
    docs/fixes/<slug>/ (the run-discovery rule), so an empty fixes
    directory orients to capture before any artifact exists. The folder
    alone decides (#2180): a defect.md in a product or feature run does
    not move it onto the maintenance ladder, so the ladder always agrees
    with run_ref's kind."""
    run_dir = Path(run_dir)
    return (run_dir.parent.name == "fixes"
            and run_dir.parent.parent.name == "docs")


# A completed feature or fix run the operate skill compacted (#2058):
# its directory keeps summary.md (and prd.md or breakdown.md when they
# carry typed ids) and nothing else, so no stage artifact can orient
# it. The product run at docs/ is not covered: docs/ holds the
# project's own docs, and a docs/summary.md there is not a compaction.
COMPACTED_SUMMARY = "summary.md"


def _compacted(run_dir):
    return (run_dir.parent.name in ("features", "fixes")
            and run_dir.parent.parent.name == "docs"
            and (run_dir / COMPACTED_SUMMARY).is_file())


def _says_no_run(path):
    """Whether the file at PATH does not say that it is of a run. Every
    artifact starts with frontmatter; a block without an end, or a file
    that cannot be read, may be one."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    fields = parse_frontmatter(text)
    return not (fields is None and _FENCE.match(text.partition("\n")[0]) or {"stage", "run"} & set(fields or ()))


def _unmarked_in_docs(run_dir):
    """(the artifact names in docs/ itself, those of files that do not say
    they are of a run); none for the folder of a feature or a fix."""
    run_dir = Path(run_dir)
    if run_dir.name != "docs" or run_dir.parent.name in ("features", "fixes") and run_dir.parent.parent.name == "docs":
        return [], []
    names = [name for name in RUN_ARTIFACTS if (run_dir / name).is_file()]
    return names, [name for name in names if _says_no_run(run_dir / name)]


def own_documents(run_dir):
    """The names of the files in RUN_DIR that are named like artifacts but
    are the project's own documents: those in docs/ itself, when none of
    them says that it is of a run."""
    names, unmarked = _unmarked_in_docs(run_dir)
    return names if names == unmarked else []


def unmarked_artifacts(run_dir):
    """The names of the files that count for the product run though they do
    not say so: each may be the project's own document."""
    names, unmarked = _unmarked_in_docs(run_dir)
    counted = {artifact for _, artifact in STAGE_ARTIFACTS}  # defect.md is on no product run's ladder
    return [name for name in unmarked if name in counted] if names != unmarked else []


def completed_by_unmarked(run_dir):
    """Those of them that make a run count as complete by themselves."""
    return [name for name in unmarked_artifacts(run_dir) if name in ("release.md", "retro.md")]


UNMARKED = ("has no frontmatter at its top with a stage: or a run:, and is counted for this run:"
            " if it is the project's own document, the run has no artifact for its stage yet")


OWN_DOCUMENT = "has no frontmatter at its top with a stage: or a run: — taken for the project's own document, not for a run"


def holds_run(run_dir):
    """Whether RUN_DIR holds an artifact of a run."""
    return any((run_dir / name).is_file() for name in RUN_ARTIFACTS) and not own_documents(run_dir)


def _re_entry_architect(run_dir):
    """Re-entry depth is decided at capture time and recorded in
    defect.md frontmatter (re-entry: implement | architect). Only an
    explicit architect re-entry brings the architecture.md +
    breakdown.md chain into the run; otherwise those stages are
    skipped."""
    defect = run_dir / "defect.md"
    if not defect.is_file():
        return False
    return (read_frontmatter(defect) or {}).get("re-entry") == "architect"


def _maintenance_breakdown(run_dir):
    """The breakdown-placement rule: checkboxes live inline in defect.md
    with re-entry: implement, and in breakdown.md with re-entry:
    architect. There is no third option."""
    name = "breakdown.md" if _re_entry_architect(run_dir) else "defect.md"
    return run_dir / name


def breakdown_path(run_dir):
    """Where this run's implement checkboxes live: breakdown.md, except
    a re-entry: implement maintenance run keeps them inline in
    defect.md (the breakdown-placement rule, ADR-0025)."""
    run_dir = Path(run_dir)
    if is_maintenance_run(run_dir):
        return _maintenance_breakdown(run_dir)
    return run_dir / "breakdown.md"


def _stage_complete(stage, artifact, run_dir):
    if stage == "implement":
        return _all_boxes_checked(run_dir / "breakdown.md")
    if stage == "ux-design":
        return (run_dir / artifact).is_file() or _ux_skipped(run_dir)
    if stage == "ship":
        return _ship_reached(run_dir)
    if stage == "operate":
        return _retro_populated(run_dir)
    return (run_dir / artifact).is_file()


def _maintenance_stage_complete(stage, artifact, run_dir):
    if stage == "implement":
        return _all_boxes_checked(_maintenance_breakdown(run_dir))
    if stage in ("architect", "decompose"):
        return ((run_dir / artifact).is_file()
                or not _re_entry_architect(run_dir))
    if stage == "ship":
        return _ship_reached(run_dir)
    if stage == "operate":
        return _retro_populated(run_dir)
    return (run_dir / artifact).is_file()


def retro_pending(run_dir):
    """Whether a run still owes a post-launch Operate retrospective
    (ADR-0147). False before Ship reaches a real outcome, once a retro
    is populated (or predates ADR-0102), or once compacted."""
    run_dir = Path(run_dir)
    if _compacted(run_dir) and not (run_dir / "retro.md").is_file():
        return False
    if (run_dir / "retro.md").is_file():
        return not _retro_populated(run_dir)
    return _ship_reached(run_dir)


def next_stage(run_dir):
    """First stage in pipeline order that is not complete. A populated
    retro.md marks the whole run complete regardless of earlier gaps
    (the protocol's run-discovery rule and the router's step 6 both
    key on it); a retro.md without its population line is Operate not
    yet complete, whatever lies before it (ADR-0102). Without a retro, a
    compacted feature or fix run (summary.md, #2058) is complete, and a
    reached release.md (released, rolled-back, or legacy without
    outcome:) completes delivery so shipped runs leave the active queue
    while Operate runs post-launch on demand (ADR-0147). Maintenance
    runs walk their own rows (ADR-0025); every other run walks the
    product/feature table."""
    run_dir = Path(run_dir)
    if (run_dir / "retro.md").is_file():
        return "complete" if _retro_populated(run_dir) else "operate"
    if _compacted(run_dir):
        return "complete"
    if _ship_reached(run_dir):
        return "complete"
    if is_maintenance_run(run_dir):
        rows = MAINTENANCE_STAGE_ARTIFACTS
        complete = _maintenance_stage_complete
    else:
        rows = STAGE_ARTIFACTS
        complete = _stage_complete
    for stage, artifact in rows:
        if not complete(stage, artifact, run_dir):
            return stage
    return "complete"


def _stage_skipped(stage, artifact, run_dir):
    """Completion excused by rule rather than by artifact: the ux:
    conditional, with no ux.md actually written."""
    return (stage == "ux-design"
            and not (run_dir / artifact).is_file()
            and _ux_skipped(run_dir))


def _maintenance_stage_skipped(stage, artifact, run_dir):
    """Completion excused by rule rather than by artifact: re-entry:
    implement drops the architect + decompose chain (ADR-0025), unless
    the artifact was written anyway."""
    return (stage in ("architect", "decompose")
            and not (run_dir / artifact).is_file()
            and not _re_entry_architect(run_dir))


# Every state stage_states may return, in roster order. The renderers
# (the pipeline-board grammar and boilerplate legend, the assembly
# line's crate card) draw each one.
STAGE_STATES = ("done", "current", "ahead", "missing", "skipped")


def stage_states(run_dir):
    """Every stage of this run's own ladder, in order, with its state:
    done | current | ahead | missing | skipped. The full form of the
    next_stage walk — the one "current" row IS next_stage (a complete
    run has no current row), "skipped" marks completion excused by rule
    rather than by artifact, and a stage after current whose artifact
    exists anyway reads "done" so a gapped run shows its gap. An
    incomplete stage before current — or anywhere in a complete run —
    was passed over, not yet reached: it reads "missing", never "ahead"
    (#2281; only a retro.md can place a run past a gap, ADR-0102).
    A compacted run (#2058) reads "done" throughout: its stage
    artifacts are in git history, not the tree."""
    run_dir = Path(run_dir)
    if is_maintenance_run(run_dir):
        rows = MAINTENANCE_STAGE_ARTIFACTS
        complete = _maintenance_stage_complete
        skipped = _maintenance_stage_skipped
    else:
        rows = STAGE_ARTIFACTS
        complete = _stage_complete
        skipped = _stage_skipped
    if _compacted(run_dir) and not (run_dir / "retro.md").is_file():
        return [(stage, "done") for stage, _ in rows]
    current = next_stage(run_dir)  # "complete" matches no row
    shipped_only = (current == "complete"
                    and not (run_dir / "retro.md").is_file()
                    and _ship_reached(run_dir))
    # Past current, an incomplete stage is ahead; before it (and
    # throughout a retro-complete run, which matches no row) it is
    # missing. A delivery-complete run without a retro keeps Operate
    # ahead (post-launch, ADR-0147) while earlier gaps stay missing.
    past_current = False
    states = []
    for stage, artifact in rows:
        if complete(stage, artifact, run_dir):
            state = ("skipped" if skipped(stage, artifact, run_dir)
                     else "done")
            if shipped_only and stage == "ship":
                past_current = True
        elif stage == current:
            state = "current"
            past_current = True
        else:
            state = "ahead" if past_current else "missing"
        states.append((stage, state))
    return states


# The seed-backlog entry grammar (ADR-0029): docs/backlog.md is an
# advisory bullet list, one seed per line, each carrying its origin
# run-ref and optionally the run that claimed it. Only `- ` bullets are
# held to the grammar; the run-ref forms mirror the protocol doc's
# "Seed backlog (optional)" section.
_BACKLOG_RUN_REF = re.compile(
    r"product|feature:[a-z0-9-]+|maintenance:[a-z0-9-]+"
    r"|session:\d{4}-\d{2}-\d{2}")
_BACKLOG_ENTRY = re.compile(
    r"- (?P<text>.+?) \(from: (?P<origin>[^()]+)\)"
    r"(?: \(claimed: (?P<claimed>[^()]+)\))?")
# A list item that ends as a seed does, whatever its marker.
_SEED_LIKE = re.compile(rf" {{0,3}}(?:[-*+]|\d{{1,9}}[.)])\s+\S.* \((?:from|claimed): (?:{_BACKLOG_RUN_REF.pattern})\)\s*$")
# A (claimed: ...) inside the seed text: the marker came before (from:).
_MISORDERED_CLAIM = re.compile(r"\(claimed: [^()]+\)")


def _backlog_refs(match):
    """The (marker, run-ref) pairs a matched entry carries; claimed may
    be absent."""
    return [(marker, match.group(marker))
            for marker in ("origin", "claimed")
            if match.group(marker) is not None]


def parse_backlog(text):
    """Parse backlog text into entries {line, text, origin, claimed}
    (line is the 1-based file line, claimed is None on unclaimed
    seeds). Never raises: malformed bullets, non-bullet lines and lines
    commented out are skipped — check_backlog is where they become problems."""
    entries = []
    for number, line in enumerate(
            drop_commented_lines(text.splitlines()), 1):
        match = _BACKLOG_ENTRY.fullmatch(line)
        if (not match or _MISORDERED_CLAIM.search(match["text"])
                or not all(_BACKLOG_RUN_REF.fullmatch(ref)
                           for _, ref in _backlog_refs(match))):
            continue
        entries.append({"line": number,
                        "text": match.group("text"),
                        "origin": match.group("origin"),
                        "claimed": match.group("claimed")})
    return entries


def check_backlog(text):
    """Problem strings (`backlog: line N: ...`) for every bullet line
    that breaks the entry grammar, and every other list item that ends as a
    seed does; [] when conformant. Other lines (header, blanks, prose) and
    commented-out ones are ignored, and malformed input yields problem
    strings, never exceptions."""
    problems = []
    for number, line in enumerate(
            drop_commented_lines(text.splitlines()), 1):
        if not line.startswith("- "):
            if _SEED_LIKE.match(line):
                problems.append(f"backlog: line {number}: a seed must begin with '- '")
            continue
        match = _BACKLOG_ENTRY.fullmatch(line)
        if not match:
            problems.append(f"backlog: line {number}: entry does not "
                            "match '- <seed text> (from: <run-ref>)'")
            continue
        if _MISORDERED_CLAIM.search(match["text"]):
            problems.append(f"backlog: line {number}: '(claimed: ...)' "
                            "must follow '(from: <run-ref>)'")
            continue
        problems.extend(
            f"backlog: line {number}: invalid run-ref {ref!r}"
            for _, ref in _backlog_refs(match)
            if not _BACKLOG_RUN_REF.fullmatch(ref))
    return problems


_INVISIBLE_CONTROL_RE = re.compile(
    r"[\u202a-\u202e\u2066-\u2069\u200b-\u200d\U000e0000-\U000e007f]"
)
_SHELL = r"(?:[\w./-]*/)?(?:ba|z|da|k|fi)?sh(?![\w/-]|\.\w)"
_FETCH = r"(?:curl|wget)\b"
# Fetched text run as a script: piped into a shell, directly or through
# other commands (`| sudo -E bash`, `| tee f | sh`), or substituted into one
# (`bash <(curl ...)`, `sh -c "$(curl ...)"`, `eval "$(curl ...)"`).
_PIPED_INSTALL_RE = re.compile(
    rf"\b{_FETCH}[^\n]*?\|\s*(?:(?:sudo|doas|env|command|exec|nohup)\b[^\n|;&]*?\s)?{_SHELL}"
    rf"|(?<![\w./-])(?:{_SHELL}(?:\s+-\w+)*|eval|source|\.)\s+[\"']?(?:<\(|\$\(|`)\s*{_FETCH}")


def unicode_safety_problems(path, text, label=None):
    """Problem strings for raw Trojan-Source bidi, zero-width, Unicode tag
    (U+E0000-U+E007F), and mid-file BOM codepoints. Escaped literals such
    as '\\u202e' in source text are ASCII and do not match. Pure stdlib."""
    label = label or str(path)
    problems = []
    invisible = sorted(set(_INVISIBLE_CONTROL_RE.findall(text)))
    if invisible:
        codes = ", ".join(f"U+{ord(ch):04X}" for ch in invisible)
        problems.append(
            f"{label} contains invisible/bidi control character(s) ({codes})")
    if "\ufeff" in text[1:]:
        problems.append(f"{label} contains mid-file BOM character (U+FEFF)")
    return problems


def piped_install_problems(path, text, label=None):
    """Problem strings for piped remote-script execution commands
    (curl/wget ... | sh/bash/zsh). Pure stdlib. [] when clean."""
    label = label or str(path)
    problems = []
    lines = enumerate(text.splitlines(), 1)
    for lineno, line in lines:
        while line.endswith("\\"):  # a continued command is one line
            line = line[:-1] + next(lines, (0, ""))[1]
        match = _PIPED_INSTALL_RE.search(line)
        if match:
            problems.append(
                f"{label} line {lineno} contains piped remote-script command "
                f"({match.group(0).strip()})")
    return problems


def skill_safety_problems(path, text, label=None):
    """Problem strings for prompt-injection and piped-install safety hazards
    in one skill or reference markdown file. Pure stdlib. [] when clean."""
    return (
        unicode_safety_problems(path, text, label)
        + piped_install_problems(path, text, label)
    )
