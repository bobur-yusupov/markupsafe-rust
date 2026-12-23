"""Leaks, memory exhaustion and concurrent use of the Rust backend."""

from __future__ import annotations

import sys
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType

import pytest
from lina_support import model
from lina_support import run_python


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
@pytest.mark.parametrize("unit", ("<", "\xe9<", "\ud800<"), ids=ascii)
def test_out_of_memory_is_memory_error(unit: str, tmp_path: Path) -> None:
    """Running out of memory must raise, not abort the process or panic.
    Sweeping the limit makes each of the allocations fail in turn.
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
