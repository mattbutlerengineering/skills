---
summary: Detectors C and I scan every repo markdown, fences included; an example PRD/ADR/WO id or a sample link fails gates.
sources: tools/gates.py, tools/knowledge_plane.py, tools/validator.py
verified: 864b0e4921d2be258b85a8d2f4f31d3864e826bc
related: pr-body-contract, manifest-regen
---

# Gates scan every doc, including the examples in it

`gates._scannable_files` hands detectors C and I every markdown file under
`docs/`, the repo root, `.github/`, `skills/` and `factory/` — minus
`factory/templates/` and `factory/evals/fixtures/`. Each line is scanned
as text: fenced blocks and inline code are not skipped.

- **C** requires every four-digit `PRD-`, `ADR-` and `WO-` token to
  resolve (a `prd.md` declaring it, a `docs/adr/` file, a breakdown row).
  A `breakdown.md` is no longer exempt from the work-order check: every
  `WO-` token in it must resolve to a row too. A row quoted inside a
  fenced block is not a row (`knowledge_plane.breakdown_rows`, #2174),
  so it resolves nothing.
  An illustrative id in prose — a made-up work order in a research note,
  an example in a fix brief — is a dangling-token failure.
- **I** requires every markdown link target that is not a URL or an
  anchor to exist on disk, relative to the file (a leading `/` reads
  from the repo root). Targets are read through
  `knowledge_plane.local_link_targets`, the one link grammar kb lint and
  kb drift share since #758: a `"title"` is dropped, an `<angle target>`
  keeps its spaces, and `#fragment` and `?query` are ignored; the path is
  then percent-decoded, so an encoded target names the file it decodes to.
  The target must match the on-disk name exactly, case included, and stay
  inside the repo (`knowledge_plane.link_target_problem`): `readme.md`
  for `README.md` passes `exists()` on macOS and fails on Linux CI, so I
  calls it `no such path` everywhere, and a `../../` that climbs out of
  the repo is `outside the repo`.
  A sample layout in a copied research note — a markdown link to an illustrative
  `pages/x.md` — is a stale link, even inside backticks.

A doc that does not decode as UTF-8 is not scanned at all: detector D
reports it as `cannot read <path>` (#882), so fix the encoding first.

What works: placeholders that cannot match (`WO-####`, `WO-00xx`, ids
with fewer than four digits) and URL-shaped sample links. Run
`python3 tools/gates.py` after writing any doc, not only before committing
code — a docs-only change can turn CI red.

Not the same rule as the PR-body gates. Detector B
(`gates.pr_body_problems`) blanks HTML comments through
`gates._blank_html_comments` before it looks for a `WO-` token (#2453),
and the validator's uncited-skip gate (`validator._unquoted`, ADR-0064)
strips fenced blocks and blockquote lines before reading a token as a
claim. The section-reading detectors H, M and O blank HTML comments the
same way (reworked in #2386, #2388, #2412 and #2418 to follow how GitHub
renders mid-line, in-HTML-block and raw-passthrough comments). C and I
never call it: they read raw lines, so a token or link inside an HTML
comment, a fence or a code span still counts. Inside the repo's markdown,
for C and I, nothing is stripped.
