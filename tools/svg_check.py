#!/usr/bin/env python3
"""svg-check: a mechanical check for the diagram skills' SVG output.

The run is docs/features/svg-mechanical-check/. For one SVG file it
refuses a DTD or entity before any parse that could expand it, then names
every defect it finds, one problem string each.

OFFLINE AND NOT A GATE. Standard library only, no network, no model, no
write, outside `make check`. The smallest-text reading is a report, never a
failure. The file is read whole; the refusal below is the untrusted-input
defence, not a size cap.
"""
import math
import re
import sys
from collections import Counter
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html.entities import html5
from xml.parsers import expat

LABEL = "svg-check"
USAGE = (f"{LABEL}: usage: python3 tools/svg_check.py <file.svg|file.html>"
         " [--embed-width PX] [--animated]")
DEFAULT_EMBED = 830.0
REFUSED = ("refused: the file declares a DTD or an entity (remove the"
           " <!DOCTYPE>; the check does not expand either)")
DOT_BUDGET = 6
# HTML runs an unclosed comment, script or style to the end of the file.
_ATTRS = r"""(?:"[^"]*"|'[^']*'|[^<>"'])*"""
_SVG_TAG_RE = re.compile(rf"<svg\b{_ATTRS}>|</svg\s*>", re.I)
# What a page may hold that is no markup: the first group stays, the rest of
# the match (a comment, the body of a script) goes.
_HTML_HIDDEN_RE = re.compile(
    rf"(<(?!(?:script|style|title)\b)[a-z]{_ATTRS}>|<(?:script|style|title)\b{_ATTRS}/>|<(style|title)\b{_ATTRS}>.*?(?:</\2\s*>|\Z))"
    rf"|<!--.*?(?:-->|\Z)|(<script\b{_ATTRS}>).*?(</script\s*>|\Z)", re.I | re.S)
_HTML_STYLE_RE = re.compile(rf"<style\b({_ATTRS})>(.*?)(?:</style\s*>|\Z)", re.I | re.S)
_HTML_ENTITY_RE = re.compile(r"&(?!(?:lt|gt|amp|quot|apos);)(\w+;)")
# One parenthesised argument, itself holding at most one more level.
_ARG = r"\((?:[^()]|\([^()]*\))*\)"
# One item of a selector list, and one function of a transform.
_SELECTORS_RE = re.compile(rf"(?:{_ARG}|[^,])+")
_TRANSFORM_RE = re.compile(r"([A-Za-z]\w*)\s*\(([^()]*)\)[\s,]*")
_STYLE_TRANSFORM_RE = re.compile(r"(?:^|;)\s*transform\s*:\s*([^;]*)", re.I)
_LENGTH_RE = re.compile(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(%|[a-z]*)", re.I)
_TURN = {"": 360, "deg": 360, "grad": 400, "rad": math.tau, "turn": 1}
_PRINT_RE = re.compile(r"""\bmedia\s*=\s*["']?\s*print\b(?![^"'>]*,)""", re.I)
_DOCTYPE_ENTITY_RE = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.I)
_KEYFRAMES_RE = re.compile(r"@keyframes\s+([\w-]+)\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.S)
_ANIM_NAME_RE = re.compile(r"\banimation(?:-name)?\s*:\s*([^;}]+)")
_DASHARRAY_RE = re.compile(r"\bstroke-dasharray\s*:\s*([^;}]+)")
_DASHOFFSET_RE = re.compile(r"\bstroke-dashoffset\s*:\s*([-+]?\d*\.?\d+)(?:px)?")
_FILL_RE = re.compile(r"\bfill\s*:\s*([^;}\s]+)", re.I)
_NUM_RE = re.compile(r"[-+]?\d*\.?\d+")


@dataclass
class Report:
    refusal: "str | None" = None
    problems: list = field(default_factory=list)
    smallest_px: "float | None" = None
    embed_px: float = DEFAULT_EMBED
    unread: int = 0
    skipped_rules: int = 0
    note: "str | None" = None  # why smallest_px is unset: "no text" or a reason


@dataclass
class Page:
    """What an HTML page gives the SVGs inlined in it."""
    css: str = ""
    ids: frozenset = frozenset()


SVG_NS = "http://www.w3.org/2000/svg"
URL_RE = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s]*))\s*\)""")
CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
CLOCK = r"(?:\d+:\d\d(?::\d\d)?(?:\.\d+)?|\d+(?:\.\d+)?(?:h|min|s|ms)?)"
# One SMIL begin/end item naming an element: `<id>.<event>` and an optional
# offset. A bare clock value such as `1.6s` or `-1.6s` has no event name,
# so it never matches and is never read as an id.
TIMING_REF_RE = re.compile(
    r"(\S+?)\.([A-Za-z]\w*(?:\([^)]*\))?)(?:\s*[+-]\s*" + CLOCK + r")?$")
# A font-size declaration or the `font:` shorthand, which sets the size
# too (`font: 600 13px system-ui`); `font-family:` and kin never match.
FONT_DECL_RE = re.compile(r"(?:^|[;{\s])(font-size|font)\s*:\s*([^;}]+)")
# The shorthand's size token: a length or percentage, before any
# `/line-height`. Unitless numbers there are weights, never sizes.
SHORTHAND_SIZE_RE = re.compile(
    r"(\d*\.?\d+)(px|pt|pc|em|rem|ex|ch|%|vw|vh|vmin|vmax|cm|mm|in|q)$",
    re.I)
SELECTOR_RE = re.compile(r"([A-Za-z][\w-]*)?(?:\.([\w-]+))?$")
PX_RE = re.compile(r"\s*(\d+(?:\.\d+)?|\.\d+)\s*(?:px)?\s*$")


class _Refused(Exception):
    pass


def _refuse(*_args):
    raise _Refused


def _refusal(data):
    """None when the file is well-formed and declares no DTD or entity,
    else the refusal text. expat is the only place the declarations can be
    intercepted, and it fires before an entity is defined or used."""
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    try:
        parser.Parse(data, True)
    except _Refused:
        return REFUSED
    except (expat.ExpatError, LookupError, ValueError) as e:
        # LookupError: no codec; ValueError: a multi-byte encoding
        return f"not well-formed: {e}"
    return None


def check(data, embed_width=DEFAULT_EMBED, page=None):
    """Check one SVG's bytes, inlined in PAGE when it is given; never
    raises on file content. A non-positive
    or non-finite embed_width is a caller bug and raises ValueError."""
    if not (isinstance(embed_width, (int, float))
            and math.isfinite(embed_width) and embed_width > 0):
        raise ValueError(f"embed_width must be a positive number: "
                         f"{embed_width!r}")
    report = Report(embed_px=float(embed_width))
    report.refusal = _refusal(data)
    if report.refusal:
        return report
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        report.refusal = f"not well-formed: {e}"
        return report
    _defects(root, report.problems, page)
    if root.tag == f"{{{SVG_NS}}}svg":
        _reading(root, report, page)
    else:
        report.note = "the root is not svg"
    return report


def _local(name):
    """The name without its `{namespace}` prefix."""
    return name.rpartition("}")[2]


def _px(value):
    """A positive px or unitless length as a float, else None."""
    m = PX_RE.match(value or "")
    return float(m.group(1)) if m and float(m.group(1)) > 0 else None


CSS_WIDE = ("inherit", "initial", "unset", "revert", "revert-layer")


def _size_decls(text):
    """[(value, important)] for every size a declaration block sets, in
    order. A shorthand whose size cannot be read yields "unparsed",
    which _px refuses, so the element counts as unread — never as a
    size inherited from somewhere else."""
    out = []
    for prop, value in FONT_DECL_RE.findall(text):
        important = "!important" in value
        value = value.replace("!important", "").strip()
        if prop == "font" and value.lower() in CSS_WIDE:
            continue  # `font: inherit` sets no size of its own
        if prop == "font":
            heads = (token.split("/")[0] for token in value.split())
            value = next((head for head in heads
                          if SHORTHAND_SIZE_RE.match(head)), "unparsed")
        out.append((value, important))
    return out


def _urls(text):
    """Every url() target in a CSS or attribute value."""
    return [next(g for g in m.groups() if g is not None).strip()
            for m in URL_RE.finditer(text)]


def _defects(root, problems, page):
    """Append one problem string per defect found in the parsed tree."""
    if root.tag != f"{{{SVG_NS}}}svg":
        problems.append(f"root element is {root.tag}, not svg")
        return
    # A page may size an inline SVG with CSS; an <img> needs the attributes.
    for dim in () if page else ("width", "height"):
        value = root.get(dim)
        if value is None:
            problems.append(f"root {dim} missing")
        elif _px(value) is None:
            problems.append(f'root {dim} "{value}" is not a px length')
    elements = list(root.iter())
    counts = Counter(e.get("id") for e in elements if e.get("id") is not None)
    ids = set(counts) | (page.ids if page else set())
    for name, n in counts.items():
        if n > 1:
            problems.append(f'duplicate id "{name}" on {n} elements')
    for e in elements:
        tag = _local(e.tag)
        for attr, value in e.attrib.items():
            attr = _local(attr)
            if attr == "href":
                _href(problems, ids, tag, value.strip())
            elif attr in ("begin", "end"):
                _timing(problems, ids, tag, attr, value)
            _css_urls(problems, ids, value, f"{tag} {attr}")
        if tag == "style":
            css = CSS_COMMENT_RE.sub("", "".join(e.itertext()))
            _css_urls(problems, ids, css, "<style>")


def _timing(problems, ids, tag, attr, value):
    for item in value.split(";"):
        m = TIMING_REF_RE.match(item.strip())
        if m and m.group(1) not in ids:
            problems.append(f'dangling timing reference "{m.group(1)}" '
                            f"in {tag} {attr}")


def _scale(root, embed, page):
    """(content scale, None), or (None, why it cannot be computed). An
    <img> is scaled down to the column and never up, so the rendered width
    is min(root width, embed); the smaller axis scale is the `meet` fit."""
    w, h = _px(root.get("width")), _px(root.get("height"))
    box = root.get("viewBox")
    unsized = w is None or h is None
    if unsized and not page:
        return None, "root width and height are needed to scale text"
    if box is None:
        if unsized:
            return 1.0, None
        vb_w, vb_h = w, h  # no viewBox: user units are px
    else:
        try:
            nums = [float(n) for n in re.split(r"[\s,]+", box.strip())]
        except ValueError:
            nums = []
        if (len(nums) != 4 or not all(map(math.isfinite, nums))
                or nums[2] <= 0 or nums[3] <= 0):
            return None, ("viewBox is not four numbers with a positive"
                          " width and height")
        vb_w, vb_h = nums[2], nums[3]
        if unsized:
            w = w or (h * vb_w / vb_h if h else vb_w)
            h = w * vb_h / vb_w
    rendered = min(w, embed)
    try:
        scale = min(rendered / vb_w, rendered * (h / w) / vb_h)
    except ZeroDivisionError:
        scale = 0
    if not 0 < scale < math.inf:
        return None, "the viewBox and the size give no usable scale"
    return scale, None


def _style_text(root, page):
    """The CSS that reaches the SVG, comments dropped: the page's, then its own."""
    return CSS_COMMENT_RE.sub("", "\n".join([page.css if page else "", *(
        "".join(e.itertext()) for e in root.iter() if _local(e.tag) == "style")]))


def _font_rules(root, page):
    """(rules, skipped). A rule is (specificity, order, tag, class, value)
    for a `tag`, `.class`, `tag.class` or comma-list selector. A <style>
    rule carrying font-size under any other selector, or inside an at-rule,
    is counted in skipped, never silently ignored."""
    css = _style_text(root, page)
    rules, skipped, i = [], 0, 0
    while True:
        brace = css.find("{", i)
        if brace < 0:
            return rules, skipped
        prelude, depth, j = css[i:brace].strip(), 1, brace + 1
        while j < len(css) and depth:
            depth += (css[j] == "{") - (css[j] == "}")
            j += 1
        body, i = css[brace + 1:j - 1], j
        while prelude.startswith("@") and ";" in prelude:
            prelude = prelude.partition(";")[2].strip()  # @import and kin
        decls = _size_decls(body)
        if not decls:
            continue
        if prelude.startswith("@"):
            skipped += 1
            continue
        value, important = _winning(decls)
        readable = True
        for sel in prelude.split(","):
            m = SELECTOR_RE.match(sel.strip())
            if not m or not sel.strip():
                readable = False
                continue
            tag, cls = m.groups()
            rules.append((important,
                          (cls is not None) * 10 + (tag is not None),
                          len(rules), tag, cls, value))
        skipped += not readable


def _winning(decls):
    """The (value, important) that wins among one block's declarations:
    the last !important one, else the last, as CSS has it."""
    return ([d for d in decls if d[1]] or decls)[-1]


def _declared(node, rules):
    """The font-size declaration that applies to this element itself, in
    precedence inline style, <style> rule, attribute — except that an
    !important rule beats a normal inline style, as CSS has it; None if
    it has none."""
    inline = _size_decls(node.get("style", ""))
    classes = (node.get("class") or "").split()
    tag = _local(node.tag)
    hits = [r for r in rules if r[3] in (None, tag)
            and r[4] in (None, *classes)]
    best = max(hits) if hits else None
    if inline and (_winning(inline)[1] or best is None or not best[0]):
        return _winning(inline)[0]
    if best is not None:
        return best[5]
    value = node.get("font-size")
    return value.strip() if value is not None else None


def _font_sizes(root, rules):
    """{element: px} from each element's nearest declaration, itself or
    an ancestor's — None when that declaration is not px or unitless
    (em, %, var()) or there is none. One top-down walk: re-walking the
    ancestors per element was quadratic in nesting depth."""
    sizes, stack = {}, [(root, None)]
    while stack:
        node, inherited = stack.pop()
        value = _declared(node, rules)
        size = _px(value) if value is not None else inherited
        sizes[node] = size
        stack.extend((child, size) for child in node)
    return sizes


def _linear(text):
    """The (a, b, c, d) of a transform list, its moves left out; the
    identity for a list that is in error, as a browser has it."""
    a, b, c, d = 1.0, 0.0, 0.0, 1.0
    if _TRANSFORM_RE.sub("", text).strip():
        return a, b, c, d
    for name, args in _TRANSFORM_RE.findall(text):
        name, args = name.lower(), _LENGTH_RE.findall(args)
        n = [float(v) / 100 if unit == "%" else float(v) for v, unit in args]
        turns = [math.tau * float(v) / _TURN.get(unit.lower(), 360) for v, unit in args] + [0.0]
        if not n or not all(map(math.isfinite, n)):
            continue
        step = {"scale": (n[0], 0, 0, n[-1]), "scalex": (n[0], 0, 0, 1), "scaley": (1, 0, 0, n[0]),
                "matrix": tuple(n[:4]) if len(n) == 6 else None,
                "rotate": (math.cos(turns[0]), math.sin(turns[0]), -math.sin(turns[0]), math.cos(turns[0])),
                "skew": (1, math.tan(turns[1]), math.tan(turns[0]), 1),
                "skewx": (1, 0, math.tan(turns[0]), 1), "skewy": (1, math.tan(turns[0]), 0, 1)}.get(name)
        if step:
            e, f, g, h = step
            a, b, c, d = a * e + c * f, b * e + d * f, a * g + c * h, b * g + d * h
    return a, b, c, d


def _text_scales(root):
    """{element: how much its text's height is scaled by the transforms on it
    and around it}, 0 for text that is scaled to nothing. What sits inside a
    text element takes no transform of its own."""
    scales, stack = {}, [(root, (1.0, 0.0, 0.0, 1.0), False)]
    while stack:
        node, (a, b, c, d), inside = stack.pop()
        if not inside:
            styled = _STYLE_TRANSFORM_RE.findall(node.get("style", ""))
            e, f, g, h = _linear(styled[-1] if styled else node.get("transform", ""))
            a, b, c, d = a * e + c * f, b * e + d * f, a * g + c * h, b * g + d * h
        width = math.hypot(a, b)
        scales[node] = abs(a * d - b * c) / width if width else 0
        inside = inside or _local(node.tag) == "text"
        stack.extend((child, (a, b, c, d), inside) for child in node)
    return scales


def _has_text(e):
    return bool((e.text or "").strip()
                or any((c.tail or "").strip() for c in e))


def _text_runs(root):
    """The elements whose own text is a run: text and tspan, plus the
    textPath and a that sit under a text element. One top-down walk
    carrying an "inside text" flag."""
    runs, stack = [], [(root, False)]
    while stack:
        e, inside = stack.pop()
        tag = _local(e.tag)
        if (tag in ("text", "tspan")
                or (tag in ("textPath", "a") and inside)) and _has_text(e):
            runs.append(e)
        stack.extend((child, inside or tag == "text")
                     for child in reversed(list(e)))
    return runs


def _reading(root, report, page):
    """Fill the text fields of report: the smallest text size at the embed
    width, or the reason it was not read."""
    rules, report.skipped_rules = _font_rules(root, page)
    texts = _text_runs(root)
    by_node = _font_sizes(root, rules)
    scales = _text_scales(root)
    sizes = [by_node[e] and by_node[e] * scales[e] for e in texts]
    sizes = [size if size and math.isfinite(size) else None for size in sizes]
    report.unread = sizes.count(None)
    scale, why = _scale(root, report.embed_px, page)
    if not texts:
        report.note = "no text"
    elif why:
        report.note = why
    elif len(sizes) == report.unread:
        report.note = "no text size resolved"
    else:
        report.smallest_px = min(s for s in sizes if s is not None) * scale


def _text_line(report):
    if report.smallest_px is not None:
        line = (f"smallest text {round(report.smallest_px, 1):g}px at "
                f"{report.embed_px:g}px embed width")
    elif report.note == "no text":
        line = "no text"
    else:
        line = f"smallest text not read: {report.note}"
    counts = [f"{n} {what}" for n, what in (
        (report.unread, "text elements unread"),
        (report.skipped_rules, "style rules skipped")) if n]
    return f"{line} ({', '.join(counts)})" if counts else line


def _href(problems, ids, tag, value):
    if not value.startswith("#"):
        problems.append(f'external href "{value}" on {tag}')
    elif value[1:] not in ids:
        problems.append(f'dangling href "{value}" on {tag}')


def _css_urls(problems, ids, text, where):
    for target in _urls(text):
        if not target.startswith("#"):
            problems.append(f"external url({target}) in {where}")
        elif target[1:] not in ids:
            problems.append(f"dangling url({target}) in {where}")


def _parse_css_blocks(css):
    """[(prelude, body)] for top-level CSS blocks in CSS."""
    blocks, i = [], 0
    while True:
        brace = css.find("{", i)
        if brace < 0:
            return blocks
        prelude, depth, j = css[i:brace].strip(), 1, brace + 1
        while j < len(css) and depth:
            depth += (css[j] == "{") - (css[j] == "}")
            j += 1
        body, i = css[brace + 1:j - 1], j
        while prelude.startswith("@") and ";" in prelude:
            prelude = prelude.partition(";")[2].strip()
        blocks.append((prelude, body))


def _dasharray_period(raw):
    nums = [float(n) for n in _NUM_RE.findall(raw)]
    if not nums or any(n <= 0 for n in nums):
        return None
    total = sum(nums)
    return total * 2 if len(nums) % 2 == 1 else total


def _keyframe_delta(body):
    vals = [float(v) for v in _DASHOFFSET_RE.findall(body)]
    if len(vals) < 2:
        return None
    return vals[-1] - vals[0]


def _reaches(selector, used):
    """Whether a page's rule can match in an SVG whose elements have the USED
    classes: by the classes of the selector's last part, else by any."""
    plain = re.sub(rf":[\w-]+(?:{_ARG})?", "", selector)
    last = re.findall(r"\.([\w-]+)", re.split(r"[\s>+~]+", plain.strip())[-1])
    return used.issuperset(last) if last else bool(used.intersection(re.findall(r"\.([\w-]+)", plain)))


def _animated_defects(root, problems, page):
    """Check animation contracts: reduced-motion, mpath targets, dash seams, dot budget."""
    style_text = _style_text(root, page)
    elements = list(root.iter())
    by_id = {e.get("id"): e for e in elements if e.get("id")}
    has_smil = any(_local(e.tag) in ("animate", "animateMotion", "animateTransform")
                   for e in elements)
    # A page's other rules style the page, not this SVG.
    used = {name for e in elements for name in (e.get("class") or "").split()}
    blocks = [(prelude, body, used) for prelude, body in _parse_css_blocks(
        CSS_COMMENT_RE.sub("", page.css if page else ""))]
    blocks += [(prelude, body, None) for prelude, body in _parse_css_blocks(_style_text(root, None))]
    class_fills = {}
    class_dash = {}
    class_anim = {}
    keyframes = {}
    for prelude, body, used in blocks:
        if prelude.startswith("@keyframes"):
            kf_name = prelude.split(None, 1)[1].strip() if len(prelude.split(None, 1)) > 1 else ""
            if kf_name:
                keyframes[kf_name] = body
            continue
        if prelude.startswith("@"):
            continue
        fill_m = _FILL_RE.search(body)
        dash_m = _DASHARRAY_RE.search(body)
        anim_m = _ANIM_NAME_RE.search(body)
        for sel in _SELECTORS_RE.findall(prelude):
            sel = " ".join(sel.split())
            if sel.startswith(".") and (used is None or _reaches(sel, used)):
                cls = (sel[1:].split(":")[0].split() or [""])[0]
                if fill_m and re.fullmatch(rf"\.[\w-]+(?::not{_ARG})*", sel):
                    class_fills[cls] = fill_m.group(1).lower()
                if used is not None:  # one wrapper class can open many page rules
                    cls = sel[1:]
                if dash_m:
                    p = _dasharray_period(dash_m.group(1))
                    if p:
                        class_dash[cls] = p
                if anim_m:
                    token = anim_m.group(1).strip().split()[0]
                    class_anim[cls] = token
    has_keyframes = bool(_KEYFRAMES_RE.search(_style_text(root, None))) \
        or any(name in keyframes for name in class_anim.values())
    if (has_smil or has_keyframes) and "prefers-reduced-motion" not in style_text:
        problems.append("animated diagram lacks prefers-reduced-motion media query")
    dots = sum(1 for e in elements if _local(e.tag) == "animateMotion")
    if dots > DOT_BUDGET:
        problems.append(f"too many animated dots: {dots} (budget <= {DOT_BUDGET})")
    for cls, period in class_dash.items():
        kf_name = class_anim.get(cls)
        if not kf_name or kf_name not in keyframes:
            continue
        delta = _keyframe_delta(keyframes[kf_name])
        if delta is not None and delta != 0:
            ratio = abs(delta) / period
            if abs(ratio - round(ratio)) > 1e-6:
                problems.append(
                    f'stroke-dashoffset delta ({delta:g}) on .{cls} is not a multiple of stroke-dasharray period ({period:g})')
    for e in elements:
        if _local(e.tag) != "mpath":
            continue
        href = None
        for attr, val in e.attrib.items():
            if _local(attr) == "href":
                href = val.strip()
                break
        if not href or not href.startswith("#"):
            continue
        target = by_id.get(href[1:])
        if target is None:
            continue
        if _local(target.tag) != "path":
            problems.append(f'mpath target "{href}" is {_local(target.tag)}, not path')
            continue
        inline_fill = _FILL_RE.search(target.get("style", ""))
        classes = (target.get("class") or "").split()
        cls_fill = next((class_fills[c] for c in classes if c in class_fills), None)
        attr_fill = (target.get("fill") or "").strip().lower() or None
        eff_fill = (inline_fill.group(1).lower() if inline_fill else
                    (cls_fill if cls_fill is not None else attr_fill))
        if eff_fill != "none":
            problems.append(f'mpath target "{href}" must have fill="none" (got {eff_fill or "default"})')


def check_animated(data, embed_width=DEFAULT_EMBED, page=None):
    """Like check(), plus animation contract checks."""
    report = check(data, embed_width, page)
    if report.refusal:
        return report
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return report
    if root.tag == f"{{{SVG_NS}}}svg":
        _animated_defects(root, report.problems, page)
    return report


def _as_xml(snippet):
    """An inline SVG as a file of its own: HTML binds the namespaces and
    knows its named characters without a declaration."""
    root = (_SVG_TAG_RE.match(snippet) or [snippet])[0]
    declared = "" if re.search(r"\sxmlns\s*=", root) else f' xmlns="{SVG_NS}"'
    if "xlink:" in snippet and "xmlns:xlink" not in root:
        declared += ' xmlns:xlink="http://www.w3.org/1999/xlink"'
    return _HTML_ENTITY_RE.sub(
        lambda m: "".join(f"&#{ord(c)};" for c in html5.get(m[1], "")) or m[0],
        snippet[:4] + declared + snippet[4:])


def extract_inline_svgs(html_bytes):
    """([svg_bytes, ...], Page, refusal_or_None) from HTML bytes. A nested
    svg belongs to the one around it; comments and scripts hold none."""
    text = _HTML_HIDDEN_RE.sub(lambda m: m[1] or (m[3] or "") + (m[4] or ""),
                               html_bytes.decode("utf-8", errors="replace"))
    blocks, outside, depth, start, end = [], [], 0, 0, 0
    for tag in _SVG_TAG_RE.finditer(text):
        closes = tag[0].startswith("</")
        if closes and not depth:
            continue  # a stray end tag
        if not depth:
            start = tag.start()
            outside.append(text[end:start])
        depth += -1 if closes else not tag[0].endswith("/>")
        if not depth:
            end = tag.end()
            blocks.append(text[start:end])
    if depth:  # never closed: its own parse says so
        blocks.append(text[start:])
    else:
        outside.append(text[end:])
    if any(map(_DOCTYPE_ENTITY_RE.search, blocks)):
        return [], Page(), REFUSED
    files, ids = [_as_xml(block).encode("utf-8") for block in blocks], set()
    for data in files:
        if _refusal(data) is None:
            ids.update(e.get("id") for e in ET.fromstring(data).iter())
    css = "\n".join(body for attrs, body in _HTML_STYLE_RE.findall("\n".join(outside))
                    if not _PRINT_RE.search(attrs))
    return files, Page(css, frozenset(ids - {None})), None


def _usage(argv):
    """(path, embed_width, animated) or None when argv is invalid."""
    path, embed, animated, args = None, DEFAULT_EMBED, False, list(argv)
    while args:
        a = args.pop(0)
        if a == "--animated":
            animated = True
        elif a == "--embed-width" or a.startswith("--embed-width="):
            raw = a.partition("=")[2] if "=" in a else (
                args.pop(0) if args else None)
            try:
                embed = float(raw)
            except (TypeError, ValueError):
                return None
            if not (math.isfinite(embed) and embed > 0):
                return None
        elif a.startswith("--") or path is not None:
            return None
        else:
            path = a
    return None if path is None else (path, embed, animated)


def main(argv):
    """`python3 tools/svg_check.py <file.svg|file.html> [--embed-width PX] [--animated]` — exit 0 clean,
    1 with defects, 2 when the file was not checked (usage, unreadable,
    refused). Writes nothing."""
    if argv in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    parsed = _usage(argv)
    if parsed is None:
        print(USAGE)
        return 2
    path, embed, animated = parsed
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        print(f"{LABEL}: {path}: cannot read: {e.strerror or e}")
        return 2
    checker = check_animated if animated else check
    if path.lower().endswith((".html", ".htm")):
        blocks, page, refusal = extract_inline_svgs(data)
        if refusal:
            print(f"{LABEL}: {path}: {refusal}")
            return 2
        if not blocks:
            print(f"{LABEL}: {path}: no inline <svg> element found")
            return 1
        any_problem = False
        for idx, block in enumerate(blocks, 1):
            report = checker(block, embed, page)
            tag = f"{path} [svg #{idx}]" if len(blocks) > 1 else path
            if report.refusal:
                print(f"{LABEL}: {tag}: {report.refusal}")
                return 2
            for problem in report.problems:
                print(f"{LABEL}: {tag}: {problem}")
            line = _text_line(report)
            print(f"{LABEL}: {tag}: {line}" if report.problems
                  else f"{LABEL}: {tag}: pass — {line}")
            any_problem = any_problem or bool(report.problems)
        return 1 if any_problem else 0
    report = checker(data, embed)
    if report.refusal:
        print(f"{LABEL}: {path}: {report.refusal}")
        return 2
    for problem in report.problems:
        print(f"{LABEL}: {path}: {problem}")
    line = _text_line(report)
    print(f"{LABEL}: {path}: {line}" if report.problems
          else f"{LABEL}: {path}: pass — {line}")
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
