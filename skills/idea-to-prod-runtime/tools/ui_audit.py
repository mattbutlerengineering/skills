#!/usr/bin/env python3
"""ui-audit: static scanner for polish WCAG patterns, ux-patterns counts, and ux-writing copy.

Modes:
  polish   - static WCAG 2.2 / inspect pattern checks across UI files
  patterns - UI pattern variant counts + docs/ux-patterns.md link/date lint
  writing  - UI string inventory, glossary synonym check, copy/i18n/a11y lint
Stdlib only, portable across any target repo.
"""
import codecs
import json
import os
import re
import stat
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path, PurePosixPath

import cli
import lean_markers

LABEL = "ui-audit"
USAGE = (f"{LABEL}: usage: python3 tools/ui_audit.py --mode <polish|patterns|writing>"
         " [root] [paths...] [--glossary <path>] [--json]")

_IGNORE_DIRS = {".git", "node_modules", "dist", "build", "vendor", "__pycache__", ".venv", ".next", "out",
                lean_markers.OWN_COPY}
_UI_SUFFIXES = {
    ".html", ".htm", ".tsx", ".jsx", ".vue", ".svelte", ".astro",
    ".css", ".scss", ".sass", ".less", ".erb", ".hbs", ".ejs",
    ".njk", ".twig", ".liquid", ".jinja", ".jinja2", ".pug",
}
_CODE_SUFFIXES = _UI_SUFFIXES | {".ts", ".js", ".mjs", ".cjs"}
_I18N_SUFFIXES = {".json", ".po", ".pot", ".arb", ".strings", ".ftl"}
_CATALOGUE_PATHS = ("i18n", "locale", "lang", "messages", "strings")  # what a .json catalogue has in its path

_OUTLINE_NONE = re.compile(r"(?<![\w$@-])outline\s*:\s*(?:none|0)\b", re.IGNORECASE)
# An unterminated tag is given up after this many characters.
_TAG_LIMIT = 5000
_TAG_OPEN = re.compile(r"<(div|span|button|img|input|meta)(?=[\s/>])", re.IGNORECASE)
_POS_TABINDEX = re.compile(r"\btab[Ii]ndex\s*=\s*(?:\{\s*[1-9]\d*\s*\}|[\"'][1-9]\d*[\"'])")
_ASSERTIVE = re.compile(r"""aria-live\s*=\s*["']assertive["']|role\s*=\s*["']alert["']""", re.IGNORECASE)
# Not `line-height` or `min-height`, which let a box grow, nor `overflow-x`.
_FIXED_H_OVERFLOW = re.compile(r"(?<![\w-])(?:max-)?height\s*:\s*(\d+(?:\.\d+)?|\.\d+)(px|rem|em)\b", re.IGNORECASE)
_OVERFLOW_HIDDEN = re.compile(r"(?<![\w-])overflow(?:-y)?\s*:\s*hidden\b", re.IGNORECASE)
_MOVES = re.compile(r"@keyframes\b|\btransition\s*:(?!\s*(?:none|0m?s?)(?:\s+0m?s)?\s*(?:[;}!]|$))", re.IGNORECASE)
# A whole <style> tag. A `>` in a quoted value, an arrow function or a
# template tag does not end it.
_STRING = r'''"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`'''
_BRACED = r"\{[^{}\"'`]*\}"
for _ in range(4):  # braces in braces
    _BRACED = r"\{(?:[^{}\"'`]|" + _STRING + "|" + _BRACED + r")*\}"
_STYLE_TAG = re.compile(
    rf"<style(?![\w-])(?:<%[^%]*%>|<\?[^?]*\?>|\{{%[^%]*%\}}|(?!\{{%){_BRACED}|{_STRING}|=>|[^<>{{}}\"'`])*>", re.IGNORECASE | re.DOTALL)
_STYLE_OPEN = re.compile(r"<style(?![\w-])", re.IGNORECASE)
_STYLE_CLOSED = re.compile(r"(?<!/)(?:=[^\s\"'{}<>=]*)?/>\Z")
# A page's script or prose may name a <style>, so the next one ends it too.
_STYLE_END = re.compile(r"</style\s*>|</script\s*>|<style(?![\w-])|\Z", re.IGNORECASE)
_JS_ESCAPE = re.compile(r"\\(.)")
# A template literal may hold others in its `${...}`. A string that is compared
# with, a key and a comment are no text of the page's.
_TEMPLATE = (r"`(?:[^`\\$]|\\.|\$(?!\{)|\$" + _BRACED + ")*`")
_JS_STRING = re.compile(
    rf"""[=!]=\s*(?:{_STRING})|["']__html["']|({_TEMPLATE}|{_STRING})|/\*.*?\*/|(?<![:\w])//[^\n]*""", re.DOTALL)
_CSS_ASIDE = re.compile(
    r"""("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|\burl\([^()"'\n]*\))|/\*.*?(?:\*/|\Z)|(?:(?<=[\s;{}])|\A)//[^\n]*""", re.DOTALL)
_NOT = re.compile(r"(?<!\\):not\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)", re.IGNORECASE)
_PLAIN_PSEUDO = re.compile(r"(?<!\\)::?[\w-]+(?![\w(-])")

_PATTERN_PROBES = {
    "destructive": (
        ("window-confirm", re.compile(r"\b(?:window\.)?confirm\(")),
        ("dialog-component", re.compile(r"<(?:Alert)?Dialog\b|ConfirmModal\b")),
        ("undo-toast", re.compile(r"\bundo\b", re.IGNORECASE)),
    ),
    "loading": (
        ("spinner", re.compile(r"\bspinner\b|animate-spin", re.IGNORECASE)),
        ("skeleton", re.compile(r"\bskeleton\b", re.IGNORECASE)),
        ("suspense", re.compile(r"<Suspense\b")),
    ),
    "errors": (
        ("error-boundary", re.compile(r"\bErrorBoundary\b|componentDidCatch\b")),
        ("toast-alert", re.compile(r"\btoast\.(?:error|warn)\b|\brole=[\"']alert[\"']")),
    ),
    "forms": (
        ("on-change", re.compile(r"\bonChange\b")),
        ("on-blur", re.compile(r"\bonBlur\b")),
        ("on-submit", re.compile(r"\bonSubmit\b")),
        ("disabled-attr", re.compile(r"\bdisabled\s*=")),
    ),
    "navigation": (
        ("link-el", re.compile(r"<(?:Link|a)\b")),
        ("imperative-nav", re.compile(r"\b(?:router\.push|navigate)\(")),
    ),
    "focus": (
        ("tabindex", re.compile(r"\btab[Ii]ndex\b")),
        ("autofocus", re.compile(r"\bauto[Ff]ocus\b")),
    ),
}

_FILLER_RE = re.compile(
    r"\b(?:please|simply|just|in order to|successfully|you can now)\b", re.IGNORECASE
)
_GENERIC_LABELS = {"ok", "submit", "yes", "no", "click here", "learn more", "get started"}
_DIRECTIONAL_RE = re.compile(r"\b(?:on the right|on the left|above|below)\b", re.IGNORECASE)
_CLAIM_ADJ_RE = re.compile(r"\b(?:seamless|powerful|revolutionary|effortless)\b", re.IGNORECASE)
_ALT_FILENAME_RE = re.compile(r"\.(?:png|jpe?g|svg|webp|gif)\b|\b(?:image|picture|photo) of\b", re.IGNORECASE)
_TERNARY_PLURAL_RE = re.compile(r"===\s*1\s*\?")
_CONCAT_COUNT_RE = re.compile(r"""["']\s*\+\s*\w*count\w*\s*\+\s*["']""", re.IGNORECASE)
# Not after `:`, where Vue holds an expression rather than copy.
_ATTR_STR_RE = re.compile(
    r"""(?<![\w:])(aria-label|placeholder|title|alt)\s*=\s*\{?\s*(?:"([^"]+)"|'([^']+)')""", re.IGNORECASE)
# Code inside a string of copy: a template value, or the script around a
# string of markup (`title="' + name + '"`). Unclosed, it runs to the end.
_CODE_IN_COPY = re.compile(
    r"""\{\{(?:.*?\}\}|.*)|\{%(?:.*?%\}|.*)|<%(?:.*?%>|.*)|\$\{(?:[^{}]*\}|.*)"""
    r"""|(['"])\s*\+(?!\1)(?:.*?\+\s*\1|.*)|(['"])\s*,\s*[\w.()]+\s*,\s*\2""", re.DOTALL)
_LABEL_OPEN = re.compile(r"<(button|a|h[1-6])(?=[\s/>])", re.IGNORECASE)
# `/*` opens a comment only at the start of a line, statement or block: one
# later in a line may be in a string (`'GET /*'`, or `${base}/*`).
_COMMENT_RE = re.compile(r"<!--.*?-->|(^|[{;]|\}(?=\s))(?:[ \t]*/\*.*?\*/)+|^[ \t]*//[^\n]*", re.DOTALL | re.MULTILINE)
_JSON_STRING = re.compile(r'''"(?:[^"\\]|\\.)*"(\s*:)?''')
# Some loaders take comments and a comma before a closing bracket. Strings come
# first in both, so what looks like one inside them stays.
_JSON_COMMENT = re.compile(r'''"(?:[^"\\\n]|\\.)*"?|//[^\r\n]*|/\*.*?(?:\*/|\Z)''', re.DOTALL)
_JSON_COMMA = re.compile(r'''"(?:[^"\\\n]|\\.)*"?|[{\[:,]\s*,|,(?=\s*[}\]])''', re.DOTALL)
_STRINGS_ENTRY = re.compile(r'''(?:^|(?<=;))[ \t]*(?:"((?:\\.|[^"\\])*)"|([\w.-]+))\s*=\s*(?:"((?:\\.|[^"\\])*)"|([\w.$:-]+))\s*;''', re.M)
_PO_LINE = re.compile(r'''(?:(msgid|msgid_plural|msgstr|msgctxt)\s*(?:\[\d+\]\s*)?)?"((?:\\.|[^"\\])*)"\s*$''')
_FTL_LINE = re.compile(r"(-?[A-Za-z][\w-]*)\s*=\s*(.*)|(?:\s+|(?=[.{}]|\*?\[[^\[]))(?:\.([\w-]+)\s*=\s*|\*?\[[^\]]*\]\s*)?(.*)")
# FreeMarker templates are named .ftl too; `${ $n }` is Fluent.
_FREEMARKER = re.compile(r"</?[#@]|\[/?[#@][A-Za-z]|\$\{(?!\s*[$\"-])|^<[!A-Za-z]", re.M)
_CATALOGUE_FOLDER = re.compile(r"i18n|l10n|locale|lang|messages|strings", re.I)
_BACKTICK_PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)`")
_DATED_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _without_comments(text):
    """TEXT with each comment blanked, its line breaks kept."""
    return _COMMENT_RE.sub(
        lambda m: (m[1] or "") + re.sub(r"[^\n]", " ", m[0][len(m[1] or ""):]), text)


def _tags(text, opens=_TAG_OPEN):
    """Yield (offset, name, tag, attrs) for each opening tag OPENS finds. TAG
    is the source text; ATTRS is the tag with every quoted value and `{...}`
    expression cut to a `"`, so an attribute name is matched as one. Svelte's
    `{alt}` is kept as the name `alt`, and a spread (`{...props}`) as `...`.
    The tag ends at the first `>` outside both: a JSX arrow function
    (`onClick={() => go()}`) or a quoted `a > b` does not end it."""
    for m in opens.finditer(text):
        attrs, quote, depth, start, end = [], "", 0, 0, None
        for i in range(m.end(), min(len(text), m.end() + _TAG_LIMIT)):
            ch = text[i]
            if quote:
                if ch == quote:
                    quote = ""
                    if not depth:
                        attrs.append('"')
            elif ch == "/" and text[i + 1:i + 2] == "/" and text[i - 1].isspace():
                quote = "\n"
            elif ch in "\"'" or (ch == "`" and depth):
                quote = ch
            elif ch == "{":
                if not depth:
                    start = i + 1
                depth += 1
            elif ch == "}":
                depth = max(depth - 1, 0)
                if not depth:
                    bare = re.match(r"\s*(\.\.\.|[\w-]+\s*$)", text[start:i])
                    value = "".join(attrs[-20:]).rstrip().endswith("=")
                    attrs.append(f" {bare[1]} " if bare and not value else '"')
            elif not depth:
                attrs.append(ch)
                if ch == ">":
                    end = i + 1
                    break
        if end is not None:
            yield m.start(), m.group(1).lower(), text[m.start():end], "".join(attrs)


# An event as HTML and React, Vue and Alpine, Svelte 4, or Angular writes it.
# With one of these modifiers, or in a template with no value, a click makes
# no control.
_ON = r"(?:on-?|@|(?:v-|x-)?on:|\()"
_CLICK = (rf"onclick|{_ON}click(?![\w.|]*[.|](?:self|outside|away|window|document)\b)(?:[.|]\w+)*\)?(?=\s*=)")
_OPERABLE = (rf"{_ON}key(?:down|up|press)(?:[.|][\w-]+)*\)?|(?:(?:v-|x-)?(?:bind)?:|\[(?:attr\.)?)?(?:role|tabindex)\]?"
             r"|(?:v-on|x-bind)(?=\s*=)")


def _has_attr(attrs, names):
    return re.search(rf"(?<![\w-])(?:{names})(?=[\s=/>])", attrs, re.IGNORECASE) is not None


def _lacks_attr(attrs, names):
    """True when the tag surely has none of NAMES: a spread or Vue's
    `v-bind="object"` may carry any attribute."""
    return not ("..." in attrs or re.search(r"\sv-bind\s*=", attrs) or _has_attr(attrs, names))


def _copy(value):
    """VALUE with each piece of code in it shown as `{…}`; "" when it holds
    nothing else."""
    shown = _CODE_IN_COPY.sub("{…}", value)
    return shown if shown == value or re.search(r"\w", shown) else ""


def _clips_text(body):
    """A set height with the overflow hidden, unless it is next to nothing:
    that hides text from the eye alone, for a screen reader."""
    return _OVERFLOW_HIDDEN.search(body) and any(
        float(size) > (1 if unit.lower() == "px" else 0.1) for size, unit in _FIXED_H_OVERFLOW.findall(body))


def _strings(text, start, end):
    """The spans of what stands in the JS strings of TEXT[start:end]."""
    return [(m.start(1) + 1, m.end(1) - 1) for m in _JS_STRING.finditer(text, start, end) if m[1]]


def _css_of(text):
    """The CSS of a page: TEXT with all but its <style> elements blanked. In
    JSX the CSS is a string, inside the element or set by an attribute."""
    kept, done, at = [], 0, 0
    while opened := _STYLE_OPEN.search(text, at):
        start = opened.start()
        tag = _STYLE_TAG.match(text, start)
        # A stray quote or `<` can stand in a tag: then its first `>` ends it.
        at = tag.end() if tag else text.find(">", start) + 1
        if not at:
            break
        given = re.compile(r"\b(?:dangerouslySetInnerHTML\s*[=:]|children\s*=|set:html\s*=)").search(text, start, at)
        spans = _strings(text, given.end(), at) if given else []
        closed = _STYLE_CLOSED.search(text[max(start, at - 200):at])
        if not closed or closed[0] != "/>":
            inside, at = at, _STYLE_END.search(text, at).start()
            is_js = re.compile(r"(?:\s|\{\s*\})*\{(?!\s*\}|[%{#])").match(text, inside, at)
            spans += is_js and _strings(text, inside, at) or [(inside, at)]
        for number, (first, last) in enumerate(spans):
            # A `;` in place of the tag parts one element from the last.
            cut = done if number else max(start, done)
            kept += [re.sub(r"[^\n]", " ", text[done:cut]), "" if number else ";",
                     re.sub(r"[^\n]", " ", text[cut + (not number):first]),
                     text[first:last] if text[first - 1] not in "\"'" else _JS_ESCAPE.sub(
                         lambda m: "  " if m[1] in "nrt" else " " + m[1], text[first:last])]
            done = last
    return "".join(kept)


def _selectors(text):
    """The parts of a selector list, split at each comma outside brackets."""
    parts, depth = [""], 0
    for piece in re.split(r"([(),])", text):
        depth += (piece == "(") - (piece == ")")
        if piece == "," and depth <= 0:
            parts.append("")
        else:
            parts[-1] += piece
    return parts


_FEW = r"\s*-?(?:1?\d(?:\.\d+)?|\.\d+)(?:px)?\s*"
# Declarations that change only how a thing looks that was there already: a
# partial opacity, and a move of a few pixels or a little scaling, too.
_REPAINTS = re.compile(
    r"(?:-(?:webkit|moz|ms|o)-)?(?:(?:(?:background|border|outline|text-decoration|transition)(?:-[a-z-]+)?|color|fill|stroke|cursor|box-shadow|text-shadow"
    r"|(?:backdrop-)?filter)\s*:(?!.*\b(?:url|image-set|cross-fade)\()|opacity\s*:\s*(?:0?\.[1-9]\d*|[1-9]\d(?:\.\d+)?%)\s*(?:!|\Z)"
    r"|transform\s*:(?:\s*(?:translate(?:[XY]|3d)?\((?=[^()]*[1-9])" + _FEW + "(?:," + _FEW + r"){0,2}\)"
    r"|rotate\([^()]*\)|scale\((?:0?\.9\d*|1\.[01]\d*)\)))+\s*(?:!|\Z))",
    re.IGNORECASE | re.DOTALL)
# What hides a thing until such a declaration brings it back.
_CLEAR = (r"(?:transparent|none)\b|#(?:[\da-f]{3}0|[\da-f]{6}00)\b"
          r"|(?:(?:rgb|hsl)a?\([^(),;{}]*,[^(),;{}]*,[^(),;{}]*,|(?:rgb|hsl)a\([^,;{}]{1,200},"  # Sass: `rgba(#fff, 0)`
          r"|[a-z]{3,5}\([^/;{}]{1,200}/)\s*(?:0?\.)?0+%?\s*\)")
_HIDES = tuple((name, re.compile(rf"(?<![\w-])(?:-webkit-)?{name}\s*:\s*(?:{value})", re.IGNORECASE)) for name, value in (
    ("opacity", r"0?\.0|\d(?:\.\d+)?%|0+(?:\.0*)?%?\s*(?:[;}!]|\Z)"),
    ("color", _CLEAR), ("fill", _CLEAR), ("stroke", _CLEAR),
    ("filter", r"[^;{}]{0,200}\b(?:blur|opacity)\("),
    ("transform", r"[^;{}]{0,200}(?:scale[XY]?\(\s*(?:0[.0]*|\.0+)\s*[,)]|\b1\d\d%|rotate[XY]\()")))
_PAINT = re.compile(r"(?<![\w-])(color|background(?:-color)?)\s*:\s*([^;{}!]+)", re.IGNORECASE)


def _hidden(css):
    """The properties by which CSS hides something: `color` and the background
    too when a rule gives them the same colour."""
    hidden = {name for name, hides in _HIDES if hides.search(css)}
    for block in re.split(r"[{}]", css):
        paints = {name.lower()[:5]: value.strip().lower() for name, value in _PAINT.findall(block)}
        if "color" in paints and paints["color"] == paints.get("backg"):
            hidden |= {"color", "background", "background-color"}
    return hidden


def _repaints(declaration, hidden):
    """True for no declaration, or one that shows nothing new. HIDDEN has the
    properties by which the file hides something."""
    declaration = declaration.strip()
    return not declaration or (declaration.split(":")[0].strip().lower().removeprefix("-webkit-") not in hidden
                               and bool(_REPAINTS.match(declaration)))


def _css_rules(css):
    """[(offset, selector, full, body, shows)] for each rule. FULL is the
    selector with the one around it, as Sass and nested CSS have it, BODY its
    own declarations without those of the rules inside it, and SHOWS whether
    any of these does more than repaint."""
    shown = _CSS_ASIDE.sub(lambda m: m[1] or re.sub(r"[^\n]", " ", m[0]), css)
    # Braces that open no rule: in a string, an address, an interpolation.
    hide = str.maketrans("{};", "\1\2\3")
    css = _CSS_ASIDE.sub(lambda m: m[0].translate(hide), shown)
    css = re.sub(r"[#@$]\{[^{}]*\}", lambda m: m[0].translate(hide), css)
    hidden = _hidden(css)
    rules, stack, at = [], [], 0
    for m in re.finditer(r"[{};]", css):
        piece, start, at = css[at:m.start()], at, m.end()
        if m[0] == "{":
            # A `<style jsx>` holds its CSS in a template string.
            selector = piece.strip("` \t\r\n\f")
            # The end of a long selector tells two apart, and nesting stays cheap.
            around = stack[-1][2][-500:] if stack else ""
            parent = f"({around})" if "," in around else around
            own = re.sub(r"^@(?:at-root|nest)\s+", "", selector)
            if own.startswith("@") and not own.startswith("@\1"):
                full = around
            elif "&" in own:
                full = own.replace("&", parent, 20)
            else:
                full = own if own != selector else f"{parent} {own}".strip()
            stack.append((start + len(piece) - len(piece.lstrip("` \t\r\n\f")), selector, full, [], []))
        elif stack:
            stack[-1][3].append(piece)
            if m[0] == "}":
                offset, selector, full, body, inner = stack.pop()
                shows = any(inner) or not all(_repaints(piece, hidden) for piece in body)
                if stack:
                    stack[-1][4].append(shows)
                selector = " ".join(shown[offset:offset + len(selector)].split())
                rules.append((offset, selector, full, ";".join(body), shows))
    return sorted(rules)


# One element that is both, not `:is(:disabled, .b):hover` or `.b\:disabled`.
_DISABLED = re.compile(r"\[disabled(?:=[^\[\]]*)?\]|(?<!\\):disabled(?![\w-])", re.IGNORECASE)
_LINK = re.compile(r"(?<![\w.#\[-])(?:a|summary)(?![\w-])", re.IGNORECASE)
_HOVER = re.compile(r"(?<!\\):hover(?![\w-])", re.IGNORECASE)


def _hovers_disabled(selector):
    """Whether each :hover of SELECTOR is on a disabled control. `disabled`
    does nothing on a link or a summary, so one that names either is not."""
    if "disabled" not in selector.lower() or _LINK.search(selector):
        return False
    hovered = [part for part in re.split(r"[\s>+~(),]", _NOT.sub("", selector)) if _HOVER.search(part)]
    return bool(hovered) and all(map(_DISABLED.search, hovered))


def _states(selector, state):
    """The parts of a selector list that name a :STATE, each with a mark in
    its place. `:not(...)` and the plain pseudo-classes and -elements are left
    out; `:global(.b)` and its kind stay, as they say which element it is."""
    marked = (_PLAIN_PSEUDO.sub("", re.sub(rf"(?<!\\):{state}[\w-]*", "§", _NOT.sub("", part), flags=re.I))
              for part in _selectors(selector))
    return {re.sub("§+", "§", " ".join(part.split())) for part in marked if "§" in part}


_NO_OUTLINE = re.compile(r"\s*outline\s*:\s*(?:none|0)(?![\w.])", re.IGNORECASE)
# A property with a value that can be seen, or a mixin or utility named for it.
_SHOWS_FOCUS = re.compile(
    r"\s*(?!(?:outline|border)\s*:\s*(?:none|0(?:px|r?em)?)(?:[\s!]|\Z))"
    r"(?:outline|box-shadow|border|background|stroke|text-decoration)(?:-(?!offset|collapse|spacing|size|clip|repeat|[a-z-]*radius)[a-z-]+)?\s*:"
    r"\s*(?!(?:none|0(?:px)?|transparent|inherit|initial|unset|\d+(?:px)?\s+solid\s+transparent)"
    r"(?:\s+(?:none|0(?:px)?|transparent|solid|auto))*\s*(?:!|\Z))\S"
    r"|\s*@(?:include|extend|apply)\b(?![^;(]*outline-none)[^;(]*(?:focus|ring|outline|shadow|border)", re.IGNORECASE)
_GROUP = re.compile(r"\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)\s*")
_NAME = re.compile(r"[.#]?(?:[\w-]|\\.|[\x01-\x03])+|\[[^\[\]]*\]")


def _elements(part):
    """[the names in it] for each step of one selector, as `.a > b.c` has two:
    {.a} and {b, .c}. What stands in brackets is one step."""
    steps, depth = [""], 0
    for piece in re.split(r"([()\[\]]|[\s>+~]+)", part[-500:]):
        depth += (piece in ("(", "[")) - (piece in (")", "]"))
        if depth <= 0 and piece and not piece.strip(" \t\r\n\f>+~"):
            steps.append("")
        else:
            steps[-1] += piece
    return [frozenset(_NAME.findall(step)) for step in steps if step]


def _focus_shown(rules):
    """(the elements some rule gives a focus style, those that get one when
    the focus is inside them), each as the names in its selector. An empty one
    is a rule for any element, and so is one that names no class or id."""
    own, inside = set(), set()
    for _, _, full, body, _ in rules:
        if ":focus" not in full.lower() or not any(map(_SHOWS_FOCUS.match, body.split(";"))):
            continue
        for part in _states(full, "focus"):
            part = re.sub(r":(?:is|where|host)(?=\()", "", part)
            has = re.search(r":has\([^()]*§", part)
            within = has or re.search(r":focus-within", full, re.I)
            # `.a:focus + .b` shows the focus of .a, on .b.
            for around in [part[:has.start()] if has else part.split("§")[0]] if within else [
                    part.replace("§", ""), re.match(r"[^§]*§[^\s>+~]*", part)[0].replace("§", "")]:
                for each in _selectors(around.strip()[1:-1]) if _GROUP.fullmatch(around) else [around]:
                    steps = _elements(each)
                    names = steps[-1] if steps else frozenset()
                    (inside if within else own).add(names if within or any(n[0] in ".#" for n in names) else frozenset())
    return own, inside


def _is_shown(part, shown):
    """Whether a rule in SHOWN is for the element of the selector PART."""
    own, inside = shown

    def covers(names, those):
        few = sorted(names)[:6]  # more names than that, and only a rule for one of them, or for all, counts
        return any(frozenset(some) in those for size in range(len(few) + 1) for some in combinations(few, size)) or (
            names in those or any(frozenset((name,)) in those for name in names))
    steps = _elements(_PLAIN_PSEUDO.sub("", _NOT.sub("", part))) or [frozenset()]  # `:focus` is for any element
    return covers(steps[-1], own) or any(names and covers(names, inside) for names in steps)


def _unseen(selector, full, body, shown):
    """Whether a rule takes the outline away where nothing else shows the
    focus. One for a pointer (`:hover`), for an element that only a script
    can focus, or for a focus that needs no ring, takes nothing away."""
    declarations = body.split(";")
    if not any(map(_NO_OUTLINE.match, declarations)):
        return False
    shows = [each for each in declarations if _SHOWS_FOCUS.match(each)]
    if any(each.strip().lower().startswith("outline") for each in shows):
        return False
    for part in _selectors(full):
        plain = _NOT.sub("", part)
        last = re.split(r"[\s>+~]+", plain.strip())[-1]
        focused = re.search(r"(?<!\\):focus", plain, re.I)
        if (re.search(r":not\(\s*:focus-visible\s*\)", part, re.I) or focused and shows
                or re.search(r"\[tabindex=[\"']?-1", last, re.I)
                or not focused and re.search(r"(?<!\\):(?:hover|active)\b", last, re.I) or _is_shown(part, shown)):
            continue
        return True
    return False


def _labels(text):
    """Yield (offset, name, label) for each button, link and heading whose
    whole label is literal text, inline markup and script around it aside."""
    for offset, name, tag, attrs in _tags(text, _LABEL_OPEN):
        start = offset + len(tag)
        inner, close, _rest = text[start:start + _TAG_LIMIT].partition("</" + tag[1:1 + len(name)] + ">")
        # `<a href=/docs/>` is open: its slash ends an unquoted value.
        closed = tag.endswith("/>") and not re.search(r"=[^\s\"]+/>$", attrs)
        if closed or not close or re.search(r"<(?:%|\?|(?:button|a|h[1-6]|p|div|ul|li)\b)", inner, re.I):
            continue
        inner = re.sub(r"""\{\s*(["'])\s*\1\s*\}""", " ", inner)
        inner = re.sub(r"<(?:[^<>{}]|\{[^{}]*\})*>", " ", inner)
        if not re.search(r"[<>{}]", inner):
            label = _copy(" ".join(inner.replace("\\n", " ").split()))
            if label:
                yield offset, name, label


def _is_there(path):
    """Whether something stands at PATH, or may: a locked folder hides it."""
    try:
        os.stat(path)
    except (OSError, ValueError) as err:
        return isinstance(err, PermissionError)
    return True


def _missing_paths(root, extra_paths):
    return [p for p in extra_paths if not _is_there(Path(root) / p)]


def _line_of(text, offset):
    return text.count("\n", 0, offset) + 1


def _shown(root, path):
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)


def _collect_files(root, extra_paths, suffixes, unread):
    """The files of SUFFIXES under ROOT or EXTRA_PATHS, sorted. A folder that
    cannot be listed is a problem in UNREAD."""
    def locked(err, path=None):
        unread.append(f"cannot read {_shown(root, Path(path or err.filename))}: {err}")

    files = []
    for t in [root / p for p in extra_paths] or [root]:
        try:
            is_dir = stat.S_ISDIR(os.stat(t).st_mode)
        except OSError as err:
            locked(err, t)
            continue
        if not is_dir:
            files.append(t)
        for dp, dns, fns in os.walk(t, onerror=locked) if is_dir else ():
            dns[:] = sorted(d for d in dns if d not in _IGNORE_DIRS)
            files += [Path(dp) / fn for fn in fns if Path(fn).suffix.lower() in suffixes
                      and not fn.startswith("._")  # macOS metadata
                      and (extra_paths or not fn.lower().endswith(".min.css"))]
    return sorted(files)


def _nothing_read(mode, paths, suffixes, unread, only=""):
    """Say that the scan found no file of its own kind, which is no clean one."""
    if not unread:  # else a file or folder that cannot be read is why
        unread.append(f"nothing was checked: no file in {', '.join(map(str, paths)) or 'the root'} is of a kind"
                      f" that {mode} mode reads ({', '.join(sorted(suffixes))}{only})")


def _read(path, shown, unread):
    """The text of a file, "" when there is none. One that cannot be read is a
    problem in UNREAD, never a file with nothing to find."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return ""
        with open(path, "rb") as f:
            start = f.read(4)
        # UTF-32 first: its mark can begin with the one of UTF-16.
        for wide, marks in (("utf-32", (codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)),
                            ("utf-16", (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))):
            if start.startswith(marks):
                return Path(path).read_text(encoding=wide)
    except (FileNotFoundError, NotADirectoryError):
        return ""
    except (OSError, UnicodeError) as err:
        unread.append(f"cannot read {shown}: {err}")
        return ""
    text, prob = cli.read_file(path, shown, str)
    if prob:
        unread.append(prob)
    return text or ""


def scan_polish(root, paths, unread=None):
    root = Path(root).resolve()
    unread = [] if unread is None else unread
    findings = []
    files = _collect_files(root, paths, _UI_SUFFIXES, unread)
    if not files:
        _nothing_read("polish", paths, _UI_SUFFIXES, unread)
    for path in files:
        rel = _shown(root, path)
        text = _read(path, rel, unread)
        if not text:
            continue
        text = _without_comments(text)
        is_css = path.suffix.lower() in {".css", ".scss", ".sass", ".less"}
        css = text if is_css else _css_of(text) if "<style" in text.lower() else ""
        rules = _css_rules(css)
        # What is no rule: an attribute, a script's string, the indented syntax.
        loose = "" if is_css and rules else text if not rules else "".join(
            kept if kept == "\n" or styled.isspace() else " " for kept, styled in zip(text, css.ljust(len(text))))
        if ":focus-visible" not in text:
            for m in _OUTLINE_NONE.finditer(loose):
                findings.append({"file": rel, "line": _line_of(text, m.start()),
                                 "rule": "outline-removed", "wcag": "2.4.7",
                                 "detail": "outline removed without :focus-visible"})
        if not is_css:
            for m in _POS_TABINDEX.finditer(text):
                findings.append({"file": rel, "line": _line_of(text, m.start()),
                                 "rule": "positive-tabindex", "wcag": "2.4.3",
                                 "detail": f"positive tabindex disrupts focus order: {m.group(0)}"})
            for m in _ASSERTIVE.finditer(text):
                findings.append({"file": rel, "line": _line_of(text, m.start()),
                                 "rule": "assertive-live-region", "wcag": "4.1.3",
                                 "detail": "verify assertive live region / alert is truly urgent"})
            for offset, name, tag, attrs in _tags(text):
                line = _line_of(text, offset)
                if name in ("div", "span"):
                    if _has_attr(attrs, _CLICK) and _lacks_attr(attrs, _OPERABLE):
                        findings.append({"file": rel, "line": line,
                                         "rule": "clickable-non-interactive", "wcag": "2.1.1",
                                         "detail": "click handler on div/span without role, tabindex, or key handler"})
                elif name == "meta":
                    if (re.search(r"name=[\"']viewport[\"']", tag, re.I) and re.search(
                            r"maximum-scale\s*=\s*1(?:\.0)?\b|user-scalable\s*=\s*(?:no|0)\b", tag, re.I)):
                        findings.append({"file": rel, "line": line,
                                         "rule": "viewport-zoom-locked", "wcag": "1.4.4",
                                         "detail": "viewport disables pinch zoom"})
                elif name == "button":
                    if (re.search(r"type=[\"']submit[\"']", tag, re.I)
                            and _has_attr(attrs, ":?disabled")):
                        findings.append({"file": rel, "line": line,
                                         "rule": "disabled-submit", "wcag": "3.3.1",
                                         "detail": "disabled submit button hides validation feedback"})
                elif name == "img":
                    if _lacks_attr(attrs, "(?:v-bind)?:?alt"):
                        findings.append({"file": rel, "line": line,
                                         "rule": "img-missing-alt", "wcag": "1.1.1",
                                         "detail": "<img> element lacks alt attribute"})
                elif name == "input":
                    if (_has_attr(attrs, "(?:v-bind)?:?placeholder") and _lacks_attr(
                            attrs, "(?:v-bind)?:?(?:aria-label|aria-labelledby|id)")):
                        findings.append({"file": rel, "line": line,
                                         "rule": "placeholder-only-input", "wcag": "3.3.2",
                                         "detail": "<input> uses placeholder without label/id/aria-label"})
        if css:
            shown = _focus_shown(rules)
            focused = {part for _, _, full, *_ in rules for part in _states(full, "focus")}
            for offset, sel, full, body, shows in rules:
                # A disabled control cannot take the focus.
                if (shows and re.search(":hover", sel, re.I) and ":focus" not in sel
                        and not re.match(r"@(?!at-root|nest\b|\{)", sel)
                        and _states(",".join(part for part in _selectors(full)
                                             if not _hovers_disabled(part)), "hover") - focused):
                    findings.append({"file": rel, "line": _line_of(text, offset),
                                     "rule": "hover-without-focus", "wcag": "1.4.13",
                                     "detail": f"selector '{sel[:50]}' styles :hover without :focus"})
                if _unseen(sel, full, body, shown):
                    findings.append({"file": rel, "line": _line_of(text, offset),
                                     "rule": "outline-removed", "wcag": "2.4.7",
                                     "detail": f"selector '{sel[:50]}' removes the outline, and nothing else shows the focus"})
                if _clips_text(body):
                    findings.append({"file": rel, "line": _line_of(text, offset),
                                     "rule": "fixed-height-clipped", "wcag": "1.4.4",
                                     "detail": f"selector '{sel[:50]}' pairs fixed height with overflow:hidden"})
            if (_MOVES.search(text)
                    and "prefers-reduced-motion" not in text):
                findings.append({"file": rel, "line": 1,
                                 "rule": "missing-reduced-motion", "wcag": "2.3.3",
                                 "detail": "animations/transitions present without prefers-reduced-motion"})
    return findings


def scan_patterns(root, paths, unread=None):
    root = Path(root).resolve()
    unread = [] if unread is None else unread
    counts = {cat: Counter() for cat in _PATTERN_PROBES}
    files = _collect_files(root, paths, _CODE_SUFFIXES, unread)
    for path in files:
        rel = _shown(root, path)
        text = _read(path, rel, unread)
        for cat, probes in _PATTERN_PROBES.items():
            for name, regex in probes:
                n = len(regex.findall(text))
                if n:
                    counts[cat][name] += n
    doc_problems = []
    ux_doc = root / "docs" / "ux-patterns.md"
    text = _read(ux_doc, "docs/ux-patterns.md", unread)
    if not files and not text:
        _nothing_read("patterns", paths, _CODE_SUFFIXES, unread)
    for m in _BACKTICK_PATH_RE.finditer(text):
        cand = m.group(1)
        if "/" in cand and not cand.startswith(("http", "<", "docs/ux-patterns.md")):
            if not _is_there(root / cand):
                doc_problems.append({
                    "file": "docs/ux-patterns.md",
                    "line": _line_of(text, m.start()),
                    "rule": "dangling-evidence-path",
                    "wcag": "-",
                    "detail": f"cited path '{cand}' does not exist",
                })
    in_log = False
    for idx, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            in_log = "decision" in line.lower() and "log" in line.lower()
            continue
        if in_log and line.lstrip().startswith("- ") and not _DATED_RE.search(line):
            doc_problems.append({
                "file": "docs/ux-patterns.md",
                "line": idx,
                "rule": "undated-decision",
                "wcag": "-",
                "detail": "decision log entry lacks YYYY-MM-DD date",
            })
    return {k: dict(v) for k, v in counts.items()}, doc_problems


def _parse_glossary(glossary_path, shown, unread):
    """Return [(preferred, avoid_term)] from a `## Voice & terms` table."""
    text = _read(glossary_path, shown, unread)
    pairs = []
    in_table = False
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            in_table = False
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not in_table:
            low = [c.lower() for c in cells]
            if any("avoid" in c for c in low) and len(cells) >= 2:
                in_table = True
                avoid_idx = next(i for i, c in enumerate(low) if "avoid" in c)
                prefer_idx = 0 if avoid_idx != 0 else 1
            continue
        if set(line) <= set("|- :"):
            continue
        if len(cells) > avoid_idx:
            pref = cells[prefer_idx].strip("` ")
            for bad in re.split(r"[,;/]", cells[avoid_idx]):
                b = bad.strip("` \"'")
                if b and b.lower() not in ("—", "-", "none"):
                    pairs.append((pref, b))
    return pairs


class _Pairs(list):
    """A JSON object as its pairs in document order, a repeated key kept."""


def _flatten_json_strings(obj, prefix=""):
    if isinstance(obj, str):
        return [(prefix, obj)]
    pairs = obj if isinstance(obj, _Pairs) else enumerate(obj) if isinstance(obj, list) else ()
    return [found for k, v in pairs for found in _flatten_json_strings(v, f"{prefix}.{k}" if prefix else str(k))]


def _unescape(value):
    """A quoted catalogue value as it reads, its line breaks as spaces."""
    def char(m):
        if m[1]:  # .po: the octal bytes of UTF-8 text
            return bytes(int(o, 8) & 255 for o in m[1].split("\\")[1:]).decode("utf-8", "replace")
        return chr(int(m[2], 16)) if m[2] else " " if m[3] in "nrt" else m[3]
    shown = re.sub(r"((?:\\[0-7]{3})+)|\\[uU]([0-9a-fA-F]{4})|\\(.)", char, value)
    return shown.encode("utf-16", "surrogatepass").decode("utf-16", "replace").strip()


def _without_json_extras(text):
    """TEXT with its comments and trailing commas as blanks, on the same lines."""
    def blank(m):
        # Not a string, a comment that never ends, or a comma after nothing.
        extra = m[0] == "," or m[0].startswith("//") or (m[0].startswith("/*") and m[0].endswith("*/", 2))
        return re.sub(r"\S", " ", m[0]) if extra else m[0]

    for extra in (_JSON_COMMENT, _JSON_COMMA):
        text = extra.sub(blank, text)
    return text


def _json_catalogue(text, is_arb, rel, unread):
    # parse_int: no number is needed, and int() refuses a very long one.
    if not text.strip():
        return
    try:
        try:
            found = json.loads(text, object_pairs_hook=_Pairs, parse_int=len)
        except ValueError:
            text = _without_json_extras(text)
            found = json.loads(text, object_pairs_hook=_Pairs, parse_int=len)
        found = _flatten_json_strings(found)
    except (ValueError, RecursionError) as err:
        unread.append(f"{rel} cannot be parsed as JSON: {err}")
        return
    # The strings that are not keys, in the same order as FOUND.
    values = (m for m in _JSON_STRING.finditer(text) if not m[1])
    line, at = 1, 0
    for (key, value), m in zip(found, values):
        line, at = line + text.count("\n", at, m.start()), m.start()
        if not (is_arb and key.startswith("@")):  # "@key" describes a message
            yield line, key, value


_ENGLISH = re.compile(r"(?:^|[/_.-])en[/_.-]")


def _po_catalogue(text, rel, odd):
    """Each translation, with the lines that cannot be read in ODD; the source text of an entry without one only in an
    English file or one with no translation at all, or every language would
    repeat it."""
    entries, field = [], None
    for lineno, line in enumerate(text.split("\n"), 1):
        m = _PO_LINE.match(line.strip())
        if not m:
            if line.strip() and not re.match(r"\s*(?:#|domain\b)", line):
                field = None
                odd.append((lineno, line))
            continue
        if m[1]:
            if not entries or m[1] == "msgctxt" or (m[1] == "msgid" and "msgid" in entries[-1]):
                entries.append({})
            field = entries[-1].setdefault(m[1], [])
            field.append([lineno, ""])
        if field:
            field[-1][1] += m[2]
        else:
            odd.append((lineno, line))
    # An empty msgid holds the file's header.
    entries = [e for e in entries if e.get("msgid", [[0, ""]])[0][1]]
    is_source = _ENGLISH.search(rel) or not any(
        value for e in entries for _, value in e.get("msgstr", []))
    for entry in entries:
        told = [t for t in entry.get("msgstr", []) if t[1]]
        rest = entry["msgid"] + entry.get("msgid_plural", []) if is_source else []
        for lineno, value in told or rest:
            yield lineno, _unescape(entry["msgid"][0][1]), _unescape(value)


def _po_folder(rel):
    """The folder that holds every language of the .po or .pot file at REL:
    `l` for `l/de/LC_MESSAGES/x.po`, `l/de.po` and `l/x.pot`."""
    folder = PurePosixPath(rel).parent
    return folder.parent.parent if folder.name == "LC_MESSAGES" else folder


def _one_language(inventory):
    """INVENTORY with a .po message that has the same text in many languages
    of a folder only once: in the template, else in English, else the first."""
    def rank(rel):
        return not rel.lower().endswith(".pot"), not _ENGLISH.search(rel)

    kept = {}
    for item in inventory:
        if item["file"].lower().endswith((".po", ".pot")):
            same = (_po_folder(item["file"]), item["key"], item["text"])
            item["same"] = same
            if same not in kept or rank(item["file"]) < rank(kept[same]):
                kept[same] = item["file"]
    return [item for item in inventory if kept.get(item.pop("same", None), item["file"]) == item["file"]]


def _ftl_catalogue(text, odd):
    """Each line of text under its message, `message.attribute` or variant,
    with the lines that cannot be read in ODD."""
    message = key = ""
    for lineno, line in enumerate(text.split("\n"), 1):
        m = _FTL_LINE.fullmatch(line.rstrip())
        if not m:
            if line.strip() and not re.match(r"#{1,3}(?:\s|$)|[$)]", line):
                odd.append((lineno, line))
            continue
        if m[1]:
            message = key = m[1]
        elif m[3]:
            key = f"{message}.{m[3]}"
        value = m[2] if m[1] else m[4]
        if key and value and not re.fullmatch(r"[{}]|\{[^{}]*->|\$[\w-]+\s*->", value):
            yield lineno, key, value


def _strings_catalogue(text, odd):
    """Each entry, with the lines that hold anything else in ODD."""
    text = _without_comments(text)
    for m in _STRINGS_ENTRY.finditer(text):
        yield _line_of(text, m.start(3 if m[4] is None else 4)), _unescape(m[1] or m[2] or ""), _unescape(m[3] or m[4] or "")
    left = re.sub(r"//.*", "", _STRINGS_ENTRY.sub(lambda m: "\n" * m[0].count("\n"), text))
    shown = text.split("\n")
    odd.extend((n, shown[n - 1]) for n, line in enumerate(left.split("\n"), 1) if line.strip(" \t\r\f\v;"))


def _catalogue(suffix, text, rel, unread):
    """(line, key, text) for each message in the i18n catalogue at REL. JSON
    that does not parse is a problem in UNREAD, and so is a line of another
    catalogue that cannot be read."""
    if suffix in (".json", ".arb"):
        yield from _json_catalogue(text, suffix == ".arb", rel, unread)
        return
    odd = []
    if suffix in (".po", ".pot"):
        yield from _po_catalogue(text, rel, odd)
        judged = "msgid" in text  # .Po is a list of dependencies too, made by automake
    elif suffix == ".ftl":
        found = list(_ftl_catalogue(text, odd))
        yield from found
        judged = found and _CATALOGUE_FOLDER.search(rel) and not _FREEMARKER.search(text)
    else:
        yield from _strings_catalogue(text, odd)
        judged = True
    if odd and judged:
        line, shown = odd[0]
        shown = "".join(c if c.isprintable() else ascii(c)[1:-1] for c in shown.strip())[:60]
        unread.append(f"{rel}:{line}: this line of the catalogue cannot be read, so its text is not checked: {shown}"
                      + (f" (and {len(odd) - 1} more)" if len(odd) > 1 else ""))


def scan_writing(root, paths, glossary_path=None, unread=None):
    root = Path(root).resolve()
    unread = [] if unread is None else unread
    gpath = Path(glossary_path) if glossary_path else (root / "docs" / "ux-patterns.md")
    glossary = _parse_glossary(gpath, str(glossary_path or "docs/ux-patterns.md"), unread)
    inventory = []
    findings = []
    found = False
    for path in _collect_files(root, paths, _CODE_SUFFIXES | _I18N_SUFFIXES, unread):
        rel = _shown(root, path)
        if path.name in ("package.json", "package-lock.json", "tsconfig.json"):
            continue
        suffix = path.suffix.lower()
        if suffix == ".json" and not any(seg in rel.lower() for seg in _CATALOGUE_PATHS):
            continue
        found = True
        text = _read(path, rel, unread)
        if not text:
            continue
        if suffix in _I18N_SUFFIXES:
            for line, key, val in _catalogue(suffix, text.removeprefix("\ufeff"), rel, unread):
                inventory.append({"file": rel, "line": line, "kind": "i18n", "key": key, "text": val})
        else:
            text = _without_comments(text)
            for m in _ATTR_STR_RE.finditer(text):
                value = _copy(m.group(2) or m.group(3))
                if value:
                    inventory.append({"file": rel, "line": _line_of(text, m.start()),
                                      "kind": m.group(1).lower(), "key": "", "text": value})
            for offset, name, label in _labels(text):
                inventory.append({"file": rel, "line": _line_of(text, offset),
                                  "kind": name, "key": "", "text": label})
            for m in _TERNARY_PLURAL_RE.finditer(text):
                findings.append({"file": rel, "line": _line_of(text, m.start()),
                                 "rule": "ternary-plural", "wcag": "-",
                                 "detail": "hand-rolled ternary plural breaks i18n languages"})
            for m in _CONCAT_COUNT_RE.finditer(text):
                findings.append({"file": rel, "line": _line_of(text, m.start()),
                                 "rule": "concat-count", "wcag": "-",
                                 "detail": "concatenated count string breaks word order in translation"})
    if not found:
        _nothing_read("writing", paths, _CODE_SUFFIXES | _I18N_SUFFIXES, unread,
                      f"; .json only where the path has {', '.join(_CATALOGUE_PATHS[:-1])} or {_CATALOGUE_PATHS[-1]} in it")
    inventory = _one_language(inventory)
    for item in inventory:
        s = item["text"]
        if item["kind"] == "alt" and _ALT_FILENAME_RE.search(s):
            findings.append({"file": item["file"], "line": item["line"],
                             "rule": "bad-alt-text", "wcag": "1.1.1",
                             "detail": f"alt text uses filename or 'image of': {s!r}"})
        if item["kind"] in ("button", "a") and s.lower() in _GENERIC_LABELS:
            findings.append({"file": item["file"], "line": item["line"],
                             "rule": "generic-label", "wcag": "2.4.4",
                             "detail": f"generic label {s!r} lacks action/destination"})
        if _FILLER_RE.search(s):
            findings.append({"file": item["file"], "line": item["line"],
                             "rule": "filler-word", "wcag": "-",
                             "detail": f"filler phrasing in UI copy: {s[:60]!r}"})
        if _DIRECTIONAL_RE.search(s):
            findings.append({"file": item["file"], "line": item["line"],
                             "rule": "directional-copy", "wcag": "1.3.3",
                             "detail": f"directional language in copy: {s[:60]!r}"})
        if _CLAIM_ADJ_RE.search(s):
            findings.append({"file": item["file"], "line": item["line"],
                             "rule": "claim-adjective", "wcag": "-",
                             "detail": f"marketing claim adjective in UI copy: {s[:60]!r}"})
        for pref, avoid in glossary:
            if re.search(rf"\b{re.escape(avoid)}\b", s, re.IGNORECASE):
                findings.append({"file": item["file"], "line": item["line"],
                                 "rule": "glossary-avoid", "wcag": "-",
                                 "detail": f"use {pref!r} instead of {avoid!r}"})
    return inventory, findings


def _once(problems):
    return list(dict.fromkeys(problems))


def main(argv):
    """`python3 tools/ui_audit.py --mode <polish|patterns|writing> [root] [paths...] [--json]`."""
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0 if argv else 2
    args = list(argv)
    as_json = "--json" in args
    if as_json:
        args.remove("--json")
    mode = None
    if "--mode" in args:
        i = args.index("--mode")
        if i + 1 >= len(args):
            print(USAGE)
            return 2
        mode = args[i + 1]
        del args[i:i + 2]
    glossary = None
    if "--glossary" in args:
        i = args.index("--glossary")
        if i + 1 >= len(args):
            print(USAGE)
            return 2
        glossary = args[i + 1]
        del args[i:i + 2]
    if mode not in ("polish", "patterns", "writing"):
        print(USAGE)
        return 2
    root = args[0] if args else "."
    extra = args[1:] if len(args) > 1 else []
    if not Path(root).is_dir():
        print(f"{LABEL}: {root} is not a directory")
        return 2
    missing = _missing_paths(root, extra)
    if glossary is not None and (
            not _is_there(glossary) or os.path.exists(glossary) and not os.path.isfile(glossary)):
        missing.append(glossary)
    if missing:
        for path in missing:
            print(f"{LABEL}: {path} does not exist")
        return 2
    unread = []
    if mode == "polish":
        findings = scan_polish(root, extra, unread)
        if as_json:
            print(json.dumps({"mode": mode, "findings": findings, "unread": _once(unread)}, indent=2))
            return 1 if findings or unread else 0
        problems = [f"{LABEL}: {f['file']}:{f['line']}: [{f['rule']}] {f['detail']} (WCAG {f['wcag']})"
                    for f in findings]
        return cli.report(LABEL, problems + [f"{LABEL}: {p}" for p in _once(unread)])
    if mode == "patterns":
        counts, doc_probs = scan_patterns(root, extra, unread)
        if as_json:
            print(json.dumps({"mode": mode, "counts": counts, "findings": doc_probs, "unread": _once(unread)}, indent=2))
            return 1 if doc_probs or unread else 0
        for cat, cmap in counts.items():
            if cmap:
                print(f"{cat}: " + ", ".join(f"{k}={v}" for k, v in sorted(cmap.items())))
        problems = [f"{LABEL}: {f['file']}:{f['line']}: [{f['rule']}] {f['detail']}"
                    for f in doc_probs]
        return cli.report(LABEL, problems + [f"{LABEL}: {p}" for p in _once(unread)])
    inventory, findings = scan_writing(root, extra, glossary_path=glossary, unread=unread)
    if as_json:
        print(json.dumps({"mode": mode, "strings": len(inventory), "inventory": inventory, "findings": findings, "unread": _once(unread)}, indent=2))
        return 1 if findings or unread else 0
    problems = [f"{LABEL}: {f['file']}:{f['line']}: [{f['rule']}] {f['detail']}"
                for f in findings]
    return cli.report(LABEL, problems + [f"{LABEL}: {p}" for p in _once(unread)], prefix=f"{len(inventory)} string(s), ")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
