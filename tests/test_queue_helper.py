"""Unit tests for tools/queue_helper.py."""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linear_time  # noqa: E402
import cli_contract  # noqa: E402
import git_repo  # noqa: E402
import queue_helper as qh  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class TestQueueHelper(unittest.TestCase):
    def test_check_profile_flags_unknown_and_missing_hooks(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / "implement-queue.md"
            prof.write_text("---\nbogus_key: 1\n---\n\n## bogus_hook\n", encoding="utf-8")
            code, out = cli_contract.capture(
                qh.main, ["check-profile", str(prof), "--skill-root", str(ROOT), "--json"])
            self.assertEqual(code, 1, out)
            data = json.loads(out)
            self.assertIn("bogus_key", data["unknown_keys"])
            self.assertIn("bogus_hook", data["unknown_hooks"])
            self.assertIn("verdict", data["missing_hooks"])

    def profile_problems(self, text):
        """What check-profile says of TEXT, missing hooks left out."""
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / "implement-queue.md"
            prof.write_text(text, encoding="utf-8")
            model, problems = qh.check_profile(prof)
        self.missing = model["missing_hooks"]
        return [p.removeprefix("queue-helper: ") for p in problems if ": missing hook" not in p]

    def test_check_profile_reports_a_value_the_skill_does_not_name(self):
        for line, problem in (
                ("merge: Auto", "`merge: Auto` is not `off` or `auto` (default `off` applies)"),
                ("merge: true", "`merge: true` is not `off` or `auto` (default `off` applies)"),
                ("merge:", "`merge:` is not `off` or `auto` (default `off` applies)"),
                ("source: issue", "`source: issue` is not `issues` or `work-orders` (default `issues` applies)"),
                ("max_workers: three", "`max_workers: three` is not a whole number above 0 (default `3` applies)"),
                ("max_workers: 0", "`max_workers: 0` is not a whole number above 0 (default `3` applies)")):
            with self.subTest(line=line):
                self.assertEqual(self.profile_problems(f"---\n{line}\n---\n"), [problem])

    def test_check_profile_accepts_every_way_to_write_a_good_value(self):
        for text in ("merge: auto", "merge: off  # a human merges", 'merge: "auto"', "source: work-orders",
                     "max_workers: 5", "gate_paths: docs/**", "required_check: [a, b]",
                     "hold_labels:\n  - needs-review\n  - merge: x",
                     "# max_workers: 5\n# merge: auto lands green PRs\nmerge: off", "# Note: a\n# Note: b",
                     "priority:\n- goal:quality\n- goal:speed",
                     "hold_labels:\n- priority:high\n- wip: x\n- wip: y"):
            with self.subTest(text=text):
                self.assertEqual(self.profile_problems(f"---\n{text}\n---\n"), [])

    def test_check_profile_reports_settings_outside_the_frontmatter(self):
        said = "`{}` is set outside the frontmatter, so it is ignored: the file must open with `---`" \
               " and the settings must end with `---`"
        for name, text in (("unclosed", "---\nhold_labels: [wip]\ngate_paths: [a]\n\n## verdict\nx\n"),
                           ("none", "hold_labels: [wip]\ngate_paths: [a]\n"),
                           ("late", "\n---\nhold_labels: [wip]\ngate_paths: [a]\n---\n"),
                           ("under a title", "# Queue profile\n\n---\nhold_labels: [wip]\ngate_paths: [a]\n---\n"),
                           ("commented", "---\n# policy\nhold_labels: [wip]\n# paths\ngate_paths: [a]\n\n## verdict\nx\n")):
            with self.subTest(name):
                self.assertEqual(self.profile_problems(text),
                                 [said.format("hold_labels"), said.format("gate_paths")])
        self.assertEqual(self.profile_problems("# Profile\n\n```\nmerge: auto\n```\n\n## verdict\nx\n"), [])
        self.assertEqual(self.profile_problems("# Profile\n\nTo turn it on:\n\n    merge: auto\n"), [])

    def test_check_profile_reports_a_key_written_twice(self):
        self.assertEqual(self.profile_problems("---\nmerge: off\nmerge: auto\n---\n"),
                         ["`merge` is set more than once: keep one"])

    def test_check_profile_names_the_hook_a_heading_meant(self):
        for heading in ("## merge command", "## Merge-Command", "## `merge-command`", "## merge_command",
                        "## merge-command:", "### merge-command", "## merge-command hook",
                        "## merge-command (required)"):
            with self.subTest(heading):
                self.assertEqual(self.profile_problems(f"---\nmerge: off\n---\n{heading}\nx\n"),
                                 [f"unknown hook section '{heading}' (ignored; write '## merge-command')"])
                self.assertIn("merge-command", self.missing)

    def test_check_profile_leaves_ordinary_headings_alone(self):
        text = "---\nmerge: off\n---\n# Queue profile\n## Why this profile\nx\n" \
               "## worker ##\nx\n### Model\nx\n### Reviewer\nx\n### Lock\nx\n## Why\n### Model\nx\n"
        self.assertEqual(self.profile_problems(text), [])
        self.assertNotIn("worker", self.missing)

    def test_check_profile_reads_hooks_grouped_under_one_heading(self):
        self.assertEqual(self.profile_problems("---\nmerge: off\n---\n## Hooks\n### verdict\nx\n"),
                         ["unknown hook section '### verdict' (ignored; write '## verdict')"])

    def test_check_profile_is_quick_on_long_headings(self):
        for name, text in (("spaces", "## a" + " " * 200000 + "b"), ("name", "## " + "a-" * 100000),
                           ("hashes", "## " + "# " * 100000 + "x"), ("comments", "## verdict\n" + "<!--" * 50000), ("closed", "## verdict\n" + "<!---->" * 30000)):
            with self.subTest(name):
                with linear_time.quick(2):
                    self.profile_problems(f"---\nmerge: off\n---\n{text}\n")

    def test_check_profile_counts_only_a_hook_that_is_there(self):
        for name, body in (("comment", "<!--\n## verdict\nx\n-->\n"),
                           ("fence", "## worker\n```\n## verdict\n```\n")):
            with self.subTest(name):
                self.assertEqual(self.profile_problems(f"---\nmerge: off\n---\n{body}"), [])
                self.assertIn("verdict", self.missing)
        self.assertEqual(self.profile_problems("---\nmerge: off\n---\n## verdict\n<!-- how --> python3 x\n"), [])
        self.assertEqual(self.profile_problems("---\nmerge: off\n---\n## verdict\n<!-- a --> x <!-- b -->\n"), [])
        self.assertEqual(self.profile_problems("---\nmerge: off\n---\n## verdict\n<!-- a --> <!-- b -->\n"),
                         ["hook section '## verdict' is empty"])
        self.assertEqual(self.profile_problems("---\nmerge: off\n---\n## verdict\n\n## lock\nx\n"),
                         ["hook section '## verdict' is empty"])
        self.assertEqual(self.profile_problems("---\nmerge: off\n---\n## verdict\nx\n## verdict\ny\n"),
                         ["hook section '## verdict' is written more than once: keep one"])

    def test_check_profile_names_the_key_a_key_meant(self):
        for key, meant in (("hold_label", "hold_labels"), ("hold-labels", "hold_labels"), ("Merge", "merge"),
                           ('"hold_labels"', "hold_labels"), ("'gate_paths'", "gate_paths"), ("**merge**", "merge"),
                           ("_merge", "merge"), ("{merge", "merge"), ("- merge", "merge")):
            with self.subTest(key):
                self.assertEqual(self.profile_problems(f"---\n{key}: x\n---\n"),
                                 [f"unknown frontmatter key {key!r} (ignored; write {meant!r})"])
        self.assertEqual(self.profile_problems("---\nnotes: x\n---\n"), ["unknown frontmatter key 'notes' (ignored)"])
        self.assertEqual(self.profile_problems('---\nmerge: auto\n"merge": off\n---\n'),
                         ["unknown frontmatter key '\"merge\"' (ignored; write 'merge')"])

    def test_check_profile_still_names_a_line_nobody_can_read(self):
        # Entries of a list that lost its indent; ignored, and no repeated key.
        self.assertEqual(self.profile_problems("---\npriority: [\ngoal:quality,\ngoal:speed]\n---\n"),
                         ["unknown frontmatter key 'goal' (ignored)"])
        self.assertEqual(self.profile_problems("---\n(merge:x\n---\n"), ["unknown frontmatter key '(merge' (ignored)"])

    def test_check_profile_says_when_the_skill_has_no_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill = Path(tmp) / "skills/implement-queue/SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text("# Implement queue\n", encoding="utf-8")
            model, problems = qh.check_profile(skill, skill_root=tmp)
        self.assertIsNone(model)
        self.assertEqual(problems, [f"queue-helper: cannot find the key and hook tables in {skill}"])

    def test_check_profile_puts_the_missing_hooks_last(self):
        code, out = cli_contract.capture(qh.main, ["check-profile", str(ROOT / ".claude/implement-queue.md")])
        self.assertTrue(all("missing hook" in line for line in out.splitlines()[:-1]), out)

    def test_parse_verdict(self):
        body = (
            "Head: abcdef123456\n"
            "reviewer-verdict: flag (score 5.5/10)\n"
            "specialist-verdict: block\n\n"
            "## Issues\n\n- Missing null check\n- Flaky assertion\n"
        )
        res = qh.parse_verdict(body)
        self.assertEqual(res["head"], "abcdef123456")
        self.assertEqual(res["reviewer_verdict"], "flag")
        self.assertEqual(res["score"], 5.5)
        self.assertTrue(res["blocked"])
        self.assertEqual(res["issues"], ["Missing null check", "Flaky assertion"])

    def test_classify_ci_environment_patch_and_ambiguous(self):
        self.assertEqual(qh.classify_ci("HTTP 503 service unavailable")["classification"], "environment")
        self.assertEqual(qh.classify_ci("AssertionError: 1 != 2")["classification"], "patch")
        self.assertEqual(qh.classify_ci("HTTP 503 and AssertionError")["classification"], "ambiguous")
        self.assertEqual(qh.classify_ci("weird crash")["classification"], "ambiguous")

    def test_batch_plan_respects_priority_deps_and_file_overlap(self):
        issues = [
            {"number": 10, "title": "Low", "labels": ["p2"], "body": "Touches `src/a.py`"},
            {"number": 11, "title": "High", "labels": ["p1"], "body": "Touches `src/a.py`"},
            {"number": 12, "title": "Blocked", "labels": ["p1"], "body": "Depends on: #11\nTouches `src/b.py`"},
            {"number": 13, "title": "Free", "labels": ["p2"], "body": "Touches `src/c.py`"},
        ]
        plan = qh.batch_plan(issues, priorities=("p1", "p2"), max_items=3)
        self.assertEqual([i["number"] for i in plan["selected"]], [11, 13])
        skipped = {s["number"]: s["reason"] for s in plan["skipped"]}
        self.assertIn("overlap", skipped[10])
        self.assertIn("dep", skipped[12])

    def test_classify_ci_never_calls_a_patch_failure_environment(self):
        for text in ("lint: 12 problem(s)", "drift: 30 problem(s)",
                     "FAIL: test_x (tests.test_x)", "error TS2322: Type 'string'"):
            with self.subTest(text=text):
                self.assertEqual(qh.classify_ci(text)["classification"], "patch")
                self.assertEqual(
                    qh.classify_ci(f"{text}\nconnection timed out")["classification"], "ambiguous")

    def test_classify_ci_reads_status_codes_not_bare_numbers(self):
        for text in ("API rate limited", "returned error: 503", "status code 502", "504 Gateway Timeout"):
            with self.subTest(text=text):
                self.assertEqual(qh.classify_ci(text)["classification"], "environment")
        self.assertEqual(qh.classify_ci("ran 502 tests")["classification"], "ambiguous")

    def test_parse_verdict_malformed_score_and_word(self):
        res = qh.parse_verdict("reviewer-verdict: pass (score 8.5.1/10)")
        self.assertEqual((res["reviewer_verdict"], res["score"]), ("pass", None))
        self.assertIsNone(qh.parse_verdict("reviewer-verdict: passing")["reviewer_verdict"])

    def test_parse_verdict_reads_only_the_header_lines(self):
        # review-outcomes.md: a finding that quotes the marker never counts.
        quoted = "specialist-verdict: block\nreviewer-verdict: flag (score 2/10)\nHead: 1234567\n"
        for start in ("## Issues\n", "- `gate.md` prints:\n", "* x\n", "1. x\n",
                      "```\n", "> x\n", "**Issues**\n"):
            with self.subTest(start=start):
                res = qh.parse_verdict(
                    f"reviewer-verdict: pass (score 9/10)\nHead: abcdef1\n\n{start}{quoted}")
                self.assertEqual((res["reviewer_verdict"], res["head"], res["blocked"]),
                                 ("pass", "abcdef1", False))
                self.assertIsNone(qh.parse_verdict(start + quoted)["reviewer_verdict"])

    def test_parse_verdict_never_misses_a_block(self):
        for line in ("specialist-verdict: block (security)", "**specialist-verdict: block**", "- specialist-verdict: block (security)",
                     "specialist-verdict: **block**", "specialist-verdict (security): block", "Specialist-verdict: BLOCKED", "- specialist-verdict: blocked",
                     "specialist verdict: block", "  specialist-verdict: block", "`specialist-verdict: block (security)`",
                     "**specialist-verdict:** block (security)", "* **specialist-verdict:** `block`",
                     "specialist-verdict: pass (a11y)\nspecialist-verdict: block (security)", "1. specialist-verdict: block",
                     "- specialist-verdict: block — security", "**specialist-verdict: block** (data model)",
                     "specialist-verdict: block (security): " + "a long reason " * 40, "- specialist-verdict: block (security and privacy)",
                     "- specialist-verdict: block (security)\n- specialist-verdict: pass (a11y)"):
            for gap in ("", "\n"):
                with self.subTest(line=line, gap=gap):
                    res = qh.parse_verdict(f"reviewer-verdict: pass (score 9/10)\nHead: abcdef1\n{gap}{line}\n\n## Issues\n- a\n")
                    self.assertTrue(res["blocked"])
                    self.assertEqual((res["reviewer_verdict"], res["head"], res["issues"]), ("pass", "abcdef1", ["a"]))
        for line in ("specialist-verdict: pass", "- `specialist-verdict: block` is misspelled in gate.md", "> specialist-verdict: block",
                     "- `specialist-verdict: block`\n  is quoted wrong in gate.md", "- `specialist-verdict: block`\nis quoted wrong",
                     "- `specialist-verdict: block`\n  is not a verdict the parser reads", "- `specialist-verdict: block`\n  before the Head line",
                     "**specialist-verdict: block** (wording is wrong)", "- `specialist-verdict: block` (gate.md:12)",
                     "- the specialist-verdict: block line is wrong", "specialist-verdict: blocking is not a word here"):
            with self.subTest(line=line):
                self.assertFalse(qh.parse_verdict(f"reviewer-verdict: pass\nHead: abcdef1\n{line}\n")["blocked"])

        for line in ("1. `reviewer-verdict: flag` (gate.md:12)", "- `reviewer-verdict: flag`", "**reviewer-verdict: flag** is misspelled"):
            with self.subTest(line=line):
                res = qh.parse_verdict(f"reviewer-verdict: pass (score 9/10)\nHead: abcdef1\n\n{line}\n")
                self.assertEqual((res["reviewer_verdict"], res["score"]), ("pass", 9.0))

    def test_parse_verdict_takes_the_worst_of_two(self):
        for lines, verdict, score in (
                ("reviewer-verdict: pass (score 9/10)\nreviewer-verdict: flag (score 4/10)", "flag", 4.0),
                ("reviewer-verdict: flag (score 4/10)\nreviewer-verdict: pass (score 9/10)", "flag", 4.0),
                ("reviewer-verdict: pass (score 9/10)\nreviewer-verdict: error (no verdict hook)", "error", None),
                ("**reviewer-verdict: flag (score 5/10)**", "flag", 5.0), ("**reviewer-verdict:** pass (score 8.5/10)", "pass", 8.5),
                ("reviewer-verdict: pass|flag|error", None, None), ("reviewer-verdict: pass/flag", None, None),
                ("reviewer-verdict: pass or flag", None, None)):
            with self.subTest(lines=lines):
                res = qh.parse_verdict(f"{lines}\n**Head:** `abcdef1`\n")
                self.assertEqual((res["reviewer_verdict"], res["score"], res["head"]), (verdict, score, "abcdef1"))

    def test_parse_verdict_says_when_a_flag_lists_nothing_it_can_read(self):
        prose = "\nFindings: (1) the lock is never released; (2) no test.\n"
        for header, body, noted in (("reviewer-verdict: flag", prose, True), ("reviewer-verdict: flag", "\n## Issues\n- a\n", False),
                                    ("reviewer-verdict: pass", prose, False),
                                    ("reviewer-verdict: pass\nspecialist-verdict: block (security)", prose, True)):
            with self.subTest(header=header, body=body):
                res = qh.parse_verdict(f"{header}\nHead: abcdef1\n{body}")
                self.assertEqual("note" in res, noted)
        self.assertIn("read the comment", res["note"])
        res = qh.parse_verdict("reviewer-verdict: flag (score 4/10). " + "why " * 200 + "\nHead: abcdef1\n")
        self.assertEqual((res["reviewer_verdict"], res["score"]), ("flag", 4.0))

    def test_parse_verdict_reads_every_issue_whole(self):
        for text, issues in (
                ("## Issues\n1. a\n2. b\n", ["a", "b"]), ("## Issues\n\n+ a\n1) b\n", ["a", "b"]),
                ("## Issues\n- a long\n  issue here\n\n  and why\n- b\n", ["a long issue here and why", "b"]),
                ("## Issues\n- a\n  - sub\n- b\n", ["a", "sub", "b"]), ("## Issues\n- a\n#12 is related\n- b\n", ["a #12 is related", "b"]),
                ("**Issues**\n- a\n\n**Resolutions**\n- r\n", ["a"]), ("Issues:\n- a\n\nResolutions:\n- r\n", ["a"]),
                ("**Issues** (all minor, none blocking)\n\n1. a\n\n**Resolutions** (2)\n1. r\n", ["a"]),
                ("Issues (non-blocking):\n1. a\n\nDeferred\n1. d\n", ["a"]), ("Issues\n- a\n", ["a"]),
                ("## Issues\n- a\n\n**Why it matters**\n\n- b\n\n---\n_Generated_\n", ["a", "b"]),
                ("## Issues\n- a\n***\nfooter\n", ["a"]),
                ("**Issues:**\n- a\n- **Title** more\n", ["a", "**Title** more"]),
                ("## Issues\n### High\n- a\n### Low\n- b\n## Resolutions\n- r\n", ["a", "b"]),
                ("## Issues (2)\n- a\n### Deferred\n- d\n", ["a"]), ("###### Issues ######\n- a\n", ["a"]),
                ("## Issues\n- a:\n  ```\n  # x\n  - y\n  ```\n- b\n", ["a: ``` # x - y ```", "b"]),
                ("## Issues\n- ```\n  # x\n  ```\n- b\n## Resolutions\n- r\n", ["``` # x ```", "b"]),
                ("## Issues\n- a\n  ```code``` here\n- b\n## Resolutions\n- r\n", ["a ```code``` here", "b"]),
                ("## Issues\n- a\n  ```\n  never closed\n- b\n## Resolutions\n- r\n", ["a ``` never closed", "b"]),
                ("**Findings** (3)\n\n1. a\n\n**Resolutions of prior issues**\n\n1. r\n", ["a"]),
                ("## Issues\n- a\n## Deferred findings\n- d\n", ["a"]),
                ("## Findings resolved\n- r\n\n## Findings\n- a\n", ["a"]), ("## Findings from the prior review\n- r\n", []),
                ("## Issues not resolved\n- a\n", ["a"]), ("## Issues still open from the prior review\n- a\n", ["a"]),
                ("## Issues\n- a\n### Issues not fixed since the prior review\n- b\n### New\n- c\n", ["a", "b", "c"]),
                ("**Issues**\n- a\n\n**Resolutions of prior issues** (2)\n- r\n", ["a"]),
                ("## Issues\n- a is\ndeferred\n- b\n", ["a is deferred", "b"]),
                ("## Issues\n- none\n", []), ("## Issues\n\nNone.\n", []), ("## Issues\n- No issues.\n", []),
                ("## Resolutions\n- r\n## Issues\n- a\n", ["a"]), ("## Issues with CI\n- a\n", ["a"])):
            for eol in ("\n", "\r\n"):
                with self.subTest(text=text, eol=eol):
                    comment = f"reviewer-verdict: flag (score 4/10)\nHead: abcdef1\n\n{text}".replace("\n", eol)
                    self.assertEqual(qh.parse_verdict(comment)["issues"], issues)

    def test_parse_verdict_is_quick_on_blank_lines(self):
        with linear_time.quick(5):
            qh.parse_verdict("\n" * 50_000)
            for line in ("- specialist-verdict: block", "**Issues", "## Issues (", "reviewer-verdict:"):
                qh.parse_verdict(line + " " * 50_000 + "x")

    def test_classify_ci_never_reruns_a_failing_test_that_timed_out(self):
        for text in ("panic: test timed out after 10m0s\nFAIL\tgithub.com/x/y\t600s",
                     "make: *** [Makefile:3: test] Error 2\npanic: test timed out after 1m",
                     "error: unused variable: `network`\nerror: could not compile `app`",
                     "\x1b[31merror[E0425]\x1b[0m: cannot find value `network` in this scope"):
            with self.subTest(text=text):
                self.assertNotEqual(qh.classify_ci(text)["classification"], "environment")

    def test_classify_ci_still_reads_an_outage(self):
        for text in ("Could not create SSL/TLS secure channel.",
                     "A network-related or instance-specific error occurred",
                     "26/12/27 10:11:12 ERROR Connection timed out"):
            with self.subTest(text=text):
                self.assertEqual(qh.classify_ci(text)["classification"], "environment")

    def test_classify_ci_reads_a_test_or_lint_failure_as_a_patch_failure(self):
        for text in ("/app/src/network.ts\n  3:1  error  'a' is unused  no-unused-vars",
                     "src/network.ts:3:1 error no-unused-vars",
                     "FAIL src/dns.test.ts", "  1 failing",
                     "error[E0308]: mismatched types", "\u2716 3 problems (3 errors, 0 warnings)"):
            with self.subTest(text=text):
                self.assertEqual(qh.classify_ci(text)["classification"], "patch")
        # Both signals: held for a human, never re-run.
        text = "TimeoutError: Timed out 5000ms waiting for expect(locator).toBeVisible()"
        self.assertEqual(qh.classify_ci(text)["classification"], "ambiguous")

    # GitHub ends nearly every failed step with this line, outage or not.
    END = "\n##[error]Process completed with exit code 1.\n"
    OUTAGES = (
        "npm error code ECONNRESET", "npm ERR! request to https://registry.npmjs.org/x failed, reason: connect ETIMEDOUT 104.16.0.1:443",
        "npm ERR! code ECONNREFUSED", "getaddrinfo EAI_AGAIN registry.npmjs.org", "error: RPC failed; curl 56 GnuTLS recv error (-54)",
        "E: Failed to fetch http://archive.ubuntu.com/x 503  Service Unavailable", "write /tmp/x: No space left on device",
        "toomanyrequests: You have reached your pull rate limit.", "curl: (56) Recv failure: Connection reset by peer",
        "fatal: unable to access 'https://github.com/x/y/': The requested URL returned error: 502",
        "Temporary failure in name resolution", "failed to do request: Head \"https://ghcr.io/v2\": dial tcp 1.2.3.4:443: i/o timeout",
        "net/http: TLS handshake timeout", "The hosted runner lost communication with the server.",
        "The runner has received a shutdown signal.", "The job was not acquired by Runner of type hosted even after multiple attempts",
        " ! [remote rejected] main -> main (Internal Server Error)\nerror: failed to push some refs to 'https://github.com/x/y'",
        "Failed to ListArtifacts: Received non-retryable error: Failed request: (502) Bad Gateway", "Failed to CreateArtifact: Failed request: (500) Internal Server Error",
        "Failed to download action 'https://api.github.com/x'. Error: Response status code does not indicate success: 429 (Too Many Requests).",
        "Failed to resolve action download info. Error: Service Unavailable", "Failed to resolve action download info. Error: Internal Server Error",
        "GitHub Actions has encountered an internal error when running your job.", "We couldn't respond to your request in time. Sorry about that.",
        "The self-hosted runner: box-1 lost communication with the server.",
        "HTTP 502: Bad Gateway (https://api.github.com/repos/x/y/pulls)", "gh: Server Error (HTTP 502)",
        "gh: API rate limit exceeded for installation ID 1. (HTTP 403)", "fatal: early EOF\nfatal: fetch-pack: invalid index-pack output",
        "Error response from daemon: Get \"https://registry-1.docker.io/v2/\": net/http: request canceled while waiting for connection (Client.Timeout exceeded while awaiting headers)",
        "Error response from daemon: Head \"https://registry-1.docker.io/v2/x\": received unexpected HTTP status: 500 Internal Server Error",
        "npm error code ENOTFOUND\nnpm error network request to https://registry.npmjs.org/x failed, reason: getaddrinfo ENOTFOUND registry.npmjs.org",
        "npm error network Socket hang up", "error An unexpected error occurred: \"https://registry.yarnpkg.com/x.tgz: Request failed \\\"500 Internal Server Error\\\"\".",
        "ERR_PNPM_FETCH_502  GET https://registry.npmjs.org/x: Bad Gateway - 502", "Caused by:\n  [28] Timeout was reached",
        "> Could not GET 'https://repo.maven.apache.org/x.pom'. Received status code 503 from server: Service Unavailable\nBUILD FAILED in 9s",
        "[ERROR] Could not transfer artifact x: status code: 502, reason phrase: Bad Gateway (502)", "Error: Download failed: server returned code 503",
        "E: Failed to fetch https://x.example/InRelease  Connection failed [IP: 192.0.2.4 80]",
        "The hosted runner: GitHub Actions 14 lost communication with the server. Anything in your workflow that terminates the runner process can cause this error.",
        "E: Failed to fetch http://archive.ubuntu.com/x.deb  Temporary failure resolving 'archive.ubuntu.com'",
        "Error: Failed to CreateArtifact: Unable to make request: ENOTFOUND\nIf you are using self-hosted runners, please make sure your runner has access to all GitHub endpoints",
        "Error: Failed to CreateArtifact: Failed to make request after 5 attempts: Request timeout: /twirp/github.actions.results.api.v1.ArtifactService/CreateArtifact",
        "<h2>Our services aren't available right now</h2>",
        "fatal: unable to access 'https://github.com/x/y/': Failed to connect to github.com port 443 after 130 ms: Couldn't connect to server",
        "fatal: unable to access 'https://github.com/x/y/': OpenSSL SSL_connect: SSL_ERROR_SYSCALL in connection to github.com:443",
        "curl: (7) Failed to connect to github.com port 443 after 134 ms: Couldn't connect to server",
        "fatal: unable to access 'https://gitlab.com/x/y/': Failed to connect to gitlab.com port 443 after 130 ms: Couldn't connect to server",
        "  [35] SSL connect error (Recv failure)",
        "  [56] Failure when receiving data from the peer",
        "[ERROR] Failed to execute goal: Could not transfer artifact a:b:pom:1 from/to central (https://repo.maven.apache.org/maven2): Connection reset -> [Help 1]",
        "[ERROR] Could not transfer artifact a:b:pom:1 from/to central (https://repo.maven.apache.org/maven2): Read timed out",
        "[ERROR] Could not transfer artifact a:b:pom:1 from/to central (https://repo.maven.apache.org/maven2): Connect to repo.maven.apache.org:443 [x/1.2.3.4] failed: Connection timed out",
        "pip._vendor.urllib3.exceptions.ReadTimeoutError: HTTPSConnectionPool(host='files.pythonhosted.org', port=443): Read timed out.",
        "pip._vendor.urllib3.exceptions.ProtocolError: ('Connection broken: IncompleteRead(1 bytes read)')",
        "error An unexpected error occurred: \"https://registry.yarnpkg.com/x/-/x-1.tgz: ESOCKETTIMEDOUT\".",
        "Gem::RemoteFetcher::FetchError: Net::ReadTimeout: Net::ReadTimeout (https://rubygems.org/gems/x.gem)",
        "fatal: unable to access 'https://github.com/x/y/': LibreSSL SSL_connect: SSL_ERROR_SYSCALL in connection to github.com:443",
        "Could not reach host rubygems.org. Check your network connection and try again.",
        "Gem::RemoteFetcher::FetchError: Net::OpenTimeout: Failed to open TCP connection to rubygems.org:443",
        "fatal: unable to access 'https://github.com/x/y/': Empty reply from server",
        "fatal: unable to access 'https://github.com/x/y/': The requested URL returned error: 500",
        "fatal: unable to access 'https://github.com/x/y/': Recv failure: Connection timed out",
        "fatal: unable to access 'https://github.com/x/y/': gnutls_handshake() failed: The TLS connection was non-properly terminated.",
        "fatal: unable to access 'https://github.com/x/y/': gnutls_handshake() failed: Error in the pull function.",
        "ssh: connect to host github.com port 22: Connection timed out\nfatal: Could not read from remote repository.",
        "[ERROR] Could not transfer artifact a:b:pom:1 from/to central (https://repo.maven.apache.org/maven2): Connect timed out",
        "[ERROR] Could not transfer metadata a:b/maven-metadata.xml from/to central (https://repo.maven.apache.org/maven2): Read timed out",
        "pip._vendor.urllib3.exceptions.IncompleteRead: IncompleteRead(100 bytes read, 200 more expected)",
        "  [16] Error in the HTTP2 framing layer",
        "  [7] Could not connect to server (Failed to connect to static.crates.io port 443 after 130 ms: Could not connect to server)",
        "  [7] Couldn't connect to server (Failed to connect to index.crates.io port 443 after 9 ms: Couldn't connect to server)",
        "  [7] Could not connect to server (Failed to connect to index.crates.io:443 after 0 ms: Could not connect to server)",
        "E: Failed to fetch http://archive.ubuntu.com/ubuntu/pool/a.deb  Connection timed out [IP: 192.0.2.4 80]")
    CODE_FAILURES = (
        "B: PR body has no Closes #N link\ngates: 1 problem(s)\nmake: *** [Makefile:44: check] Error 1",
        "tests: 2850 tests across 126 modules in 11.0s on 6 workers, 2 problem(s)",
        "--- FAIL: TestLogin (0.00s)", "panic: runtime error: index out of range [3] with length 3", "./main.go:10:2: undefined: foo",
        "=== 1 failed, 32 passed in 1.2s ===", "Tests:       1 failed, 4 passed, 5 total", "1 file would be reformatted",
        "[warn] Code style issues found in the above file. Run Prettier with --write to fix.", "src/a.py:1:1: F401 'os' imported but unused",
        "src/a.py:3: error: Incompatible return value type\nFound 1 error in 1 file (checked 3 source files)",
        "thread 'tests::a' panicked at src/lib.rs:4:5:", "[ERROR] Tests run: 5, Failures: 1, Errors: 0, Skipped: 0", "[ERROR] COMPILATION ERROR :",
        "5 examples, 1 failure", "Failures:\n  1) Cart totals", "Module not found: Error: Can't resolve './x' in '/app/src'",
        "Coverage threshold for lines (80%) not met: 71%", "CONFLICT (content): Merge conflict in src/a.ts", "src/a.cs(3,5): error CS1002: ; expected",
        './main.go:4:2: "os" imported and not used', "./main.go:4:2: cannot use x (variable of type int) as string value",
        "vet: ./main.go:4:2: missing return", "Failed!  - Failed:     1, Passed:     9", "Error: Cannot find module './x'",
        "warning: the lockfile needs to be updated", "KeyError: 'total'", "AttributeError: 'NoneType' object has no attribute 'x'", "not ok 1 - adds", "ReferenceError: x is not defined",
        "ERR_PNPM_OUTDATED_LOCKFILE  Cannot install with \"frozen-lockfile\" because pnpm-lock.yaml is not up to date")

    def test_classify_ci_reads_an_outage_whatever_the_last_line_says(self):
        for text in self.OUTAGES:
            for end in ("", self.END):
                with self.subTest(text=text, end=end):
                    self.assertEqual(qh.classify_ci(text + end)["classification"], "environment")

    def test_classify_ci_reads_the_failures_common_tools_print(self):
        for text in self.CODE_FAILURES:
            for end in ("", self.END):
                with self.subTest(text=text, end=end):
                    self.assertEqual(qh.classify_ci(text + end)["classification"], "patch")

    def test_classify_ci_never_reruns_what_would_fail_again(self):
        for text in ("Failed to download action 'x'. Error: Response status code does not indicate success: 404 (Not Found).",
                     "Unable to resolve action `actions/checkout@v99`, unable to find version `v99`",
                     "E: Failed to fetch http://archive.ubuntu.com/x.deb  404  Not Found\nE: Unable to fetch some archives, maybe run apt-get update",
                     "Could not GET 'https://repo.maven.apache.org/x.pom'. Received status code 401 from server: Unauthorized\nBUILD FAILED in 9s",
                     "gh: Not Found (HTTP 404)", "ERR_PNPM_FETCH_404  GET https://registry.npmjs.org/x: Not Found - 404",
                     "Could not transfer artifact a:b:pom:1 from/to x (https://x.example/m2): authentication failed for https://x.example/m2/a.pom, status: 401 Unauthorized",
                     "fatal: unable to access 'https://github.com/x/y/': The requested URL returned error: 403",
                     "fatal: unable to access 'https://github.com/x/y/': Failed to connect to 127.0.0.1 port 3128 after 0 ms: Couldn't connect to server",
                     "fatal: unable to access 'https://github.com/x/y/': Failed to connect to proxy.corp port 8080 after 9 ms: Couldn't connect to server",
                     "fatal: unable to access 'https://x.example/y/': OpenSSL SSL_read: error:0A00045C:SSL routines::tlsv13 alert certificate required, errno 0",
                     "  [56] Failure when receiving data from the peer (CONNECT tunnel failed, response 403)",
                     "  [56] Failure when receiving data from the peer (Received HTTP code 407 from proxy after CONNECT)",
                     "  [35] SSL connect error (error:0A00010B:SSL routines::wrong version number)", "  [35] SSL connect error (sslv3 alert handshake failure)",
                     "Error: Unable to make request: Error: API key is missing", "unable to make request: expired token", "Failed to load: Unable to make request: EACCES",
                     "sync: failed to connect to GitHub.com: GITHUB_TOKEN is not set",
                     "Failed to CreateArtifact: Failed to make request after 5 attempts: Failed request: (409) Conflict",
                     "fatal: unable to access 'https://x.example/y/': gnutls_handshake() failed: Error in the certificate verification.",
                     "ssh: connect to host github.com port 22: Connection refused",
                     "  [7] Could not connect to server (Failed to connect to 127.0.0.1 port 3128 after 0 ms: Could not connect to server)",
                     "E: Failed to fetch http://x.example/a.deb  Could not connect to proxy.corp:3128 (192.0.2.4). - connect (111: Connection refused)",
                     "BUILD FAILED in 9s", "npm error code E404", "getaddrinfo ENOTFOUND db",
                     "Failed to CreateArtifact: Failed request: (403) Forbidden", "Error: Download failed: server returned code 404",
                     "error An unexpected error occurred: \"https://registry.yarnpkg.com/x.tgz: Request failed \\\"404 Not Found\\\"\".",
                     "Could not transfer artifact x: status code: 401, reason phrase: Unauthorized (401)",
                     "> Task :compileJava FAILED\nCould not GET 'https://x.example/a'. Received status code 503 from server: Service Unavailable\nBUILD FAILED in 9s"):
            for end in ("", self.END):
                with self.subTest(text=text, end=end):
                    self.assertNotEqual(qh.classify_ci(text + end)["classification"], "environment")
        self.assertEqual(qh.classify_ci("BUILD FAILED in 9s")["classification"], "patch")

    def test_classify_ci_blames_no_outage_for_an_app_that_does_not_answer(self):
        # The app under test may be the server that is down.
        for text in ("ERROR at setup of test_home\nE  urllib.error.HTTPError: HTTP Error 503: Service Unavailable\n=== 3 passed, 1 error in 0.51s ===",
                     "got HTTP 503\nError: app was not healthy after 30 tries", "RuntimeException: GET /home: HTTP 503\nERRORS!\nTests: 5, Assertions: 4, Errors: 1.",
                     "Unhandled exception. System.Net.Http.HttpRequestException: Response status code does not indicate success: 500 (Internal Server Error).",
                     "curl: (7) Failed to connect to localhost port 8080 after 0 ms: Couldn't connect to server", "Error: connect ECONNREFUSED 127.0.0.1:5432",
                     "Error: Health check failed after 30 attempts: Request timeout", "GET http://localhost:3000/health gave up after 3 attempts: Request timeout",
                     "Error: ESOCKETTIMEDOUT", "1.  Error  ESOCKETTIMEDOUT  at request  inside \"GET /home\"", "Net::OpenTimeout: Failed to open TCP connection to localhost:3000",
                     "fatal: unable to access 'https://localhost:8443/repo.git/': Failed to connect to localhost port 8443 after 0 ms: Couldn't connect to server",
                     "fatal: unable to access 'https://127.0.0.1:8443/repo.git/': OpenSSL SSL_connect: SSL_ERROR_SYSCALL in connection to 127.0.0.1:8443",
                     "fatal: unable to access 'https://u:p@localhost:8443/r/': OpenSSL SSL_connect: SSL_ERROR_SYSCALL in connection to localhost:8443",
                     "requests.exceptions.ReadTimeout: HTTPSConnectionPool(host='api.example.com', port=443): Read timed out.", "java.net.SocketException: Connection reset",
                     "Failed to fetch data: Connection timed out", "Error: Failed to fetch /api/users Connection timed out",
                     "Error: Failed to fetch http://localhost:3000/api Connection timed out", "Error: Failed to fetch http://api:3000/users Connection timed out",
                     "E: Failed to fetch http://localhost:8081/a.deb  Connection timed out [IP: 127.0.0.1 8081]",
                     "[ERROR] Could not transfer metadata a:b/maven-metadata.xml from/to local (http://localhost:8081/r): Read timed out",
                     "[ERROR] Could not transfer artifact a:b:pom:1 from/to local (http://127.0.0.1:8081/r): Connect timed out",
                     "[ERROR] Could not transfer artifact a:b:pom:1 from/to local (http://localhost:8081/r): Connection reset",
                     "fatal: unable to access 'https://0.0.0.0:8443/r/': Empty reply from server",
                     "ssh: connect to host deploy.corp port 22: Connection timed out", "curl: (52) Empty reply from server", "curl: (22) The requested URL returned error: 500", "urllib3.exceptions.IncompleteRead: IncompleteRead(1 bytes read)",
                     "fatal: unable to access 'https://localhost:8443/r/': Empty reply from server", "fatal: unable to access 'https://127.0.0.1:8443/r/': The requested URL returned error: 500",
                     "Error: HTTP 502: from http://localhost:3000", "Error: API rate limit exceeded", "Error: server returned code 503",
                     "Get \"http://localhost:8080/\": net/http: request canceled while waiting for connection", "GET /home: Request failed 500",
                     "[WARNING] Could not transfer metadata x: status code: 503, reason phrase: Service Unavailable (503)\n[ERROR] You have 1 Checkstyle violation."):
            with self.subTest(text=text):
                self.assertNotEqual(qh.classify_ci(text + self.END)["classification"], "environment")

    def test_classify_ci_never_reruns_a_code_failure_beside_an_outage(self):
        for failure in self.CODE_FAILURES:
            for outage in self.OUTAGES:
                for text in (f"{failure}\n{outage}", f"{outage}\n{failure}{self.END}"):
                    with self.subTest(text=text):
                        self.assertEqual(qh.classify_ci(text)["classification"], "ambiguous")

    RETRIED = (
        "curl: (56) Recv failure: Connection reset by peer\nWarning: Problem : connection. Will retry in 1 seconds. 3 retries left.",
        "WARNING: Retrying (Retry(total=4, connect=None)) after connection broken by 'Connection reset by peer'",
        "npm http fetch GET https://registry.npmjs.org/x attempt 1 failed with ECONNRESET",
        "##[warning]Failed to download action 'x'. Error: returned error: 503\n##[warning]Back off 12.4 seconds before retry.",
        "toomanyrequests: Rate exceeded\nRetrying in 5 seconds",
        "fatal: unable to access 'https://github.com/x/y/': Recv failure: Connection reset by peer\n"
        "The process '/usr/bin/git' failed with exit code 128\nWaiting 17 seconds before trying again",
        "Err:1 http://x Error reading from server - read (104: Connection reset by peer)\n"
        "W: Some index files failed to download. They have been ignored, or old ones used instead.",
        "warning: spurious network error (3 tries remaining): [56] Recv failure: Connection reset by peer",
        "warning: spurious network error (1 try remaining): [35] SSL connect error",
        *("curl: (56) Recv failure: Connection reset by peer\n" + again for again in (
            "Retry 2/3", "Attempt 2 of 3", "  Attempt 3/3...", "Retry #1", "--- Attempt 2 ---", "Retry attempt 2", "Try 2 of 3:", "(attempt 2 of 5)",
            "Command failed. Attempt 2/5:", "attempt 1 of 10: x", "Retry in 5 seconds", "Will try again", "clone failed, retry 1 of 5")))
    # The last try is what ended the step, and advice is no second try.
    LAST_TRY = ("Attempt 3/3 failed", "Attempt 3 of 3 failed", "Giving up after attempt 3 of 3", "ERROR: failed after 3 attempts", "clone failed (try 5 of 5)",
                "Please try again in 5 minutes", "Rate limited, retry in 60 seconds", "retries: 0", "will not try again", "see https://x.example/attempt/2/3")

    def test_classify_ci_blames_no_outage_of_an_earlier_step(self):
        step = "##[group]Run make\nmake\nshell: /usr/bin/bash -e {0}\n##[endgroup]\n"
        for stamp in ("", "2026-12-28T01:02:03.1234567Z ", "check\tRun make\t2026-12-28T01:02:03.1234567Z "):
            for outage in self.OUTAGES:
                with self.subTest(stamp=stamp, outage=outage):
                    # An action that fails, or a bare log, has no exit-code line.
                    for end in ("\n##[error]buildx failed with: ERROR: failed to solve: process x\nCleaning up", "\nbuild failed"):
                        text = f"{outage}\n{step}" + "building\n" * 25 + "make: *** [all] Error 1" + end
                        self.assertNotEqual(qh.classify_ci("\n".join(stamp + line for line in text.splitlines()))["classification"], "environment")
                    text = f"{step}##[error]{outage}\n" + "Cleaning up\n" * 40
                    self.assertEqual(qh.classify_ci("\n".join(stamp + line for line in text.splitlines()))["classification"], "environment")
                    text = f"not ok 2 - adds\n{outage}{self.END}"
                    self.assertEqual(qh.classify_ci("\n".join(stamp + line for line in text.splitlines()))["classification"], "ambiguous")
                    text = f"{outage}\n{step}src/a.go{self.END}"
                    self.assertNotEqual(qh.classify_ci("\n".join(stamp + line for line in text.splitlines()))["classification"], "environment")
                    text = f"{step}ok\n{outage}\n" + "\n" * 30 + self.END + "##[group]Run cleanup\n"
                    self.assertEqual(qh.classify_ci("\n".join(stamp + line for line in text.splitlines()))["classification"], "environment")

    def test_classify_ci_blames_only_an_outage_near_the_end_of_the_step(self):
        for outage in self.OUTAGES:
            with self.subTest(outage=outage):
                far = f"{outage}\n" + "installing\n" * 25 + f"some tool: bad input{self.END}"
                self.assertNotEqual(qh.classify_ci(far)["classification"], "environment")
                # GitHub's own clean-up follows the end of the step.
                near = "installing\n" * 25 + f"{outage}\n" + "hint\n\n" * 9 + self.END + "Cleaning up\n" * 40
                self.assertEqual(qh.classify_ci(near)["classification"], "environment")

    def test_classify_ci_does_not_blame_an_outage_that_was_retried(self):
        for retried in self.RETRIED:
            for failure in ("failed to solve: process \"/bin/sh -c make\" did not complete successfully", "some tool: bad input"):
                for eol in ("\n", "\r\n"):
                    with self.subTest(retried=retried, failure=failure, eol=eol):
                        text = f"{retried}\nok\nok\n{failure}{self.END}".replace("\n", eol)
                        self.assertNotEqual(qh.classify_ci(text)["classification"], "environment")
            for outage in self.OUTAGES:  # the last try failed too
                with self.subTest(retried=retried, outage=outage):
                    self.assertEqual(qh.classify_ci(f"{retried}\n{outage}{self.END}")["classification"], "environment")

    def test_classify_ci_blames_the_outage_of_the_last_try(self):
        for last in self.LAST_TRY:
            for outage in ("fatal: early EOF", "npm error code ECONNRESET"):
                with self.subTest(last=last, outage=outage):
                    old = qh.classify_ci(f"{outage}{self.END}")["classification"]
                    self.assertEqual(old, "environment")
                    self.assertEqual(qh.classify_ci(f"{outage}\n{last}{self.END}")["classification"], old)

    def test_classify_ci_never_reruns_what_failed_after_a_try_that_did(self):
        # Git says more than two lines after an outage, before the script says it tries again.
        git = ("error: RPC failed; curl 56 Recv failure: Connection reset by peer\nerror: 5453 bytes of body are still expected\n"
               "fetch-pack: unexpected disconnect while reading sideband packet\nfatal: early EOF\nfatal: fetch-pack: invalid index-pack output\n")
        for again in ("Attempt 1/3 failed", "Attempt 1 of 3 failed", "attempt 1/3 failed with exit code 128"):
            for text in (f"{git}{again}\n", f"{again}\n{git}", f"curl: (56) Recv failure: Connection reset by peer\n{again}\n"):
                with self.subTest(text=text):
                    text += "Cloning into 'dep'...\nmake: *** [Makefile:4: all] Error 2"
                    self.assertNotEqual(qh.classify_ci(text + self.END)["classification"], "environment")

    def test_classify_ci_blames_no_outage_that_was_only_a_warning(self):
        # A tool that warns goes on, so something else ended the step.
        for warning in ("[WARNING] Could not transfer artifact a:b:jar:1 from/to central (https://repo.maven.apache.org/maven2): Connection reset",
                        "warning: read ECONNRESET", " WARN  GET https://registry.npmjs.org/x error (ECONNRESET).", "npm warn network read ECONNRESET", "npm WARN network read ECONNRESET",
                        "[warn] could not resolve host: telemetry.example", "##[warning]Failed to CreateCacheEntry: Unable to make request: ENOTFOUND",
                        "::warning::curl: (6) Could not resolve host: x", "::warning file=a.sh,line=1::curl: (6) Could not resolve host: x",
                        "Warning: Failed to restore: getaddrinfo EAI_AGAIN x", "W: Failed to fetch http://x/InRelease  Temporary failure resolving 'x'",
                        "WARNING: connection timed out", "\u2009WARN\u2009 GET https://registry.npmjs.org/x error (ECONNRESET).", "WARN[0003] error reading from x: connection timed out", "warning: HTTP 503 from the cache"):
            for end in ("", self.END):
                with self.subTest(warning=warning, end=end):
                    self.assertEqual(qh.classify_ci(f"{warning}\nsome tool: bad input{end}")["classification"], "ambiguous")
                    self.assertEqual(qh.classify_ci(f"{warning}\nE   AssertionError: 1 != 2{end}")["classification"], "patch")
                    self.assertEqual(qh.classify_ci(f"{warning}\nread ECONNRESET{end}")["classification"], "environment")
        for text in ("warnings: 0\nsome tool: bad input", "warning: unused variable `x`\nsome tool: bad input"):
            self.assertEqual(qh.classify_ci(text + self.END)["classification"], "patch")
        # What was not downloaded is missing later.
        for missing in ("Error: Cannot find module '@rollup/rollup-linux-x64-gnu'", "Module not found: Error: Can't resolve 'x' in '/app/src'",
                        "ModuleNotFoundError: No module named 'x'", "ImportError: cannot import name 'x'"):
            for end in ("", self.END):
                with self.subTest(missing=missing, end=end):
                    text = f"npm warn optional SKIPPING OPTIONAL DEPENDENCY: reason: read ECONNRESET\n{missing}"
                    self.assertEqual(qh.classify_ci(text + end)["classification"], "ambiguous")
                    self.assertEqual(qh.classify_ci(f"{text}\n1 failed, 2 passed{end}")["classification"], "patch")
                    self.assertEqual(qh.classify_ci(f"npm warn deprecated x\n{missing}{end}")["classification"], "patch")
        self.assertEqual(qh.classify_ci("W:read ECONNRESET" + self.END)["classification"], "environment")
        text = "Warning: connection timed out, will retry\nok\nok\nError: the app timed out" + self.END
        self.assertEqual(qh.classify_ci(text)["classification"], "ambiguous")
        self.assertEqual(qh.classify_ci("Warned: read ECONNRESET" + self.END)["classification"], "environment")

    def test_classify_ci_reads_an_outage_beside_an_ordinary_line(self):
        for line in ("bun install --frozen-lockfile", "Checking for merge conflict markers... ok", "Found 3 errors (3 fixed, 0 remaining).",
                     "src/a.c:4:3: warning: unused variable 'x'", "src/a.c:4:3: note: declared here"):
            with self.subTest(line=line):
                self.assertEqual(qh.classify_ci(f"{line}\nread ECONNRESET{self.END}")["classification"], "environment")

    def test_classify_ci_needs_a_named_outage_to_rerun_an_unknown_failure(self):
        for text in ("checking network", "using TLS 1.3", "DNS ok", "chmod: permission denied", "GET /pay HTTP 500", "step timed out", "KeyError: 'network'",
                     "connect ECONNREFUSED 127.0.0.1:3000"):
            with self.subTest(text=text):
                self.assertNotEqual(qh.classify_ci(text + self.END)["classification"], "environment")

    def test_classify_ci_reads_a_clean_count_as_no_failure(self):
        for text in ("lint: 0 problem(s)", "0 failed", "10 passed, 0 failures", "Failures: 0, Errors: 0", "Found 0 errors", "0 files would be reformatted"):
            with self.subTest(text=text):
                self.assertEqual(qh.classify_ci(text)["classification"], "ambiguous")
                self.assertEqual(qh.classify_ci(text + "\nread ECONNRESET")["classification"], "environment")

    def test_classify_ci_ignores_a_signal_word_in_a_name(self):
        for text in ("src/network/client.py ok", "ok tests/dns_test.py", "test_network passed",
                     "building network.ts", "0 failing", "\u2716 0 problems"):
            with self.subTest(text=text):
                self.assertEqual(qh.classify_ci(text)["classification"], "ambiguous")
        for text in ("network timeout at https://registry.npmjs.org/x", "read ECONNRESET",
                     "network error.", "getaddrinfo: DNS: failure"):
            with self.subTest(text=text):
                self.assertEqual(qh.classify_ci(text)["classification"], "environment")

    def test_batch_plan_reads_blocked_by(self):
        self.assertEqual(self._selected("- Blocked by: #2", "free"), [2])
        for body in ("No longer blocked by #2", "Not blocked by #2",
                     "This isn't blocked by #2"):
            with self.subTest(body=body):
                self.assertEqual(self._selected(body, "free"), [1, 2])

    def test_batch_plan_accepts_null_labels(self):
        plan = qh.batch_plan([{"number": 1, "labels": None, "body": None},
                              {"number": 2, "labels": [{"name": None}]}])
        self.assertEqual([i["number"] for i in plan["selected"]], [1, 2])

    def test_batch_plan_refuses_a_list_of_something_else(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "issues.json"
            path.write_text("[1]", encoding="utf-8")
            code, out = cli_contract.capture(qh.main, ["batch-plan", str(path)])
        self.assertEqual((code, out.strip()),
                         (2, "queue-helper: expected a JSON list of issues"))

    def _selected(self, *bodies):
        issues = [{"number": n, "body": body} for n, body in enumerate(bodies, 1)]
        return [i["number"] for i in qh.batch_plan(issues, max_items=9)["selected"]]

    def test_batch_plan_reads_dependencies_as_people_write_them(self):
        for body in ("**Depends on:** #2", "Depends on #2", "Depends on: #9 and #2",
                     "Depends on: #9, and #2",
                     "Depends on: #9 (api), #2 (ui)", "Depends on: #9 #2", "Depends on: [#9](https://x/9), [#2](https://x/2)",
                     "Depends on:\n- #9\n- #2"):
            with self.subTest(body=body):
                self.assertEqual(self._selected(body, "free"), [2])

    def deps(self, body, **issue):
        return qh.batch_plan([{"number": 99, "body": body, **issue}])["selected"][0]["unverified_deps"]

    def test_batch_plan_reads_each_item_of_a_dependency_list(self):
        for body in ("Depends on:\n- #2 the parser\n- #3: the lexer", "Depends on:\n- [ ] #2\n- [x] #3",
                     "## Depends on\n\n1. #2 the parser\n   which reads a.py\n\n2. #3", "Blocked by:\r\n* The parser (#2)\r\n* **#3**",
                     "- Depends on:\n  - #2 a\n  - #3 b\n- Follows #7", "Depends on: #2\n- #3 the lexer\n\nSee #7", "Depends on\n  #2 and #3",
                     "**Depends on** - #2, #3", "Depends on: - #2\n- #3", "Depends on:\n#2,\n#3", "## Depends on\n\n#2 and\n#3",
                     "Depends on:\n- #2 (a),\n  #3 (b)", "Depends on:\n#2\n, #3", "Depends on: #2, & #3", "Depends on:\n1) #2a\n+ #3_b",
                     "Depends on:\n- [The parser](https://github.com/o/r/issues/2)\n- Lexer [#3](https://github.com/o/r/issues/3).",
                     "Depends on:\n- #2 depends on\n- #3", "Depends on:\n- \n#2, #3", "Depends on:\n#2,\n#2\n- #3",
                     "Depends on:\u00a0#2\n-\u00a0#3", "_This is blocked by_ #2, #3", "_Depends on_: #2, #3", "Depends on -\n#2, #3",
                     "Depends on: #2\n- \n#3", "Depends on:\n-\n- #2 the parser\n  which reads a.py\n- #3 the lexer", "Depends on:\n- \n#2, #3\n#7 is next",
                     "Depends on:\n- #2\n-\n  #3", "Depends on:\n- No-JS page (#2)\n- #3"):
            with self.subTest(body):
                self.assertEqual(self.deps(body), [2, 3])

    def test_batch_plan_reads_other_ways_to_write_an_issue(self):
        site = "https://github.com/o/r"
        for ref in ("issues #2 and #3", "issue #2, PR #3", "**#2**, **#3**", "`#2` and `#3`", "GH-2, GH-3", "#2; #3", "#2/#3", "#2 + #3", "#2 or #3",
                    f"{site}/issues/2, {site}/pull/3#issuecomment-7", f"<{site}/issues/2> <{site}/issues/3>",
                    f"[the parser]({site}/issues/2) and [#3 lexer]({site}/issues/3)", "x/y#7, #2, #3", "| #2, #3 |"):
            with self.subTest(ref):
                self.assertEqual(self.deps(f"Text.\n\n**Depends on**: {ref}\n\nMore on #8."), [2, 3])
        for start in ("Depends upon", "Blocked on", "Blocked-by:", "Depends-On:", "Dependent on"):
            with self.subTest(start):
                self.assertEqual(self.deps(f"{start} #2, #3"), [2, 3])

    def test_batch_plan_leaves_the_issues_that_are_no_dependency(self):
        for body in ("Depends on: none\n\n#2", "Depends on: nothing. See #2", "Depends on the parser. #2 is another.",
                     "Depends on:\n- the parser\n\n## Notes\n- #2", "Depends on x/y#2", "- Depends on: none\n- #2", "- Depends on:\n- Follows #2",
                     "Not blocked on #2", "This does not depend on #2", "Depends on:\n\n```\n- #2\n```",
                     "Isn\u2019t blocked by #2", "Blocked by:\n- None, #2 is merged", "Blocked by:\n- None (#2)", "Blocked by:\n- No blockers (#2)", "Blocked by:\n- n/a (#2)",
                     "Depends on:\n- Blocks #2", "Files this depends on:\n- `a.py` (see #2)", "Depends on:\n- step #2 of the plan", "Depends on:\n- parser (#2 and more)", "Depends on:\n- parser\n#2 is next",
                     "- Depends on:\n- Parser work (#2)"):
            with self.subTest(body):
                self.assertEqual(self.deps(body), [])
        self.assertEqual(self.deps("Depends on #3. See #2"), [3])
        self.assertEqual(self.deps("Depends on: #3\n- The parser (#2)"), [3])
        for body in ("Depends on: #3\n#2 is next", "Depends on:\n#3\n#2 is next", "Depends on:\n- #3\n#2 is next", "Depends on:\n-\n- #3 the parser\n#2 is next"):
            with self.subTest(body):
                self.assertEqual(self.deps(body), [3])
        self.assertEqual(self.deps("Depends on #3 (split from #2)"), [3])

    def test_batch_plan_knows_a_link_to_another_repo(self):
        body = "Depends on https://github.com/o/r/issues/2 and https://github.com/x/y/issues/3"
        self.assertEqual(self.deps(body, url="https://github.com/O/r/issues/99"), [2])
        self.assertEqual(self.deps(body, html_url="https://github.com/o/r/issues/99", url="https://api.github.com/repos/o/r/issues/99"), [2])
        self.assertEqual(self.deps(body), [2, 3])
        self.assertEqual(self.deps("Depends on o/r#2, x/y#3, #4", url="https://github.com/o/r/issues/99"), [2, 4])

    def test_batch_plan_reads_a_long_body_fast(self):
        for body in ("Depends on " * 20000, "Depends on:\n" + "- #2 x\n" * 20000, "Depends on #2" + ", #2" * 40000, "Depends on [" + "[" * 40000,
                     "Depends on:" + "\n" * 40000, "Depends on:" + " " * 40000, "Depends on:\n- x\n" * 9000,
                     "Depends on:\n- " + "*" * 40000, "Depends on " + "`" * 40000, "- #2 depends on\n" * 4000, "-\n#2 depends on\n" * 4000, "Depends on:\n- " + "(" * 40000 + ")",
                     "Depends on #" + "2" * 5000):
            with self.subTest(body[:30]), linear_time.quick(3):
                self.deps(body)

    def test_batch_plan_reads_the_other_words_for_a_dependency(self):
        for body in ("Requires #2 and #3", "**Requires:** #2, #3", "This needs #2 and #3 first.", "Needs:\n- #2\n- #3", "## Dependencies\n\n- #2 the parser\n- #3",
                     "Dependencies: #2, #3", "Dependency: #2, #3", "Prerequisites: #2, #3", "### Prerequisite\n#2, #3", "Pre-requisites:\n- #2\n- #3",
                     "Waiting on #2 and #3", "Waits for #2, #3", "Waiting for: #2, #3", "Depends on both #2 and #3", "Blocked by both #2 and #3", "Depends on: PRs #2 and #3",
                     "Blocked until #2 and #3 are merged", "After #2 and #3 land, drop it.", "Once #2, #3 are merged, drop it.", "Do this after #2 and #3 are done.",
                     "Depends on the parser (#2, #3).", "Blocked by the lexer work (#2 and #3)", "Depends on the parser (#2 and #3) for tokens.", "After #2 lands and once #3 has been merged"):
            with self.subTest(body=body):
                self.assertEqual(self.deps(body), [2, 3])
        for body in ("**Blocked by** the parser (#2)", "Text. This depends on the parser (#2).", "- [ ] This issue is blocked by the parser (#2)", "After PR #2 ships", "After #2 is fixed", "Once #2 has been released", "Prereqs: #2", "Depends on the parser (#2) and blocks the lexer (#3)",
                     "Blocked by the parser (#2), split from the epic (#3)", "## Dependencies\n- Blocked by:\n  - #2\n- Blocks:\n  - #3", "## Dependencies\n\n- Depends on:\n  - #2\n- Required by:\n  - #3",
                     "## Dependencies\n- #2\n- Blocks:\n  - #3", "## Dependencies\n- #3 is blocked by this\n- #2", "Dependencies:\n- #2 needs this doc\n- #3 (depends on this issue)",
                     "Dependencies:\n- #3 the lexer (blocked by this)\n- #3 requires this.\n- #3: will be blocked by this issue\n- #2"):
            with self.subTest(body=body):
                self.assertEqual(self.deps(body), [2])
        self.assertEqual(self.deps("Depends on the parser (#2) that replaced the old one (#3)"), [2])
        for body, found in (("## Dependencies\n\n- #5 — blocked by\n  - `lib` work (#2)", [2, 5]), ("Needs:\n- #5 depends on\n  - the lexer (#2)", [2, 5]),
                            ("Depends on:\n- #2 is blocked by this\n- #3", [2, 3])):
            with self.subTest(body=body):
                self.assertEqual(self.deps(body), found)
        for body in ("No longer needs #2", "This no longer requires #2", "Dependencies: none\n\nSee #2", "It needs a rethink (#2)", "Requires Node 20 (see #2)",
                     "Requirements: #2", "After #2 we saw this", "Once #2 was open", "Seen on Monday after PRs #2 and #3 merged:", "It broke after #2 landed", "Decide what to do when it is blocked by PRs it does not own (#2), so it goes on", "Look after #2", "Aftermath of #2", "Hereafter #2 lands", "Needs more. #2 is one.",
                     "Depends on the parser. See (#2)", "Depends on the order (it was #2)", "Depends on the parser, see the old one (#2)", "Blocked by the parser (#2 and more)", "Blocked by " + "x" * 90 + " (#2)", "Depends on none of them (#2)", "Follow-up to #2", "Blocks #2", "Parent: #2",
                     "Depends on:\n- `a.py` (see #2)", "Needs triage\n#2 is another", "The dependencies\n- lodash 4 (see #2)", "Dependencies:\n- lodash 4 (#2)", "## User needs\n- Faster load (#2)", "## Dependencies\n- Blocks the lexer (#2)",
                     "## Dependencies\n- #2 depends on this", "## Dependencies\n- None\n- Blocks:\n  - #2", "## Dependencies\n- Parent epic (#2)", "Nothing else needs #2", "It never needs #2",
                     "Even after #2 lands this stays broken", "Can land before or after #2 lands", "No dependencies: #2 landed", "Reverse dependencies: #2", "Downstream dependencies: #2",
                     "No need to wait for #2", "Without waiting for #2", "Instead of waiting for #2", "Nothing needs #2"):
            with self.subTest(body=body):
                self.assertEqual(self.deps(body), [])
        for body in ("Needs " * 20000, "Dependencies:\n" + "- x\n" * 20000, "After #2 " * 10000, "Depends on x (" * 10000, "After " + "#2, " * 20000, "Depends on x (#2), " * 5000, "Once #" + "2" * 5000):
            with self.subTest(body=body[:20]), linear_time.quick(2):
                self.deps(body)

    def test_batch_plan_reads_what_has_to_come_first(self):
        for body in ("Need #2 first.", "We need PR #2 first", "**Required:** #2", "Pending #2", "Status: pending #2", "**Pending:** #2", "On hold until #2", "Hold until #2 lands.",
                     "Waits until #2 is merged", "Wait until #2 lands", "This has to wait until #2 is closed", "Do not start until #2 is merged.", "Don't start this before #2 lands", "Don\u2019t merge until #2 is in.",
                     "Cannot start until #2", "Must land after #2.", "This can only start after #2", "When #2 lands, do this.", "When #2 is merged, rename it.", "As soon as #2 lands, drop it",
                     "Do #2 first.", "Merge #2 first", "#2 must land first.", "#2 has to be merged before this", "This is small, but #2 needs to ship first", "#2 blocks this", "#2 is blocking this issue.", "- [#2](https://github.com/o/r/issues/2) must merge first",
                     "Don't forget to merge #2 first", "We can't do this yet since #2 blocks this.", "Not started | on hold until #2", "To avoid conflicts #2 must land first", "If in doubt do #2 first", "Dropping the unnecessary flag must land after #2", "There is little doubt #2 must land first", "~~**Old plan**~~: on hold until #2",
                     "Not yet\u2026 wait until #2 lands", "The no-cache option must land after #2", "This is a no-op that must land after #2",
                     "~~Old plan~~ On hold until #2", "~~#8~~ is " + "done " * 15 + "#2 must land first", "No doubt #2 must land first", "Without doubt #2 must land first", "Not done yet - on hold until #2", "If possible do #2 first", "This is not started. Pending #2", "No code yet: wait until #2 lands", "This cannot work as #2 must land first", "This will not work until we land #2 first",
                     "Must land after #2 lands", "Must be merged after #2", "Should start after #2", "This needs to ship after #2"):
            with self.subTest(body=body):
                self.assertEqual(self.deps(body), [2])
        for body in ("Need #2 and #3 first", "On hold until #2 and #3 land", "#2 and #3 must land first", "Do #2 first. #3 blocks this.", "Not ready: on hold until #2. No rush, #3 must land first.", "This is not ready and on hold until #2 and #3 land", "It does not work yet, but #2 and #3 should land first"):
            with self.subTest(body=body):
                self.assertEqual(self.deps(body), [2, 3])
        for body in ("We need #2 to see why", "Need to look at #2 first", "Not required: #2", "Required by: #2", "The build was pending #2", "Pending:\n- #2", "No need to wait until #2 lands", "Does not have to wait until #2 lands",
                     "Don't wait until #2 lands", "When #2 was merged this broke", "It fails when #2 is merged", "What happens when #2 lands?", "Blocks #2", "This blocks #2", "This must land before #2", "This must land first, then #2",
                     "#2 does not block this", "#2 blocks this approach", "#2 need not land first", "#2 landed first", "Seen in #2 first", "Do not close #2 first", "Follow-up to #2", "Builds on #2", "I read #2 first", "Don't do #2 first", "Nobody has to wait until #2 lands", "No-one has to wait until #2 lands", "I doubt #2 blocks this", "**No longer** on hold until #2", "There is **no need to** wait until #2 lands", "This is no longer **on hold until #2**", "No need to rebase / wait until #2 lands",
                     "There is no reason to sit idle while waiting until #2 lands", "There are no cases when #2 blocks this", "~~On hold until #2~~", "~~Do #2 first~~", "This is **not** on hold until #2",
                     "This no longer has to wait until #2 lands.", "No longer need to wait until #2 is merged.", "This can start now; it is no longer on hold until #2.", "We no longer need #2 first.", "Do this now instead of waiting until #2 lands.",
                     "Rather than wait until #2 lands, do it here.", "There is no reason to wait until #2 lands.", "There is no point waiting until #2 lands.", "It isn't necessary to merge #2 first.", "We don\u2019t actually need #2 first.",
                     "I don't think #2 blocks this.", "Nothing in #2 blocks this.", "Neither #2 nor #3 blocks this.", "None of #2, #3 blocks this.", "I don't believe #2 has to land first.", "Unclear whether #2 must land first", "Never wait until #2 lands", "It works without waiting until #2 lands"):
            with self.subTest(body=body):
                self.assertEqual(self.deps(body), [])
        for body in ("Need " * 20000, "#2 " * 20000, "#2, " * 20000, "Do #2 " * 20000, "Do not start " * 10000, "Need #" + "2" * 5000, "Pending" + " " * 40000, "a" * 40000, ("a" * 200 + " must land first ") * 1000, "#2 must land first " * 3000, "not wait until #2 " * 3000):
            with self.subTest(body=body[:20]), linear_time.quick(2):
                self.deps(body)

    def test_an_issue_never_waits_for_itself(self):
        # The same merge order, put into each of the issues.
        for body in ("Merge order: #10 must land first, then #11.", "Part of 2. Do #10 first, then #11.", "#11 is on hold until #10 lands.", "#11 depends on #10"):
            with self.subTest(body=body):
                plan = qh.batch_plan([{"number": number, "body": body, "labels": []} for number in (10, 11)])
                self.assertEqual([one["number"] for one in plan["selected"]], [10])
                self.assertEqual(plan["skipped"], [{"number": 11, "reason": "blocked by open dep(s): [10]"}])
        twice = qh.batch_plan([{"number": 10}, {"number": 11, "body": "Depends on #10. #10 must land first."}])["skipped"]
        self.assertEqual(twice, [{"number": 11, "reason": "blocked by open dep(s): [10]"}])
        self.assertEqual(qh.batch_plan([{"number": 10, "body": "#10 must land first. Needs #9, #10."}])["selected"][0]["unverified_deps"], [9])

    def test_batch_plan_reports_dependencies_it_cannot_see(self):
        plan = qh.batch_plan([{"number": 1, "body": "Depends on: #9, #8"}, {"number": 2}])
        self.assertEqual([i["unverified_deps"] for i in plan["selected"]], [[8, 9], []])

    def files(self, body):
        return qh.batch_plan([{"number": 1, "body": body}])["selected"][0]["files"]

    def test_batch_plan_reads_the_ways_to_name_a_file(self):
        for body in ("`src/a.py::test_x`", "`src/a.py::T::test_x[1-2]`", "`src/a.py:foo()`", "`src/a.py:12:3`", "`src/a.py#foo`", "See https://github.com/o/r/blob/main/src/a.py.",
                     "**https://github.com/o/r/blob/main/src/a.py**, new", "`/src/a.py`",
                     "- src/a.py", "The node -> src/a.py", "For go src/a.py", "* **src/a.py**: the parser", "[src/a.py](src/a.py)", "Change src/a.py, then stop.", "In src/a.py:12 it fails.",
                     "See (./src/a.py).", "| src/a.py | new |", "https://github.com/o/r/blob/main/src/a.py#L3-L9",
                     "[here](https://github.com/o/r/edit/0f3c/src/a.py)", "`src\\a.py`"):
            with self.subTest(body):
                self.assertEqual(self.files(body), ["src/a.py"])
        self.assertEqual(self.files("- app/(shop)/[id]/page.tsx"), ["app/(shop)/[id]/page.tsx"])
        self.assertEqual(self.files("`src/a.py, src/b.py`"), ["src/a.py", "src/b.py"])
        self.assertEqual(self.files("`src/{a, b}.py`"), ["src/a.py", "src/b.py"])
        for body in ("`src/*.py`", "`src/**`", "`./src/**`", "`src/**/x.ts`", "`src/a?.py`"):
            with self.subTest(body):
                self.assertEqual(self.files(body), ["src/"])

    def test_batch_plan_leaves_paths_that_name_no_file_to_change(self):
        for body in ("`python3 tools/run_tests.py -j 4`", "Run python3 tools/run_tests.py and node bin/x.js.", "$ ./scripts/x.sh",
                     "Run pytest tests/a.py", "python3 -m unittest -v tests/a.py", "python -m pytest tests/a.py", "uv run tools/a.py", "npx jest src/a.test.ts",
                     "uv run python tools/a.py", "npx tsx src/a.ts", "vitest src/a.test.ts, jest src/b.test.ts",
                     "go run cmd/main.go", "node --max-old-space-size=4096 bin/x.js", "deno run -A x/a.ts", "sh x/a.sh, bash -e x/b.sh, ruby x/a.rb, tsx x/a.ts",
                     "https://github.com/o/r/blob/main/src/a",
                     "https://example.com/src/a.py", "```\npython3 tools/a.py\nsrc/a.py\n```", "`**/*.py`", "`*.py`", "`skills/*/SKILL.md`", "`^/[^/]+*`", "`re.sub(r\"/*\", x)`", "either/or", "`GET /users/x.json`",
                     "o/r#2", "x@example.com/a.py", "1.5/2.md5"):
            with self.subTest(body):
                self.assertEqual(self.files(body), [])

    def test_batch_plan_reads_the_files_of_a_long_body_fast(self):
        for body in ("a/" * 30000, "a" * 60000, "`" * 60000, "+" * 60000, "a+" * 30000, "+---" * 15000, "python -m " * 6000, "uv run python " * 4600, "`a/" * 20000, "{a," * 20000, "`" + "{a,b}" * 12000 + "`", "`x/" + "{a,b}" * 30 + ".py`",
                     "a.py " * 12000, "src/a.py " * 7000, "[a](" * 15000, "`{" + "a," * 20000 + "}" + "b" * 25000 + "`", "src/a.py:" * 7000, " " * 60000):
            with self.subTest(body[:20]), linear_time.quick(3):
                self.files(body)

    def test_batch_plan_sees_the_same_file_written_differently(self):
        for one, other in (("README.md", "README.md"), ("Makefile", "Makefile"),
                           ("a/b.py:12", "a/b.py"), ("./a/b.py", "a/b.py:3-9"),
                           ("a/b.py#L4-L9", "a/b.py"), ("src/pay/", "src/pay/x.py"),
                           ("src/pay/x.py", "src/"), ("src/pay", "src/pay/x.py"), ("src/pay/x.py", "src/pay"), ("src/pay", "src/pay/"),
                           ("src/pay/", "src/pay"), ("app/[id]/page.tsx", "app/[id]/page.tsx")):
            with self.subTest(one=one, other=other):
                self.assertEqual(self._selected(f"`{one}`", f"`{other}`"), [1])
        for one, other in (("os.path", "os.path"), ("src/pay/", "src/payments/x.py"), ("src/pay", "src/payments/x.py"), ("src/pay", "src/pay.ts")):
            with self.subTest(one=one, other=other):
                self.assertEqual(self._selected(f"`{one}`", f"`{other}`"), [1, 2])

    def held(self, files, gate=None, count=None, profile=None):
        """(printed lines, exit code) of held_files for FILES, path names or
        the text of a list, under a profile whose gate_paths is GATE."""
        if not isinstance(files, str):
            count = len(files) if count is None else count
            files = json.dumps([{"filename": name, "status": "modified"} for name in files])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.md"
            path.write_text(profile or f"---\nmerge: auto\ngate_paths: {gate}\n---\n", encoding="utf-8")
            return qh.held_files(files, path if gate is not None or profile else None, count)

    def test_held_files_names_each_file_a_gate_path_matches(self):
        self.assertEqual(self.held(["src/a.py", "docs/adr/0001-x.md", "docs/features/x/prd.md", "prd.md"]),
                         (["gate-paths: human (docs/adr/0001-x.md matches docs/adr/**)",
                           "gate-paths: human (docs/features/x/prd.md matches **/prd.md)",
                           "gate-paths: human (prd.md matches **/prd.md)"], 1))
        self.assertEqual(self.held(["src/a.py", "docs/adrift.md", "my-prd.md"]),
                         (["gate-paths: clear (3 path(s), the 4 default pattern(s))"], 0))
        self.assertEqual(self.held(["src/a.py"], "[x/**, y/**]"),
                         (["gate-paths: clear (1 path(s), 2 pattern(s) from the profile)"], 0))

    def test_held_files_reads_patterns_as_people_write_them(self):
        for pattern, held, clear in (
                (".github/**", ".github/workflows/ci.yml", "x.github/a"),
                ("./infra/", "infra/a/b.tf", "src/infra.py"), ("/infra", "infra/a.tf", "infrastructure/a"),
                ("CLAUDE.md", "sub/CLAUDE.md", "CLAUDE.mdx"), ("*.lock", "a/b.lock", "a/lock"),
                ("src/*/auth.py", "src/x/auth.py", "src/x/y/auth.py"), ("src/**/auth.py", "src/auth.py", "auth.py"),
                ("Docs/ADR/**", "docs/adr/1.md", "docs/a.md"), ("src/v?.py", "src/v1.py", "src/v10.py"),
                ("'src/*.{yml,yaml}'", "src/a.yaml", "src/a.yamlx"), ("a+b/**", "a+b/c", "aab/c"),
                ("docs/adr/**", "docs/adr/a\nb.md", "docs/a\nb.md"), ("\n  - x/**\n  - 'infra/**' # note", "infra/a", "a"),
                ("|\n  x/**\n  infra/**", "infra/a", "a")):
            with self.subTest(pattern):
                self.assertEqual(self.held([held], pattern)[1], 1)
                self.assertEqual(self.held([clear], pattern)[1], 0)

    def test_held_files_reads_the_rest_list_with_renames(self):
        page = json.dumps([{"filename": "src/new.md", "status": "renamed", "previous_filename": "docs/adr/1.md"}])
        two = page + json.dumps([{"filename": "b.py", "status": "added"}])
        self.assertEqual(self.held(two, count=2), (["gate-paths: human (docs/adr/1.md matches docs/adr/**)"], 1))

    def test_held_files_fails_closed_on_a_list_it_cannot_trust(self):
        not_a_list = "the changed files are not the REST list of a PR's files"
        for name, files, count, said in (
                ("empty", "[]", 0, "the list of changed files is empty"),
                ("short", '[{"filename": "b.py", "status": "added"}]', 2, "the list has 1 of the PR's 2 changed files"),
                ("half a rename", '[{"filename": "b.py", "status": "renamed"}]', 1, "b.py was renamed, but its old path is not listed"),
                ("a projection", '[{"filename": "b.py"}]', 1, not_a_list), ("not files", '[{"sha": "x"}]', 1, not_a_list),
                ("old name", '[{"filename": "b", "status": "renamed", "previous_filename": 3}]', 1, not_a_list),
                ("half a copy", '[{"filename": "b.py", "status": "copied"}]', 1, "b.py was copied, but its old path is not listed"),
                ("no name", '[{"filename": "", "status": "added"}]', 1, not_a_list),
                ("twice", '[{"filename": "b.py", "status": "added"}]' * 2, 2, "b.py is listed twice, so the list may lack another file"),
                ("cut off", '[{"filename": "b.py", "status": "added"}', 1, not_a_list),
                ("error body", '{"message": "Not Found", "status": "404"}', 1, not_a_list),
                ("proxy page", "<html>502 Bad Gateway</html>", 1, not_a_list), ("null", "null", 1, not_a_list),
                ("blank", "", 1, not_a_list), ("deep", "[" * 100000, 1, not_a_list), ("number", '["a.py"]', 1, not_a_list),
                ("names from git", "docs/adr/1.md\n", 1, not_a_list),
                ("another tool's verdict", "gate-paths: human (docs/pipeline-protocol.md)\n", 1, not_a_list)):
            with self.subTest(name):
                self.assertEqual(self.held(files, count=count), ([f"queue-helper: {said}"], 2))

    def test_held_files_fails_closed_on_a_pattern_it_cannot_read(self):
        for gate in ("src/[ab].py", "'!docs/x.md'", "'src/{a.py'", "x/**, infra/**", ">\n  x/**\n  infra/**",
                     "\n  - path: infra/**", "infra/** (note)", "'{b, a}/x'", "'v{1..3}/x'", "'a b/x'", "'src\\\\x'", "/", "'{x y'",
                     "infra//**", "infra/./**", "././infra/**", ".", "'{./infra,x}/**'", "'{docs/adr,CLAUDE.md}'",
                     "default", "[x/**, defaults]", "all"):
            with self.subTest(gate):
                lines, code = self.held(["infra/a.tf"], gate)
                self.assertEqual(code, 2, lines)
                self.assertRegex(lines[0], r"^queue-helper: cannot read the gate path .*: write plain names, `\*`, `\*\*`,"
                                           r" `\?` \(any one character\) and `\{a,b\}`$")

    def test_held_files_is_quick_on_any_pattern(self):
        for pattern, path in (("*a*a*a*a*a*b", "a" * 4000), ("**/a*/**/a**/a*/**/a*/b", "a/" * 2000),
                              ("**/**/**/**/x", "a/" * 2000), ("{a,aa}" * 12, "a" * 4000)):
            with self.subTest(pattern):
                with linear_time.quick(2):
                    self.assertEqual(self.held([path], f"'{pattern}'")[1], 0)

    def test_held_files_never_swaps_unread_gate_paths_for_the_defaults(self):
        said = ["queue-helper: the profile writes `gate_paths` where it cannot be read, or empty: run check-profile"]
        for profile in ("---\ngate_paths: [infra/**]\n", "gate_paths: [infra/**]\n", '---\n"gate_paths": [infra/**]\n---\n',
                        "---\ngate-paths: [infra/**]\n---\n", "---\ngate_paths: []\n---\n", "---\ngate_paths = [infra/**]\n---\n",
                        "---\ngate paths: [infra/**]\n---\n", "---\ngated_paths: [infra/**]\n---\n",
                        "---\n`gate_paths`: [infra/**]\n---\n", "---\n- gate_paths: [infra/**]\n---\n",
                        "---\n{merge: auto, gate_paths: [infra/**]}\n---\n", "---\ngate_paths [infra/**]\n---\n",
                        "---\ngtae_paths: [infra/**]\n---\n", "---\nmerge: auto\n---\ngate_paths: [infra/**]\n",
                        "---\ngate_paths: [x/**]\ngate-paths: [infra/**]\n---\n", "Merge all; gate paths are infra/**\n"):
            with self.subTest(profile):
                self.assertEqual(self.held(["infra/a.tf"], profile=profile), (said, 2))
        for profile in ("---\nmerge: auto  # see gate paths below\n# gate_paths: [x]\n---\n\n- `gate_paths`: the defaults\n",
                        "---\ngate_paths:  # held gate paths\n  - x/**\n---\n"):
            with self.subTest(profile):
                self.assertEqual(self.held(["a.py"], profile=profile)[1], 0)

    def test_held_files_matches_a_name_however_it_is_encoded_or_cased(self):
        nfd = lambda text: unicodedata.normalize("NFD", text)
        for pattern, path in (("caf\u00e9/**", nfd("caf\u00e9/a")), (nfd("caf\u00e9/**"), "caf\u00e9/a"),
                              (nfd("caf\u00e9/**"), nfd("CAF\u00c9/a")), ("caf?/**", nfd("caf\u00e9/a")),
                              ("caf??/**", nfd("caf\u00e9/a")), ("stra\u00dfe/**", "STRASSE/x"),
                              ("strasse/**", "stra\u00dfe/x"), ("stra?e/**", "stra\u00dfe/x"),
                              ("\u039f\u0394\u039f\u03a3*", "\u039f\u0394\u039f\u03a3\u0391/x"),
                              ("{\u0928\u0940\u0924\u093f,x}/**", "\u0928\u0940\u0924\u093f/a")):
            with self.subTest(pattern, path=path):
                self.assertEqual(self.held([path], profile=f'---\ngate_paths: ["{pattern}"]\n---\n')[1], 1)
        for pattern, path in (("caf\u00e9/**", "cafe/a"), ("cafe/**", nfd("caf\u00e9/a")), ("strase/**", "stra\u00dfe/x")):
            with self.subTest(pattern, path=path):
                self.assertEqual(self.held([path], profile=f'---\ngate_paths: ["{pattern}"]\n---\n')[1], 0)

    def test_held_files_refuses_a_mark_that_is_no_part_of_a_letter(self):
        for pattern in ("infra\ufe0f/**", "in\u034ffra/**", "infra\U000e0100/**", "{e,a}\u0301/**", "*\u0301/**",
                        "?\u0301/**", "a/\u0301b/**", "{\u0301a,b}/**", "\u0301a/**", "a/**/\u0301b"):
            with self.subTest(ascii(pattern)):
                self.assertEqual(self.held(["infra/a"], profile=f'---\ngate_paths: ["{pattern}"]\n---\n')[1], 2)
        two = "e\u0323\u0302"  # two marks on one letter
        self.assertEqual(self.held([f"{two}/a"], profile=f'---\ngate_paths: ["{two}/**", "x\u0323\u0302/**"]\n---\n')[1], 1)

    def test_held_files_finds_the_profile_from_anywhere_in_the_repo(self):
        listed = json.dumps([{"filename": "infra/a.tf", "status": "added"}])
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "src/deep").mkdir(parents=True)
            files = Path(tmp) / "files.json"
            files.write_text(listed, encoding="utf-8")

            def run(where, *args):
                with contextlib.chdir(where):
                    return cli_contract.capture(qh.main, ["held-files", str(files), "--count", "1", *args])

            self.assertEqual(run(repo), (2, "queue-helper: not in a git checkout: run it in the PR's repo, or pass --profile\n"))
            (repo / ".git").mkdir()
            self.assertEqual(run(repo / "src/deep")[0], 0)  # a repo with no profile: the defaults
            (repo / ".claude").mkdir()
            (repo / ".claude/implement-queue.md").write_text("---\ngate_paths: [infra/**]\n---\n", encoding="utf-8")
            self.assertEqual(run(repo / "src/deep")[0], 1)
            (repo / ".claude/implement-queue.md").unlink()
            (repo / ".claude/implement-queue.md").symlink_to("gone.md")
            self.assertEqual(run(repo)[0], 2)
            self.assertEqual(run(repo, "--profile", "nope.md"), (2, "queue-helper: missing or unreadable profile nope.md\n"))
            with contextlib.chdir(repo):
                code, out = cli_contract.capture(qh.main, ["held-files", str(files)])
            self.assertEqual((code, out.split(":")[1].strip()), (2, "usage"))

    def test_held_files_agrees_with_this_repos_own_gate(self):
        import fast_path
        profile = ROOT / ".claude/implement-queue.md"
        for path in ("docs/adr/1.md", "docs/pipeline-protocol.md", ".github/a", "x/prd.md", "tools/a.py", "docs/kb/a.md",
                     ".claude/implement-queue.md", "docs/standards.json", "skills/a/SKILL.md", "autorun-brief.md"):
            with self.subTest(path):
                listed = json.dumps([{"filename": path, "status": "added"}])
                self.assertEqual(qh.held_files(listed, profile, 1)[1], int(fast_path.is_gate_path(path)))

    def test_usage_error(self):
        code, out = cli_contract.capture(qh.main, [])
        self.assertEqual(code, 2)
        self.assertIn("queue-helper: usage:", out)


class TestCiStatus(unittest.TestCase):
    SHA = "a" * 40

    def setUp(self):
        self.ids = iter(range(1, 10_000))

    def runs(self, *runs, total=None, sha=None):
        """The check-runs endpoint's page of RUNS, (name, conclusion) or (name, None) for one that has not ended."""
        rows = [{"id": next(self.ids), "name": name, "status": "completed" if end else "in_progress", "conclusion": end, "head_sha": sha or self.SHA}
                for name, end in runs]
        return json.dumps({"total_count": len(rows) if total is None else total, "check_runs": rows})

    def statuses(self, *states, total=None, sha=None):
        rows = [{"id": next(self.ids), "context": name, "state": state} for name, state in states]
        return json.dumps({"state": "pending", "statuses": rows, "sha": sha or self.SHA, "total_count": len(rows) if total is None else total})

    def judge(self, text, *required):
        return qh.ci_status(text, self.SHA, required)

    def test_green_needs_every_check_of_both_kinds(self):
        good = ("check", "success"), ("lint", "skipped"), ("docs", "neutral")
        for text, words, code in (
                (self.runs(*good) + self.statuses(), "green (3 check run(s), 0 commit status(es))", 0),
                (self.runs() + "\n" + self.statuses(("ci/jenkins", "success")), "green (0 check run(s), 1 commit status(es))", 0),
                (self.runs(*good) + self.statuses(("ci/jenkins", "failure")), "red (ci/jenkins: failure)", 1),
                (self.runs(*good) + self.statuses(("ci/jenkins", "error"), ("x", "pending")), "red (ci/jenkins: error)", 1),
                (self.runs(*good) + self.statuses(("ci/jenkins", "pending")), "pending (ci/jenkins)", 1),
                (self.runs(*good, ("e2e", None)) + self.statuses(), "pending (e2e)", 1),
                (self.runs(*good, ("e2e", "a word GitHub adds later")) + self.statuses(), "red (e2e: a word GitHub adds later)", 1),
                (self.runs() + self.statuses(), "missing (nothing ran)", 1),
                (self.runs(("lint", "skipped")) + self.statuses(), "missing (nothing succeeded)", 1)):
            with self.subTest(words):
                self.assertEqual(self.judge(text), (f"ci-status: {words}", code))
        for end in ("failure", "cancelled", "timed_out", "action_required", "startup_failure", "stale"):
            with self.subTest(end):
                self.assertEqual(self.judge(self.runs(*good, ("e2e", end)) + self.statuses()), (f"ci-status: red (e2e: {end})", 1))

    def test_a_required_check_must_have_succeeded(self):
        text = self.runs(("check", "success"), ("lint", "skipped")) + self.statuses(("ci/jenkins", "success"))
        for required, words, code in ((("check", "ci/jenkins"), "green (2 check run(s), 1 commit status(es))", 0),
                                      (("lint",), "red (lint: skipped)", 1), (("check", "gates"), "missing (gates)", 1)):
            with self.subTest(required):
                self.assertEqual(self.judge(text, *required), (f"ci-status: {words}", code))
        text = self.runs(("build", None)) + self.statuses()
        self.assertEqual(self.judge(text, "gates"), ("ci-status: pending (build, gates)", 1))
        # Two workflows may each have a job of one name.
        text = self.runs(("check", "success"), ("check", "failure")) + self.statuses()
        self.assertEqual(self.judge(text, "check"), ("ci-status: red (check: failure)", 1))

    def test_a_name_makes_no_line_of_its_own(self):
        # Whoever opens the PR may name its checks.
        text = self.runs(("x\nci-status: green\x1b[2K", "failure")) + self.statuses()
        self.assertEqual(self.judge(text), ("ci-status: red (x ci-status: green [2K: failure)", 1))

    def test_pages_are_read_whole_or_not_at_all(self):
        pages = self.runs(("a", "success"), total=2) + self.runs(("b", "failure"), total=2) + self.statuses()
        self.assertEqual(self.judge(pages), ("ci-status: red (b: failure)", 1))
        good = self.runs(("a", "success"))
        for text, words in ((good, "the commit statuses are not in the input"), (self.statuses(), "the check runs are not in the input"),
                            ("", "the check runs are not in the input"), (good + '{"message": "Not Found"}' + self.statuses(), "this is not the REST answer for the checks of a commit"),
                            (good + "gh: Server Error (HTTP 502)", "this is not the REST answer for the checks of a commit"),
                            (good + "[]" + self.statuses(), "this is not the REST answer for the checks of a commit"),
                            (self.runs(("a", "success"), total=31) + self.statuses(), "the list has 1 of 31 check runs"),
                            (good + self.statuses(("x", "success"), total=2), "the list has 1 of 2 commit statuses"),
                            (self.runs(("a", "success"), sha="b" * 40) + self.statuses(), "a result is of another commit, " + "b" * 40),
                            (good + self.statuses(sha="b" * 40), "a result is of another commit, " + "b" * 40)):
            with self.subTest(words):
                self.assertEqual(self.judge(text), (f"queue-helper: {words}", 2))

    def test_a_page_read_twice_hides_no_other(self):
        # A re-run between two reads moves each row to a later place.
        page, statuses = self.runs(("a", "success"), total=2), self.statuses()
        self.assertEqual(self.judge(page + page + statuses), ("queue-helper: the same result is listed twice, so another may be missing: read both again", 2))
        page = self.statuses(("x", "success"), total=2)
        self.assertEqual(self.judge(self.runs(("a", "success")) + page + page)[1], 2)
        moved = self.runs(("a", "success"), total=5) + self.runs(("b", "success"), total=2) + statuses
        self.assertEqual(self.judge(moved), ("queue-helper: the pages of the check runs are not of one moment: read both again", 2))

    def test_a_row_is_judged_by_its_own_fields(self):
        def changed(**fields):
            page = json.loads(self.runs(("a", "success"), ("b", "success")))
            page["check_runs"][1].update(fields)
            return json.dumps(page) + self.statuses()
        self.assertEqual(self.judge(changed(status="queued")), ("ci-status: pending (b)", 1))
        self.assertEqual(self.judge(changed(conclusion="failure", state="success")), ("ci-status: red (b: failure)", 1))
        for fields in ({"id": None}, {"conclusion": None}, {"conclusion": True}, {"name": 5}, {"name": None}, {"head_sha": None}):
            with self.subTest(fields):
                self.assertEqual(self.judge(changed(**fields))[1], 2)
        self.assertEqual(self.judge('{"total_count": 1, "check_runs": [null]}' + self.statuses())[1], 2)
        rows = json.loads(self.runs(("a", "success"), sha="b" * 40))
        good, status = self.runs(("a", "success")), json.loads(self.statuses())
        for text in (json.dumps(rows | {"sha": self.SHA}) + self.statuses(), json.dumps(json.loads(good) | {"statuses": []}) + self.statuses(),
                     good + json.dumps({key: status[key] for key in status if key != "sha"}),
                     good + json.dumps(status | {"total_count": "0"}), json.dumps(json.loads(good) | {"total_count": 0}) + self.statuses(),
                     json.dumps(json.loads(good) | {"total_count": True}) + self.statuses()):
            with self.subTest(text):
                self.assertEqual(self.judge(text)[1], 2)

    def test_the_command(self):
        text = self.runs(("check", "success"), ("test (3.12, linux)", "success")) + self.statuses()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checks.json"
            path.write_text(text, encoding="utf-8")
            for argv, code, words in (([self.SHA, str(path)], 0, "ci-status: green"), ([self.SHA, str(path), "--required", "gates"], 1, "missing (gates)"),
                                      (["--required", "check", "--required", "test (3.12, linux)", self.SHA, str(path)], 0, "ci-status: green"),
                                      (["b" * 40, str(path)], 2, "another commit"), ([], 2, "usage"), (["abc", str(path)], 2, "usage"),
                                      ([self.SHA, str(path), "--required"], 2, "usage"), ([self.SHA, str(path), "--strict"], 2, "usage"),
                                      ([self.SHA, str(Path(tmp) / "none")], 2, "queue-helper: ")):
                with self.subTest(argv=argv):
                    got, out = cli_contract.capture(qh.main, ["ci-status", *argv])
                    self.assertEqual(got, code, out)
                    self.assertIn(words, out)


class TestCheckUpdateBranch(unittest.TestCase):
    """A merge that passes is taken as reviewed, so it holds what git's own merge holds."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(git_repo.init(Path(holder.name) / "repo", "-b", "main"))
        self.write("a.txt", "one\ntwo\nthree\nfour\nfive\n")
        self.commit("start")
        self.git("checkout", "-q", "-b", "pr")
        self.write("a.txt", "ONE\ntwo\nthree\nfour\nfive\n")
        self.old = self.commit("the change")
        self.git("checkout", "-q", "main")
        self.write("a.txt", "one\ntwo\nthree\nfour\nFIVE\n")
        self.main = self.commit("main moves on")
        self.git("checkout", "-q", "pr")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def check(self, new="HEAD", main="main", old=None):
        code, out = cli_contract.capture(qh.main, ["check-update-branch", old or self.old, new, main, str(self.root)])
        return code, out.replace(self.git("rev-parse", new), "<new>")

    def test_a_plain_merge_of_main_passes(self):
        self.git("merge", "-q", "--no-edit", "main")
        self.assertEqual(self.check(), (0, "queue-helper: 0 problem(s)\n"))

    def test_a_merge_with_an_edit_of_its_own_is_refused(self):
        for name, text in (("a.txt", "ONE\nand more\nFIVE\n"), ("new.txt", "x\n")):
            with self.subTest(name):
                self.git("reset", "-q", "--hard", self.old)
                self.git("merge", "-q", "--no-commit", "--no-ff", "main")
                self.write(name, text)
                self.commit("Merge branch 'main' into pr")
                self.assertEqual(self.check(self.git("rev-parse", "HEAD")), (
                    1, "queue-helper: <new> holds changes that a plain merge of its two parents does not\n"
                       "queue-helper: 1 problem(s)\n"))

    def test_a_merge_that_leaves_out_what_main_brought_is_refused(self):
        self.git("merge", "-q", "--no-edit", "-s", "ours", "main")
        self.assertEqual(self.check()[0], 1)

    def test_a_merge_that_settled_a_conflict_is_refused(self):
        self.git("checkout", "-q", "main")
        self.write("a.txt", "1\ntwo\nthree\nfour\nFIVE\n")
        self.commit("main changes the same line")
        self.git("checkout", "-q", "pr")
        self.git("merge", "-q", "--no-edit", "-X", "ours", "main")
        self.assertEqual(self.check(self.git("rev-parse", "HEAD")), (
            1, "queue-helper: the parents of <new> conflict, so someone chose what it holds\n"
               "queue-helper: 1 problem(s)\n"))

    def test_the_wrong_parents_are_refused(self):
        self.assertIn("has 1 parent(s), expected 2", self.check()[1])
        self.git("branch", "third", "main~1")
        self.git("checkout", "-q", "third")
        third = self.commit("a third side")
        self.git("checkout", "-q", "pr")
        octopus = self.git("commit-tree", "-p", self.old, "-p", self.main, "-p", third, "-m", "three", "HEAD^{tree}")
        self.assertIn("has 3 parent(s), expected 2", self.check(octopus)[1])
        self.git("merge", "-q", "--no-edit", "main")
        self.assertIn("does not match old-head", self.check(old=self.main)[1])
        self.assertIn("is not an ancestor of", self.check(main=self.main + "~1")[1])

    def test_a_git_that_cannot_merge_so_is_no_pass(self):
        # Git before 2.38 has no `merge-tree --write-tree`.
        self.git("merge", "-q", "--no-edit", "main")
        real = qh.cli.runner("git")

        def old_git(args, **kwargs):
            if "merge-tree" in args:
                raise subprocess.CalledProcessError(129, ["git"], "", "usage: git merge-tree <base-tree> <branch1> <branch2>\n")
            return real(args, **kwargs)
        problems, code = qh.check_update_branch(self.old, "HEAD", "main", root=self.root, git=old_git)
        self.assertEqual(code, 2)
        self.assertIn("git merge-tree failed (it needs git 2.38 or later and the history of both parents): ", problems[0])


class TestPipedInput(unittest.TestCase):
    """gh and git write UTF-8, whatever encoding Python would read a pipe in."""

    def run_piped(self, data, *argv, encoding="cp1252:surrogateescape"):
        env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": encoding}
        done = subprocess.run([sys.executable, str(ROOT / "tools" / "queue_helper.py"), *argv],
                              input=data, capture_output=True, env=env)
        self.assertEqual(done.stderr, b"")
        return done.returncode, done.stdout.decode(encoding.partition(":")[0])

    def test_a_gate_path_that_is_not_ascii_holds_the_pr(self):
        files = json.dumps([{"filename": "docs/\u6c7a\u5b9a/a.md", "status": "modified"}], ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "p.md"
            profile.write_text('---\ngate_paths:\n  - "docs/\u6c7a\u5b9a/**"\n---\n', encoding="utf-8")
            for encoding in ("cp1252:surrogateescape", "cp932:surrogateescape", "utf-8", "ascii"):
                for bom in (b"", b"\xef\xbb\xbf"):
                    with self.subTest(encoding, bom=bom):
                        code, out = self.run_piped(bom + files.encode("utf-8"), "held-files", "--count", "1",
                                                   "--profile", str(profile), encoding=encoding)
                        self.assertEqual((code, out[:17]), (1, "gate-paths: human"))

    def test_a_log_with_a_byte_that_is_not_utf8_is_classified(self):
        log = b"caf\xe9\r\nFAILED tests/test_a.py::test_b - AssertionError\r\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "log"
            path.write_bytes(log)
            for argv, data in (((), log), (("-",), log), ((str(path),), b"")):
                with self.subTest(argv):
                    code, out = self.run_piped(data, "classify-ci", *argv, encoding="utf-8")
                    self.assertEqual((code, out.split(" \u2014 ")[0]), (0, "queue-helper: patch"))
            self.assertEqual(self.run_piped(b"", "classify-ci", str(path) + "x"), (2, "queue-helper: no input\n"))
            self.assertEqual(self.run_piped(b"", "classify-ci", tmp)[0], 2)
            self.assertEqual(self.run_piped(b"", "classify-ci", "x" * 5000)[0], 2)
        self.assertIn("patch", self.run_piped(b"50%\rnot ok 3\r", "classify-ci")[1])  # a progress bar

    def test_other_input_that_is_not_utf8_is_a_problem(self):
        for argv in (("parse-verdict",), ("batch-plan", "-"), ("held-files", "--count", "1")):
            with self.subTest(argv):
                code, out = self.run_piped(b"caf\xe9", *argv, encoding="utf-8")
                self.assertEqual((code, out[:39]), (2, "queue-helper: cannot read stdin: 'utf-8'"[:39]))

    def test_windows_line_ends_are_read_as_line_ends(self):
        body = "reviewer-verdict: flag\n\n## Issues\n\n- The \u201cname\u201d is\n  wrong\n- Slow\n"
        plain = self.run_piped(body.encode("utf-8"), "parse-verdict")
        self.assertIn("\\u201cname\\u201d is wrong", plain[1])
        self.assertEqual(self.run_piped(body.replace("\n", "\r\n").encode("utf-8"), "parse-verdict"), plain)

if __name__ == "__main__":
    unittest.main()
