"""Reproduced gate-detector gaps (fail-open shapes an audit found): H, M
and O reading HTML-comment content as visible, H's verdict label read
too narrowly, F passing an effort table dispatch rejects, E standing its
mirror half down on a marker alone, K's status read by one spelling, O
crediting one section's citation to another, and selftest rows that
stayed green with a sub-rule dead.

Same discipline as test_gates: public interfaces, exact problem strings.
"""
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import factory_config
import gates
import gates_selftest as fixtures

sys.path.insert(0, str(Path(__file__).resolve().parent))
from factory_fixture import CONFIG  # noqa: E402
from fixture_tree import FixtureTree  # noqa: E402
import linear_time  # noqa: E402
from declarer_cache import cache_label_declarers  # noqa: E402


def setUpModule():
    cache_label_declarers()

FM = "---\nstage: verify\ndate: 2026-11-01\n---\n"
NEVER = re.compile(r"(?!x)x")


def claim(lineno, title, verdict="PASS"):
    return (lineno, f'criterion "{title}" asserts {verdict} with neither'
                    " literal evidence nor a NOT-RUN disclaimer (evidence"
                    " must be a fenced code block in this section)")


BACKSTOP = (1, "verification artifact shows neither literal evidence nor"
               " a NOT-RUN disclaimer (evidence must be a fenced code"
               " block)")


class TestEvidenceIgnoresHtmlComments(unittest.TestCase):
    def test_a_fence_inside_a_comment_is_not_evidence(self):
        text = (FM + "# V\n\n## AC1\n\n<!--\n```\nfake output\n```\n-->\n"
                "- Result: PASS\n")
        self.assertEqual(gates.evidence_problems(text), [claim(14, "AC1")])

    def test_a_not_run_inside_a_comment_discloses_nothing(self):
        text = FM + "# V\n\n## AC1\n\nAll fine. <!-- not run -->\n"
        self.assertEqual(gates.evidence_problems(text), [BACKSTOP])

    def test_a_summary_naming_the_unknown_in_a_comment_names_nothing(self):
        text = (FM + "# V\n\n## Summary\n\nAll pass. <!-- 1 not run -->\n\n"
                "## AC1\n\n- Result: NOT RUN\n")
        self.assertEqual(gates.evidence_problems(text), [
            (7, 'summary "Summary" neither counts nor names the 1 criterion'
                ' section(s) disclosed as not run (first: "AC1", line 13);'
                " unknown never rolls up to pass")])

    def test_a_verdict_inside_a_comment_asserts_nothing(self):
        text = (FM + "# V\n\n## AC1\n\n<!--\n- Result: PASS\n-->\n"
                "```\nok\n```\n")
        self.assertEqual(gates.evidence_problems(text), [])

    def test_a_comment_opener_inside_a_fence_is_quoted_not_hidden(self):
        """A `<!--` in fenced evidence is output: it must not hide the
        headings and verdicts between it and a later `-->`."""
        text = (FM + "# V\n\n## AC1\n\n```\n<!--\n```\n- Result: PASS\n\n"
                "## AC2\n\n- Result: PASS\n\n## AC3\n\n```\nend -->\n```\n"
                "- Result: PASS\n")
        self.assertEqual(gates.evidence_problems(text), [claim(16, "AC2")])

    def test_an_unclosed_line_start_comment_hides_the_rest(self):
        text = (FM + "# V\n\n## AC1\n\n```\nok\n```\n- Result: PASS\n\n"
                "<!--\n## AC2\n\n- Result: PASS\n")
        self.assertEqual(gates.evidence_problems(text), [])

    def test_a_mid_line_unclosed_opener_is_literal(self):
        text = FM + "# V\n\n## AC1\n\nSee `<!--` here.\n- Result: PASS\n"
        self.assertEqual(gates.evidence_problems(text), [claim(10, "AC1")])

    def test_a_mid_line_opener_closed_later_in_its_paragraph_hides(self):
        # GitHub hides an inline comment that spans lines of one
        # paragraph, as B's shared engine now does; H read the verdict in it.
        text = (FM + "# V\n\n## AC1\n\nEvidence pending <!--\n"
                "Result: PASS\n-->\n")
        self.assertEqual(gates.evidence_problems(text), [BACKSTOP])

    def test_a_blank_line_ends_a_mid_line_opener_paragraph(self):
        # The paragraph ends at the blank line, so the `<!--` stays text.
        text = (FM + "# V\n\n## AC1\n\nSee <!-- here.\n\n"
                "- Result: PASS\n\n-->\n")
        self.assertEqual(gates.evidence_problems(text), [claim(11, "AC1")])

    def test_a_heading_or_list_item_ends_a_mid_line_openers_paragraph(self):
        # Regression from #2369: only a blank line or a fence ended the
        # look-ahead, so a later heading and its verdict were blanked
        # through a prose `-->`, and H failed open.
        text = (FM + "# V\n\n## AC1\n\nRan it <!-- link pending\n"
                "## AC2\n- Result: FAIL (input --> output)\n")
        self.assertEqual(gates.evidence_problems(text),
                         [claim(11, "AC2", "FAIL (input --> output)")])
        text = (FM + "# V\n\n## AC1\n\n- step one <!-- todo\n"
                "- Result: PASS, a --> b\n")
        self.assertEqual(gates.evidence_problems(text),
                         [claim(10, "AC1", "PASS, a --> b")])

    def test_only_lines_that_interrupt_a_paragraph_end_the_look_ahead(self):
        # Regression from #2382, each case checked against GitHub's own
        # renderer: a quoted continuation, an ordered item not starting at
        # 1 and an empty item do NOT interrupt a paragraph, so the comment
        # stays hidden and its "not run" or verdict is not read.
        for body in ("Looks good.\n\n> Reviewer note <!-- draft:\n"
                     "> the suite was not run yet -->\n",
                     "Looks good, see <!-- draft:\n"
                     "2. the suite was not run yet -->\n",
                     "Ran it <!-- x\n1.\nResult: PASS\n-->\n",
                     "Ran it <!-- x\n*\nResult: PASS\n-->\n"):
            with self.subTest(body=body):
                self.assertEqual(gates.evidence_problems(
                    FM + "# V\n\n## AC1\n\n" + body), [BACKSTOP])

    def test_a_setext_underline_or_quoted_block_shows_the_verdict(self):
        # Regressions from #2384's review, each checked against GitHub's
        # renderer: a lone `-` or `===` underlines a setext heading, and a
        # quoted list item behind `>` plus its optional space starts a
        # block, so the `<!--` stays literal and the verdict is visible.
        for body in ("Ran it <!-- x\n-\nResult: PASS -->\n",
                     "Ran it <!-- x\n===\nResult: PASS -->\n",
                     "> Ran it <!-- x\n>    - Result: PASS -->\n",
                     "> Ran it <!-- x\n>\t- Result: PASS -->\n"):
            with self.subTest(body=body):
                problems = gates.evidence_problems(
                    FM + "# V\n\n## AC1\n\n" + body)
                self.assertNotEqual(problems, [BACKSTOP], problems)
                self.assertIn("asserts PASS", problems[0][1])

    def test_a_depth_two_quote_continues_its_own_paragraph(self):
        # GitHub hides the comment through `> >` continuation lines.
        text = (FM + "# V\n\n## AC1\n\n> > Ran it <!-- x\n"
                "> > not run yet -->\n")
        self.assertEqual(gates.evidence_problems(text), [BACKSTOP])

    def test_an_html_block_start_ends_a_mid_line_openers_paragraph(self):
        # CommonMark HTML blocks of type 2 (a line-start `<!--`) and type 6
        # (a block-level tag) interrupt a paragraph, so the mid-line opener
        # stays literal; an inline tag (type 7) does not. Each checked
        # against GitHub's renderer.
        def repro(middle):
            return [s["lines"] for s in gates.capture_sections(
                FM + "# Defect\n\n## Repro\n\nsteps <!-- SECRET\n"
                + middle + "\nmore -->\n") if s["title"] == "Repro"][0]
        self.assertEqual(repro("<!-- y"), ["", "steps <!-- SECRET", "", ""])
        for tag in ("<div>", "</section>", "<table class=x>"):
            with self.subTest(tag=tag):
                self.assertEqual(repro(tag), ["", "steps <!-- SECRET", tag,
                                              "more -->"])
        for inline in ("<span>", "<divx>"):
            with self.subTest(inline=inline):
                self.assertEqual(repro(inline), ["", "steps ", "", ""])

    def test_inside_an_html_block_the_comment_runs_through_tags(self):
        # Regression from #2386: a block-level tag ends a PARAGRAPH, but a
        # mid-line `<!--` already inside an HTML block is raw HTML and
        # hides through any tag to its `-->`, as GitHub renders it.
        def repro(body):
            return [s["lines"] for s in gates.capture_sections(
                FM + "# Defect\n\n## Repro\n\n" + body)
                if s["title"] == "Repro"][0]
        self.assertEqual(repro("<details>\n<summary>x</summary>\n"
                               "text <!-- SECRET\n</details> -->\n"),
                         ["", "<details>", "<summary>x</summary>", "text ",
                          ""])
        self.assertEqual(repro("<span>\na <!-- SECRET\n<div> -->\n"),
                         ["", "<span>", "a ", ""])

    def test_a_comment_after_an_html_block_ends_stays_visible(self):
        # Regressions a review found in #2388, each checked against
        # GitHub's renderer: the block had already ended, so the next
        # paragraph's `<!--` is literal and the heading or item after it
        # is what a reader sees.
        cases = {
            "raw-text block ends at its closing tag":
                "<pre>\nx\n</pre>\ntext <!--\n# SECRET\n-->",
            "script": "<script>\n</script>\ntext <!--\n# SECRET\n-->",
            "one-line style": "<style>x</style>\ntext <!--\n# SECRET\n-->",
            "textarea": "<textarea>\n</textarea>\ntext <!--\n- SECRET\n-->",
            "one-line pre": "<pre>x</pre>\ntext <!--\n> SECRET\n-->",
            "quoted pre": "> <pre>\n> </pre>\n> text <!--\n> # SECRET\n> -->",
            "invalid tag: bare string attribute":
                'para\n\n<x "y">\ntext <!--\n# SECRET\n-->',
            "invalid tag: unclosed quote":
                "para\n\n<a b='c>\ntext <!--\n# SECRET\n-->",
            "invalid tag: no attribute name":
                "para\n\n<a =b>\ntext <!--\n# SECRET\n-->",
            "invalid tag: quote in unquoted value":
                'para\n\n<a b=c"d>\ntext <!--\n# SECRET\n-->',
            "quote ends the block": "> <div>\ntext <!--\n# SECRET\n-->",
            "list item ends the block":
                "1. a\n\n   <div>\ntext <!--\n# SECRET\n-->",
            "quoted blank line ends the block":
                "> <div>\n>\n> text <!--\n> # SECRET\n> -->",
        }
        for name, body in cases.items():
            with self.subTest(name):
                out = gates._blank_html_comments(body.split("\n"))
                self.assertTrue(any("SECRET" in line for line in out), out)

    def test_a_raw_text_block_spans_blank_lines(self):
        # A `<pre>` block (CommonMark type 1) ends at `</pre>`, not at a
        # blank line, so a comment inside it hides through a heading.
        out = gates._blank_html_comments(
            "<pre>\n\ntext <!--\n# SECRET\n-->\n</pre>".split("\n"))
        self.assertFalse(any("SECRET" in line for line in out), out)

    def test_a_comment_left_open_in_an_html_block_hides_the_rest(self):
        # GitHub passes the block's `<!--` through raw; once the block
        # ends, a `-->` in markdown is escaped text, so the comment runs
        # on to a raw `-->` in a later HTML block, or to the end.
        def visible(body):
            return "\n".join(gates._blank_html_comments(body.split("\n")))
        for body in ("<div> <!--\n\n# SECRET\n\nmore",
                     "<div> <!--\n\n# SECRET\n\n-->\n\n# SECRET",
                     "<pre>\ntext <!--\n</pre>\n\n# SECRET",
                     "para\n\n<span>\nt <!--\n\n## SECRET",
                     "<div> <!--\n\n```\n<div> -->\n```\n\n# SECRET"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", visible(body))
        for body in ("<div> <!--\n\nSECRET\n\n<div> -->\n\n# VISIBLE",
                     "<div> <!--\n\nSECRET\n\n<!-- x -->\n\n# VISIBLE"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", visible(body))
                self.assertIn("# VISIBLE", visible(body))

    def test_a_whole_tag_line_opens_a_block_after_a_closed_block(self):
        # A type 7 line cannot interrupt a paragraph, but a heading, a
        # thematic break or a closed fence leaves no paragraph open.
        for before in ("# H", "---", "```\nx\n```"):
            with self.subTest(before=before):
                out = gates._blank_html_comments(
                    (before + "\n<span>\ntext <!--\n# SECRET\n-->")
                    .split("\n"))
                self.assertFalse(any("SECRET" in line for line in out), out)

    def test_a_non_comment_opener_in_an_html_block_hides_nothing(self):
        # A second review of #2388, each checked against GitHub's
        # renderer: in raw HTML these `<!--` open no lasting comment.
        openers = (
            '<img alt="<!--">', '<div title="<!--">', "<div title='<!--'>",
            '<p><a href="<!--">x</a></p>', '<div>\n<img alt=\n"<!--">',
            "<div> <!-->", "<div> <!--->", "<div> <!--x--!>",
            "<div> <!--\nx --!>", "<div> <![CDATA[ <!-- ]]>",
            "<div> <!x <!-- >", "<div> <?x <!-- ?>",
        )
        for opener in openers:
            with self.subTest(opener=opener):
                out = gates._blank_html_comments(
                    (opener + "\n\n# SECRET").split("\n"))
                self.assertIn("# SECRET", out)

    def test_a_real_opener_in_an_html_block_still_hides(self):
        # GitHub hides these: the quote is not an attribute value, or the
        # tag is one its tag filter turns into text.
        openers = (
            "<div a=b\"> <!--", '<div a=x?q="> <!--', '<div "> <!--',
            "<div> it's <!--", '<div> a < b "<!--', "<div> </ <!-- >",
            "<div> <![CDATA[ > <!--", '<textarea x="<!--">',
            '<div><script>"<!--"</script>', '<div title="x"> <!--',
        )
        for opener in openers:
            with self.subTest(opener=opener):
                out = gates._blank_html_comments(
                    (opener + "\n\n# SECRET").split("\n"))
                self.assertNotIn("# SECRET", out)

    def test_a_raw_comment_closes_where_github_closes_it(self):
        # A fence line inside a later HTML block is raw HTML, not a fence;
        # `--!>` closes; so does a markdown line's own inline comment.
        closers = (
            "<div>\n```\n-->", "<div>\n~~~\n-->", "<div> --!>",
            "text <!-- x -->", "- <!-- x -->", "# h <!-- x -->",
            "text <!--\nx -->",
        )
        for closer in closers:
            with self.subTest(closer=closer):
                out = gates._blank_html_comments(
                    ("<div> <!--\n\n" + closer + "\n\nSECRET").split("\n"))
                self.assertIn("SECRET", out)
        for still_open in ("text -->", "text `<!-- x -->`",
                           "text <!--\n\nx -->"):
            with self.subTest(still_open=still_open):
                out = gates._blank_html_comments(
                    ("<div> <!--\n\n" + still_open + "\n\nSECRET")
                    .split("\n"))
                self.assertNotIn("SECRET", out)

    def test_a_raw_comment_closes_inside_a_terminator_block(self):
        # `<!--`, `<![CDATA[`, `<!x` and `<?` blocks run past blank lines
        # and fence markers to their terminator, all raw HTML.
        for block in ("<!--\n# H\n\n`-->`", "<![CDATA[\n\n```\n--!>",
                      "<!x\n```\n--!>", "<?x\n\n```\n-->"):
            with self.subTest(block=block):
                out = gates._blank_html_comments(
                    ("<div> <!--\n\n" + block + "\n\nSECRET").split("\n"))
                self.assertIn("SECRET", out)

    def test_an_empty_comment_opening_a_line_hides_nothing(self):
        for empty in ("<!-->", "<!--->"):
            with self.subTest(empty=empty):
                out = gates._blank_html_comments(
                    ["<div>", "a <!--", empty, "", empty, "", "SECRET"])
                self.assertIn("SECRET", out)

    # The #2406 cases: each expectation is GitHub's render of the snippet
    # as a repository file (the contents API's HTML media type).
    def visible(self, body):
        return "\n".join(gates._blank_html_comments(body.split("\n")))

    def test_an_unclosed_declaration_block_hides_to_the_next_gt(self):
        for body in ("<details>\na <!--\n<!-->\n\n<![CDATA[\n\nSECRET",
                     "<![CDATA[\n\nSECRET", "<?x\n\nSECRET",
                     "<!X\n\nSECRET", "text\n<?x\n\nSECRET",
                     "<?x\n\n```\nSECRET"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", self.visible(body))
        for body in ("<?x\n\n> q\n\nSECRET", "<!x\n\nSECRET",
                     "> <?x\n\nSECRET", "- a\n\n  <?x\n\nSECRET",
                     "<div>\n<?x\n\nSECRET", "```\n<?x\n```\n\nSECRET",
                     "<![CDATA[ x > y\n\nSECRET"):
            with self.subTest(body=body):
                self.assertIn("SECRET", self.visible(body))

    def test_an_html_block_has_no_code_spans(self):
        for body in ("<div>\n`<!--`\n\nSECRET", "<div> `<!--`\n\nSECRET"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", self.visible(body))

    def test_raw_comment_closers_in_an_html_block_end_the_comment(self):
        for body in ("<div> <!--> SECRET <!-- x -->",
                     "<div> <!---> SECRET <!-- x -->",
                     "<div> <!--x--!> VISIBLE SECRET -->",
                     "<div>\n<!--x--!> SECRET"):
            with self.subTest(body=body):
                self.assertIn("SECRET", self.visible(body))

    def test_a_line_start_opener_inside_a_tag_is_no_comment(self):
        for body in ('<div title="\n<!--">\n\nSECRET',
                     "<div title='\n<!-- x'>\nSECRET\n</div>",
                     '<div\ntitle="\n<!--">\n\nSECRET', "<div\n<!--\n\nSECRET"):
            with self.subTest(body=body):
                self.assertIn("SECRET", self.visible(body))
        self.assertNotIn("SECRET", self.visible(
            '<div title="\n<!-- a">\n<!--\n\nSECRET'))

    def test_a_terminator_block_in_a_list_item_is_raw(self):
        for body in ("<div> <!--\n\n- <?x\n\n  -->\n\nSECRET",
                     "<div> <!--\n\n1. <?x\n\n   -->\n\nSECRET"):
            with self.subTest(body=body):
                self.assertIn("SECRET", self.visible(body))
        # The block ends with its item, so this `-->` is escaped text.
        self.assertNotIn("SECRET", self.visible(
            "<div> <!--\n\n- <?x\n\n-->\n\nSECRET"))

    def test_text_after_a_declaration_blocks_gt_is_read_for_comments(self):
        for body in ("<?x\n?><!-- SECRET -->", "<?x\n?> <!--\nSECRET\n-->",
                     "<?x\n> <!--\nSECRET", "<!X\n><!-- SECRET -->"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", self.visible(body))
        for body in ("<?x\n?><!-- a --> SECRET", "<?x\n?> <!--\n\n<p> -->\nSECRET",
                     "<?x\n> <!--\n-->\n?>\nSECRET"):
            with self.subTest(body=body):
                self.assertIn("SECRET", self.visible(body))

    def test_an_unclosed_quoted_attribute_leaves_a_line_start_opener(self):
        for body in ('<div title="\n<!--x--!>\nSECRET',
                     '<div title="\n<!--\na > b\nSECRET\n> q',
                     "<div title='\n<!--\n\nSECRET"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", self.visible(body))

    def test_an_unclosed_quoted_comment_block_hides_what_follows(self):
        for body in ("<div>\n<!--x--!>\n\n> <!-- z\nSECRET",
                     "> <!-- z\nSECRET", "> <!-- z\n\n-->\nSECRET",
                     "> > <!-- z\n> -->\nSECRET"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", self.visible(body))
        for body in ("> <!-- z\n> -->\nSECRET", "> <!--x--!>\n\nSECRET",
                     "> ```\n> <!-- z\n> ```\n\nSECRET",
                     ">     <!-- z\n\nSECRET",
                     "> <!-- z\n\n<div>\n-->\nSECRET"):
            with self.subTest(body=body):
                self.assertIn("SECRET", self.visible(body))

    # The #2416 cases, checked the same way.
    def test_a_fence_on_a_list_item_line_is_not_tracked(self):
        # Accepted differences, the same as before #2416: GitHub shows the
        # first two and hides the third.
        for body in ("- ```\n  > <!-- z\n  ```\n\nSECRET",
                     "> - ```\n>   > <!-- z\n\nSECRET"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", self.visible(body))
        self.assertIn("SECRET", self.visible(
            "- ```\n  a\n  ```\n\n<!--\nSECRET"))

    def test_a_commented_verdict_after_a_list_fence_stays_hidden_or_as_is(self):
        # An ordered item from 2 with a fence on its marker line: the
        # item's indented closer reads as an opener, so what follows is
        # shown. GitHub hides it; recorded, and unchanged since before.
        for body in (
                "1. Build\n2. ```sh\n   make\n   ```\n\n<!--\nSECRET\n-->",
                "1. a\n2. ```\n   x\n   ```\n<!--\nSECRET\n-->",
                "10. a\n11. ```\n    x\n    ```\n<!--\nSECRET\n-->",
                "- a\n\n  b\n2. ```\n   x\n   ```\n<!--\nSECRET\n-->",
                "<!-- c -->\n2. ```\n   x\n   ```\n<!--\nSECRET\n-->"):
            with self.subTest(body=body):
                self.assertIn("SECRET", self.visible(body))
        # Hidden, as on GitHub.
        self.assertNotIn("SECRET", self.visible(
            "text\n2. ```\n   <!--\nSECRET"))
        # The reverse: GitHub shows these.
        for body in ("1. a\n2. ```\n   <!--\n   ```\n\nSECRET",
                     ">\n2. ```\n   <!--\nSECRET",
                     "text\n1. ```\n   <!--\nSECRET",
                     "text\n\n2. ```\n   <!--\nSECRET"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", self.visible(body))

    def test_a_terminator_block_stays_raw_after_its_comment_closes(self):
        self.assertNotIn("SECRET", self.visible(
            "> <!-- z\n<!--x--!>\n```\n?><!-- a\nSECRET"))
        # `-->` ends the block, so the fence after it is a fence.
        self.assertIn("SECRET", self.visible(
            "> <!-- z\n<!--x-->\n```\n<!-- a\nSECRET"))

    def test_a_declaration_block_stays_raw_after_its_first_gt(self):
        for body in ('?><!-- a\n<?x\n<!--x--!>\n<div title="\nSECRET\n',
                     '<?x\n<!--x--!>\n<div title="\n?><!-- a\nSECRET\na > b',
                     "<![CDATA[\n<div\n<!--x--!>\n?><!-- a\nSECRET"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", self.visible(body))
        self.assertIn("SECRET", self.visible("<?x\n>\n?>\n```\n<!--\nSECRET"))

    def test_a_line_inside_a_tag_is_not_visible(self):
        # A fence marker inside an HTML block opens no fence.
        self.assertNotIn("SECRET", self.visible(
            "<div\n<!--\n```\n<!--\nSECRET\n<!-- a -->"))
        self.assertIn("SECRET", self.visible("<div\n\nSECRET"))

    def test_a_declaration_opened_in_a_declaration_block_hides(self):
        for body in ("<?x\n>\n<?x\nSECRET", "<![CDATA[\n>\n<!X\nSECRET",
                     "<?x\n</p>\n<?x\nSECRET",
                     "> <!-- z\n<!--x--!>\n<!X\nSECRET"):
            with self.subTest(body=body):
                self.assertNotIn("SECRET", self.visible(body))

    def test_a_comment_inside_a_tag_still_closes_the_tag(self):
        for body in ("<div\n<!--x--!>\nSECRET",
                     "<details\n<!-- c -->\nSECRET\n</details>",
                     "<div>\n<a <!-- c -->\nSECRET", "<div>\n<p <!--->\nSECRET",
                     "<pre>\n<a <!-- c -->\n\nSECRET\n</pre>",
                     "<?x\n><a <!-- c -->\nSECRET"):
            with self.subTest(body=body):
                self.assertIn("SECRET", self.visible(body))

    def test_a_quoted_comment_behind_a_list_marker_hides(self):
        self.assertNotIn("SECRET", self.visible("- > <!-- z\n\nSECRET"))
        self.assertIn("SECRET", self.visible("- > <!-- z\n  > -->\nSECRET"))

    def test_githubs_tag_list_decides_what_interrupts(self):
        # GitHub's parser predates CommonMark 0.31: `search` is inline
        # there and `source` is block-level; raw-text tags such as `pre`
        # (type 1) interrupt a paragraph too.
        def repro(tag):
            return [s["lines"] for s in gates.capture_sections(
                FM + "# Defect\n\n## Repro\n\na <!-- SECRET\n" + tag
                + " -->\n") if s["title"] == "Repro"][0]
        self.assertEqual(repro("<search>"), ["", "a ", ""])
        for tag in ("<source>", "<pre>"):
            with self.subTest(tag=tag):
                self.assertEqual(repro(tag), ["", "a <!-- SECRET",
                                              tag + " -->"])

    def test_an_opener_in_a_code_span_stays_literal_before_a_close(self):
        text = (FM + "# V\n\n## AC1\n\nSee `<!--` here.\n"
                "- Result: PASS\nthen `-->`.\n")
        self.assertEqual(gates.evidence_problems(text), [claim(10, "AC1")])

    def test_text_after_a_comment_close_is_still_read(self):
        text = (FM + "# V\n\n## AC1\n\n<!--\nhidden\n--> - Result: PASS\n")
        self.assertEqual(gates.evidence_problems(text), [claim(11, "AC1")])


class TestVerdictLabelReadWidely(unittest.TestCase):
    APPENDIX = "\n## Appendix\n\n```\nok\n```\n"

    def test_each_reworded_label_asserts(self):
        for line in ("✅ Result: PASS", "Result for AC1: PASS",
                     "Verdict (AC1): PASS", "Test 2 result: PASS",
                     "Criterion 3 result: PASS", "Result (smoke): PASS",
                     "- ✔️ **Verdict of the smoke run:** PASS"):
            with self.subTest(line=line):
                text = FM + "# V\n\n## AC1\n\n" + line + "\n" + self.APPENDIX
                self.assertEqual(gates.evidence_problems(text),
                                 [claim(9, "AC1")])

    def test_the_verdict_value_is_read_after_the_clause(self):
        self.assertEqual(
            gates.RESULT_LINE.match("Verdict (AC1): NOT RUN").group(1),
            "NOT RUN")
        self.assertEqual(
            gates.RESULT_LINE.match("Result for AC1: PASS").group(1), "PASS")

    def test_inputs_and_asides_still_assert_nothing(self):
        for line in ("Check: ran it", "Note: see above",
                     "Evidence for AC1: below", "Command (smoke): make"):
            with self.subTest(line=line):
                self.assertIsNone(gates.RESULT_LINE.match(line))

    def test_the_wider_label_stays_linear(self):
        for unit, tail in (("✅", "x"), ("- ", "x"), ("✅ -", ""),
                           ("✅", "Result for " + "a" * 60)):
            with self.subTest(unit=unit):
                self.assertLess(linear_time.growth(
                    gates.RESULT_LINE.match,
                    lambda n, u=unit, t=tail: u * n + t, 20000),
                    linear_time.GROWTH_LIMIT)


def brief(**sections):
    """A fresh defect.md with every required section filled for real,
    each overridable by keyword (the title with spaces and slashes
    dropped)."""
    body = ""
    for name in gates.CAPTURE_REQUIRED_SECTIONS:
        key = re.sub(r"\W+", "_", name).strip("_").lower()
        body += sections.get(key, f"## {name}\n\nreal content\n") + "\n"
    return ("---\nstage: capture\nrun: maintenance:demo\ndate: 2026-11-01\n"
            "re-entry: implement\n---\n\n# Defect: demo\n\n" + body)


class TestCaptureIgnoresHtmlComments(unittest.TestCase):
    def test_a_filled_brief_is_clean(self):
        self.assertEqual(gates.capture_completeness_problems(brief()), [])

    def test_a_section_holding_only_comments_is_placeholder_only(self):
        for content in ("<!-- TODO fill this in -->",
                        "<!-- who? -->\n<!-- since when -->",
                        "<!--\nreal content\n-->"):
            with self.subTest(content=content):
                text = brief(blast_radius=f"## Blast radius\n\n{content}\n")
                self.assertEqual(gates.capture_completeness_problems(text), [
                    "required section 'Blast radius' is present but"
                    " placeholder-only (template text was never filled in)"])

    def test_a_section_wrapped_in_a_comment_is_missing(self):
        text = brief(blast_radius="<!--\n## Blast radius\n\nreal content\n"
                                  "-->\n")
        self.assertEqual(gates.capture_completeness_problems(text), [
            "missing required section 'Blast radius'"])


class TestPrdSectionsIgnoreHtmlComments(unittest.TestCase):
    ROOT = Path("/repo")

    def check(self, prd, rows):
        from test_gates import parsed_run, run_entry
        parsed = parsed_run(runs=[run_entry(
            self.ROOT / "docs/features/demo", prd_id="PRD-0001",
            prd_date="2026-11-01", prd=prd, breakdown=rows)])
        return gates.check_prd_coverage(self.ROOT, parsed)

    PRD = ["---", "stage: prd", "id: PRD-0001", "date: 2026-11-01", "---",
           "# P", ""]

    def test_a_commented_out_heading_is_not_a_section(self):
        prd = self.PRD + ["<!--", "## Hidden", "-->", "", "## Solution",
                          "x"]
        self.assertEqual(
            self.check(prd, ["- [ ] WO-0001 a (PRD-0001 §Solution)"]), [])

    def test_a_waiver_still_waives_and_line_numbers_survive(self):
        prd = self.PRD + ["<!-- a note", "spanning lines -->",
                          "## Actors", "",
                          "<!-- coverage-waiver: context, not work -->",
                          "## Scope", "y"]
        self.assertEqual(self.check(prd, ["- [ ] WO-0001 a (PRD-0001)"]), [
            "O: docs/features/demo/prd.md:13 PRD-0001 §Scope is cited by no"
            " breakdown row and carries no coverage waiver"])


class TestPrdCitationResolvesToOneSection(unittest.TestCase):
    ROOT = Path("/repo")
    PRD = ["---", "stage: prd", "id: PRD-0001", "date: 2026-11-01", "---",
           "# P", "", "## Solution", "x", "", "## Solution details", "y",
           "", "## Scope", "z"]

    def check(self, rows):
        from test_gates import parsed_run, run_entry
        parsed = parsed_run(runs=[run_entry(
            self.ROOT / "docs/features/demo", prd_id="PRD-0001",
            prd_date="2026-11-01", prd=self.PRD, breakdown=rows)])
        return gates.check_prd_coverage(self.ROOT, parsed)

    def uncited(self, lineno, title):
        return (f"O: docs/features/demo/prd.md:{lineno} PRD-0001 §{title}"
                " is cited by no breakdown row and carries no coverage"
                " waiver")

    def test_a_longer_title_does_not_credit_its_prefix(self):
        self.assertEqual(
            self.check(["- [ ] WO-0001 a (PRD-0001 §Solution details,"
                        " §Scope)"]),
            [self.uncited(8, "Solution")])

    def test_another_prds_section_credits_nothing_here(self):
        self.assertEqual(
            self.check(["- [ ] WO-0001 a (PRD-0001 §Solution; PRD-0002"
                        " §Solution details, §Scope)"]),
            [self.uncited(11, "Solution details"), self.uncited(14, "Scope")])

    def test_each_section_cited_on_its_own_is_covered(self):
        self.assertEqual(
            self.check(["- [ ] WO-0001 a (PRD-0001 §Solution,"
                        " §Solution details, §Scope)"]), [])

    def test_a_citation_before_any_id_belongs_to_the_rows_first_id(self):
        self.assertEqual(
            self.check(["- [ ] WO-0001 §Solution, §Solution details,"
                        " §Scope (PRD-0001)"]), [])


class TestEffortKeySet(unittest.TestCase):
    REL = "factory/templates/factory.json"

    def check(self, config):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write(self.REL, json.dumps(config))
            return gates.check_config_shape(tree.root)

    def test_an_effort_table_missing_a_band_is_flagged(self):
        config = dict(CONFIG, effort={"mechanical": "low"})
        self.assertEqual(self.check(config), [
            f"F: {self.REL} effort must map exactly mechanical,"
            " implementation, architecture_review"])
        self.assertEqual(
            factory_config.resolve_effort("implementation", config)[1],
            ["config: factory.json names no effort for the implementation"
             " band"])

    def test_an_absent_effort_table_is_not_a_shape_problem(self):
        config = {k: v for k, v in CONFIG.items() if k != "effort"}
        self.assertEqual(self.check(config), [])

    def test_a_whitespace_model_is_no_model_at_gate_or_dispatch(self):
        config = dict(CONFIG, routing=dict(CONFIG["routing"],
                                           mechanical="   "))
        self.assertEqual(self.check(config), [
            f"F: {self.REL} routing.mechanical must name a model id"])
        self.assertEqual(factory_config.resolve_model("mechanical", config),
                         (None, ["config: factory.json routes no model to"
                                 " the mechanical band"]))


class TestToolsOnlyMarkerNeedsNoMirror(unittest.TestCase):
    def test_a_marker_beside_a_real_mirror_still_checks_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = fixtures.scaffold_sync_fixture(root)
            manifest = root / "factory" / "manifest.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            manifest.write_text(json.dumps(
                {gates.INSTALL_KEY: gates.TOOLS_ONLY, **data}),
                encoding="utf-8")
            self.assertEqual(gates.check_scaffold_sync(root), [])
            path.write_text("check: tampered\n", encoding="utf-8")
            self.assertEqual(gates.check_scaffold_sync(root), [
                "E: factory/templates/Makefile does not match its manifest"
                " checksum (re-run `python3 tools/factory_init.py"
                " update-manifest` in the skills repo, never hand-edit)"])


class TestStandardsStatusVocabulary(unittest.TestCase):
    ENTRY = {"slug": "some-slug", "statement": "Something MUST happen.",
             "level": "MUST", "source": "adr/0001#some-slug",
             "status": "advisory", "domain": "factory"}

    def check(self, entries, adr_status="accepted"):
        with tempfile.TemporaryDirectory() as tmp:
            tree = FixtureTree(tmp)
            tree.write("docs/adr/0001-real.md",
                       f"# Real\n\n- Status: {adr_status}\n\n"
                       "## Normative statements\n\n- **some-slug**"
                       " (factory): Something MUST happen.\n")
            tree.write("docs/standards.json", json.dumps(entries))
            return gates.check_standards_drift(tree.root)

    def test_a_status_outside_the_vocabulary_is_flagged(self):
        for status in ("Enforced", "enforcd", None):
            with self.subTest(status=status):
                self.assertEqual(
                    self.check([dict(self.ENTRY, status=status)],
                               "superseded"),
                    ["K: docs/standards.json entry 'some-slug' has status"
                     f" {status!r}, not one of advisory, enforced"])

    def test_a_non_object_member_is_flagged(self):
        self.assertEqual(self.check([self.ENTRY, None, 42, "x"]), [
            "K: docs/standards.json entry 1 is not a JSON object",
            "K: docs/standards.json entry 2 is not a JSON object",
            "K: docs/standards.json entry 3 is not a JSON object"])

    def test_the_vocabulary_is_silent(self):
        self.assertEqual(self.check([self.ENTRY]), [])
        self.assertEqual(
            self.check([dict(self.ENTRY, status="enforced")]), [])


class TestSelftestSubRules(unittest.TestCase):
    """Each sub-rule going dead must turn its own selftest row red."""

    def failures(self, name, replacement):
        with mock.patch.object(gates, name, replacement), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            code = fixtures.selftest()
        labels = {line.split(":", 1)[0]
                  for line in out.getvalue().splitlines()
                  if not line.startswith("selftest:")}
        return code, labels

    def test_each_dead_sub_rule_turns_its_row_red(self):
        for name, replacement, label in (
                ("PLACEHOLDER_LINE", NEVER, "H placeholder"),
                ("NOT_RUN_TOKEN", NEVER, "H prose disclosure"),
                ("CAPTURE_AUTOLINK", NEVER, "M autolink"),
                ("TOOLS_ONLY", object(), "E tools-only")):
            with self.subTest(name=name):
                self.assertEqual(self.failures(name, replacement),
                                 (1, {label}))


if __name__ == "__main__":
    unittest.main()
