"""Leaks, memory exhaustion and concurrent use of the Rust backend."""

from __future__ import annotations

import sys
import sysconfig
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType

import pytest
from lina_support import EscapeInner
from lina_support import model
from lina_support import run_python

FREE_THREADED = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))


class Sub(str):
    pass


KINDS = {
    "ascii": "a",
    "latin1": "\xe9",
    "ucs2": "\u4e2d",
    "ucs4": "\U0001f980",
    "surrogate": "\ud800",
}


@pytest.mark.parametrize("cls", (str, Sub))
@pytest.mark.parametrize("special", ("", "<"))
@pytest.mark.parametrize("char", KINDS.values(), ids=KINDS)
def test_no_leak(rust_module: ModuleType, char: str, special: str, cls: type) -> None:
    func = rust_module._escape_inner
    s = cls(char * 1000 + special)
    func(s)
    before = sys.getrefcount(s)

    for _ in range(200):
        func(s)

    assert sys.getrefcount(s) == before

    # A new input each time, so a leaked input or temporary adds up to at
    # least 200 * 1000 bytes.
    tracemalloc.start()

    try:
        start = tracemalloc.get_traced_memory()[0]

        for _ in range(200):
            func(cls(char * 1000 + special))

        growth = tracemalloc.get_traced_memory()[0] - start
    finally:
        tracemalloc.stop()

    assert growth < 50_000


@pytest.mark.skipif(sys.platform != "linux", reason="needs RLIMIT_AS and /proc")
@pytest.mark.skipif(
    FREE_THREADED, reason="mimalloc reserves memory, so the limit has no effect"
)
@pytest.mark.parametrize("unit", ("<", "\xe9<", "\ud800<"), ids=ascii)
def test_out_of_memory_is_memory_error(unit: str, tmp_path: Path) -> None:
    """Running out of memory must raise, not abort the process or panic.
    Sweeping the limit covers failures at different points.
    """
    code = """
import resource, sys
import markupsafe._speedups as speedups

unit = sys.argv[1].encode("ascii").decode("unicode_escape")
hard = resource.getrlimit(resource.RLIMIT_AS)[1]
failed = passed = 0

for headroom in range(2, 160, 6):
    s = unit * 2_000_000
    with open("/proc/self/statm") as f:
        used = int(f.read().split()[0]) * resource.getpagesize()
    resource.setrlimit(resource.RLIMIT_AS, (used + headroom * 1_000_000, hard))
    try:
        result = speedups._escape_inner(s)
    except MemoryError:
        failed += 1
    else:
        passed += 1
        del result
    finally:
        resource.setrlimit(resource.RLIMIT_AS, (hard, hard))

assert failed and passed, (failed, passed)
print("ok")
"""
    escaped = unit.encode("unicode_escape").decode("ascii")
    assert run_python(code, tmp_path, escaped) == "ok"


def test_threads(rust_module: ModuleType) -> None:
    """Threads sharing the same input objects get correct results."""
    func = rust_module._escape_inner
    shared = [char * 50 + special for char in KINDS.values() for special in ("", "&<")]
    expected = [model(s) for s in shared]

    def work(_: int) -> bool:
        return all([func(s) for s in shared] == expected for _ in range(200))

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(work, range(8)))


@pytest.mark.skipif(sys.platform != "linux", reason="needs RLIMIT_AS and /proc")
@pytest.mark.parametrize("unit", ("<", "\xe9<", "\ud800<"), ids=ascii)
def test_exhausted_memory_is_memory_error(unit: str, tmp_path: Path) -> None:
    """With even small allocations failing, creating the exception must not
    need memory that is no longer there.

    Depending on the allocator, a few free blocks of the right size remain, so
    results are kept until one call fails.
    """
    code = """
import resource, sys
import markupsafe._speedups as speedups

s = sys.argv[1].encode("ascii").decode("unicode_escape") * 20
hard = resource.getrlimit(resource.RLIMIT_AS)[1]
with open("/proc/self/statm") as f:
    used = int(f.read().split()[0]) * resource.getpagesize()
resource.setrlimit(resource.RLIMIT_AS, (used + 30_000_000, hard))
hold = [None] * 200_000
results = [None] * 1000
i = 0

for size in (1 << 20, 1 << 16, 1 << 12, 1024, 600, *range(512, 0, -16)):
    try:
        while True:
            hold[i] = bytes(size)
            i += 1
    except MemoryError:
        pass

try:
    for i in range(1000):
        results[i] = speedups._escape_inner(s)
except MemoryError:
    outcome = "MemoryError"
else:
    outcome = "ok"

del hold, results
print(outcome)
"""
    escaped = unit.encode("unicode_escape").decode("ascii")
    assert run_python(code, tmp_path, escaped) == "MemoryError"


@pytest.mark.skipif(
    sys.version_info < (3, 14), reason="uses the interpreter API of Python 3.14"
)
def test_no_state_outlives_subinterpreter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Python objects kept in Rust statics would dangle once the interpreter
    that created them is gone. The debug allocator overwrites freed memory, so
    using such an object fails reliably.
    """
    # Free-threaded Python only has its own allocator.
    allocator = "debug" if FREE_THREADED else "malloc_debug"
    monkeypatch.setenv("PYTHONMALLOC", allocator)
    code = """
import _interpreters

config = _interpreters.new_config(
    "isolated",
    gil="shared",
    check_multi_interp_extensions=True,
    use_main_obmalloc=False,
)
interp = _interpreters.create(config)
check = r'''
import markupsafe._speedups as speedups
assert speedups._escape_inner("\\ud800<") == "\\ud800&lt;"
'''
error = _interpreters.exec(interp, check)
assert error is None, error
_interpreters.destroy(interp)
exec(check)
print("ok")
"""
    assert run_python(code, tmp_path) == "ok"


@pytest.mark.parametrize(
    "unit", ("a<", "\xe9<", "\xe9", "\u4e2d<", "\ud800<", "\ud800"), ids=ascii
)
def test_each_python_allocation_failure(unit: str, tmp_path: Path) -> None:
    """Fail the Nth CPython allocation, for every N. The result must be
    MemoryError or the correct string: never a panic, never the input
    returned unescaped, and no reference to the input may be kept. There is no
    warm-up call, so state created by the first call is covered as well.
    """
    pytest.importorskip("_testcapi")
    code = """
import sys, _testcapi
from markupsafe._speedups import _escape_inner as f

unit = sys.argv[1].encode("ascii").decode("unicode_escape")
outcomes = []

for n in range(2000):
    if outcomes[-10:] == [False] * 10:
        break
    s = "".join([unit] * 4)
    expected = s.replace("<", "&lt;")
    before = sys.getrefcount(s)
    result = None
    failed = False
    _testcapi.set_nomemory(n, n + 1)
    try:
        result = f(s)
    except MemoryError:
        failed = True
    finally:
        _testcapi.remove_mem_hooks()
    if not failed:
        assert result == expected, n
    result = None
    assert sys.getrefcount(s) == before, n
    outcomes.append(failed)

# Every allocation that was made to fail must have been reported. Input that
# needs no escaping is returned without allocating anything.
count = sum(outcomes)
assert (count > 0) is ("<" in unit) and len(outcomes) < 2000, (count, len(outcomes))
assert outcomes == [True] * count + [False] * (len(outcomes) - count), outcomes
print("ok")
"""
    escaped = unit.encode("unicode_escape").decode("ascii")
    assert run_python(code, tmp_path, escaped) == "ok"


@pytest.mark.skipif(sys.platform != "linux", reason="needs /proc")
@pytest.mark.parametrize("unit", ("a<", "\ud800<"), ids=ascii)
def test_no_native_heap_leak(unit: str, tmp_path: Path) -> None:
    """tracemalloc cannot see Rust's allocator, so watch the process size.
    A leaked copy of the text would add at least 20 MB.
    """
    code = """
import resource, sys
from markupsafe._speedups import _escape_inner as f

unit = sys.argv[1].encode("ascii").decode("unicode_escape")

def size():
    with open("/proc/self/statm") as fh:
        return int(fh.read().split()[0]) * resource.getpagesize()

s = unit * 100_000
for _ in range(20):
    f(s)
start = size()
for _ in range(100):
    f(s)
growth = size() - start
assert growth < 10_000_000, growth
print("ok")
"""
    escaped = unit.encode("unicode_escape").decode("ascii")
    assert run_python(code, tmp_path, escaped) == "ok"


@pytest.mark.parametrize("char", KINDS.values(), ids=KINDS)
def test_very_large(rust_module: ModuleType, char: str) -> None:
    """Large results are correct and not kept alive."""
    s = char * 10_000_000 + "<"
    result = rust_module._escape_inner(s)
    ok = result == char * 10_000_000 + "&lt;"
    assert ok
    fresh = "".join(["x"] * 3)
    assert sys.getrefcount(result) == sys.getrefcount(fresh)


def _measure(func: EscapeInner, s: str) -> tuple[int, int]:
    """The peak of traced memory during a call, and how much the input grew."""
    before = str.__sizeof__(s)
    tracemalloc.start()

    try:
        start = tracemalloc.get_traced_memory()[0]
        func(s)
        peak = tracemalloc.get_traced_memory()[1] - start
    finally:
        tracemalloc.stop()

    return peak, str.__sizeof__(s) - before


@pytest.mark.parametrize("special", ("", "<"))
@pytest.mark.parametrize("char", KINDS.values(), ids=KINDS)
def test_memory_matches_c(
    c_module: ModuleType, rust_module: ModuleType, char: str, special: str
) -> None:
    """Python's allocator is only asked for the result, and no UTF-8 copy stays in
    the input. Buffers allocated by Rust are not visible here, see the next test.
    """
    unit = char * 9 + special
    c_peak, c_growth = _measure(c_module._escape_inner, unit * 100_000)
    peak, growth = _measure(rust_module._escape_inner, unit * 100_000)
    assert abs(peak - c_peak) < 1_000
    assert growth == c_growth == 0


@pytest.mark.skipif(sys.platform != "linux", reason="needs /proc")
@pytest.mark.parametrize("char", KINDS.values(), ids=KINDS)
def test_peak_process_memory(char: str, tmp_path: Path) -> None:
    """The process grows by the size of the result. A second copy of the text, in
    whichever allocator, would double that.
    """
    code = """
import re, sys
from markupsafe._speedups import _escape_inner as f

def status(key):
    with open("/proc/self/status") as fh:
        return int(re.search(rf"^{key}:\\s+(\\d+) kB", fh.read(), re.M)[1]) * 1024

s = (chr(int(sys.argv[1])) * 9 + "<") * 1_000_000
f("<")
with open("/proc/self/clear_refs", "w") as fh:
    fh.write("5")  # reset the peak
before = status("VmRSS")
result = f(s)
growth = status("VmHWM") - before
size = sys.getsizeof(result)
assert abs(growth - size) < 1_000_000, (growth, size)
print("ok")
"""
    assert run_python(code, tmp_path, str(ord(char))) == "ok"


@pytest.mark.skipif(sys.platform != "linux", reason="needs RLIMIT_AS and /proc")
@pytest.mark.skipif(
    FREE_THREADED, reason="mimalloc reserves memory, so the limit has no effect"
)
@pytest.mark.parametrize("unit", ("<", "\ud800<"), ids=ascii)
def test_memory_error_keeps_no_reference(unit: str, tmp_path: Path) -> None:
    code = """
import resource, sys
from markupsafe._speedups import _escape_inner as f

unit = sys.argv[1].encode("ascii").decode("unicode_escape")
hard = resource.getrlimit(resource.RLIMIT_AS)[1]
failed = 0

for headroom in range(2, 80, 6):
    s = unit * 2_000_000
    before = sys.getrefcount(s)
    with open("/proc/self/statm") as fh:
        used = int(fh.read().split()[0]) * resource.getpagesize()
    resource.setrlimit(resource.RLIMIT_AS, (used + headroom * 1_000_000, hard))
    try:
        f(s)
    except MemoryError:
        failed += 1
    finally:
        resource.setrlimit(resource.RLIMIT_AS, (hard, hard))
    assert sys.getrefcount(s) == before, headroom
assert failed
print("ok")
"""
    escaped = unit.encode("unicode_escape").decode("ascii")
    assert run_python(code, tmp_path, escaped) == "ok"
