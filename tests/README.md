# tests/ — conventions

## Naming

- `test_<module>.py` — the primary suite pinning that `tools/` module's
  contract; `test_<module>_<facet>.py` when one module carries several
  suites (e.g. `test_cli_process_reaping.py` is cli.harness_run
  coverage). Suites over cross-cutting artifacts that no single module
  owns keep a descriptive name.
- Each suite's docstring says what it pins. There is no index here: a
  hand-kept one drifted until half its rows named deleted suites. For a
  list, run `grep -m1 '"""' tests/test_*.py`.
- Shared helper modules carry **no** `test_` prefix — that is the
  marking: the runner collects only `test_*.py`, so un-prefixed files are
  scaffolding, never suites.
- Flat directory, no subpackages: helpers are imported by bare module
  name. `python3 tools/run_tests.py` runs one `python3 -m unittest
  tests.<module>` child per module, so a suite that imports a helper adds
  its own directory to `sys.path` first (the two-line pattern every such
  suite carries); under the runner, a suite that forgets fails to import.

## Shared helpers (un-prefixed, defines no discovered tests)

- `cli_contract.py` — CliContract mixin: the tools' shared CLI contract
- `eval_trends_fixture.py` — temp eval-record trees for the eval_trends
  suites
- `fake_gh.py` — the one fake gh at cli.gh_runner's seam
- `fake_git.py` — FakeGh's shape at the git port
- `fixture_tree.py` — shared temp fixture-tree builder
- `frontmatter_shapes.py` — the one shape table for where a file's
  frontmatter ends (ADR-0118)
- `git_repo.py` — the one way a suite makes a real temp git repo
  (init/clone with auto-gc and auto-maintenance off, #874, and without the
  signatures and hooks of the machine)
- `harness_contract.py` — RunEvalContract mixin for the run_eval twins
- `linear_time.py` — pins a linear-time claim by growth (best of
  repeats at N and 4N), never a wall-clock bound (#1794)
- `review_repo.py` — the temp repo of the review_preflight suites
- `timings.json` — each suite's last recorded wall time, which
  `run_tests.py` schedules longest-first from, after every module with
  no entry here (an unrecorded module runs first); rewritten by
  `python3 tools/run_tests.py --record` after a clean run
- `fixtures/` — committed fixture trees and recorded transcripts (each
  transcript family has its own README)
