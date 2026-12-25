"""One measurement in one process. Started by run.py, prints JSON.

usage: <env>/bin/python -I worker.py '{"part": ..., "dataset": ..., ...}'
"""

from __future__ import annotations

import ctypes
import gc
import hashlib
import json
import random
import resource
import sys
from collections import Counter
from importlib.machinery import ExtensionFileLoader
from importlib.util import module_from_spec
from importlib.util import spec_from_loader
from pathlib import Path
from statistics import median
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # dropped by -I

import datasets as ds  # noqa: E402

import markupsafe  # noqa: E402

TARGET = HERE.parent / ".work" / "profiling-target"
VALUES = 7
VALUE_SECONDS = 0.002  # each value repeats the step until it takes this long
PERIOD = 200  # code points, for the periodic order


def load_steps():
    loader = ExtensionFileLoader("steps", str(TARGET / "release" / "libsteps.so"))
    module = module_from_spec(spec_from_loader("steps", loader))
    loader.exec_module(module)
    return module


steps = load_steps()
inner = markupsafe._escape_inner


# --- Machine ------------------------------------------------------------------


def calibrate() -> float:
    """The loop from section 6 of METHODOLOGY.md, minimum of 5."""
    best = float("inf")
    for _ in range(5):
        x = 0
        start = perf_counter()
        for i in range(30_000):
            x += i & 3
        best = min(best, perf_counter() - start)
    return best


def calibrate_until(limit: float, seconds: float) -> float:
    """Repeat for up to `seconds` while the machine is slower than `limit`."""
    end = perf_counter() + seconds
    best = calibrate()
    while best > limit and perf_counter() < end:
        best = min(best, calibrate())
    return best


def extension_sha256() -> str | None:
    if inner.__module__ == "markupsafe._native":
        return None
    path = sys.modules["markupsafe._speedups"].__file__
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# --- Timing -------------------------------------------------------------------


def measure(actions: dict) -> dict[str, list[float]]:
    """Seconds per run for each action, which maps loops to total seconds.

    One value of every action in turn, so that drift affects all alike.
    """
    loops = {}
    for name, action in actions.items():
        loops[name] = 1
        while action(loops[name]) < VALUE_SECONDS:
            loops[name] *= 2
    values: dict[str, list[float]] = {name: [] for name in actions}
    for _ in range(VALUES):
        for name, action in actions.items():
            values[name].append(action(loops[name]) / loops[name])
    return values


def first_and_second_pass(spec: ds.Spec, s: str, action) -> dict[str, list[float]]:
    """Seconds per string for objects without, then with, cached UTF-8."""
    count = ds.pool_count(spec)
    result: dict[str, list[float]] = {"cold": [], "repass": []}
    for index in range(VALUES + 1):
        pool = ds.fresh_copies(s, count)
        if index == 0:
            assert not any(map(ds.utf8_is_cached, pool)), "the pool is not cold"
        ds.touch(pool)
        cold, repass = action(pool) / count, action(pool) / count
        if index:  # the first pool is the warm-up
            result["cold"].append(cold)
            result["repass"].append(repass)
    return result


# --- Parts --------------------------------------------------------------------


def count_pass(s: str) -> dict:
    """The C module's count pass: calls that fail at PyUnicode_New.

    `refused_tiny` is the same for two characters: the cost of call and error.
    """
    tiny = "<" + max(s)
    return {
        "refused": lambda n: steps.call_refused(inner, s, 1, n),
        "refused_tiny": lambda n: steps.call_refused(inner, tiny, 1, n),
    }


def part_steps(job: dict) -> dict:
    spec = ds.Spec.parse(job["dataset"])
    s = ds.build(spec)
    want = ds.expected(s)
    text = spec.category != "surrogate"
    data = s.encode("utf-8", "surrogatepass")
    out = want.encode("utf-8", "surrogatepass")
    max_char = {1: 127 if s.isascii() else 255, 2: 0xFFFF, 4: 0x10FFFF}[spec.kind]
    changed = want != s

    # First, so that nothing has been encoded or freed yet.
    pools = {"call": first_and_second_pass(spec, s, lambda p: steps.call(inner, p, 1))}
    if job["backend"] == "rust":
        pools["to_str"] = first_and_second_pass(spec, s, lambda p: steps.to_str(p, 1))

    inner(s)
    cached = job["backend"] == "rust" and text and not s.isascii()
    assert ds.utf8_is_cached(s) == cached, "unexpected state of the UTF-8 cache"
    actions = {
        "noop": lambda n: steps.call(callable, [s], n),
        "call": lambda n: steps.call(inner, [s], n),
    }
    if changed:
        actions["py_alloc"] = lambda n: steps.new_unicode(len(want), max_char, n)
        actions["memcpy"] = lambda n: steps.copy(out, n)
    if job["backend"] == "rust":
        assert steps.escaped(data, text) == out, "escape.rs differs from the model"
        actions["to_str"] = lambda n: steps.to_str([s], n)
        actions["scan"] = lambda n: steps.scan(data, text, n)
        if not text:
            actions["encode"] = lambda n: steps.encode(s, n)
        if changed:
            actions["escape"] = lambda n: steps.escape_all(data, text, n)
            actions["rust_alloc"] = lambda n: steps.rust_alloc(len(out), n)
        if changed and text:
            actions["new_str"] = lambda n: steps.new_str(out, n)
        if changed and not text:
            actions["new_bytes"] = lambda n: steps.new_bytes(out, n)
            actions["decode"] = lambda n: steps.decode(out, n)
    elif changed:
        actions |= count_pass(s)
    return {"values_s": measure(actions), "pools_s": pools, "_check": (s, want)}


def part_order(job: dict) -> dict:
    """The same characters, once as a repeated block and once shuffled."""
    text = ds.build(ds.Spec.parse(job["dataset"]))
    periodic = text[:PERIOD] * (len(text) // PERIOD)
    chars = list(periodic)
    random.Random(job["dataset"]).shuffle(chars)
    shuffled = "".join(chars)
    assert Counter(shuffled) == Counter(periodic)

    actions = {}
    for name, s in (("periodic", periodic), ("shuffled", shuffled)):
        actions[f"call_{name}"] = lambda n, s=s: steps.call(inner, [s], n)
        if job["backend"] == "rust":
            data = s.encode()
            actions[f"scan_{name}"] = lambda n, d=data: steps.scan(d, True, n)
        elif job["backend"] == "c" and ds.expected(s) != s:
            for key, action in count_pass(s).items():
                actions[f"{key}_{name}"] = action
    return {
        "values_s": measure(actions),
        "code_points": len(shuffled),
        "bytes": len(shuffled.encode()),
        "specials": sum(shuffled.count(c) for c in ds.SPECIALS),
        "_check": (shuffled, ds.expected(shuffled)),
    }


def part_faults(job: dict) -> dict:
    # expected() is only computed later: it would change malloc's history.
    s = ds.build(ds.Spec.parse(job["dataset"]))
    faults: list[float] = []

    def action(loops: int) -> float:
        before = resource.getrusage(resource.RUSAGE_SELF).ru_minflt
        seconds = steps.call(inner, [s], loops)
        after = resource.getrusage(resource.RUSAGE_SELF).ru_minflt
        faults.append((after - before) / loops)
        return seconds

    values = measure({"call": action})
    return {
        "values_s": values,
        "minflt_per_call": faults[-VALUES:],
        "_check": (s, None),
    }


def load_sampler():
    lib = ctypes.CDLL(str(TARGET / "sampler.so"))
    lib.start.argtypes = [ctypes.c_long]
    lib.data.restype = ctypes.POINTER(ctypes.c_uint64)
    lib.control.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_double]
    lib.control.restype = ctypes.c_double
    return lib


def file_offsets(addresses: list[int]) -> dict[str, dict[int, int]]:
    """Count the samples per file and offset in that file."""
    maps = []
    for line in Path("/proc/self/maps").read_text().splitlines():
        span, _, offset, _, _, *path = line.split(maxsplit=5)
        first, last = (int(x, 16) for x in span.split("-"))
        maps.append((first, last, int(offset, 16), path[0] if path else "[anonymous]"))
    result: dict[str, Counter] = {}
    for address in addresses:
        for first, last, offset, path in maps:
            if first <= address < last:
                result.setdefault(path, Counter())[address - first + offset] += 1
                break
        else:
            result.setdefault("[unknown]", Counter())[address] += 1
    return result


def sampled(lib, job: dict, action) -> dict:
    start = perf_counter()
    assert lib.start(job["interval_ns"]) == 0, "the timer could not be created"
    truth = action()
    count = lib.stop()
    seconds = perf_counter() - start
    # dlsym resolves these to the variant for this CPU, which has no symbol.
    libc = ctypes.CDLL(None)
    variants = {
        name: file_offsets([ctypes.cast(libc[name], ctypes.c_void_p).value])
        for name in ("memcpy", "memmove", "memset", "memchr")
    }
    return {
        "offsets": file_offsets(lib.data()[:count]),
        "libc_variants": variants,
        "samples": count,
        "seconds": seconds,
        "truth": truth,
    }


def part_sample(job: dict) -> dict:
    s = ds.build(ds.Spec.parse(job["dataset"]))
    lib = load_sampler()
    inner(s)
    loops = 1
    while (once := steps.call(inner, [s], loops)) < 0.02:
        loops *= 2
    loops = max(1, round(loops * job["seconds"] / once))
    result = sampled(lib, job, lambda: steps.call(inner, [s], loops))
    return result | {
        "calls": loops,
        "call_s": result["truth"] / loops,
        # The same again without the sampler, to see what it costs.
        "call_unsampled_s": steps.call(inner, [s], loops // 4 + 1) / (loops // 4 + 1),
        "_check": (s, None),
    }


def part_control(job: dict) -> dict:
    lib = load_sampler()
    n_a, n_b = job["iterations"]
    return sampled(lib, job, lambda: lib.control(n_a, n_b, job["seconds"]))


def main() -> None:
    job = json.loads(sys.argv[1])
    if job["part"] == "reference":
        calibrate_until(0, 0.1)
        print(json.dumps(median(calibrate() for _ in range(20))))
        return

    gc.disable()
    calibrate_until(0, 0.1)  # let the frequency governor ramp up
    limit = 1.25 * job["reference_s"]
    before = calibrate_until(limit, 1.0)
    result = globals()["part_" + job["part"]](job)
    after = calibrate_until(limit, 0.1)

    if "_check" in result:
        s, want = result.pop("_check")
        assert inner(ds.fresh_copy(s)) == (want or ds.expected(s)), "wrong output"
    result["calibration_s"] = [before, after]
    result["extension_sha256"] = extension_sha256()
    result["nivcsw"] = resource.getrusage(resource.RUSAGE_SELF).ru_nivcsw
    print(json.dumps(result))


if __name__ == "__main__":
    main()
