"""Memory use of `_escape_inner` per backend (METHODOLOGY.md, section 10).

    python3 memory.py                      # full run, writes results/memory.json
    python3 memory.py --quick --out PATH   # smoke test

The driver starts one worker (this file with --worker) per measurement, one at a
time, in the environment of the backend. Increments are stored in bytes.

Limits: "peak" (from VmHWM) is only good to about 0.25 MB and tends to read low;
the other values are read exactly. "live_bytes" is what glibc malloc has handed
out, without pymalloc's arenas (objects up to 512 bytes). tracemalloc sees only
what goes through Python's allocators, so it does NOT see the Rust buffers, and it
counts reserved memory that is never touched.
"""

from __future__ import annotations

import argparse
import ctypes
import gc
import hashlib
import json
import os
import platform
import re
import resource
import statistics
import subprocess
import sys
import tracemalloc
from datetime import datetime
from datetime import UTC
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # workers run with -I, which removes it

import datasets  # noqa: E402

BACKENDS = ("python", "c", "rust")
MODES = {"mmap": "glibc.malloc.mmap_threshold=131072", "default": None}
REPETITIONS = 3
EXTRA_REPETITIONS = 5  # for cells whose values are not stable
UNSTABLE_BYTES = 256 * 1024
UNSTABLE_SHARE = 0.05  # only applied to medians of at least 1 MB
TOLERANCE = 256 * 1024  # of the controls
CONTROL_BYTES = 10_000_000
# Expected (peak, held) of each control; all of them retain nothing.
CONTROLS = {
    "positive": (CONTROL_BYTES, CONTROL_BYTES),
    "transient": (2 * CONTROL_BYTES, CONTROL_BYTES),
    "null": (0, 0),
}
MANY_TOTAL = 10_000_000


def control_positive(_):
    return b"\x01" * CONTROL_BYTES  # not bytes(n): untouched pages are not resident


def control_transient(_):
    temporary = b"\x01" * CONTROL_BYTES
    result = b"\x02" * CONTROL_BYTES
    del temporary
    return result


def control_null(_):
    return None


# --- Worker -------------------------------------------------------------------


class Mallinfo2(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_size_t)
        for name in (
            "arena ordblks smblks hblks hblkhd usmblks fsmblks uordblks"
            " fordblks keepcost"
        ).split()
    ]


class Reader:
    """Stores raw /proc contents in preallocated buffers, parsed only at the end.

    Parsing between two points would allocate memory inside the measurement.
    """

    def __init__(self, names):
        libc = ctypes.CDLL(None)
        self.mallinfo2 = libc.mallinfo2
        self.mallinfo2.restype = Mallinfo2
        self.trim = libc.malloc_trim
        self.trim.argtypes = [ctypes.c_size_t]
        self.status = os.open("/proc/self/status", os.O_RDONLY)
        self.rollup = os.open("/proc/self/smaps_rollup", os.O_RDONLY)
        self.clear_refs = os.open("/proc/self/clear_refs", os.O_WRONLY)
        self.slots = {n: [bytearray(4096), bytearray(4096), None] for n in names}
        self.spare = [bytearray(4096), bytearray(4096), None]

    def read(self, slot):
        slot[2] = self.mallinfo2()
        os.preadv(self.status, [slot[0]], 0)
        os.preadv(self.rollup, [slot[1]], 0)

    def point(self, name):
        self.read(self.slots[name])

    def reset_peak(self):
        os.write(self.clear_refs, b"5")

    def parsed(self):
        def kb(buffer, key):
            return int(re.search(rb"^%s:\s+(\d+) kB" % key, buffer, re.M)[1])

        return {
            name: {
                "rss_kb": kb(status, b"VmRSS"),
                "hwm_kb": kb(status, b"VmHWM"),
                "anon_kb": kb(rollup, b"Anonymous"),
                "pss_kb": kb(rollup, b"Pss"),
                "vmswap_kb": kb(status, b"VmSwap"),
                "live_bytes": info.uordblks + info.hblkhd,
            }
            for name, (status, rollup, info) in self.slots.items()
        }


def load_backend(backend):
    """The function of this environment, proven to be the named implementation."""
    import markupsafe

    function = markupsafe._escape_inner
    provenance = json.loads((HERE / "results" / "provenance.json").read_text())
    info = provenance["environments"][backend]
    assert markupsafe.__file__ == info["package"], markupsafe.__file__
    if backend == "python":
        try:
            from markupsafe import _speedups
        except ImportError:
            pass
        else:
            raise AssertionError(f"python backend has {_speedups.__file__}")
        assert function.__module__ == "markupsafe._native"
        return function, None

    from markupsafe import _speedups

    assert function is _speedups._escape_inner
    digest = hashlib.sha256(Path(_speedups.__file__).read_bytes()).hexdigest()
    assert digest == info["sha256"], (backend, digest)
    return function, digest


def measure_os(function, spec):
    reader = Reader("ABCDE")
    s = datasets.fresh_copy(datasets.build(spec))
    function(datasets.fresh_copy("\udc80<" if spec.category == "surrogate" else "ä<"))
    gc.collect()
    gc.disable()
    reader.read(reader.spare)  # first use of everything the reader needs
    before = sys.getsizeof(s)

    reader.reset_peak()
    reader.point("A")
    result = function(s)
    reader.point("B")
    length = None if result is None else len(result)
    del result
    reader.point("C")
    reader.trim(0)
    reader.point("D")
    after = sys.getsizeof(s)
    del s
    reader.point("E")
    return reader.parsed(), [before, after], length


def measure_many(function, spec):
    reader = Reader("ACDE")
    count = MANY_TOTAL // spec.size
    pool = datasets.fresh_copies(datasets.build(spec), count)
    function(datasets.fresh_copy("ä<"))
    gc.collect()
    gc.disable()
    reader.read(reader.spare)
    before = sys.getsizeof(pool[0])

    reader.reset_peak()
    reader.point("A")
    for s in pool:
        function(s)
    reader.point("C")
    reader.trim(0)
    reader.point("D")
    after = sys.getsizeof(pool[0])
    s = None
    assert all(function(x) == datasets.expected(x) for x in pool[:100])
    del pool
    reader.point("E")
    return reader.parsed(), [before, after], count


def measure_tracemalloc(function, spec):
    s = datasets.fresh_copy(datasets.build(spec))
    function(datasets.fresh_copy("\udc80<" if spec.category == "surrogate" else "ä<"))
    gc.collect()
    gc.disable()
    before = sys.getsizeof(s)

    tracemalloc.start()
    tracemalloc.reset_peak()
    a = tracemalloc.get_traced_memory()
    result = function(s)
    b = tracemalloc.get_traced_memory()
    length = len(result)
    del result
    c = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    points = {
        name: {"traced_bytes": current, "traced_peak_bytes": peak}
        for name, (current, peak) in zip("ABC", (a, b, c), strict=True)
    }
    return points, [before, sys.getsizeof(s)], length


def worker(job):
    spec = datasets.Spec.parse(job["dataset"])
    function, digest = load_backend(job["backend"])
    if job["method"] == "control":
        function = globals()["control_" + job["function"]]

    strings = 1
    if job["method"] == "many":
        points, sizes, strings = measure_many(function, spec)
    elif job["method"] == "tracemalloc":
        points, sizes, length = measure_tracemalloc(function, spec)
    else:
        points, sizes, length = measure_os(function, spec)

    # Full check only now, so that it cannot influence any point.
    if job["method"] in ("os", "tracemalloc"):
        s = datasets.build(spec)
        want = datasets.expected(s)
        assert length == len(want), (length, len(want))
        assert function(s) == want, "wrong output"

    print(
        json.dumps(
            {
                "extension_sha256": digest,
                "cpus": sorted(os.sched_getaffinity(0)),
                "points": points,
                "getsizeof": sizes,
                "strings": strings,
                "nivcsw": resource.getrusage(resource.RUSAGE_SELF).ru_nivcsw,
            }
        )
    )


# --- Driver -------------------------------------------------------------------


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def number(path, divide=1):
    text = read(path)
    return None if text is None else int(text) // divide


def environment():
    cpu = "/sys/devices/system/cpu/cpu2"
    meminfo = dict(
        line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines()
    )
    swap = {key: int(meminfo[key].split()[0]) for key in ("SwapTotal", "SwapFree")}
    supplies = Path("/sys/class/power_supply")
    ac = next(supplies.glob("A*/online"), None)
    battery = next(supplies.glob("BAT*"), None)
    temperature = [
        number(z / "temp", 1000)
        for z in Path("/sys/class/thermal").glob("thermal_zone*")
        if read(z / "type") == "x86_pkg_temp"
    ]
    return {
        "ac_online": number(ac) if ac else None,
        "battery_status": read(battery / "status") if battery else None,
        "battery_percent": number(battery / "capacity") if battery else None,
        "no_turbo": number("/sys/devices/system/cpu/intel_pstate/no_turbo"),
        "governor": read(f"{cpu}/cpufreq/scaling_governor"),
        "energy_preference": read(f"{cpu}/cpufreq/energy_performance_preference"),
        "cur_freq_khz": number(f"{cpu}/cpufreq/scaling_cur_freq"),
        "temp_c": temperature[0] if temperature else None,
        "core_throttle_count": number(f"{cpu}/thermal_throttle/core_throttle_count"),
        "package_throttle_count": number(
            f"{cpu}/thermal_throttle/package_throttle_count"
        ),
        "sibling_busy": None,  # only matters for timing
        "loadavg": os.getloadavg()[0],
        "swap_used_kb": swap["SwapTotal"] - swap["SwapFree"],
    }


def run_worker(job):
    """One record. A process that was partly swapped out is repeated."""
    python = HERE / ".work" / "env" / job["backend"] / "bin" / "python"
    env = {k: v for k, v in os.environ.items() if k != "GLIBC_TUNABLES"}
    if MODES[job["mode"]]:
        env["GLIBC_TUNABLES"] = MODES[job["mode"]]

    # VmHWM comes from per-CPU counters that the kernel only sums approximately.
    # A process that runs on one CPU from its start has a much smaller error.
    cpu = max(os.sched_getaffinity(0))

    for attempt in range(3):
        before = environment()
        process = subprocess.run(
            [python, "-I", __file__, "--worker", json.dumps(job)],
            env=env,
            preexec_fn=lambda: os.sched_setaffinity(0, {cpu}),
            capture_output=True,
            text=True,
            timeout=300,
        )
        if process.returncode:
            sys.exit(f"worker failed: {job}\n{process.stderr}")
        output = json.loads(process.stdout)
        info = before | {k: output.pop(k) for k in ("nivcsw", "cpus")}
        for key in ("core_throttle_count", "package_throttle_count"):
            info[key] = [info[key], environment()[key]]
        swapped = any(p.get("vmswap_kb") for p in output["points"].values())
        record = job | output
        record |= {"attempt": attempt, "env": info, "valid": not swapped}
        record["reasons"] = ["VmSwap > 0"] if swapped else []
        yield record
        if not swapped:
            return


def metrics(record):
    """The increments of one record, in bytes."""
    points = record["points"]
    a = points["A"]

    def delta(point, key):
        scale = 1024 if key.endswith("_kb") else 1
        return (points[point][key] - a[key]) * scale

    if record["method"] == "tracemalloc":
        return {
            "peak": points["B"]["traced_peak_bytes"] - a["traced_bytes"],
            "held": delta("B", "traced_bytes"),
            "retained": delta("C", "traced_bytes"),
        }
    if record["method"] == "many":
        return {
            "growth_anon": delta("C", "anon_kb"),
            "growth_anon_trimmed": delta("D", "anon_kb"),
            "growth_live": delta("C", "live_bytes"),
        }
    out = {
        "peak": (points["B"]["hwm_kb"] - a["rss_kb"]) * 1024,
        "process_peak": points["B"]["hwm_kb"] * 1024,
    }
    for name, point in (("held", "B"), ("retained", "C"), ("trimmed", "D")):
        for key in ("rss_kb", "anon_kb", "pss_kb", "live_bytes"):
            out[f"{name}_{key.split('_')[0]}"] = delta(point, key)
    return out


def cell_of(record):
    keys = ("method", "backend", "function", "dataset", "mode")
    return tuple(record[k] for k in keys)


def group(records):
    cells = {}
    for record in records:
        if record["valid"]:
            cells.setdefault(cell_of(record), []).append(record)
    return cells


def is_unstable(records):
    values = [metrics(r) for r in records]
    for key in values[0]:
        # The process total and PSS depend on what else is running.
        if key == "process_peak" or "pss" in key:
            continue
        column = [v[key] for v in values]
        spread = max(column) - min(column)
        median = abs(statistics.median(column))
        if spread > UNSTABLE_BYTES or (
            median >= 1e6 and spread > UNSTABLE_SHARE * median
        ):
            return True
    return False


def summarize(records):
    summary = []
    for cell, members in group(records).items():
        values = [metrics(r) for r in members]
        row = dict(
            zip(("method", "backend", "function", "dataset", "mode"), cell, strict=True)
        )
        row["n"] = len(members)
        row["unstable"] = is_unstable(members)
        row["bytes"] = {
            key: {
                "median": statistics.median(v[key] for v in values),
                "min": min(v[key] for v in values),
                "max": max(v[key] for v in values),
            }
            for key in values[0]
        }
        if cell[0] == "many":
            count = members[0]["strings"]
            sizes = members[0]["getsizeof"]
            row["strings"] = count
            row["getsizeof_change"] = sizes[1] - sizes[0]
            row["anon_per_string"] = row["bytes"]["growth_anon"]["median"] / count
        summary.append(row)
    return summary


def overheads(summary):
    """(Rust - C) / C in percent, only where C needs at least 1 MB."""
    rows = {
        (r["method"], r["dataset"], r["mode"]): r
        for r in summary
        if r["backend"] == "c"
    }
    out = []
    for rust in summary:
        key = (rust["method"], rust["dataset"], rust["mode"])
        # tracemalloc does not see Rust's buffers, so it cannot compare the two.
        if rust["backend"] != "rust" or key not in rows or key[0] == "tracemalloc":
            continue
        percent = {}
        for name, stats in rust["bytes"].items():
            c = rows[key]["bytes"][name]["median"]
            percent[name] = (stats["median"] - c) / c * 100 if c >= 1e6 else None
        out.append(dict(zip(("method", "dataset", "mode"), key, strict=True)) | percent)
    return out


def jobs(method, quick):
    """One job per (cell, repetition)."""
    if method == "many":
        categories = ["cyrillic"] if quick else ["ascii", "cyrillic", "emoji"]
        sizes = [100] if quick else [100, 1_000]
        specs = [datasets.Spec(c, n, 0) for c in categories for n in sizes]
    elif quick:
        specs = [
            datasets.Spec(c, 1_000_000, 10) for c in ("ascii", "cyrillic", "surrogate")
        ]
    else:
        categories = ["ascii", "latin1", "cyrillic", "emoji", "surrogate"]
        specs = [
            datasets.Spec(c, n, d)
            for c in categories
            for n in (1_000_000, 10_000_000)
            for d in (0, 10)
        ]
        specs.append(datasets.Spec("ascii", 1_000_000, 100))
    return [
        {
            "backend": backend,
            "function": "inner",
            "method": method,
            "dataset": spec.id,
            "mode": mode,
            "repetition": repetition,
        }
        for repetition in range(1 if quick else REPETITIONS)
        for spec in specs
        # The malloc policy cannot change what tracemalloc sees.
        for mode in (["default"] if method == "tracemalloc" else MODES)
        for backend in BACKENDS
    ]


def run_controls():
    records, failures = [], []
    for name, (peak, held) in CONTROLS.items():
        for backend in BACKENDS:
            for mode in MODES:
                job = {
                    "backend": backend,
                    "function": name,
                    "method": "control",
                    "dataset": "ascii-1000000b-d0",
                    "mode": mode,
                    "repetition": 0,
                }
                record = list(run_worker(job))[-1]
                record["metrics"] = got = metrics(record | {"method": "os"})
                want = {"held_live": held, "retained_live": 0}
                # With the default policy glibc may reuse or keep resident pages,
                # so only the live bytes are known there. The null control has
                # nothing to reuse.
                if mode == "mmap" or name == "null":
                    want |= {"peak": peak, "held_rss": held, "held_anon": held}
                    want["retained_anon"] = 0
                off = {
                    k: got[k] for k, v in want.items() if abs(got[k] - v) > TOLERANCE
                }
                record["expected"] = want
                record["passed"] = not off and record["valid"]
                records.append(record)
                if not record["passed"]:
                    failures.append(f"{name} {backend} {mode}: {off or 'swapped'}")
    return records, failures


def datasets_hash():
    """The combined hash that `python datasets.py` prints."""
    specs = sorted({c.spec for m in datasets.MATRICES.values() for c in m()})
    digest = hashlib.sha256()
    for spec in specs:
        digest.update(f"{spec.id} {datasets.sha256(datasets.build(spec))}\n".encode())
    return digest.hexdigest()


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def campaign():
    provenance = (HERE / "results" / "provenance.json").read_bytes()
    cpu = re.search(r"model name\s*:\s*(.*)", Path("/proc/cpuinfo").read_text())
    git = ["git", "-C", str(HERE), "rev-parse", "HEAD"]
    return {
        "started": now(),
        "finished": None,
        "git_head": subprocess.check_output(git, text=True).strip(),
        "provenance_sha256": hashlib.sha256(provenance).hexdigest(),
        "datasets_sha256": datasets_hash(),
        "pyperf": None,  # not used here
        "python": json.loads(provenance)["tools"]["python"],
        "kernel": platform.release(),
        "cpu_model": cpu[1] if cpu else None,
        "reference_calibration_s": None,  # nothing is timed
        "rounds": None,
        "affinity": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true", help="small smoke test")
    parser.add_argument("--method", default="os,many,tracemalloc")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        return worker(json.loads(args.worker))

    methods = args.method.split(",")
    if unknown := set(methods) - {"os", "many", "tracemalloc"}:
        parser.error(f"unknown method: {unknown}")
    default = ".work/memory-quick.json" if args.quick else "results/memory.json"
    out = args.out or HERE / default
    out.parent.mkdir(parents=True, exist_ok=True)

    info = campaign()
    info["rounds"] = 1 if args.quick else REPETITIONS
    result = {"schema": 1, "campaign": info}

    result["controls"], failures = run_controls()
    if failures:
        out.write_text(json.dumps(result, indent=1) + "\n")
        sys.exit("controls failed:\n" + "\n".join(failures))
    print(f"{len(result['controls'])} controls passed", flush=True)

    todo = [job for method in methods for job in jobs(method, args.quick)]
    names = sorted({job["dataset"] for job in todo})
    result["datasets"] = {n: datasets.describe(datasets.Spec.parse(n)) for n in names}
    records = []
    with out.with_suffix(".jsonl").open("w") as log:

        def run(job):
            for record in run_worker(job):
                records.append(record)
                log.write(json.dumps(record) + "\n")
                log.flush()

        for i, job in enumerate(todo, 1):
            run(job)
            if i % 50 == 0 or i == len(todo):
                print(f"{i}/{len(todo)}", flush=True)

        if not args.quick:
            unstable = {c for c, m in group(records).items() if is_unstable(m)}
            print(f"{len(unstable)} unstable cells get {EXTRA_REPETITIONS} more runs")
            for job in [j for j in todo if j["repetition"] == 0]:
                if cell_of(job) in unstable:
                    for extra in range(EXTRA_REPETITIONS):
                        run(job | {"repetition": REPETITIONS + extra})

    info["finished"] = now()
    result["records"] = records
    result["summary"] = summarize(records)
    result["overhead_rust_vs_c_percent"] = overheads(result["summary"])
    out.write_text(json.dumps(result, indent=1) + "\n")
    invalid = sum(not r["valid"] for r in records)
    print(f"wrote {out}: {len(records)} records, {invalid} invalid (swapped)")


if __name__ == "__main__":
    main()
