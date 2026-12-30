#!/usr/bin/env python3
"""factory: the one front door over the root tools' CLI legs
(issue #237). Every root module that carries a CLI is invoked by
filename; this is the index that did not exist and a dispatcher over the
mains that already do. How many there are is VERBS' to say and
`factory.py help` prints them — a number written here would be a second
owner, and the one that used to be here drifted three behind.

A ROUTER, NOT A SEAM: every verb delegates to a module's main() and the
router owns no knowledge of its own. The verb IS the module's name
(underscores hyphenated) — one vocabulary, not two; the index line IS
the module's own docstring summary sentence, read at print time; and
tests/test_factory_cli.py pins the verb table to a mechanical scan of
the CLI-bearing root modules, so adding or retiring a tool breaks the
build until the table follows. Any logic that landed here would be logic
that stopped being testable where it lives now.

  python3 tools/factory.py <verb> [args...]   delegate: args pass through
                                        verbatim (`factory.py gates
                                        --selftest` is `gates.py
                                        --selftest`)
  python3 tools/factory.py help               the verb index
  python3 tools/factory.py schema <verb>      JSON Schema Draft-2020-12 descriptor

Verbs whose main() takes no arguments (lint) refuse extras
rather than dropping them silently.
`cli.py` is the external-CLI/harness-IO seam (ADR-0037/0040/0042), which
is why this file is not called that.
"""
import importlib
import json
import re
import sys

# verb -> (module, calling convention). Pinned derived, never grown by
# hand alone: test_factory_cli asserts one verb per CLI-bearing root
# module and that each verb is its module's name. Conventions: "argv"
# mains take argv[1:]-shaped args, "bare" mains have no argv slot at all
# — a main whose slot merely carries a default must still be routed
# "argv", or calling it bare leaves it reading THIS process's sys.argv.
VERBS = {
    "adr-status": ("adr_status", "argv"),
    "assembly-line": ("assembly_line", "argv"),
    "automate-scan": ("automate_scan", "argv"),
    "board": ("board", "argv"),
    "decompose-grade": ("decompose_grade", "argv"),
    "decompose-lessons": ("decompose_lessons", "argv"),
    "decompose-signals": ("decompose_signals", "argv"),
    "doctor": ("doctor", "argv"),
    "eval-append-only": ("eval_append_only", "argv"),
    "eval-trends": ("eval_trends", "argv"),
    "fast-path": ("fast_path", "argv"),
    "goal-metrics": ("goal_metrics", "argv"),
    "kb": ("kb", "argv"),
    "launch-demo": ("launch_demo", "argv"),
    "lean-markers": ("lean_markers", "argv"),
    "lint": ("lint", "bare"),
    "md-claims": ("md_claims", "argv"),
    "npx-bundle": ("npx_bundle", "argv"),
    "one-owner": ("one_owner", "argv"),
    "permission-canary": ("permission_canary", "argv"),
    "pipeline": ("pipeline", "argv"),
    "prisma-inspect": ("prisma_inspect", "argv"),
    "queue-helper": ("queue_helper", "argv"),
    "reap-worktrees": ("reap_worktrees", "argv"),
    "release-due": ("release_due", "argv"),
    "review-preflight": ("review_preflight", "argv"),
    "reviewer-verdict": ("reviewer_verdict", "argv"),
    "run-tests": ("run_tests", "argv"),
    "spec-lint": ("spec_lint", "argv"),
    "svg-check": ("svg_check", "argv"),
    "test-canary": ("test_canary", "argv"),
    "trace": ("trace", "argv"),
    "trigger-eval": ("trigger_eval", "argv"),
    "ui-audit": ("ui_audit", "argv"),
    "voice-grade": ("voice_grade", "argv"),
    "worker-context": ("worker_context", "argv"),
}


# A provenance parenthetical — (PRD-0001; ADR-0032 ...), (feature:x),
# (faster-sdlc #903) — which the index drops: it says where a tool came
# from, not what it does.
_CITATION = re.compile(r"\s*\((?=[^()]*(?:ADR-|PRD-|WO-|feature:|#\d))[^()]*\)")
_SENTENCE = re.compile(r"(.+?\.)(?:\s|$)")
SUMMARY_LIMIT = 100


def summary(doc, names):
    """A docstring's index line: the first sentence of its first
    paragraph (not its first physical line, which wraps mid-phrase),
    citations dropped, a leading `<name>: ` that repeats the verb or
    module dropped, and anything still over SUMMARY_LIMIT cut at its
    first ` — ` clause, else at a word with an ellipsis."""
    paragraph = []
    for line in (doc or "").strip().splitlines():
        if not line.strip():
            break
        paragraph.append(line.strip())
    text = _CITATION.sub("", " ".join(paragraph))
    found = _SENTENCE.match(text)
    line = found.group(1) if found else text
    for name in names:
        for sep in (": ", " — ", " - "):
            if line.lower().startswith(name.lower() + sep):
                line = line[len(name) + len(sep):]
                break
    if len(line) > SUMMARY_LIMIT and " — " in line:
        line = line.split(" — ")[0].rstrip(" ,;:") + "."
    if len(line) > SUMMARY_LIMIT:
        line = line[:SUMMARY_LIMIT].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return line[:1].upper() + line[1:]


_FLAG = re.compile(r"(?<![A-Za-z0-9-])(--[A-Za-z0-9][A-Za-z0-9-]*|-[A-Za-z])(?=$|[\s=,\[\]|)])")
_SUBCMD_PIPE = re.compile(r"\b([a-z][a-z0-9-]*(?:\|[a-z][a-z0-9-]*)+)\b")
_POSITIONAL = re.compile(r"(?:<[A-Za-z0-9_./|-]+>|\[[A-Za-z0-9_./|-]+\])")


def _extract_usage(verb, module, style):
    if style == "bare":
        return f"python3 tools/factory.py {verb} (takes no arguments)"
    usage = getattr(module, "USAGE", None)
    if isinstance(usage, str) and usage.strip():
        return usage.strip().splitlines()[0].strip()
    for text in (getattr(module.main, "__doc__", None), module.__doc__):
        for raw in (text or "").splitlines():
            line = raw.strip().strip("`")
            if line.lower().startswith(("usage:", "python3 tools/")):
                return line
    return f"python3 tools/factory.py {verb} [args...]"


def schema(verb):
    """Derive a JSON Schema Draft-2020-12 descriptor for `verb` directly
    from its module's existing metadata without duplicating USAGE owners."""
    module_name, style = VERBS[verb]
    module = importlib.import_module(module_name)
    usage = _extract_usage(verb, module, style)
    if style == "bare":
        flags = []
        subcommands = []
        positionals = []
    else:
        source_text = "\n".join(
            part for part in (usage, getattr(module.main, "__doc__", None) or "")
            if part
        )
        flags = sorted({m.group(1) for m in _FLAG.finditer(source_text)})
        subcommands = []
        seen_sub = set()
        for match in _SUBCMD_PIPE.finditer(usage):
            for tok in match.group(1).split("|"):
                if tok not in seen_sub:
                    seen_sub.add(tok)
                    subcommands.append(tok)
        positionals = []
        seen_pos = set()
        for match in _POSITIONAL.finditer(usage):
            tok = match.group(0)
            if tok not in seen_pos and not tok.startswith("[-"):
                seen_pos.add(tok)
                positionals.append(tok)
    subcmd_prop = (
        {"type": "string", "enum": subcommands}
        if subcommands
        else {"type": "string"}
    )
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"factory.py {verb}",
        "type": "object",
        "description": summary(module.__doc__, (verb, module_name, f"{module_name}.py")),
        "properties": {
            "subcommand": subcmd_prop,
            "args": {"type": "array", "items": {"type": "string"}, "examples": positionals},
            "flags": {"type": "array", "items": {"type": "string", "enum": flags}} if flags else {"type": "array", "items": {"type": "string"}},
        },
        "x-verb": verb,
        "x-module": module_name,
        "x-style": style,
        "x-usage": usage,
        "x-json-output": "--json" in flags,
        "x-exit-codes": {
            "0": "clean / success",
            "1": "findings / check failed",
            "2": "usage or input error",
        },
    }


def index():
    """The verb index, each line the module's own docstring summary
    (summary()) — read from the module at print time, never restated
    here where it would drift."""
    width = max(len(verb) for verb in VERBS)
    lines = ["the factory's tools, one verb each:", ""]
    for verb, (module_name, _) in sorted(VERBS.items()):
        doc = importlib.import_module(module_name).__doc__
        line = summary(doc, (verb, module_name, f"{module_name}.py"))
        lines.append(f"  {verb:<{width}}  {line}".rstrip())
    lines += ["", "python3 tools/factory.py <verb> [args...] — args pass"
              " through verbatim",
              "python3 tools/factory.py schema <verb> — JSON Schema descriptor"]
    return "\n".join(lines)


def main(argv):
    if not argv:
        print(__doc__.strip())
        return 2
    verb, rest = argv[0], argv[1:]
    if verb in ("help", "--help", "-h"):
        print(index())
        return 0
    if verb == "schema":
        if rest in (["-h"], ["--help"]):
            print("usage: python3 tools/factory.py schema <verb>")
            return 0
        if len(rest) != 1:
            print("usage: python3 tools/factory.py schema <verb>")
            return 2
        target = rest[0]
        if target not in VERBS:
            print(f"factory: unknown verb {target!r} — `python3 tools/factory.py"
                  " help` lists what exists")
            return 2
        print(json.dumps(schema(target), indent=2))
        return 0
    if verb not in VERBS:
        print(f"factory: unknown verb {verb!r} — `python3 tools/factory.py"
              " help` lists what exists")
        return 2
    module_name, style = VERBS[verb]
    module = importlib.import_module(module_name)
    if style == "bare":
        if rest in (["-h"], ["--help"]):
            print(f"usage: python3 tools/factory.py {verb} (takes no arguments)")
            return 0
        if rest:
            print(f"factory: {verb} takes no arguments"
                  f" (got {' '.join(rest)!r})")
            return 2
        return module.main()
    return module.main(rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
