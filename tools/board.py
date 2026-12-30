#!/usr/bin/env python3
"""board: the pipeline-board model — every active run placed on its own
ladder — as one JSON document on stdout (feature:pipeline-board).

Facts only, per ADR-0062: the pipeline-board skill renders this output
verbatim and derives nothing. A run appears in `runs` or `attention`,
never both and never neither; completed runs (orientation's word, not
retro.md's presence — ADR-0102) appear nowhere.
Same seam discipline as orientation_pack: functions take `root` and
read real files under it, tested against tempfile fixture trees.
"""
import argparse
import json
import math
import os
import re
import sys
import tempfile
import unicodedata
from bisect import bisect_right
from datetime import datetime
from itertools import accumulate
from pathlib import Path
from xml.sax.saxutils import escape

import cli
from knowledge_plane import active_runs
from protocol import breakdown_path, checkbox_progress, run_ref, stage_states


REASON_MAX = 120
# The widths that fit, in columns of one Latin letter. An attention row is one
# mono-10 line inside the 832px content width.
TITLE_MAX = 80
SLUG_MAX = 24
ATTENTION_MAX = 130
# The hundredths of a column that a Chinese, Japanese or Korean character
# takes: it is as wide as the type is high, a Latin letter less than that.
_WIDE = 170
_WIDE_TITLE = 195
_COL_HEADS = ("Idea", "PRD", "UX", "Arch", "Dcmp",
              "Impl", "Vrfy", "Rvw", "Ship", "Oper")
_NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_MAINT_OFFSET = 3  # architect aligns with column index 3
_BOARD_STYLE = """  :root {
    --paper: #f6f5f1;
    --raised: #ffffff;
    --ink: #262a33;
    --muted: #5b6472;
    --soft: #666e7b;
    --rule: rgba(38,42,51,0.12);
    --accent: #d9622b;
    --accent-text: #b84f1c;
    --accent-tint: rgba(217,98,43,0.08);
    --assumed: #8a5c00;
    --ahead: rgba(38,42,51,0.25);
    --skip: rgba(38,42,51,0.30);
    --chip: rgba(38,42,51,0.03);
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --paper: #0d1117;
      --raised: #161b22;
      --ink: #e6edf3;
      --muted: #8b949e;
      --soft: #8b949e;
      --rule: rgba(230,237,243,0.12);
      --accent: #f0925e;
      --accent-text: #f0925e;
      --accent-tint: rgba(240,146,94,0.10);
      --assumed: #d29922;
      --ahead: rgba(230,237,243,0.25);
      --skip: rgba(230,237,243,0.30);
      --chip: rgba(230,237,243,0.03);
    }
  }
  .eyebrow { font: 500 8px ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
             letter-spacing: 0.14em; text-transform: uppercase; fill: var(--soft); }
  .title   { font: 400 20px Georgia, "Times New Roman", serif; fill: var(--ink); }
  .subtitle{ font: 400 11px system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; fill: var(--muted); }
  .colhead { font: 400 9px ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
             letter-spacing: 0.06em; text-transform: uppercase; fill: var(--soft); text-anchor: middle; }
  .slug    { font: 600 13px system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; fill: var(--ink); }
  .kind    { font: 400 10px ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace; fill: var(--muted); }
  .count   { font: 400 9px ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
             fill: var(--accent-text); text-anchor: middle; }
  .chiplbl { font: 500 8px ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
             letter-spacing: 0.10em; text-transform: uppercase; fill: var(--muted); text-anchor: middle; }
  .chiplbl-cur { font: 500 8px ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
                 letter-spacing: 0.10em; text-transform: uppercase; fill: var(--accent-text); text-anchor: middle; }
  .warnhead{ font: 500 8px ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
             letter-spacing: 0.14em; text-transform: uppercase; fill: var(--assumed); }
  .warnrow { font: 400 10px ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace; fill: var(--muted); }
  .legend  { font: 500 9px system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
             letter-spacing: 0.04em; text-transform: uppercase; fill: var(--soft); }
  .rule    { stroke: var(--rule); stroke-width: 1; }
  .done    { stroke: var(--muted); stroke-width: 1.4; fill: none; stroke-linecap: round; stroke-linejoin: round; }
  .skipline{ stroke: var(--skip); stroke-width: 1.2; stroke-linecap: round; }
  .gapring { stroke: var(--muted); stroke-width: 1.2; fill: none; }"""


def reason(err):
    """A per-run failure as one bounded line for the attention strip."""
    text = " ".join(str(err).split()) or type(err).__name__
    return text if len(text) <= REASON_MAX else text[:REASON_MAX - 1] + "…"


def _position(ladder):
    """How far along its own ladder the current stage sits, 0.0..1.0 —
    ladders differ in length across run kinds, so the fraction is what
    "furthest along" means when sorting them together."""
    for index, row in enumerate(ladder):
        if row["state"] == "current":
            return index / max(len(ladder) - 1, 1)
    return 1.0


def run_identity(root, run_dir):
    """(ref, kind, slug) for a run directory, from the path alone, so it
    never raises on a run orientation cannot read. The product run's ref
    is bare "product"; its slug is the repo directory's name."""
    ref = run_ref(root, run_dir)
    kind, _, slug = ref.partition(":")
    if not slug:
        kind, slug = "product", Path(root).resolve().name
    return ref, kind, slug


# one-owner: assembly_line._history (ADR-0061) — defines the {stage, state} ladder dicts consumed by assembly_line._history
def run_entry(root, run_dir):
    """One run as the model's contract fields — active here, and any
    run for assembly_line, which places completed runs too. Raises
    whatever orientation raises — gather turns that into an attention
    entry."""
    # The folder decides both kind and ladder (#2180), so the kind from
    # the path is the ladder stage_states walks.
    ref, kind, slug = run_identity(root, run_dir)
    ladder = [{"stage": stage, "state": state}
              for stage, state in stage_states(run_dir)]
    current = next((row["stage"] for row in ladder
                    if row["state"] == "current"), None)
    progress = None
    if current == "implement":
        done, total = checkbox_progress(breakdown_path(run_dir))
        progress = {"done": done, "total": total}
    return {"ref": ref, "kind": kind, "slug": slug,
            "dir": str(run_dir.relative_to(root)),
            "ladder": ladder, "progress": progress}


def gather(root, clock=None):
    """(model, problems). The one repo-level problem — no docs/ tree —
    yields (None, [it]); everything narrower stays inside the model, so
    an empty board or a broken run renders honestly instead of aborting
    (PRD-0004)."""
    clock = clock or (lambda: datetime.now().astimezone())
    root = Path(root)
    if not (root / "docs").is_dir():
        return None, [f"board: {root} has no docs/ tree"]
    runs, attention = [], []
    for run_dir, _, error in active_runs(root):
        try:
            if error is not None:
                raise error
            entry = run_entry(root, run_dir)
            if all(row["state"] == "done" for row in entry["ladder"]):
                continue  # complete without retro.md: not active
            runs.append(entry)
        except Exception as err:  # noqa: BLE001 — per-run honesty:
            # a run this tool cannot orient is reported with its
            # reason, never guessed onto a stage and never fatal.
            attention.append({"dir": str(run_dir.relative_to(root)),
                              "reason": reason(err)})
    runs.sort(key=lambda entry: (-_position(entry["ladder"]),
                                 entry["slug"]))
    model = {"generated": clock().isoformat(timespec="seconds"),
             "repo": root.resolve().name,
             "runs": runs, "attention": attention}
    return model, []


def _xml(text):
    """TEXT as XML holds it. A folder name may have a character that XML or
    UTF-8 has no place for, which would leave no board at all."""
    return escape(_NOT_XML.sub("\ufffd", text))


def _truncate(text, limit, wide=_WIDE):
    """TEXT cut to LIMIT columns, the last of them for the `…`."""
    def width(char):
        # It sits on the character before it, is not seen, or is the vowel or
        # the end of a Korean syllable written in parts.
        if unicodedata.category(char) in ("Mn", "Me", "Cf") or "\u1160" <= char <= "\u11ff":
            return 0
        return wide if unicodedata.east_asian_width(char) in "WF" else 100

    ends = list(accumulate(map(width, text)))
    return text if not ends or ends[-1] <= limit * 100 else text[:bisect_right(ends, limit * 100 - 100)] + "…"


def _glyph_svg(state, stage, cx, cy, progress):
    if state == "done":
        return [f'<path class="done" d="M{cx - 5} {cy} l3.5 4 6.5 -8"/>']
    if state == "current":
        if stage == "implement" and progress is not None:
            done, total = progress["done"], progress["total"]
            return [
                f'<circle cx="{cx}" cy="{cy - 2}" r="5.5" fill="none" stroke="var(--accent)" stroke-width="1.2"/>',
                f'<path d="M{cx} {cy - 7.5} a5.5 5.5 0 0 1 0 11 Z" fill="var(--accent)"/>',
                f'<text class="count" x="{cx}" y="{cy + 14}">{done}/{total}</text>',
            ]
        return [f'<circle cx="{cx}" cy="{cy - 2}" r="5.5" fill="var(--accent)"/>']
    if state == "ahead":
        return [f'<circle cx="{cx}" cy="{cy - 2}" r="1.5" fill="var(--ahead)"/>']
    if state == "missing":
        return [f'<circle class="gapring" cx="{cx}" cy="{cy - 2}" r="3.5"/>']
    if state == "skipped":
        return [f'<line class="skipline" x1="{cx - 5}" y1="{cy - 2}" x2="{cx + 5}" y2="{cy - 2}"/>']
    return []


def render_svg(model):
    """Render a board model dict as a self-contained theme-aware SVG."""
    runs = model["runs"]
    attention = model["attention"]
    lane_count = max(len(runs), 1)
    att_h = (24 + 18 * len(attention) + 14) if attention else 0
    raw_h = 112 + 56 * lane_count + att_h + 56
    height = int(math.ceil(raw_h / 8.0) * 8)
    repo = _xml(str(model["repo"]))
    generated = _xml(str(model["generated"]))
    n_runs = len(runs)
    run_word = "run" if n_runs == 1 else "runs"
    desc_parts = [f"{r['ref']} at {next((s['stage'] for s in r['ladder'] if s['state'] == 'current'), 'complete')}" for r in runs]
    att_parts = [f"{a['dir']}: {a['reason']}" for a in attention]
    desc_text = _xml("; ".join(desc_parts + att_parts) or "No active runs.")
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="880" height="{height}" viewBox="0 0 880 {height}" role="img" aria-labelledby="pb-title pb-desc">',
        f'<title id="pb-title">Pipeline board — {repo}</title>',
        f'<desc id="pb-desc">{desc_text}</desc>',
        "<style>",
        _BOARD_STYLE,
        "</style>",
        f'<rect x="0" y="0" width="880" height="{height}" fill="var(--paper)"/>',
        '<text class="eyebrow" x="24" y="34">Pipeline board</text>',
        f'<text class="title" x="24" y="58">{_xml(_truncate(str(model["repo"]), TITLE_MAX, _WIDE_TITLE))}</text>',
        f'<text class="subtitle" x="24" y="76">{n_runs} active {run_word} · snapshot {generated}</text>',
        '<g class="colhead">',
    ]
    for i, head in enumerate(_COL_HEADS):
        lines.append(f'  <text x="{248 + 64 * i}" y="104">{head}</text>')
    lines += ["</g>", '<line class="rule" x1="24" y1="112" x2="856" y2="112"/>']
    y = 112
    if not runs:
        lines.append(f'<text class="subtitle" x="440" y="{y + 32}" text-anchor="middle">No active runs</text>')
        lines.append(f'<line class="rule" x1="24" y1="{y + 56}" x2="856" y2="{y + 56}"/>')
        y += 56
    for run in runs:
        cy = y + 24
        slug = _xml(_truncate(str(run["slug"]), SLUG_MAX))
        kind = _xml(str(run["kind"]))
        lines.append(f'<text class="slug" x="24" y="{y + 28}">{slug}</text>')
        lines.append(f'<text class="kind" x="24" y="{y + 42}">{kind}</text>')
        ladder = run["ladder"]
        if run["kind"] == "maintenance" and ladder:
            cap_state = ladder[0]["state"]
            is_cur = cap_state == "current"
            stroke = "var(--accent)" if is_cur else "var(--rule)"
            lbl_cls = "chiplbl-cur" if is_cur else "chiplbl"
            lbl_txt = "Capture" if is_cur else ("Capture ✓" if cap_state == "done" else "Capture")
            lines.append(f'<rect x="224" y="{cy - 10}" width="176" height="20" rx="2" fill="var(--chip)" stroke="{stroke}"/>')
            lines.append(f'<text class="{lbl_cls}" x="312" y="{cy + 3}">{lbl_txt}</text>')
            for idx, row in enumerate(ladder[1:], start=_MAINT_OFFSET):
                lines.extend(_glyph_svg(row["state"], row["stage"], 248 + 64 * idx, cy, run.get("progress")))
        else:
            for idx, row in enumerate(ladder):
                lines.extend(_glyph_svg(row["state"], row["stage"], 248 + 64 * idx, cy, run.get("progress")))
        y += 56
        lines.append(f'<line class="rule" x1="24" y1="{y}" x2="856" y2="{y}"/>')
    if attention:
        lines.append(f'<text class="warnhead" x="24" y="{y + 24}">Needs attention</text>')
        row_y = y + 42
        for entry in attention:
            row_txt = _xml(_truncate(f"{entry['dir']} — {entry['reason']}", ATTENTION_MAX))
            lines.append(f'<text class="warnrow" x="24" y="{row_y}">{row_txt}</text>')
            row_y += 18
        y = row_y - 4
        lines.append(f'<line class="rule" x1="24" y1="{y}" x2="856" y2="{y}"/>')
    legend_y = height - 34
    lines += [
        f'<g transform="translate(24,{legend_y})">',
        '  <path class="done" d="M0 0 l3.5 4 6.5 -8"/>',
        '  <text class="legend" x="16" y="3">done</text>',
        '  <circle cx="66" cy="0" r="5" fill="var(--accent)"/>',
        '  <text class="legend" x="78" y="3">current</text>',
        '  <circle cx="140" cy="0" r="5" fill="none" stroke="var(--accent)" stroke-width="1.2"/>',
        '  <path d="M140 -5 a5 5 0 0 1 0 10 Z" fill="var(--accent)"/>',
        '  <text class="legend" x="152" y="3">in progress n/m</text>',
        '  <circle cx="256" cy="0" r="1.5" fill="var(--ahead)"/>',
        '  <text class="legend" x="266" y="3">ahead</text>',
        '  <circle class="gapring" cx="320" cy="0" r="3.5"/>',
        '  <text class="legend" x="330" y="3">missing</text>',
        '  <line class="skipline" x1="396" y1="0" x2="406" y2="0"/>',
        '  <text class="legend" x="414" y="3">skipped</text>',
        '  <text class="legend" x="832" y="3" text-anchor="end">sorted furthest-along first</text>',
        "</g>",
        "</svg>",
    ]
    return "\n".join(lines) + "\n"


USAGE = "board: usage: python3 tools/board.py [root] [--svg] [--out PATH]"


def main(argv):
    """`python3 tools/board.py [root] [--svg] [--out PATH]` — root defaults to the project
    around the working directory, the way the skill invokes it."""
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    parser = argparse.ArgumentParser(prog="python3 tools/board.py", add_help=False)
    parser.add_argument("root", nargs="?")
    parser.add_argument("--svg", action="store_true")
    parser.add_argument("--out")
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        print(USAGE)
        return 2
    model, problems = gather(args.root or cli.project_root("docs"))
    if problems:
        return cli.report("board", problems)
    if args.svg or args.out:
        svg = render_svg(model)
        if args.out:
            target = Path(args.out)
        else:
            handle, name = tempfile.mkstemp(prefix="pipeline-board-", suffix=".svg")
            os.close(handle)
            target = Path(name)
        try:
            target.write_text(svg, encoding="utf-8")
        except OSError as err:
            return cli.report("board", [f"board: cannot write {target}: {err}"])
        print(target.resolve())
        return 0
    print(json.dumps(model, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
