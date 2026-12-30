"""The one way a suite pins a linear-time claim (#1794).

An absolute wall-clock bound measures the machine, not the algorithm: two
such pins went red under a loaded full suite on a docs-only diff, and
passed when re-run alone. Growth does not move with load: time F at
input sizes N and FACTOR·N, keep the best of REPEATS runs of each (load
only ever adds time, so the minimum is the least disturbed sample), and
compare. The clock is process CPU time, not wall time: a preempted
process keeps its wall clock running, and the longer large-input run is
preempted more often, which inflated the ratio past the limit (28x, 41x)
under three concurrent suites (#2026). Linear work grows by about FACTOR; quadratic by about FACTOR².

`growth` returns that ratio; `GROWTH_LIMIT` sits between the two at the
default FACTOR, twice the linear ratio and half the quadratic one.

`quick` is for input so hostile that a slow reading takes minutes, where a
wide limit is enough. It counts CPU time too, but a shared runner can take
several times the CPU time for the same work, which made most of the red
CI runs of 2026-12-28 to 30. So past the limit it times a fixed piece of
work, and widens the limit by how much slower than usual that is, up to
MOST_SLOWDOWN. The work must be in this process: a child's time is not
counted.
"""
import contextlib
import re
import time

FACTOR = 4
REPEATS = 5
GROWTH_LIMIT = 8.0
MOST_SLOWDOWN = 8.0
# CPU seconds that the work of `slowdown` takes on an idle machine.
USUAL = 0.055


def _best(fn, arg, repeats):
    samples = []
    for _ in range(repeats):
        started = time.process_time()
        fn(arg)
        samples.append(time.process_time() - started)
    return min(samples)


def slowdown():
    """How many times its usual CPU time a fixed piece of work, of the kind
    these suites do, takes on this machine now."""
    lines = ["| a | b_%d | - x: y |" % n for n in range(2000)]
    started = time.process_time()
    for _ in range(20):
        for line in lines:
            re.sub(r"[|\s]+", " ", line).strip().split(" ")
            re.search(r"\bx:\s*(\w)$", line)
    return (time.process_time() - started) / USUAL


@contextlib.contextmanager
def quick(seconds):
    """Fail when the body takes more than SECONDS of CPU time."""
    started = time.process_time()
    yield
    took = time.process_time() - started
    if took <= seconds:
        return
    wider = seconds * min(slowdown(), MOST_SLOWDOWN)
    if took > wider:
        also = f", and of {wider:.2f} s for a machine this slow" if wider > seconds else ""
        raise AssertionError(f"took {took:.2f} s of CPU time, over the limit of {seconds} s{also}")


def growth(fn, make_input, size, factor=FACTOR, repeats=REPEATS):
    """How much FN's best run time grows when MAKE_INPUT(SIZE)'s size is
    multiplied by FACTOR."""
    small, large = make_input(size), make_input(size * factor)
    return _best(fn, large, repeats) / _best(fn, small, repeats)
