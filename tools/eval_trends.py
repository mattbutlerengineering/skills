#!/usr/bin/env python3
"""eval-trends: a read-only view of eval pass-rate trends over recorded history.

Reads the eval records the repo already holds (evals/results/ and
plugin-evals/records/), groups the records that are comparable (same
suite, same case set), and prints per-surface pass-rate trends with a
Wilson 95 percent interval, cost per pass where a record carries one,
and a REFUSED line wherever the records cannot support a trend claim
(ADR-0115; the run is docs/features/eval-trends/).

READ-ONLY, FREE AND LOCAL. It reads every record, writes nothing, and
calls no model, no CLI and no network. NOT A GATE: a
refusal is data and exits 0. Descriptive only: an interval comparison is
not a significance test, and a trend line is never a claim that an eval
improved.
"""
import datetime
import hashlib
import json
import math
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

from cli import finite, read_file, report
from eval_schema import HARNESSES, parse_results_stem

LABEL = "eval-trends"
SURFACES = ("trigger", "charter", "output", "plugin", "decompose-signals")
NOTE = "docs/research/eval-quality-metrics-2026-10-21.md"
USAGE = ("python3 tools/eval_trends.py [<repo-root>] | "
         "--compare <A> <B> [--bootstrap-iters N] [--seed S] [--json]")
HEADER = (f"{LABEL}: descriptive only; a REFUSED line means the records "
          "cannot support a trend claim, not that nothing changed")
NOT_COMPUTED = (f"{LABEL}: not computed from any record: judge drift, "
                f"contamination, saturation, flake rate; see {NOTE}")
SIGNALS_REFUSED = (f"{LABEL}: REFUSED decompose-signals: not an eval run: "
                   "records re-measure one git history; no trend claim")
OVERLAP = ("intervals overlap: not distinguishable "
           "(descriptive, not a significance test)")
SEPARATE = ("intervals do not overlap "
            "(descriptive, not a significance test)")
# one-owner: kb.ISO_DATE (ADR-0061) — independent tool; sharing a one-line date regex adds unnecessary coupling
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PLUGIN_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}(?:-(?:[2-9]|[1-9]\d+))?$")

# A trend needs at least MIN_DAYS distinct days and MIN_CASES cases in every
# record of the group. A convention, chosen with the Wilson arithmetic in
# docs/features/eval-trends/architecture.md; the research note argues it.
MIN_CASES = 30
MIN_DAYS = 2
MIN_RECORDS = 2
Z = 1.96

# A record above this many bytes is refused unread. Measured 2026-10-22:
# the largest real record anywhere (evals/results, plugin-evals/records,
# tests/fixtures/eval_trends_2026_10_21) is 70,641 bytes; 4 MiB is about
# 59x that, so no real record nears it and a runaway file never loads whole.
MAX_RECORD_BYTES = 4 * 1024 * 1024


def wilson(hits, n):
    """The 95 percent Wilson score interval for hits of n, as fractions."""
    p = hits / n
    scale = 1 + Z * Z / n
    centre = (p + Z * Z / (2 * n)) / scale
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / scale
    return max(0.0, centre - half), min(1.0, centre + half)


def day_interval(rows):
    """[min lower, max upper] over the Wilson intervals of one day's rows.

    The hull, not a pooled interval: reruns share cases, so pooling would
    shrink the interval as if n had grown."""
    intervals = [wilson(r["hits"], r["n"]) for r in rows]
    return min(lo for lo, _ in intervals), max(hi for _, hi in intervals)


def cost_per_pass(rows):
    """Summed costUsd over summed passed cases to four decimals, or None
    when any row carries no cost or no case passed (the line is refused)."""
    if any(r["cost"] is None for r in rows):
        return None
    passed = sum(r["hits"] for r in rows)
    if passed == 0:
        return None
    return round(sum(r["cost"] for r in rows) / passed, 4)


def _case_key(case):
    """A sort key that cannot raise: ids may mix ints and strings
    (eval_schema.valid_id allows both), and comparing them raised
    TypeError. All-string tuples keep their plain order."""
    return tuple((isinstance(x, int), x if isinstance(x, str) else repr(x))
                 for x in case)


def case_set_hex(case_set):
    """The first 8 hex of a sha256 of the sorted case tuples: a label for
    printing, never the identity groups rely on (they key on the tuples)."""
    return hashlib.sha256(
        repr(tuple(sorted(case_set, key=_case_key))).encode("utf-8")
    ).hexdigest()[:8]


_ORDER = re.compile(r"\d{4}-\d{2}-\d{2}(?:-(\d+))?(?:\.json)?$")


def _order(file):
    """A file's place among same-day collisions: the unsuffixed name is
    first, then -2, -3 ... (plain string order puts -2 before the bare
    name, since - sorts before .)."""
    match = _ORDER.search(file)
    return int(match[1]) if match and match[1] else 1


def group_rows(rows):
    """{(suite, case_set): rows ordered by (day, collision order, file)}
    for one surface."""
    groups = defaultdict(list)
    for r in rows:
        groups[(r["suite"], r["case_set"])].append(r)
    return {key: sorted(members, key=lambda r: (r["day"], _order(r["file"]), r["file"]))
            for key, members in groups.items()}


def _group_state(members):
    """(state, reason) shared by the records of one group of 2 or more."""
    if len({r["day"] for r in members}) < MIN_DAYS:
        return "same-day", None
    if any(r["n"] < MIN_CASES for r in members):
        return "small", None
    return "trend", None


def _single_reason(key, groups):
    """Why a lone record has no partner: another group shares its suite
    but not its case set, or no other group shares its suite."""
    suite = key[0]
    return ("case sets differ"
            if any(other[0] == suite and other != key for other in groups)
            else "different suites")


def classify(rows):
    """Every row of one surface with exactly one state and reason added,
    in input order, as new dicts (the input is never mutated).

    too few records: the surface holds fewer than 2 rows. single: its
    group holds one record (reason: case sets differ | different suites).
    same-day: its group spans one day. small: it spans MIN_DAYS or more
    but some record has fewer than MIN_CASES cases. trend: otherwise."""
    groups = group_rows(rows)
    out = []
    for r in rows:
        key = (r["suite"], r["case_set"])
        if len(rows) < 2:
            state, reason = "too few records", None
        elif len(groups[key]) == 1:
            state, reason = "single", _single_reason(key, groups)
        else:
            state, reason = _group_state(groups[key])
        out.append({**r, "state": state, "reason": reason})
    return out


class RecordError(Exception):
    """One record is malformed; the message is the reason in its problem."""


def _need(data, key, kind):
    """data[key] when present and an instance of kind, else RecordError."""
    if key not in data:
        raise RecordError(f"missing field {key}")
    if not isinstance(data[key], kind) or (
            isinstance(data[key], bool) and kind is int):
        raise RecordError(f"malformed field {key}")
    return data[key]


def _day(text, key):
    """The YYYY-MM-DD day a date or timestamp field opens with, which
    must be a real calendar day."""
    if not isinstance(text, str) or not DAY.match(text[:10]) \
            or len(text) < 10:
        raise RecordError(f"malformed field {key}")
    try:
        datetime.date.fromisoformat(text[:10])
    except ValueError:
        raise RecordError(f"malformed field {key}") from None
    return text[:10]


def _named_day(text, key, name_day):
    """_day, and the day must be the one the file's name carries: a
    record the name dates differently is not read, so it cannot move
    between days (or into a same-day group) by its content alone."""
    day = _day(text, key)
    if day != name_day:
        raise RecordError(f"{key} disagrees with its name")
    return day


def _entries(data, key, fields):
    """The list data[key], each entry an object holding every field."""
    entries = _need(data, key, list)
    for entry in entries:
        if not isinstance(entry, dict) \
                or any(field not in entry for field in fields):
            raise RecordError(f"malformed field {key}")
    return entries


def _trigger_row(rel, data):
    """The row for one trigger record, or RecordError."""
    parsed = parse_results_stem(rel.stem)
    if parsed is None or parsed[0] != "trigger":
        raise RecordError("name fits no results grammar")
    harness = parsed[1] or HARNESSES[0]  # the unmarked primary harness
    if data.get("harness", harness) != harness:
        raise RecordError(
            f"harness {data['harness']!r} disagrees with its name")
    day = _named_day(_need(data, "date", str), "date", parsed[2])
    results = _entries(data, "results", ("id", "expected", "query", "pass"))
    summary = _need(data, "summary", dict)
    if not all(isinstance(r["pass"], bool) for r in results):
        raise RecordError("malformed field results")
    hits = sum(1 for r in results if r["pass"])
    if summary.get("total") != len(results) \
            or summary.get("passed") != hits:
        raise RecordError("summary disagrees with its results")
    if summary.get("errors", 0):
        raise RecordError(f"records {summary['errors']} error(s)")
    case_set = tuple(sorted(((r["id"], r["expected"], r["query"])
                             for r in results), key=_case_key))
    suite = (harness, data.get("model"), data.get("runs_per_query"),
             data.get("threshold"))
    return {"surface": "trigger", "file": rel.name, "day": day,
            "suite": suite, "case_set": case_set, "n": len(results),
            "hits": hits, "cost": None}


def _charter_row(rel, data):
    """The row for one charter record: a control run's metric is the
    count of `sensitive` verdicts, a charter's guard noticing its own
    removal, never a pass rate; a plain replay's is its passing cases."""
    parsed = parse_results_stem(rel.stem)
    if parsed is None or parsed[0] != "charter":
        raise RecordError("name fits no results grammar")
    day = _named_day(_need(data, "date", str), "date", parsed[2])
    # a plain replay (run_suite output) carries no arm and no verdicts;
    # its hits are the cases that passed
    arm = _need(data, "arm", str) if "arm" in data else "replay"
    charters = _need(data, "charters", dict)
    metric = "verdict" if "arm" in data else "pass"
    results = _entries(data, "results", ("id", "role", metric))
    suite = (arm, data.get("model"), tuple(sorted(charters.items())))
    return {"surface": "charter", "file": rel.name, "day": day,
            "suite": suite,
            "case_set": tuple(sorted(((r["id"], r["role"]) for r in results),
                                     key=_case_key)),
            "n": len(results),
            "hits": sum(1 for r in results
                        if (r["verdict"] == "sensitive" if "arm" in data
                            else r["pass"])),
            "cost": None}


def _output_row(rel, data):
    """The row for one output grading: the slug and date come from the
    directory name, through the one results-name parser."""
    parsed = parse_results_stem(rel.parent.name)
    if parsed is None or parsed[0] != "output":
        raise RecordError("name fits no results grammar")
    expectations = _entries(data, "expectations", ("text", "passed"))
    summary = _need(data, "summary", dict)
    if not all(isinstance(e["passed"], bool) for e in expectations):
        raise RecordError("malformed field expectations")
    hits = sum(1 for e in expectations if e["passed"])
    if summary.get("total") != len(expectations) \
            or summary.get("passed") != hits:
        raise RecordError("summary disagrees with its results")
    return {"surface": "output", "file": rel.parent.name,
            "day": _day(parsed[2], "name"),
            "suite": (parsed[4],),
            "case_set": tuple(sorted((e["text"],) for e in expectations)),
            "n": len(expectations), "hits": hits, "cost": None}


def _plugin_case(case):
    """One plugin case as (name, prompt, graders' (name, markdown))."""
    graders = case["graders"]
    if not isinstance(graders, list) or any(
            not isinstance(g, dict) or "name" not in g for g in graders):
        raise RecordError("malformed field cases")
    return (case["name"], case["promptMarkdown"],
            tuple(sorted((g["name"], g.get("graderMarkdown") or "")
                         for g in graders)))


def _plugin_row(rel, data):
    """The row for one plugin-eval record. Cost is the recorded
    top-level costUsd, never summed across fields, decomposed or
    estimated."""
    if data.get("partial") is True:
        raise RecordError("is partial")
    if not PLUGIN_NAME.match(rel.stem):
        raise RecordError("name fits no results grammar")
    day = _named_day(_need(data, "startedAt", str), "startedAt",
                     rel.stem[:10])  # plugin records are named <date>[-N]
    suite = _need(data, "suite", dict)
    tags = _need(suite, "tagFilters", list)
    cases = _entries(data, "cases", ("name", "promptMarkdown", "graders"))
    aggregates = _need(data, "aggregates", dict)
    n, hits = _need(aggregates, "casesTotal", int), \
        _need(aggregates, "casesPassed", int)
    if n != len(cases) or not 0 <= hits <= n:
        raise RecordError("aggregates disagree with its cases")
    cost = data.get("costUsd")
    if cost is not None and (isinstance(cost, bool)
                             or not isinstance(cost, (int, float))
                             or not finite(cost) or cost < 0):
        raise RecordError("malformed field costUsd")
    return {"surface": "plugin", "file": rel.name, "day": day,
            "suite": (tuple(sorted(tags)), suite.get("ablation"),
                      suite.get("modelOverride"), suite.get("judgeModel"),
                      suite.get("threshold")),
            "case_set": tuple(sorted(_plugin_case(c) for c in cases)),
            "n": n, "hits": hits, "cost": cost}


def _signals_row(rel, data):
    """The inventory-only row for one decompose-signals record: its
    aggregates re-measure one git history at a head, not an eval case
    set, so it carries a day and nothing to compare."""
    parsed = parse_results_stem(rel.stem)
    if parsed is None or parsed[0] != "decompose-signals":
        raise RecordError("name fits no results grammar")
    return {"surface": "decompose-signals", "file": rel.name,
            "day": _named_day(_need(data, "date", str), "date", parsed[2]),
            "suite": None,
            "case_set": None, "n": None, "hits": None, "cost": None}


def measured(rows):
    """The rows that are eval runs: everything but the inventory-only
    surface. Only these may reach classify."""
    return [r for r in rows if r["surface"] != "decompose-signals"]


def _refusal(root, rel):
    """Why the record at root/rel is not read (a symlink, a symlinked
    directory below the root, or a file above MAX_RECORD_BYTES), or None.
    A missing or non-regular path is left to cli.read_file."""
    path = Path(root) / rel
    if path.is_symlink():
        return "is a symlink; not read"
    if any((Path(root) / parent).is_symlink()
           for parent in rel.parents if parent != Path(".")):
        return "is under a symlinked directory; not read"
    try:
        size = path.stat().st_size
    except OSError:
        return None  # read_file reports it
    if size > MAX_RECORD_BYTES:
        return (f"is {size} bytes, above the {MAX_RECORD_BYTES}-byte "
                "bound; not read")
    return None


def _read_surface(root, pattern, row_of):
    """(rows, problems) for the files matching pattern under root, in
    sorted path order; each file is read through cli.read_file, after
    _refusal has turned away links and oversize files."""
    rows, problems = [], []
    for path in sorted(Path(root).glob(pattern)):
        rel = path.relative_to(root)
        why = _refusal(root, rel)
        if why:
            problems.append(f"{LABEL}: {rel.as_posix()} {why}")
            continue
        data, problem = read_file(path, rel.as_posix(), dict)
        if problem:
            problems.append(f"{LABEL}: {problem}")
            continue
        if data is None:  # read_file's (None, None): no regular file here
            problems.append(f"{LABEL}: {rel.as_posix()} "
                            "is not a regular file; not read")
            continue
        try:
            row = row_of(rel, data)
            hash((row["suite"], row["case_set"]))  # groups key on these
            rows.append(row)
        except RecordError as err:
            problems.append(f"{LABEL}: {rel.as_posix()} {err}")
        except TypeError:  # an object or list where a scalar belongs
            problems.append(
                f"{LABEL}: {rel.as_posix()} malformed field values")
    return rows, problems


READERS = (("evals/results/trigger*.json", _trigger_row),
           ("evals/results/charter-*.json", _charter_row),
           ("evals/results/output/*/grading.json", _output_row),
           ("plugin-evals/records/[!.]*.json", _plugin_row),
           ("evals/results/decompose-signals-*.json", _signals_row))


def load_rows(root):
    """(rows, problems) for every record under root, surfaces in SURFACES
    order and files in sorted path order. A malformed record is one
    labelled problem and no row; an absent location is an empty surface."""
    rows, problems = [], []
    for pattern, row_of in READERS:
        found, bad = _read_surface(root, pattern, row_of)
        rows += found
        problems += bad
    return rows, problems


def _pct(x):
    return f"{x * 100:.1f}"


def _label(value):
    """A suite key as one printable token: scalars joined by commas,
    nested keys by plus signs, None as none."""
    if value is None:
        return "none"
    if isinstance(value, (tuple, list)):
        return "+".join(_label(v) for v in value)
    return str(value)


def _suite_label(suite):
    return ",".join(_label(part) for part in suite)


def _inventory_line(surface, rows):
    if not rows:
        return f"{LABEL}: {surface}: 0 record(s)"
    days = sorted({r["day"] for r in rows})
    head = (f"{LABEL}: {surface}: {len(rows)} record(s), "
            f"{days[0]}..{days[-1]}, {len(days)} day(s)")
    if surface == "decompose-signals":
        return head
    sizes = [r["n"] for r in rows]
    return f"{head}, cases {min(sizes)}-{max(sizes)} per record"


def _by_day(members):
    """{day: rows} for one group, days in order."""
    days = defaultdict(list)
    for r in members:
        days[r["day"]].append(r)
    return dict(sorted(days.items()))


def _metric(surface):
    """What a row's hits count: a charter's metric is its guard noticing
    its own removal, never a pass rate."""
    return "sensitive" if surface == "charter" else "passed"


def _day_text(rows):
    """hits/n, the rate and the interval for one day of one group. A lone
    record prints its own Wilson 95 percent interval; a day of reruns
    prints its lowest-to-highest hits and rate and the `range` its reruns'
    intervals cover (lowest lower to highest upper), which is no interval
    of any stated confidence level."""
    lo, hi = day_interval(rows)
    n = rows[0]["n"]  # one case set, one n
    hits = sorted(r["hits"] for r in rows)
    if len(rows) == 1:
        counts, rate = f"{hits[0]}/{n}", _pct(hits[0] / n)
    else:
        counts = f"{hits[0]}..{hits[-1]}/{n}"
        rate = f"{_pct(hits[0] / n)}..{_pct(hits[-1] / n)}"
    word = " sensitive" if rows[0]["surface"] == "charter" else ""
    label = "95%" if len(rows) == 1 else "range"
    return f"{counts}{word} ({rate}%, {label} {_pct(lo)}-{_pct(hi)}%)"


def _files(members):
    return ", ".join(r["file"] for r in members)


# A charter's case set leaves out the verdicts, so reruns that agree on a
# count may have found different cases sensitive.
_SPREAD_CAVEAT = {"charter": "; counts only, the sensitive case may "
                             "differ between runs"}


def _spread_lines(surface, members):
    """One rerun-spread line per day of this group holding 2 or more."""
    return [
        f"{LABEL}: {surface} rerun spread {day} set "
        f"{case_set_hex(rows[0]['case_set'])}: {_metric(surface)} "
        f"{min(r['hits'] for r in rows)}..{max(r['hits'] for r in rows)} of "
        f"{rows[0]['n']} over {len(rows)} run(s) ({_files(rows)})"
        f"{_SPREAD_CAVEAT.get(surface, '')}"
        for day, rows in _by_day(members).items() if len(rows) >= 2]


def _cost_line(surface, members, first, last):
    """The cost-per-pass line for a trend group, or its refusal."""
    before, after = cost_per_pass(first), cost_per_pass(last)
    if before is not None and after is not None:
        return (f"{LABEL}: {surface} cost per pass: {first[0]['day']} "
                f"${before:.4f} -> {last[0]['day']} ${after:.4f} "
                f"({_files(members)})")
    read = first + last  # cost_per_pass reads only the end days
    absent = sum(1 for r in read if r["cost"] is None)
    why = (f"cost field absent from {absent} of {len(read)} record(s)"
           if absent else "no passed case to divide by")
    return f"{LABEL}: {surface} cost: REFUSED {why}; no trend claim"


def _trend_lines(surface, members):
    """The trend line and its cost line for one comparable group: first
    day against last day by interval overlap, never a verdict word."""
    days = _by_day(members)
    first, last = days[min(days)], days[max(days)]
    (lo1, hi1), (lo2, hi2) = day_interval(first), day_interval(last)
    verdict = OVERLAP if lo2 <= hi1 and lo1 <= hi2 else SEPARATE
    trend = (f"{LABEL}: {surface} trend set "
             f"{case_set_hex(members[0]['case_set'])} suite "
             f"{_suite_label(members[0]['suite'])}: {first[0]['day']} "
             f"{_day_text(first)} -> {last[0]['day']} {_day_text(last)}; "
             f"{verdict} ({_files(members)})")
    return [trend, _cost_line(surface, members, first, last)]


def _refused_lines(surface, classified):
    """One REFUSED line per state present among the surface's records."""
    def of(state):
        return [r for r in classified if r["state"] == state]

    def reasoned(reason):
        return [r for r in of("single") if r["reason"] == reason]

    lines = []
    if len(classified) < MIN_RECORDS:  # also an empty surface
        lines.append(f"too few records: need {MIN_RECORDS}, "
                     f"have {len(classified)}")
    if reasoned("different suites"):
        lines.append(f"different suites: {len(reasoned('different suites'))}"
                     " record(s) share no suite with another record")
    if reasoned("case sets differ"):
        lines.append(f"case sets differ: {len(reasoned('case sets differ'))}"
                     " record(s) share a suite with another record but not"
                     " its case set")
    if of("same-day"):
        groups = len({(r["suite"], r["case_set"]) for r in of("same-day")})
        lines.append(f"only same-day records: {len(of('same-day'))} "
                     f"record(s) in {groups} group(s), each on one day")
    if of("small"):
        lines.append(f"too few cases: need {MIN_CASES}, have "
                     f"{max(r['n'] for r in of('small'))} in "
                     f"{len(of('small'))} record(s) over {MIN_DAYS}+ days")
    return [f"{LABEL}: REFUSED {surface}: {line}; no trend claim"
            for line in lines]


def _surface_lines(surface, rows):
    """Spread, trend, cost and REFUSED lines for one eval surface."""
    classified = classify(rows)
    state = {(r["suite"], r["case_set"]): r["state"] for r in classified}
    groups = sorted(group_rows(rows).items(),
                    key=lambda kv: (kv[1][0]["day"], _order(kv[1][0]["file"]),
                                    kv[1][0]["file"]))
    lines = [ln for _, members in groups
             for ln in _spread_lines(surface, members)]
    for key, members in groups:
        if state[key] == "trend":
            lines += _trend_lines(surface, members)
    return lines + _refused_lines(surface, classified)


def render(rows):
    """The whole view as lines, in the fixed order: header, one inventory
    line per surface, each surface's detail, the not-computed line."""
    by_surface = {s: [r for r in rows if r["surface"] == s]
                  for s in SURFACES}
    lines = [HEADER]
    lines += [_inventory_line(s, by_surface[s]) for s in SURFACES]
    for surface in SURFACES:
        if surface == "decompose-signals":
            lines.append(SIGNALS_REFUSED)
        else:
            lines += _surface_lines(surface, by_surface[surface])
    return lines + [NOT_COMPUTED]


def _usage(why):
    print(f"{LABEL}: {why}\n\n  {USAGE}")
    return 2


def _mcnemar_exact_p(b, c):
    """Exact two-sided McNemar p-value over discordant counts (b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    k_max = min(b, c)
    tail = sum(math.comb(n, k) for k in range(0, k_max + 1)) / (2 ** n)
    return min(1.0, 2.0 * tail)


def _paired_bootstrap_ci(pairs, iters=2000, seed=42):
    """Seeded paired bootstrap 95% CI for pass-rate delta (B - A)."""
    n = len(pairs)
    if n == 0 or iters <= 0:
        return (0.0, 0.0)
    rng = random.Random(seed)
    deltas = []
    for _ in range(iters):
        diff = 0
        for _ in range(n):
            a_ok, b_ok = pairs[rng.randrange(n)]
            diff += (1 if b_ok else 0) - (1 if a_ok else 0)
        deltas.append(diff / n)
    deltas.sort()
    lo_idx = max(0, int(0.025 * (iters - 1)))
    hi_idx = min(iters - 1, int(0.975 * (iters - 1)))
    return (round(deltas[lo_idx], 6), round(deltas[hi_idx], 6))


def _approx_mde(n, p_base, z_alpha=Z, z_beta=0.8416):
    """Approximate minimum detectable effect at alpha=0.05 (two-sided),
    power=0.80: (z_alpha + z_beta) * sqrt(2 * p_var / n). Uses p_var=0.25 at
    0.0/1.0 boundaries so MDE is never misleadingly zero."""
    if n <= 0:
        return None
    p_var = 0.25 if p_base <= 0.0 or p_base >= 1.0 else p_base * (1.0 - p_base)
    return round(min(1.0, (z_alpha + z_beta) * math.sqrt(2.0 * p_var / n)), 6)


def _extract_case_outcomes(path):
    """Return ({case_key: bool}, problem_or_None) from one JSON eval record."""
    p = Path(path)
    if p.is_symlink():
        return None, f"{LABEL}: {p} is a symlink; not read"
    if not p.is_file():
        return None, f"{LABEL}: {p} is not a regular file; not read"
    try:
        size = p.stat().st_size
    except OSError as err:
        return None, f"{LABEL}: cannot stat {p}: {err}"
    if size > MAX_RECORD_BYTES:
        return None, f"{LABEL}: {p} is {size} bytes, above the {MAX_RECORD_BYTES}-byte bound; not read"
    data, prob = read_file(p, str(p), dict)
    if prob or data is None:
        return None, f"{LABEL}: {prob or f'cannot read {p}'}"
    outcomes = {}
    if isinstance(data.get("results"), list):
        for entry in data["results"]:
            if not isinstance(entry, dict) or "id" not in entry:
                continue
            key = f"{entry['id']}|{entry.get('role', '')}|{entry.get('expected', '')}"
            if isinstance(entry.get("pass"), bool):
                outcomes[key] = entry["pass"]
            elif "verdict" in entry:
                outcomes[key] = entry["verdict"] == "sensitive"
    elif isinstance(data.get("expectations"), list):
        for entry in data["expectations"]:
            if isinstance(entry, dict) and "text" in entry and isinstance(entry.get("passed"), bool):
                outcomes[str(entry["text"])] = entry["passed"]
    else:
        for list_key in ("cases", "records"):
            items = data.get(list_key)
            if isinstance(items, list):
                for entry in items:
                    if not isinstance(entry, dict) or "id" not in entry:
                        continue
                    val = entry.get("pass") if isinstance(entry.get("pass"), bool) else entry.get("passed")
                    if isinstance(val, bool):
                        outcomes[str(entry["id"])] = val
                break
    if not outcomes:
        return None, f"{LABEL}: {p} holds no comparable boolean case outcomes"
    return outcomes, None


def compare_runs(path_a, path_b, bootstrap_iters=2000, seed=42):
    """Compare two eval records on shared cases with exact McNemar p-value,
    seeded paired bootstrap 95% CI, and approximate MDE (alpha=0.05, power=0.80)."""
    out_a, err_a = _extract_case_outcomes(path_a)
    if err_a:
        return None, [err_a]
    out_b, err_b = _extract_case_outcomes(path_b)
    if err_b:
        return None, [err_b]
    keys_a, keys_b = set(out_a), set(out_b)
    shared = sorted(keys_a & keys_b)
    if not shared:
        return None, [f"{LABEL}: no shared cases between {path_a} and {path_b}"]
    pairs = [(out_a[k], out_b[k]) for k in shared]
    n = len(pairs)
    pass_a = sum(1 for a, _ in pairs if a)
    pass_b = sum(1 for _, b in pairs if b)
    disc_b = sum(1 for a, b in pairs if (not a and b))
    disc_c = sum(1 for a, b in pairs if (a and not b))
    rate_a = pass_a / n
    rate_b = pass_b / n
    delta = rate_b - rate_a
    mcnemar_p = _mcnemar_exact_p(disc_b, disc_c)
    ci_lo, ci_hi = _paired_bootstrap_ci(pairs, iters=bootstrap_iters, seed=seed)
    mde_80 = _approx_mde(n, rate_a)
    return {
        "file_a": str(path_a),
        "file_b": str(path_b),
        "shared_cases": n,
        "only_in_a": len(keys_a - keys_b),
        "only_in_b": len(keys_b - keys_a),
        "pass_a": pass_a,
        "pass_b": pass_b,
        "rate_a": round(rate_a, 6),
        "rate_b": round(rate_b, 6),
        "delta": round(delta, 6),
        "discordant_b": disc_b,
        "discordant_c": disc_c,
        "mcnemar_p": round(mcnemar_p, 6),
        "bootstrap_iters": bootstrap_iters,
        "bootstrap_seed": seed,
        "bootstrap_ci_95": [ci_lo, ci_hi],
        "mde_80": mde_80,
        "underpowered": (abs(delta) < mde_80) if mde_80 is not None else True,
    }, []


def _parse_compare_args(argv):
    """Parse `--compare <A> <B> [--bootstrap-iters N] [--seed S] [--json]`."""
    as_json = False
    iters = 2000
    seed = 42
    paths = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--compare":
            if i + 2 >= len(argv):
                return None
            paths.extend((argv[i + 1], argv[i + 2]))
            i += 3
        elif arg == "--json":
            as_json = True
            i += 1
        elif arg == "--bootstrap-iters":
            if i + 1 >= len(argv):
                return None
            try:
                iters = int(argv[i + 1])
            except ValueError:
                return None
            if iters <= 0:
                return None
            i += 2
        elif arg == "--seed":
            if i + 1 >= len(argv):
                return None
            try:
                seed = int(argv[i + 1])
            except ValueError:
                return None
            i += 2
        else:
            return None
    if len(paths) != 2:
        return None
    return (paths[0], paths[1], iters, seed, as_json)


def _print_compare(m):
    lo, hi = m["bootstrap_ci_95"]
    power_note = "UNDERPOWERED" if m["underpowered"] else "powered"
    print(f"{LABEL}: compare {m['file_a']} vs {m['file_b']} ({m['shared_cases']} shared cases)")
    print(f"{LABEL}: pass_a={m['pass_a']}/{m['shared_cases']} ({m['rate_a']:.4f}) "
          f"pass_b={m['pass_b']}/{m['shared_cases']} ({m['rate_b']:.4f}) "
          f"delta={m['delta']:+.4f}")
    print(f"{LABEL}: discordant b={m['discordant_b']} c={m['discordant_c']} "
          f"mcnemar_p={m['mcnemar_p']:.6f}")
    print(f"{LABEL}: paired bootstrap 95% CI ({m['bootstrap_iters']} iters, seed={m['bootstrap_seed']}): "
          f"[{lo:+.4f}, {hi:+.4f}]")
    print(f"{LABEL}: approx MDE (alpha=0.05, power=0.80)={m['mde_80']:.4f} ({power_note})")


def main(argv):
    """`python3 tools/eval_trends.py [<repo-root>] | --compare <A> <B> [...]` — print trend view or paired comparison."""
    if argv in (["-h"], ["--help"]):
        print(f"usage: {USAGE}")
        return 0
    if "--compare" in argv:
        parsed = _parse_compare_args(argv)
        if parsed is None:
            return _usage(f"{' '.join(argv)!r} — invalid --compare arguments")
        path_a, path_b, iters, seed, as_json = parsed
        model, problems = compare_runs(path_a, path_b, bootstrap_iters=iters, seed=seed)
        if model is None:
            return report(LABEL, problems)
        if as_json:
            print(json.dumps(model, indent=2))
            return 0
        _print_compare(model)
        return report(LABEL, problems)
    if len(argv) > 1 or any(a.startswith("-") for a in argv):
        return _usage(f"{' '.join(argv)!r} — unknown argument")
    root = Path(argv[0]) if argv else Path(__file__).resolve().parent.parent
    if not root.is_dir():
        return _usage(f"{str(root)!r} is not a directory")
    rows, problems = load_rows(root)
    if not rows and not problems:  # empty or mistyped root, not a quiet one
        print(f"{LABEL}: no records found under {root}")
        return report(LABEL, problems)
    for line in render(rows):
        print(line)
    return report(LABEL, problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
