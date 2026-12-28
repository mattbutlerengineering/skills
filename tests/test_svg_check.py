"""svg_check.py — the offline mechanical SVG check.

The run is docs/features/svg-mechanical-check/. Every case runs through
`check` or `main` over committed fixture SVGs under tests/fixtures/svg-check/
or inline bytes, offline, with exact strings; nothing here calls a model or
the network.
"""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tools")]
import linear_time  # noqa: E402
import svg_check  # noqa: E402

FIX = ROOT / "tests/fixtures/svg-check"
SENTINEL_TEXT = "SENTINEL-CONTENTS-MUST-NEVER-APPEAR"


def fixture(name):
    return (FIX / name).read_bytes()


def run_main(*argv):
    """(exit code, printed lines) for main(argv)."""
    out = io.StringIO()
    with redirect_stdout(out):
        code = svg_check.main(list(argv))
    return code, out.getvalue().splitlines()


class TestRefusal(unittest.TestCase):
    REFUSED = ("refused: the file declares a DTD or an entity",)

    def test_entity_expansion_is_refused(self):
        r = svg_check.check(fixture("entity-expansion.svg"))
        self.assertTrue(r.refusal.startswith(self.REFUSED[0]), r.refusal)
        self.assertEqual(r.problems, [])

    def test_external_entity_is_refused_and_never_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = Path(tmp) / "sentinel.txt"
            sentinel.write_text(SENTINEL_TEXT)
            raw = fixture("external-entity.svg")
            self.assertIn(b"SENTINEL_PATH", raw)
            svg = Path(tmp) / "external-entity.svg"
            svg.write_bytes(raw.replace(b"SENTINEL_PATH",
                                        str(sentinel).encode()))
            r = svg_check.check(svg.read_bytes())
            self.assertTrue(r.refusal.startswith(self.REFUSED[0]))
            code, lines = run_main(str(svg))
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith(f"svg-check: {svg}: refused: "))
        self.assertNotIn(SENTINEL_TEXT, "\n".join(lines))
        self.assertNotIn(SENTINEL_TEXT, r.refusal)

    def test_a_benign_doctype_is_refused_too(self):
        data = (b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "x.dtd">'
                b'<svg xmlns="http://www.w3.org/2000/svg" width="1" '
                b'height="1"/>')
        self.assertTrue(svg_check.check(data).refusal.startswith(
            self.REFUSED[0]))

    def test_truncated_file_is_not_well_formed(self):
        r = svg_check.check(fixture("truncated.svg"))
        self.assertTrue(r.refusal.startswith("not well-formed: "), r.refusal)
        code, lines = run_main(str(FIX / "truncated.svg"))
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1)
        self.assertIn(": not well-formed: ", lines[0])

    def test_unknown_encoding_declaration_is_not_well_formed(self):
        # expat raises LookupError, not ExpatError, for an encoding it has
        # no codec for; the contract is that content never raises
        data = (b'<?xml version="1.0" encoding="bogus"?>'
                b'<svg xmlns="http://www.w3.org/2000/svg" width="1" '
                b'height="1"/>')
        r = svg_check.check(data)
        self.assertTrue(r.refusal.startswith("not well-formed: "), r.refusal)
        self.assertEqual(r.problems, [])

    def test_missing_path_cannot_read(self):
        missing = str(FIX / "no-such-file.svg")
        code, lines = run_main(missing)
        self.assertEqual(code, 2)
        self.assertEqual(len(lines), 1)
        self.assertTrue(
            lines[0].startswith(f"svg-check: {missing}: cannot read: "))

    def test_bad_usage_exits_2_with_one_line(self):
        for argv in ([], ["a.svg", "b.svg"], ["a.svg", "--embed-width"],
                     ["a.svg", "--embed-width", "wide"],
                     ["a.svg", "--embed-width", "0"], ["a.svg", "--nope"]):
            code, lines = run_main(*argv)
            self.assertEqual(code, 2, argv)
            self.assertEqual(len(lines), 1, argv)
            self.assertTrue(lines[0].startswith("svg-check: usage: "), argv)

    def test_invalid_embed_width_is_a_caller_bug(self):
        for bad in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                svg_check.check(b"<svg/>", bad)


def problems(data):
    return svg_check.check(data).problems


def wrap(body, root='width="400" height="200" viewBox="0 0 400 200"'):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" {root}>{body}</svg>'
            ).encode()


class TestMultiByteEncoding(unittest.TestCase):
    def test_a_multi_byte_declaration_is_a_refusal_not_a_crash(self):
        for enc in ("shift_jis", "utf-32", "gbk", "euc-jp"):
            with self.subTest(enc=enc):
                data = (f'<?xml version="1.0" encoding="{enc}"?>'
                        '<svg xmlns="http://www.w3.org/2000/svg"/>').encode()
                r = svg_check.check(data)
                self.assertTrue(r.refusal.startswith("not well-formed: "),
                                r.refusal)


class TestDefects(unittest.TestCase):
    SINGLE = {
        "no-size.svg": "root width missing",
        "dup-id.svg": 'duplicate id "a" on 2 elements',
        "dangling-url.svg": "dangling url(#nope) in rect fill",
        "external-href.svg":
            'external href "https://example.com/x.png" on image',
    }

    def test_each_single_defect_fixture_prints_exactly_its_defect(self):
        for name, line in self.SINGLE.items():
            path = str(FIX / name)
            code, lines = run_main(path)
            self.assertEqual(code, 1, name)
            defects = [ln for ln in lines if "smallest text" not in ln
                       and "no text" not in ln]
            self.assertEqual(defects, [f"svg-check: {path}: {line}"], name)

    def test_all_four_names_every_defect(self):
        path = str(FIX / "all-four.svg")
        code, lines = run_main(path)
        self.assertEqual(code, 1)
        defects = {ln for ln in lines if "smallest text" not in ln
                   and "no text" not in ln}
        self.assertEqual(defects, {
            f"svg-check: {path}: root width missing",
            f'svg-check: {path}: duplicate id "a" on 2 elements',
            f"svg-check: {path}: dangling url(#nope) in rect fill",
            f'svg-check: {path}: external href '
            f'"https://example.com/x.png" on image',
        })
        self.assertEqual(len(defects), 4)

    def test_same_document_hrefs_pass(self):
        self.assertEqual(problems(fixture("same-doc-href.svg")), [])
        self.assertEqual(run_main(str(FIX / "same-doc-href.svg"))[0], 0)

    def test_clean_fixture_exits_0(self):
        self.assertEqual(problems(fixture("clean.svg")), [])
        self.assertEqual(run_main(str(FIX / "clean.svg"))[0], 0)

    def test_root_size_must_be_a_px_length(self):
        for value in ("100%", "10em", "0", "-5", "abc"):
            p = problems(wrap("", f'width="{value}" height="200"'))
            self.assertEqual(p, [f'root width "{value}" is not a px length'],
                             value)
        p = problems(wrap("", 'width="400" height="50%"'))
        self.assertEqual(p, ['root height "50%" is not a px length'])
        self.assertEqual(problems(wrap("", 'width="400px" height="2.5"')), [])
        self.assertEqual(problems(wrap("", 'viewBox="0 0 1 1"')),
                         ["root width missing", "root height missing"])

    def test_root_must_be_svg(self):
        r = svg_check.check(b"<html><body/></html>")
        self.assertEqual(r.problems, ["root element is html, not svg"])
        wrong_ns = b'<svg xmlns="http://example.com/x" width="1" height="1"/>'
        (only,) = problems(wrong_ns)
        self.assertTrue(only.startswith("root element is "), only)
        self.assertTrue(only.endswith(", not svg"), only)

    def test_xlink_href_and_other_reference_places(self):
        xl = 'xmlns:xlink="http://www.w3.org/1999/xlink"'
        self.assertEqual(problems(wrap(
            f'<use {xl} xlink:href="#gone"/>')),
            ['dangling href "#gone" on use'])
        self.assertEqual(problems(wrap(
            '<a href="https://example.com"><text>x</text></a>')),
            ['external href "https://example.com" on a'])
        self.assertEqual(problems(wrap(
            '<image href="data:image/png;base64,AAAA"/>')),
            ['external href "data:image/png;base64,AAAA" on image'])
        self.assertEqual(problems(wrap(
            '<rect style="fill:url(#gone)"/>')),
            ["dangling url(#gone) in rect style"])
        self.assertEqual(problems(wrap(
            '<rect fill="url(https://example.com/p.svg#x)"/>')),
            ["external url(https://example.com/p.svg#x) in rect fill"])
        self.assertEqual(problems(wrap(
            '<style>@import url(https://example.com/a.css);</style>')),
            ["external url(https://example.com/a.css) in <style>"])
        self.assertEqual(problems(wrap(
            '<style>/* url(#gone) */ .a { fill: url(#gone); }</style>')),
            ["dangling url(#gone) in <style>"])
        self.assertEqual(problems(wrap(
            '<rect id="p"/><rect fill="url( &quot;#p&quot; )"/>')), [])


class TestAnimatedReferences(unittest.TestCase):
    def test_animated_clean_fixtures_pass(self):
        for name in ("smil-clean.svg", "css-clean.svg"):
            self.assertEqual(problems(fixture(name)), [], name)
            self.assertEqual(run_main(str(FIX / name))[0], 0, name)

    def test_dangling_variants_name_their_defect(self):
        path = str(FIX / "smil-dangling.svg")
        code, lines = run_main(path)
        self.assertEqual(code, 1)
        self.assertEqual(
            [ln for ln in lines if "smallest" not in ln and "no text" not in ln],
            [f'svg-check: {path}: dangling timing reference "first" in '
             "animateMotion begin"])
        self.assertEqual(problems(fixture("css-dangling.svg")),
                         ["dangling url(#g) in <style>"])

    def test_timing_items_that_are_not_ids_are_not_read_as_ids(self):
        for begin in ("1.6s; 0s; indefinite", "-1.6s", "0.5s", "2",
                      "00:01.5", "click", "indefinite", "+3s",
                      "accessKey(a)", "10ms", "1.5min"):
            body = f'<circle r="1"><animate begin="{begin}"/></circle>'
            self.assertEqual(problems(wrap(body)), [], begin)

    def test_timing_items_that_are_ids_are_checked(self):
        cases = {
            "gone.end": "gone",
            "gone.begin+1s": "gone",
            "gone.end - 0.5s": "gone",
            "gone.repeat(2)": "gone",
            "gone.click": "gone",
            "1.6s; gone.end": "gone",
            "my-id.end": "my-id",
        }
        for begin, name in cases.items():
            body = f'<circle r="1"><animate end="{begin}"/></circle>'
            self.assertEqual(
                problems(wrap(body)),
                [f'dangling timing reference "{name}" in animate end'],
                begin)
        ok = ('<circle id="d.o-t" r="1"/><circle r="1">'
              '<animate begin="d.o-t.end+1s; x_y"/></circle>')
        self.assertEqual(problems(wrap(ok)), [])
        body = ('<circle id="a" r="1"><animate begin="a.end"/>'
                '<animate begin="a.repeat(3)"/></circle>')
        self.assertEqual(problems(wrap(body)), [])

    def test_mpath_and_use_hrefs_are_checked(self):
        self.assertEqual(problems(wrap(
            '<circle r="1"><animateMotion><mpath href="#gone"/>'
            '</animateMotion></circle>')),
            ['dangling href "#gone" on mpath'])
        self.assertEqual(problems(wrap('<use href="#gone"/>')),
                         ['dangling href "#gone" on use'])

    def test_css_animation_and_keyframe_names_are_not_ids(self):
        css = ('<style>@keyframes spin { from { opacity: 0 } to '
               '{ opacity: 1 } } .a { animation: spin 2s infinite; }'
               '</style><circle class="a" r="1"/>')
        self.assertEqual(problems(wrap(css)), [])


def reading(body, root='width="400" height="200" viewBox="0 0 400 200"',
            embed=830.0):
    return svg_check.check(wrap(body, root), embed)


def main_over(data, *flags):
    """(exit code, lines, path) for main over a temp file holding data."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "x.svg"
        path.write_bytes(data)
        code, lines = run_main(str(path), *flags)
    return code, lines, str(path)


class TestSmallestText(unittest.TestCase):
    # clean.svg: root 1000x500, viewBox 500x250, so at 830px the scale is
    # 830/500 = 1.66 on both axes; its smallest text is the 5px under
    # <g font-size="5"> (the 12px title is larger): 5 x 1.66 = 8.3.
    def test_clean_fixture_prints_the_hand_worked_figure(self):
        path = str(FIX / "clean.svg")
        code, lines = run_main(path)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            f"svg-check: {path}: pass — smallest text 8.3px at 830px "
            "embed width"])

    def test_text_inside_a_textpath_or_a_link_is_read(self):
        # #1974: a text whose words sit in <textPath>/<a> has no direct text
        for inner in ('<textPath href="#p">Label</textPath>',
                      '<a href="#x">Label</a>'):
            with self.subTest(inner=inner):
                r = reading(f'<text font-size="4">{inner}</text>')
                self.assertAlmostEqual(r.smallest_px, 4.0)
                self.assertIsNone(r.note)

    def test_the_font_shorthand_sets_the_size(self):
        # A `font:` rule was ignored, so a 14px tag rule was reported for
        # the 6px text it overrides, silently (scale 1: embed = width).
        r = reading('<style>text{font-size:14px} .tiny{font:400 6px/1.2'
                    ' sans-serif}</style><text class="tiny">x</text>'
                    '<text>y</text>', embed=400.0)
        self.assertAlmostEqual(r.smallest_px, 6.0)
        r = reading('<text font-size="14" style="font: 5px sans-serif">'
                    'x</text>', embed=400.0)
        self.assertAlmostEqual(r.smallest_px, 5.0)

    def test_a_shorthand_with_no_readable_size_is_unread(self):
        r = reading('<g font-size="14"><text style="font: bold serif">x'
                    '</text></g>', embed=400.0)
        self.assertEqual((r.unread, r.note), (1, "no text size resolved"))

    def test_a_css_wide_shorthand_keeps_inheriting(self):
        r = reading('<style>text{font:inherit}</style><g font-size="14">'
                    '<text>x</text></g>', embed=400.0)
        self.assertAlmostEqual(r.smallest_px, 14.0)

    def test_an_important_rule_beats_a_normal_inline_style(self):
        r = reading('<style>.t{font-size:4px !important}</style>'
                    '<text class="t" style="font-size:20px">x</text>',
                    embed=400.0)
        self.assertAlmostEqual(r.smallest_px, 4.0)

    def test_an_important_declaration_beats_a_later_one_in_its_block(self):
        # Both picks took the block's last declaration, so 4px text read
        # as 30px and tiny text went unseen.
        for body in ('<style>text{font-size:4px !important;'
                     ' font-size:30px}</style><text>x</text>',
                     '<text style="font-size:4px !important;'
                     ' font-size:30px">x</text>',
                     '<style>text{font:4px serif !important;'
                     ' font-size:30px}</style><text>x</text>'):
            with self.subTest(body=body):
                self.assertAlmostEqual(
                    reading(body, embed=400.0).smallest_px, 4.0)

    def test_deep_nesting_is_not_quadratic(self):
        depth = 20000
        body = ('<text font-size="9">' + "<a>" * depth + "x"
                + "</a>" * depth + "</text>")
        started = __import__("time").monotonic()
        r = reading(body, embed=400.0)
        self.assertLess(__import__("time").monotonic() - started, 5.0)
        self.assertAlmostEqual(r.smallest_px, 9.0)

    def test_embed_width_option_scales_in_proportion(self):
        # 440 / 500 = 0.88; 5 x 0.88 = 4.4
        path = str(FIX / "clean.svg")
        for flags in (["--embed-width", "440"], ["--embed-width=440"]):
            code, lines = run_main(path, *flags)
            self.assertEqual(code, 0)
            self.assertEqual(lines, [
                f"svg-check: {path}: pass — smallest text 4.4px at 440px "
                "embed width"])

    def test_a_root_narrower_than_the_embed_is_not_scaled_up(self):
        # root 1000 < embed 2000: rendered 1000, scale 1000/500 = 2, 5 x 2
        r = svg_check.check(fixture("clean.svg"), 2000)
        self.assertAlmostEqual(r.smallest_px, 10.0)

    def test_scale_is_the_smaller_axis_when_aspect_ratios_differ(self):
        # root 400x100 over viewBox 400x200: x scale 1, y scale
        # 400 x (100/400) / 200 = 0.5; the smaller wins: 10 x 0.5 = 5
        r = reading('<text font-size="10">a</text>',
                    'width="400" height="100" viewBox="0 0 400 200"')
        self.assertAlmostEqual(r.smallest_px, 5.0)

    def test_no_viewbox_means_user_units_are_px(self):
        r = reading('<text font-size="10">a</text>',
                    'width="400" height="200"', embed=200)
        self.assertAlmostEqual(r.smallest_px, 5.0)

    def test_unusable_scale_leaves_the_number_unset_with_a_reason(self):
        r = reading('<text font-size="10">a</text>',
                    'viewBox="0 0 400 200"')
        self.assertIsNone(r.smallest_px)
        self.assertEqual(r.problems,
                         ["root width missing", "root height missing"])
        self.assertTrue(r.note.startswith("root width and height"))
        r = reading('<text font-size="10">a</text>',
                    'width="400" height="200" viewBox="0 0 0 200"')
        self.assertIsNone(r.smallest_px)
        self.assertTrue(r.note.startswith("viewBox"))
        code, lines, path = main_over(wrap(
            '<text font-size="10">a</text>', 'viewBox="0 0 4 2"'))
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 3)
        self.assertIn("smallest text not read: root width and height",
                      lines[-1])
        self.assertNotIn("px at", lines[-1])

    def test_defects_and_a_readable_size_print_both(self):
        code, lines, path = main_over(wrap(
            '<rect fill="url(#gone)"/><text font-size="10">a</text>'))
        self.assertEqual(code, 1)
        self.assertEqual(lines, [
            f"svg-check: {path}: dangling url(#gone) in rect fill",
            f"svg-check: {path}: smallest text 10px at 830px embed width"])

    def test_no_text(self):
        code, lines, path = main_over(wrap('<rect width="1" height="1"/>'))
        self.assertEqual(code, 0)
        self.assertEqual(lines, [f"svg-check: {path}: pass — no text"])

    def test_unresolved_sizes_are_counted_never_guessed(self):
        for size in ("1.2em", "120%", "var(--s)", "1rem"):
            r = reading(f'<text font-size="{size}">a</text>')
            self.assertIsNone(r.smallest_px, size)
            self.assertEqual(r.unread, 1, size)
        r = reading('<text>no declaration</text>')
        self.assertEqual(r.unread, 1)
        code, lines, path = main_over(wrap('<text font-size="1.2em">a</text>'))
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            f"svg-check: {path}: pass — smallest text not read: no text size"
            " resolved (1 text elements unread)"])

    def test_resolved_and_unread_text_report_both(self):
        code, lines, path = main_over(wrap(
            '<text font-size="10">a</text><text font-size="1.2em">b</text>'))
        self.assertEqual(lines, [
            f"svg-check: {path}: pass — smallest text 10px at 830px embed "
            "width (1 text elements unread)"])

    def test_complex_selector_rules_are_counted_as_skipped(self):
        code, lines, path = main_over(wrap(
            '<style>g > text { font-size: 7px }</style>'
            '<g><text font-size="10">a</text></g>'))
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            f"svg-check: {path}: pass — smallest text 10px at 830px embed "
            "width (1 style rules skipped)"])
        r = reading('<style>@media (min-width: 1px) { text '
                    '{ font-size: 3px } }</style><text font-size="10">a'
                    '</text>')
        self.assertEqual(r.skipped_rules, 1)
        self.assertAlmostEqual(r.smallest_px, 10.0)

    def test_counts_are_absent_when_zero(self):
        _, lines, _ = main_over(wrap('<text font-size="10">a</text>'))
        self.assertNotIn("(", lines[0])

    def test_precedence_inline_then_rule_then_attribute(self):
        def px(body, style=""):
            s = f"<style>{style}</style>" if style else ""
            return reading(s + body).smallest_px
        # a class rule beats a tag rule whichever is written later
        self.assertAlmostEqual(px(
            '<text class="c">a</text>',
            ".c{font-size:9px} text{font-size:8px}"), 9)
        # the later of two equal rules wins
        self.assertAlmostEqual(px(
            '<text class="c">a</text>',
            ".c{font-size:9px} .c{font-size:11px}"), 11)
        # tag.class and comma lists
        self.assertAlmostEqual(px(
            '<text class="b">a</text>', "text.b, .zz{font-size:6px}"), 6)
        # unitless CSS value
        self.assertAlmostEqual(px('<text>a</text>',
                                  "text{font-size:9}"), 9)
        # inline style beats a rule, a rule beats the attribute
        self.assertAlmostEqual(px(
            '<text style="font-size:7px;fill:red" font-size="6">a</text>',
            "text{font-size:12px}"), 7)
        self.assertAlmostEqual(px('<text font-size="6">a</text>',
                                  "text{font-size:12px}"), 12)
        self.assertAlmostEqual(px('<text font-size="6">a</text>'), 6)

    def test_ancestors_are_walked_nearest_first(self):
        r = reading('<g font-size="20"><g style="font-size:15px">'
                    '<text>a</text></g></g>')
        self.assertAlmostEqual(r.smallest_px, 15)
        r = reading('<g font-size="20"><g font-size="1.5em">'
                    '<text>a</text></g></g>')
        self.assertIsNone(r.smallest_px)
        self.assertEqual(r.unread, 1)

    def test_tspan_text_is_read_and_a_blank_text_is_not(self):
        r = reading('<text font-size="9"><tspan font-size="4">a</tspan>'
                    '</text><text font-size="1em">   </text>')
        self.assertAlmostEqual(r.smallest_px, 4)
        self.assertEqual(r.unread, 0)


class TestScaffolds(unittest.TestCase):
    """The animated-diagram scaffold, read in place, must pass its own
    step-7 check. A scaffold that drifts fails here."""
    SCAFFOLDS = {
        "skills/animated-diagram/assets/boilerplate.svg": (880, 392),
    }

    def test_each_scaffold_passes_and_reads_a_smallest_text(self):
        for rel, (w, h) in self.SCAFFOLDS.items():
            r = svg_check.check((ROOT / rel).read_bytes())
            self.assertIsNone(r.refusal, rel)
            self.assertEqual(r.problems, [], rel)
            self.assertIsNotNone(r.smallest_px, f"{rel}: {r.note}")
            self.assertEqual(run_main(str(ROOT / rel))[0], 0, rel)

    def test_root_size_equals_the_viewbox(self):
        import xml.etree.ElementTree as ET
        for rel, (w, h) in self.SCAFFOLDS.items():
            root = ET.parse(ROOT / rel).getroot()
            self.assertEqual(root.get("viewBox"), f"0 0 {w} {h}", rel)
            self.assertEqual((root.get("width"), root.get("height")),
                             (str(w), str(h)), rel)


class TestHtmlAndAnimated(unittest.TestCase):
    def test_html_inline_svg_clean_and_defect(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean_html = Path(tmp) / "clean.html"
            clean_html.write_text(
                '<html><body><svg width="200" height="100" viewBox="0 0 200 100">'
                '<text font-size="12">Hi</text></svg></body></html>',
                encoding="utf-8")
            code, lines = run_main(str(clean_html))
            self.assertEqual(code, 0, lines)
            no_svg = Path(tmp) / "empty.html"
            no_svg.write_text("<html><body>hi</body></html>", encoding="utf-8")
            code, lines = run_main(str(no_svg))
            self.assertEqual(code, 1)
            self.assertIn("no inline <svg>", lines[0])

    SIZE = 'width="80" height="40" viewBox="0 0 80 40"'

    def page(self, body, *argv, head=""):
        """(exit code, lines without the label and path) for an HTML page."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.html"
            path.write_text(f"<!DOCTYPE html><html><head>{head}</head><body>{body}</body></html>", encoding="utf-8")
            code, lines = run_main(str(path), *argv)
            return code, [line.replace(f"svg-check: {path}", "").lstrip(": ") for line in lines]

    def test_the_html_scaffold_passes_and_its_text_is_read(self):
        code, lines = run_main(str(ROOT / "skills/animated-diagram/assets/boilerplate.html"), "--animated")
        self.assertEqual((code, len(lines)), (0, 1), lines)
        # The skipped rule is the page's own `#toggle`, its pause button.
        self.assertTrue(lines[0].endswith(
            "pass — smallest text 8.5px at 830px embed width (1 style rules skipped)"), lines)

    def test_the_page_stylesheet_reaches_the_svg(self):
        path = '<path id="p" class="flow" d="M0 0 H10"/><circle r="2"><animateMotion><mpath href="#p"/></animateMotion></circle>'
        svg = f'<svg viewBox="0 0 80 40"><text class="t">a</text>{path}</svg>'
        css = ".t{font-size:9px} .flow{fill:none} .flow:hover{fill:red} .x .flow{fill:red}"
        motion = "@media (prefers-reduced-motion: reduce){*{animation:none}}"
        self.assertEqual(self.page(svg, "--animated", head=f"<style>{css}{motion}</style>"),
                         (0, ["pass — smallest text 9px at 830px embed width"]))
        self.assertEqual(self.page(svg, "--animated", head=f"<!-- {motion} --><style>{css}</style>")[1][0],
                         "animated diagram lacks prefers-reduced-motion media query")
        for only_named in ("<style>/* prefers-reduced-motion */</style>", "<script>// prefers-reduced-motion</script>",
                           '<style media="print">@media (prefers-reduced-motion: reduce){}</style>'):
            self.assertEqual(self.page(svg + only_named, "--animated", head=f"<style>{css}</style>")[1][0],
                             "animated diagram lacks prefers-reduced-motion media query")
        self.assertEqual(self.page(svg, "--animated", head=f"<style media='(width > 6px)' id=a>{css}{motion}</style>"
                                   "<style media=print>.t{font-size:3px}</style>")[0], 0)
        self.assertEqual(self.page(svg, head='<style media="print, screen">.t{font-size:9px}</style>')[1],
                         ["pass — smallest text 9px at 830px embed width"])

    def test_a_page_rule_the_svg_does_not_use_is_no_defect_of_it(self):
        css = ("<style>.spin{stroke-dasharray:3 4;animation:s 1s} @keyframes s{from{stroke-dashoffset:0}"
               "to{stroke-dashoffset:-5}}</style>")
        self.assertEqual(self.page(f"<svg {self.SIZE}><rect/></svg>", "--animated", head=css),
                         (0, ["pass — no text"]))
        self.assertEqual(self.page(f'<svg {self.SIZE}><rect class="a spin"/></svg>', "--animated", head=css)[1][:2], [
            "animated diagram lacks prefers-reduced-motion media query",
            "stroke-dashoffset delta (-5) on .spin is not a multiple of stroke-dasharray period (7)"])

    def test_a_rule_reaches_the_svg_through_a_class_around_it(self):
        gate = "@media (prefers-reduced-motion:reduce){}@keyframes m{from{stroke-dashoffset:0}to{stroke-dashoffset:-10}}"
        svg = f'<svg {self.SIZE}>%s<path class="flow async"/></svg>'
        for selector, named in ((".wrap .flow", "wrap"), (".flow>path", "flow>path"), (".flow[d]", "flow[d]"),
                                (".wrap .flow.async:hover", "wrap"), (".flow.async", "flow.async"), (".flow path", "flow"),
                                (".wrap>.flow", "wrap>.flow"), (".flow:not(.card, .x)", "flow")):
            css = f"<style>{selector}{{stroke-dasharray:6 6;animation:m 1s}}{gate}</style>"
            seam = "stroke-dashoffset delta (-10) on {} is not a multiple of stroke-dasharray period (12)"
            self.assertEqual(self.page(svg % css, "--animated")[1][0], seam.format("." + named), selector)
            self.assertEqual(self.page(svg % "", "--animated", head=css)[1][0], seam.format(selector), selector)
        for selector in (".flow .card", ".flow.card", ".card path"):
            css = f"<style>{selector}{{stroke-dasharray:6 6;animation:m 1s}}{gate}</style>"
            self.assertEqual(self.page(svg % "", "--animated", head=css), (0, ["pass — no text"]), selector)

    def test_two_page_rules_under_one_wrapper_are_two_rules(self):
        css = ("<style>.wrap .flow{stroke-dasharray:6 6;animation:m 1s} .wrap .edge{stroke-dasharray:4 4}"
               "@keyframes m{from{stroke-dashoffset:0}to{stroke-dashoffset:-%d}}"
               "@media (prefers-reduced-motion:reduce){}</style>")
        svg = f'<svg {self.SIZE}><path class="flow"/><rect class="edge"/></svg>'
        self.assertEqual(self.page(svg, "--animated", head=css % 12), (0, ["pass — no text"]))
        self.assertEqual(self.page(svg, "--animated", head=css % 16)[1][0],
                         "stroke-dashoffset delta (-16) on .wrap .flow is not a multiple of stroke-dasharray period (12)")

    def test_scaled_text_is_measured_as_it_is_drawn(self):
        text = '<text font-size="20" %s>a</text>'
        for transform, px in (
                ("scale(.5)", 10), ("scale(0.5 0.25)", 5), ("scale(1,-.5)", 10), ("matrix(.5 0 0 .5 9 9)", 10),
                ("translate(4 4) rotate(30) scale(.5)", 10), ("rotate(90) scale(.5 1)", 20), ("scale(.5 1) rotate(90)", 10),
                ("skewX(45)", 20), ("skewY(60)", 10), ("scale(2)", 40), ("scale(.5", 20), ("scale()", 20), ("", 20), ("rotate(1e999)", 20)):
            read = f"smallest text {px}px at 830px embed width"
            for body in (text % f'transform="{transform}"', f'<g transform="{transform}">{text % ""}</g>'):
                self.assertEqual(svg_check._text_line(svg_check.check(wrap(body))), read, body)
        both = '<g transform="scale(.5)"><g transform="scale(.5)">' + text % "" + "</g>" + text % "" + "</g>"
        self.assertEqual(svg_check._text_line(svg_check.check(wrap(both))), "smallest text 5px at 830px embed width")

    def drawn(self, attribute="", style="", inner="a"):
        svg = wrap(f'<text font-size="20" transform="{attribute}" style="{style}">{inner}</text>')
        return svg_check.check(svg).smallest_px

    def test_a_transform_in_error_is_no_transform(self):
        for bad in ("translate(10px,20px) scale(.5)", "rotate(45deg) scale(.5)", "scale(50%)", "scaleY(.5)", "scale(.5 .5 .5)",
                    "rotate(30 10) scale(.5)", "foo(2) scale(.5)", "SCALE(.5)", "scale(.5,)", "scale(.5),", "scale(.5) translate()",
                    "scale(.5) x", "scale(1,,.5)", "matrix(.5 0 0 .5 0)", "a" * 40000, "rotate(1e999) scale(.5)"):
            self.assertEqual(self.drawn(bad), 20, bad[:40])
        for bad in ("translate(10,20) scale(.25)", "rotate(45) scale(.25)", "scale(.25 .25)", "matrix(.2,0,0,.2,0px,0px)",
                    "scale(.25), scale(.25)", "scale (.25)", "bogus", "", "scale(1e999)"):  # then the attribute holds
            self.assertEqual(self.drawn("scale(.5)", "transform:" + bad), 10, bad)
        for huge in ("scale(1e308)", "translate(1e308) scale(.5)", "rotate(1e308) scale(.5)"):
            svg_check.check(wrap(f'<g transform="{huge}"><g transform="{huge}"><text font-size="20">a</text></g></g>'))
            svg_check.check(wrap(f'<text style="transform:{huge.replace("08)", "08turn)")}">a</text>'))

    def test_every_transform_function_and_unit(self):
        # The sizes are Chromium's, from getScreenCTM.
        for functions in ("rotate(45deg)", "rotate(50grad)", "rotate(.7853981634rad)", "ROTATE(.125turn)", "rotateZ(45deg)"):
            self.assertAlmostEqual(self.drawn("", f"transform:scale(.5,1) {functions} translate(1px, 0) scale(1,1)"),
                                   20 * 0.5 / (0.625 ** 0.5), 5, functions)
        self.assertAlmostEqual(self.drawn("scale(5e-1,1) rotate(45)"), 20 * 0.5 / (0.625 ** 0.5))
        self.assertAlmostEqual(self.drawn("scale(.5,1),rotate(20 1 1)skewX(30)"), 17.2073, 4)
        self.assertAlmostEqual(self.drawn("skewX(30) rotate(20) scale(1 .5)"), 8.4212, 4)
        self.assertAlmostEqual(self.drawn("skewX(30) rotate(-20) scale(1 .5)"), 12.2363, 4)
        for style, px in (("skew(0, 60deg)", 10), ("rotate(90deg) skewX(45deg) scale(.5)", 10), ("skewY(60deg)", 10),
                          ("scale3d(.5,.25,1) translate3d(0,0,1px)", 5), ("scale(.5) scaleZ(3)", 10)):
            self.assertAlmostEqual(self.drawn("", "transform:" + style), px, 5, style)
        for style in ("rotateX(60deg)", "var(--t)", "scale(calc(1/2))", "inherit"):  # valid, but not read
            self.assertIsNone(self.drawn("scale(.5)", "transform:" + style), style)

    def test_the_winning_inline_transform_is_read(self):
        for style, px in (("transform:scale(.5) !important", 10), ("transform:scale(.5)!important;transform:scale(.25)", 10),
                          ("transform:scale(.25);transform:scale(.5);transform:bogus", 10), ("/* ; */transform:/**/scale(.5)", 10),
                          ("-webkit-transform:scale(.5)", 10), ("--transform:scale(.5)", 20), ("TRANSFORM:Scale(.5)", 10)):
            self.assertEqual(self.drawn("", style), px, style)

    def test_what_sits_inside_a_text_takes_no_transform_of_its_own(self):
        for tag in ("tspan", "a", "textPath"):
            self.assertEqual(self.drawn("scale(.5)", "", f'<{tag} transform="scale(.1)">b</{tag}>'), 10, tag)

    def test_an_inline_style_transform_replaces_the_attribute(self):
        for style, px in (("transform: scale(.5)", 10), ("fill:red;transform:rotate(.25turn) scale(50%, 25%)", 5),
                          ("transform:scaleY(.25)", 5), ("transform:scaleX(.25)", 20), ("transform:none", 20),
                          ("transform-origin:0 0", 4)):
            svg = wrap(f'<text font-size="20" transform="scale(.2)" style="{style}">a</text>')
            self.assertEqual(svg_check._text_line(svg_check.check(svg)), f"smallest text {px}px at 830px embed width", style)

    def test_text_scaled_to_nothing_has_no_size(self):
        svg = wrap('<g transform="scale(0)"><text font-size="20">a</text></g><text font-size="9">b</text>')
        self.assertEqual(svg_check._text_line(svg_check.check(svg)),
                         "smallest text 9px at 830px embed width (1 text elements unread)")

    def test_a_page_selector_is_split_and_printed_whole(self):
        css = ("<style>/* .flow{fill:red} */.wrap\n  .flow:not(.x, :nth-child(2)){stroke-dasharray:6 6;animation:m 1s}"
               "@keyframes m{from{stroke-dashoffset:0}to{stroke-dashoffset:-10}}</style>")
        svg = f'<svg {self.SIZE} xmlns:xlink="http://www.w3.org/1999/xlink"><use xlink:href="#p"/><path id="p" class="flow"/></svg>'
        self.assertEqual(self.page(svg + css, "--animated")[1][:2], [
            "animated diagram lacks prefers-reduced-motion media query",
            "stroke-dashoffset delta (-10) on .wrap .flow:not(.x, :nth-child(2))"
            " is not a multiple of stroke-dasharray period (12)"])

    def test_a_not_selector_still_gives_a_path_its_fill(self):
        for negated in (".x", ".x, .y", ":nth-child(2)", ".x, :nth-child(2)", ":is(:nth-child(2), .a), .b"):
            svg = wrap(f'<style>.flow:not({negated}){{fill:none}} .flow:hover{{fill:red}} @media (prefers-reduced-motion:reduce){{}}'
                       '</style><path id="p" class="flow"/><circle><animateMotion><mpath href="#p"/></animateMotion></circle>')
            self.assertEqual(svg_check.check_animated(svg).problems, [], negated)

    def test_a_size_no_number_can_hold_is_a_reason_not_a_crash(self):
        for size in ('height="1" viewBox="0 0 1e-300 1e300"', 'width="1" viewBox="0 0 1e300 1e-300"',
                     'width="80" height="40" viewBox="0 0 1e-320 1e-320"'):
            self.assertEqual(self.page(f'<svg {size}><text font-size="9">a</text></svg>'),
                             (0, ["pass — smallest text not read: the viewBox and the size give no usable scale"]), size)

    def test_a_seam_is_checked_under_any_selector_that_opens_with_a_class(self):
        for selector, named in ((".flow", "flow"), (".flow.async", "flow.async"), (".flow .x", "flow"), (".flow:hover", "flow")):
            svg = wrap(f'<style>{selector}{{stroke-dasharray:2 5;animation:m 1s}} @keyframes m{{from{{stroke-dashoffset:0}}'
                       'to{stroke-dashoffset:-10}} @media (prefers-reduced-motion:reduce){}</style><g class="flow async"/>')
            self.assertEqual(svg_check.check_animated(svg).problems, [
                f"stroke-dashoffset delta (-10) on .{named} is not a multiple of stroke-dasharray period (7)"], selector)

    def test_a_page_may_size_its_svg_with_css_but_a_file_may_not(self):
        text = '<text font-size="9">a</text>'
        read = (0, ["pass — smallest text 9px at 830px embed width"])
        for size in ('viewBox="0 0 80 40"', 'width="100%" viewBox="0 0 80 40"', 'width="100%" height="auto" viewBox="0 0 80 40"',
                     self.SIZE):
            self.assertEqual(self.page(f"<svg {size}>{text}</svg>"), read, size)
        self.assertEqual(self.page(f'<svg viewBox="0 0 1660 800">{text}</svg>'),
                         (0, ["pass — smallest text 4.5px at 830px embed width"]))
        for size in ('width="40"', 'width="40" height="auto"', 'height="20"', 'width="100%" height="20"'):
            self.assertEqual(self.page(f'<svg {size} viewBox="0 0 80 40">{text}</svg>'),
                             (0, ["pass — smallest text 4.5px at 830px embed width"]), size)
        for size in ("", 'width="40"'):  # with no viewBox a unit is a px
            self.assertEqual(self.page(f"<svg {size}>{text}</svg>"), read, size)

    def test_what_html_allows_in_an_inline_svg_is_not_refused(self):
        read = (0, ["pass — smallest text 9px at 830px embed width"])
        text = '<text font-size="9">a</text>'
        for body in (f'<svg {self.SIZE}><path id="p"/><use xlink:href="#p"/>{text}</svg>',
                     f'<svg {self.SIZE}><text font-size="9">a&nbsp;b &mdash; &lt;c&gt; &amp; &LT;</text></svg>',
                     f'<svg {self.SIZE}><svg {self.SIZE}>{text}</svg><svg/><rect/></svg>',
                     f'<svg {self.SIZE} aria-label="a > b">{text}</svg>',
                     f'<svg aria-label="a > b" {self.SIZE} xmlns="{svg_check.SVG_NS}">{text}</svg>',
                     f'<style>/* the <script> below */</style><title>a <!-- b</title><svg {self.SIZE}>{text}</svg>',
                     f'<meta content="a <script> b"><svg {self.SIZE}><style/>{text}</svg><!-- <svg><use href="#q"/></svg> -->',
                     f'<!-- <svg><use href="#q"/></svg> --><script>s = \'<svg><use href="#k"/></svg>\'</script>'
                     f'<svg {self.SIZE}>{text}</svg>'):
            self.assertEqual(self.page(body), read, body)
        self.assertEqual(self.page(f'<svg {self.SIZE}><svg>{text}</svg><use href="#zz"/></svg>')[1][0],
                         'dangling href "#zz" on use')
        for script in ('<script href="https://e.com/a.js"/>', '<script href="https://e.com/a.js">var a = "<svg>"</script>'):
            self.assertEqual(self.page(f"<svg {self.SIZE}>{script}</svg>")[1][0],
                             'external href "https://e.com/a.js" on script')
        self.assertEqual(self.page(f"<svg {self.SIZE}><rect>")[0], 2)
        self.assertEqual(self.page(f"<svg {self.SIZE}><!DOCTYPE a></svg>")[0], 2)

    def test_a_stray_or_unclosed_tag_neither_hides_nor_slows_the_check(self):
        svg = f'<svg {self.SIZE}/>'
        self.assertEqual(self.page(f"</svg><p></p></svg>{svg}</svg>{svg}</svg>"),
                         (0, ["[svg #1]: pass — no text", "[svg #2]: pass — no text"]))
        for junk in ("<svg ", "<!--", "<script ", "<style>", "<svg><svg/>", "</svg>"):
            with self.subTest(junk):
                with linear_time.quick(5):
                    svg_check.extract_inline_svgs(junk.encode() * 20000)

    def test_one_svg_may_use_what_another_defines(self):
        sprite = '<svg width="0" height="0"><linearGradient id="g"/></svg>'
        user = f'<svg {self.SIZE}><rect id=\'i\' data-id="h" fill="url(#g)" stroke="url(#h)"/><text>id="h"</text><use href="#i"/></svg>'
        self.assertEqual(self.page(sprite + user), (1, [
            "[svg #1]: pass — no text", "[svg #2]: dangling url(#h) in rect stroke", "[svg #2]: smallest text not read: no text size resolved (1 text elements unread)"]))

    def test_animated_checks_reduced_motion_mpath_and_dash_seam(self):
        bad = wrap(
            '<style>.flow { stroke-dasharray: 6 6; animation: move 1s linear infinite; }'
            '@keyframes move { from { stroke-dashoffset: 0; } to { stroke-dashoffset: -10; } }'
            '</style>'
            '<rect id="r" width="10" height="10"/>'
            '<path id="p" d="M0 0 H10" fill="red"/>'
            '<circle r="2"><animateMotion><mpath href="#r"/></animateMotion></circle>'
            '<circle r="2"><animateMotion><mpath href="#p"/></animateMotion></circle>'
        )
        r = svg_check.check_animated(bad)
        joined = "\n".join(r.problems)
        self.assertIn("prefers-reduced-motion", joined)
        self.assertIn("not a multiple of stroke-dasharray period", joined)
        self.assertIn('mpath target "#r" is rect, not path', joined)
        self.assertIn('mpath target "#p" must have fill="none"', joined)

    def test_animated_boilerplate_passes_animated_check(self):
        path = ROOT / "skills/animated-diagram/assets/boilerplate.svg"
        code, lines = run_main(str(path), "--animated")
        self.assertEqual(code, 0, lines)


if __name__ == "__main__":
    unittest.main()
