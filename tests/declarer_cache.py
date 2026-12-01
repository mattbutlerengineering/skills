"""One scan of the LABELS declarers per test module (issue #2395).

gates.label_declarers() parses every module beside gates.py to find the
ones that assign LABELS: about 0.25s a call. Its answer depends only on
that source, which no test changes, yet every selftest, label-wiring and
roster test asks again: 73 scans, about 18s of the suite's CPU, across
test_gates and test_gates_detector_gaps. A module that calls this from
setUpModule asks once. The detectors still read the real declarer list.
The fix lives here, not in gates.py, because gates.py is mirrored into
the payload.
"""
import functools
import unittest
from unittest import mock

import gates


def cache_label_declarers():
    """Memoize gates.label_declarers until the calling module's tests
    finish. Call it from setUpModule. A module-scoped cleanup undoes it,
    so a serial `unittest discover` hands the next module the real
    function."""
    if hasattr(gates.label_declarers, "cache_info"):
        return  # already cached by an enclosing module run
    patcher = mock.patch.object(
        gates, "label_declarers", functools.cache(gates.label_declarers))
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)
