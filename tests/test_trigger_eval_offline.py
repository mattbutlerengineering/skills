"""Offline lexical routing and pairwise description similarity in trigger_eval.py.

Pure unit tests — never spawns a model CLI and never writes evals/results/.
"""
import contextlib
import io
import unittest

import trigger_eval


class TestPositiveDescription(unittest.TestCase):
    def test_strips_trailing_not_clause(self):
        desc = ("Use to audit code for defects. "
                "Not review (one run), doctor (install) or deepen (shape).")
        self.assertEqual(trigger_eval.positive_description(desc),
                         "Use to audit code for defects")

    def test_keeps_description_without_not_clause(self):
        desc = "Use to verify work meets PRD criteria."
        self.assertEqual(trigger_eval.positive_description(desc), desc)


class TestDescriptionSimilarity(unittest.TestCase):
    def test_flags_overlapping_positive_scopes(self):
        descs = {
            "alpha": "Audit repository defects, bugs, and security holes.",
            "beta": "Audit repository defects, bugs, and security gaps.",
            "gamma": "Generate animated SVG diagrams for documentation.",
        }
        res = trigger_eval.description_similarity(descs, threshold=0.35)
        self.assertEqual(len(res["warnings"]), 1)
        score, a, b = res["warnings"][0]
        self.assertEqual((a, b), ("alpha", "beta"))
        self.assertGreaterEqual(score, 0.35)

    def test_ignores_cross_mentions_inside_not_clauses(self):
        descs = {
            "alpha": "Audit repository defects. Not beta (SVG diagrams).",
            "beta": "Draw animated SVG diagrams. Not alpha (repository defects).",
        }
        res = trigger_eval.description_similarity(descs, threshold=0.35)
        self.assertEqual(res["warnings"], [])


class TestLexicalRouting(unittest.TestCase):
    DESCS = {
        "audit": "Find bugs, security holes, and tech debt in a repo.",
        "ship": "Release and deploy reviewed code to production with rollback.",
        "polish": "Critique UI contrast, spacing, and focus labels.",
    }

    def test_scores_top1_zero_overlap_and_collisions(self):
        cases = [
            {"id": "c-hit", "expected": "ship", "kind": "direct",
             "query": "deploy this release to production"},
            {"id": "c-miss", "expected": "polish", "kind": "situational",
             "query": "make this screen feel less generic"},
            {"id": "c-collide", "expected": "polish", "kind": "near-miss",
             "query": "check security holes, bugs, and debt in our focus repo"},
            {"id": "c-none", "expected": None, "kind": "distractor",
             "query": "what is two plus two"},
        ]
        res = trigger_eval.lexical_routing(cases, self.DESCS)
        self.assertEqual(res["evaluated"], 3)
        self.assertEqual(res["top1"], 1)
        self.assertEqual(res["zero_overlap"], ["c-miss"])
        self.assertEqual(res["collisions"], [("c-collide", "polish", "audit")])


class TestOfflineCli(unittest.TestCase):
    def test_offline_cannot_combine_with_record(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = trigger_eval.main(["--offline", "--record"])
        self.assertEqual(code, 2)
        self.assertIn("cannot be combined with --record", err.getvalue())

    def test_offline_runs_cleanly_on_the_real_repo(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = trigger_eval.main(["--offline"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("offline lexical routing", text)
        self.assertIn("description similarity", text)
        self.assertIn("lexical recall:", text)


if __name__ == "__main__":
    unittest.main()
