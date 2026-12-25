#!/usr/bin/env python3
"""Time `_escape_inner` and `escape` per backend (METHODOLOGY.md sections 6-9).

    python3 latency.py --matrix pilot
    python3 latency.py --matrix main,sensitivity,malloc [--resume]

The driver (this file under any python3) starts one worker (this file again,
under the backend's interpreter) per cell, backend and round. `throughput.py`
runs the same code for the large cells.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import gc
import hashlib
import io
import json
import math
import os
import platform
import random
import resource
import signal
import subprocess
import sys
import time
from collections import Counter
from collections import deque
from itertools import repeat
from pathlib import Path
from time import perf_counter

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # workers run with -I, which drops it

import datasets  # noqa: E402

PROVENANCE = HERE / "results" / "provenance.json"
DATASETS_SHA = "146783b1e3c7cb2e"  # printed by `python datasets.py`
WORKER_CPU = 2
SIBLING_CPU = 3
DRIVER_CPUS = range(4, 12)
ENV_OF = {"python": "python", "c": "c", "c_aa": "c", "c_o3": "c_o3", "rust": "rust"}
BASE_BACKENDS = ("python", "c", "rust")
MATRIX_BACKENDS = {
    "pilot": BASE_BACKENDS,
    "main": BASE_BACKENDS,
    # Alone, it needs the baseline and the subject. Merged with main, the block
    # is the union, so c_aa and c_o3 are the only extra processes.
    "sensitivity": ("c", "rust", "c_aa", "c_o3"),
    "malloc": BASE_BACKENDS,
    "expansion": BASE_BACKENDS,
    "content": BASE_BACKENDS,
}
ROUNDS = {
    "pilot": 2,
    "main": 8,
    "sensitivity": 8,
    "malloc": 8,
    "expansion": 7,
    "content": 8,
}
FIXED_MALLOC = (
    "glibc.malloc.mmap_threshold=33554432:glibc.malloc.trim_threshold=1073741824"
)

# Validity rules (section 7).
SLOW_LIMIT = 1.25  # calibration above this x reference rejects the block
FAST_LIMIT = 0.85  # calibration below this x reference ...
FAST_IN_A_ROW = 3  # ... in this many processes in a row stops the campaign
REFERENCE_RUNS = 20
MAX_ATTEMPTS = 3
MIN_VALID_ROUNDS = 6
MAX_REJECTED = 0.25
MIN_BATTERY = 30
POWER_KEYS = ("ac_online", "no_turbo", "governor", "energy_preference")

# Cooling pause before each worker (methodology section 13).
COOL_BELOW_C = 80
COOL_MAX_S = 1.0

MIN_VALUE_S = 0.005  # loops are doubled until one value takes this long


class Stop(Exception):
    """The campaign must not continue."""


# --- System state (driver and worker) ---------------------------------------


def _read(path: str | Path) -> str | None:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def _number(path: str | Path) -> int | None:
    text = _read(path)
    return None if text is None else int(text)


def power_state() -> dict[str, object]:
    cpu = f"/sys/devices/system/cpu/cpu{WORKER_CPU}/cpufreq"
    supplies = sorted(Path("/sys/class/power_supply").glob("*"))
    mains = [p for p in supplies if _read(p / "type") == "Mains"]
    # Not every "Battery" supply is the laptop's (pens and touchpads have one).
    battery = next((p for p in supplies if p.name.startswith("BAT")), None)
    return {
        "ac_online": _number(mains[0] / "online") if mains else None,
        "battery_status": _read(battery / "status") if battery else None,
        "battery_percent": _number(battery / "capacity") if battery else None,
        "no_turbo": _number("/sys/devices/system/cpu/intel_pstate/no_turbo"),
        "governor": _read(f"{cpu}/scaling_governor"),
        "energy_preference": _read(f"{cpu}/energy_performance_preference"),
    }


def _throttle(kind: str) -> int | None:
    cpu = f"/sys/devices/system/cpu/cpu{WORKER_CPU}"
    return _number(f"{cpu}/thermal_throttle/{kind}_throttle_count")


def _temperature() -> float | None:
    topology = f"/sys/devices/system/cpu/cpu{WORKER_CPU}/topology"
    wanted = f"Core {_read(f'{topology}/core_id')}"
    for label in Path("/sys/class/hwmon").glob("*/temp*_label"):
        if _read(label) == wanted:
            value = _number(str(label).replace("_label", "_input"))
            return None if value is None else value / 1000
    return None


def _cpu_ticks(cpu: int) -> tuple[int, int]:
    """(busy, total) from /proc/stat."""
    for line in Path("/proc/stat").read_text().splitlines():
        name, *fields = line.split()
        if name == f"cpu{cpu}":
            ticks = [int(f) for f in fields[:8]]
            return sum(ticks) - ticks[3] - ticks[4], sum(ticks)
    return 0, 0


def _swap_used_kb() -> int:
    lines = Path("/proc/meminfo").read_text().splitlines()
    info = {line.split(":")[0]: int(line.split()[1]) for line in lines}
    return info["SwapTotal"] - info["SwapFree"]


# --- Worker -----------------------------------------------------------------


def spin(seconds: float) -> None:
    end = perf_counter() + seconds
    while perf_counter() < end:
        pass


def calibration() -> float:
    best = math.inf
    for _ in range(5):
        x = 0
        t0 = perf_counter()
        for i in range(30_000):
            x += i & 3
        best = min(best, perf_counter() - t0)
    return best


def warm(loops, f, s):
    it = repeat(None, loops)
    t0 = perf_counter()
    for _ in it:
        f(s)  # the result is freed here, inside the timing
    return perf_counter() - t0


def one_pass(f, pool):
    t0 = perf_counter()
    for s in pool:
        f(s)
    return perf_counter() - t0


def minflt() -> int:
    return resource.getrusage(resource.RUSAGE_SELF).ru_minflt


def pool(loops, f, s, count):
    """Totals over `loops` pools: cold, repass, free, faults of the cold pass."""
    cold = repass = free = 0.0
    faults = 0
    for _ in range(loops):
        p = datasets.fresh_copies(s, count)
        datasets.touch(p)
        before = minflt()
        cold += one_pass(f, p)
        faults += minflt() - before
        repass += one_pass(f, p)
        t0 = perf_counter()
        p.clear()
        free += perf_counter() - t0
    return cold, repass, free, faults


def load_backend(backend: str, sha: str):
    """Import markupsafe and prove that it is the expected build."""
    import markupsafe
    from markupsafe import _native

    try:
        from markupsafe import _speedups
    except ImportError:
        _speedups = None
    if backend == "python":
        assert _speedups is None, "the python environment has an extension"
        assert markupsafe._escape_inner is _native._escape_inner
    else:
        assert _speedups is not None, f"{backend}: no extension"
        got = hashlib.sha256(Path(_speedups.__file__).read_bytes()).hexdigest()
        assert got == sha, f"{backend}: extension hash {got[:16]}, expected {sha[:16]}"
        assert markupsafe._escape_inner is _speedups._escape_inner
    return markupsafe


def caches_utf8(backend: str, s: str) -> bool:
    """Whether this backend leaves a UTF-8 copy in `s` (methodology section 4)."""
    if backend != "rust" or s.isascii():
        return False
    try:
        s.encode()  # creates no cache; surrogates cannot be encoded or cached
    except UnicodeEncodeError:
        return False
    return True


def check_pool_objects(f, backend: str, s: str, count: int) -> None:
    """Checked on a sacrificial pool: reading the cache state walks every string,
    which would change the CPU cache state of a pool that is being measured."""
    p = datasets.fresh_copies(s, count)
    datasets.touch(p)
    assert len({id(s), *map(id, p)}) == count + 1, "pool objects are not distinct"
    assert not any(map(datasets.utf8_is_cached, p)), "UTF-8 cached before cold pass"
    one_pass(f, p)
    want = caches_utf8(backend, s)
    assert all(datasets.utf8_is_cached(x) is want for x in p), (
        f"{backend}: UTF-8 cached after the cold pass should be {want}"
    )
    assert not datasets.utf8_is_cached(s), "the pool's source string got a cache"


def worker(args: argparse.Namespace) -> None:
    import pyperf

    function, scenario, dataset = args.cell.split("/")
    spec = datasets.Spec.parse(dataset)
    markupsafe = load_backend(args.backend, args.sha)
    f = markupsafe._escape_inner if function == "inner" else markupsafe.escape
    s = datasets.build(spec)
    gc.disable()

    env = {**power_state(), "core_throttle_count": [_throttle("core")]}
    env["package_throttle_count"] = [_throttle("package")]
    sibling = _cpu_ticks(SIBLING_CPU)
    switches = resource.getrusage(resource.RUSAGE_SELF).ru_nivcsw

    spin(0.1)
    before = calibration()
    deadline = perf_counter() + 1
    while before > SLOW_LIMIT * args.reference and perf_counter() < deadline:
        spin(0.05)
        before = calibration()

    count = datasets.pool_count(spec) if scenario == "pool" else None
    loops = 1
    if count:
        check_pool_objects(f, args.backend, s, count)
        while pool(loops, f, s, count)[0] < MIN_VALUE_S:
            loops *= 2
    else:
        while warm(loops, f, s) < MIN_VALUE_S:
            loops *= 2
        cached = datasets.utf8_is_cached(s)
        assert cached is caches_utf8(args.backend, s), f"warm: UTF-8 cached is {cached}"

    values = {10_000_000: 3 if count else 5, 1_000_000: 5}.get(spec.size, 10)
    side: list[tuple[float, float, float]] = []  # repass, free, faults per call

    def time_func(n):
        if count:
            cold, repass, free, faults = pool(n, f, s, count)
            side.append((repass / count / n, free / count / n, faults / count / n))
            return cold / count  # pyperf divides by loops
        start = minflt()
        elapsed = warm(n, f, s)
        side.append((0.0, 0.0, (minflt() - start) / n))
        return elapsed

    runner = pyperf.Runner()
    runner.parse_args(
        ["--worker", "--worker-task=0", f"--loops={loops}", "-w", "1", "-n"]
        + [str(values), f"--affinity={WORKER_CPU}", "-q"]
    )
    with contextlib.redirect_stdout(io.StringIO()):
        bench = runner.bench_time_func(args.cell, time_func)
    run = bench.get_runs()[0]
    measured = list(run.values)
    result = {
        "loops": loops,
        "pool_count": count,
        "warmup_s": [value for _, value in run.warmups],
        "values_s": {"warm": measured},
        "noop_s": None,
        "minflt_per_call": [faults for _, _, faults in side[1:]],  # [0] is warm-up
    }
    if count:
        result["values_s"] = {
            "cold": measured,
            "repass": [repass for repass, _, _ in side[1:]],
            "free": [free for _, free, _ in side[1:]],
        }
    elif spec.size <= datasets.LATENCY_MAX:
        warm(loops, callable, s)
        result["noop_s"] = [warm(loops, callable, s) / loops for _ in range(values)]

    after = calibration()
    deadline = perf_counter() + 0.1
    while after > SLOW_LIMIT * args.reference and perf_counter() < deadline:
        after = min(after, calibration())
    result["calibration_s"] = [before, after]

    output = f(datasets.fresh_copy(s))
    if spec.size <= datasets.LATENCY_MAX:
        assert output == datasets.expected(datasets.fresh_copy(s)), "wrong output"
    assert len(output) == args.length, f"output length {len(output)}, not {args.length}"

    busy, total = (b - a for a, b in zip(sibling, _cpu_ticks(SIBLING_CPU), strict=True))
    env["core_throttle_count"].append(_throttle("core"))
    env["package_throttle_count"].append(_throttle("package"))
    env["cur_freq_khz"] = _number(
        f"/sys/devices/system/cpu/cpu{WORKER_CPU}/cpufreq/scaling_cur_freq"
    )
    env["temp_c"] = _temperature()
    env["sibling_busy"] = round(busy / total, 3) if total else 0.0
    env["nivcsw"] = resource.getrusage(resource.RUSAGE_SELF).ru_nivcsw - switches
    env["loadavg"] = os.getloadavg()[0]
    env["swap_used_kb"] = _swap_used_kb()
    env["power_end"] = power_state()
    result["env"] = env
    print(json.dumps(result))


def verify_worker(args: argparse.Namespace) -> None:
    """Step 0: hashes of both functions' outputs for every dataset. Untimed."""
    markupsafe = load_backend(args.backend, args.sha)
    out = {}
    for dataset in args.verify.split(","):
        spec = datasets.Spec.parse(dataset)
        out[dataset] = [
            datasets.sha256(f(datasets.build(spec)))
            for f in (markupsafe._escape_inner, markupsafe.escape)
        ]
    print(json.dumps(out))


def calibrate_worker() -> None:
    import pyperf

    spin(0.1)
    print(json.dumps({"calibration_s": calibration(), "pyperf": pyperf.__version__}))


# --- Driver: processes ------------------------------------------------------


def worker_command(backend: str, *args: str) -> list[str]:
    python = HERE / ".work" / "env" / ENV_OF[backend] / "bin" / "python"
    return [str(python), "-I", "-B", str(HERE / "latency.py"), *args]


def worker_environ(malloc: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k != "GLIBC_TUNABLES" and not k.startswith("MALLOC_")
    }
    if malloc == "fixed":
        env["GLIBC_TUNABLES"] = FIXED_MALLOC
    return env


def _last_json(process: subprocess.CompletedProcess, what: str) -> dict:
    if process.returncode:
        raise Stop(f"{what} failed ({process.returncode}): {process.stderr[-1500:]}")
    return json.loads(process.stdout.splitlines()[-1])


def cool_down() -> float:
    """Wait while the worker's core is hot. Returns the seconds waited."""
    start = perf_counter()
    while (_temperature() or 0) >= COOL_BELOW_C:
        if perf_counter() - start >= COOL_MAX_S:
            break
        time.sleep(0.05)
    return round(perf_counter() - start, 3)


def run_worker(backend, sha, cell, reference, length, malloc) -> dict:
    command = ["taskset", "-c", str(WORKER_CPU)] + worker_command(
        backend,
        *("--cell", cell, "--backend", ENV_OF[backend], "--sha", sha),
        *("--reference", repr(reference), "--length", str(length)),
    )
    cooled = cool_down()
    start = perf_counter()
    process = subprocess.run(
        command, capture_output=True, text=True, env=worker_environ(malloc)
    )
    wall = perf_counter() - start
    result = _last_json(process, f"worker {backend} {cell}")
    result["wall_s"] = round(wall, 4)
    result["cooling_s"] = cooled
    return result


def measure_reference() -> tuple[float, str]:
    """Median calibration on the worker's CPU, and the workers' pyperf version."""
    command = ["taskset", "-c", str(WORKER_CPU)] + worker_command("c", "--calibrate")
    runs = [
        _last_json(
            subprocess.run(command, capture_output=True, text=True), "calibration"
        )
        for _ in range(REFERENCE_RUNS)
    ]
    values = sorted(run["calibration_s"] for run in runs)
    middle = (values[(len(values) - 1) // 2] + values[len(values) // 2]) / 2
    return middle, runs[0]["pyperf"]


def verify_outputs(backends: set[str], specs: list, hashes: dict[str, str]) -> None:
    ids = [spec.id for spec in specs]
    want = {
        spec.id: datasets.sha256(datasets.expected(datasets.build(spec)))
        for spec in specs
    }
    # In parallel on the driver's cores: nothing is being timed.
    running = {
        env: subprocess.Popen(
            worker_command(
                env,
                *("--verify", ",".join(ids), "--backend", env, "--sha", hashes[env]),
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=worker_environ("default"),
        )
        for env in sorted({ENV_OF[b] for b in backends})
    }
    problems = []
    for env, process in running.items():
        out, err = process.communicate()
        if process.returncode:
            problems.append(f"{env}: {err[-1500:]}")
            continue
        got = json.loads(out.splitlines()[-1])
        problems += [
            f"{env} {i}: wrong output" for i in ids if got[i] != [want[i], want[i]]
        ]
    if problems:
        raise Stop("output verification failed: " + "; ".join(problems[:5]))


# --- Driver: plan and records ------------------------------------------------


def cells_of(matrix: str, script: str, substring: str | None) -> list:
    return [
        cell
        for cell in datasets.MATRICES[matrix]()
        if cell.script == script and (substring or "") in cell.id
    ]


def plan_blocks(matrices, script, rounds, number: int, substring=None) -> list[dict]:
    """The blocks of round `number`, in the order in which they are run.

    One block per (cell, malloc policy), shared by all matrices that list it.
    Its `backends` maps each backend to the first matrix that asks for it.
    """
    blocks: dict[tuple[str, str], dict] = {}
    for matrix in matrices:
        if number >= rounds[matrix]:
            continue
        malloc = "fixed" if matrix == "malloc" else "default"
        for cell in cells_of(matrix, script, substring):
            block = blocks.setdefault(
                (cell.id, malloc),
                {"cell": cell, "malloc": malloc, "matrices": [], "backends": {}},
            )
            block["matrices"].append(matrix)
            for backend in MATRIX_BACKENDS[matrix]:
                block["backends"].setdefault(backend, matrix)
    plan = list(blocks.values())
    rng = random.Random(number)
    rng.shuffle(plan)
    for position, block in enumerate(plan):
        block["position"] = position
        block["order"] = list(block["backends"])
        rng.shuffle(block["order"])
    return plan


def rejection_reasons(record: dict, reference: float) -> list[str]:
    reasons = [
        f"calibration {when} {value:.6f} s > {SLOW_LIMIT} x reference"
        for when, value in zip(
            ("before", "after"), record["calibration_s"], strict=True
        )
        if value > SLOW_LIMIT * reference
    ]
    return reasons


def check_power(expected: dict, state: dict) -> None:
    changed = [
        f"{key} {expected[key]} -> {state[key]}"
        for key in POWER_KEYS
        if state[key] != expected[key]
    ]
    if changed:
        raise Stop("power state changed: " + ", ".join(changed))
    percent = state["battery_percent"]
    if percent is not None and percent < MIN_BATTERY:
        raise Stop(f"battery at {percent}%, below {MIN_BATTERY}%")


def read_log(path: Path) -> list[dict]:
    lines = []
    for line in path.read_text().splitlines():
        try:
            lines.append(json.loads(line))
        except json.JSONDecodeError:  # cut off when the driver was killed
            continue
    return lines


class Log:
    """The JSON Lines file, flushed after every line."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        cut = path.exists() and not path.read_text().endswith("\n")
        self.file = path.open("a")
        if cut:
            self.file.write("\n")

    def write(self, kind: str, data: dict) -> None:
        self.file.write(json.dumps({"type": kind, **data}) + "\n")
        self.file.flush()


def block_key(data: dict) -> tuple:
    return data["round"], data["cell"], data["malloc"]


def convert(log_path: Path, out: Path) -> dict:
    """The log as one result file in the format of section 8."""
    lines = read_log(log_path)
    campaign, described = lines[0]["campaign"], lines[0]["datasets"]
    # `run` separates the block that was interrupted from its repetition.
    blocks = {
        (*block_key(b), b["attempt"], b["run"]): b
        for b in lines
        if b["type"] == "block"
    }
    records = []
    for line in lines:
        if line["type"] != "record":
            continue
        record = {k: v for k, v in line.items() if k not in ("type", "run", "cell")}
        block = blocks.get((*block_key(line), line["attempt"], line["run"]))
        if block is None:
            record["valid"] = False
            record["reasons"] = [*record["reasons"], "block was not completed"]
        elif not block["valid"]:
            record["valid"] = False
            record["reasons"] = block["reasons"]
        records.append(record)

    ends = [line for line in lines if line["type"] in ("stop", "finished")]
    end = ends[-1] if ends else {}
    valid_rounds: Counter[str] = Counter()
    for r in records:
        key = f"{r['function']}/{r['scenario']}/{r['dataset']} {r['backend']}"
        valid_rounds[f"{key} malloc={r['malloc']}"] += r["valid"]
    rejected = [b for b in blocks.values() if not b["valid"]]
    summary = {
        "blocks": len(blocks),
        "rejected_blocks": len(rejected),
        "rejections_by_backend": Counter(b for x in rejected for b in x["culprits"]),
        "cells_below_min_valid_rounds": sorted(
            k for k, n in valid_rounds.items() if n < MIN_VALID_ROUNDS
        ),
        "campaign_invalid": len(rejected) > MAX_REJECTED * len(blocks),
    }
    result = {
        "schema": 1,
        "campaign": {
            **campaign,
            "finished": end.get("time") if end.get("type") == "finished" else None,
            "stopped": end.get("reason"),
        },
        "summary": summary,
        "datasets": described,
        "records": records,
    }
    temporary = out.with_name(out.name + ".tmp")
    temporary.write_text(json.dumps(result, indent=1) + "\n")
    temporary.replace(out)
    return summary


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def load_datasets() -> tuple[str, dict]:
    """describe() of every spec, and the combined hash as datasets.py prints it."""
    specs = sorted({c.spec for m in datasets.MATRICES.values() for c in m()})
    described = {spec.id: datasets.describe(spec) for spec in specs}
    digest = hashlib.sha256()
    for spec in specs:
        digest.update(f"{spec.id} {described[spec.id]['sha256']}\n".encode())
    return digest.hexdigest(), described


def campaign_header(script, matrices, rounds, substring) -> tuple[dict, dict]:
    provenance = PROVENANCE.read_bytes()
    digest, described = load_datasets()
    if not digest.startswith(DATASETS_SHA):
        raise Stop(f"datasets changed: combined hash {digest[:16]}, not {DATASETS_SHA}")
    used = {c.spec.id for m in matrices for c in cells_of(m, script, substring)}
    harness = hashlib.sha256()
    for name in ("latency.py", "throughput.py", "datasets.py"):
        harness.update((HERE / name).read_bytes())
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True, text=True
    )
    cpu = next(
        line.split(": ", 1)[1]
        for line in Path("/proc/cpuinfo").read_text().splitlines()
        if line.startswith("model name")
    )
    header = {
        "script": script,
        "matrices": matrices,
        "cells_filter": substring,
        "rounds": max(rounds.values()),
        "rounds_per_matrix": rounds,
        "git_head": head.stdout.strip(),
        "provenance_sha256": hashlib.sha256(provenance).hexdigest(),
        "datasets_sha256": digest,
        "harness_sha256": harness.hexdigest(),
        "python": json.loads(provenance)["environments"]["c"]["python"],
        "kernel": platform.release(),
        "cpu_model": cpu,
        "affinity": WORKER_CPU,
    }
    return header, {k: v for k, v in described.items() if k in used}


def check_resume(header: dict, old: dict) -> None:
    keys = ("script", "matrices", "cells_filter", "rounds_per_matrix", "kernel")
    keys += ("provenance_sha256", "datasets_sha256", "harness_sha256")
    differ = [k for k in keys if header[k] != old[k]]
    if differ:
        raise Stop(f"cannot resume, the campaign differs in: {', '.join(differ)}")


def campaign(script, matrices, rounds, substring, out: Path, resume: bool) -> int:
    plans = [
        plan_blocks(matrices, script, rounds, r, substring)
        for r in range(max(rounds.values()))
    ]
    if not any(plans):
        print(f"{'+'.join(matrices)} has no {script} cells here, nothing to do")
        return 0
    log_path = out.with_suffix(".jsonl")
    if resume and not log_path.exists():
        raise Stop(f"nothing to resume: {log_path} does not exist")
    if not resume:
        for path in (log_path, out):
            if path.exists():
                raise Stop(f"{path} exists; use --resume or another --out")

    header, described = campaign_header(script, matrices, rounds, substring)
    hashes = {
        name: env["sha256"] or ""
        for name, env in json.loads(PROVENANCE.read_bytes())["environments"].items()
    }
    lines = read_log(log_path) if resume else []
    if resume:
        check_resume(header, lines[0]["campaign"])
        header = lines[0]["campaign"]
        check_power(header["power"], power_state())

    backends = {b for plan in plans for block in plan for b in block["backends"]}
    specs = sorted({block["cell"].spec for plan in plans for block in plan})
    print(f"verifying {len(specs)} datasets on {len(backends)} backends", flush=True)
    verify_outputs(backends, specs, hashes)

    if not resume:
        header["started"] = now()
        header["power"] = power_state()
        header["reference_calibration_s"], header["pyperf"] = measure_reference()
        check_power(header["power"], power_state())
    reference = header["reference_calibration_s"]
    print(f"reference calibration {reference * 1000:.3f} ms", flush=True)

    log = Log(log_path)
    if not resume:
        log.write("campaign", {"campaign": header, "datasets": described})
    run = sum(line["type"] == "run" for line in lines)
    log.write("run", {"time": now()})
    finished = [line for line in lines if line["type"] == "block"]
    attempts = Counter(block_key(b) for b in finished)
    done = {block_key(b) for b in finished if b["valid"]}
    done |= {key for key, n in attempts.items() if n >= MAX_ATTEMPTS}
    fast = 0  # processes in a row with a calibration below the lower limit
    status = 0
    try:
        for number, plan in enumerate(plans):
            todo = [
                block
                for block in plan
                if (number, block["cell"].id, block["malloc"]) not in done
            ]
            # On resumption, blocks that were rejected before go to the end again.
            queue = deque(
                sorted(
                    todo,
                    key=lambda b: attempts[number, b["cell"].id, b["malloc"]] > 0,
                )
            )
            retries = sum(b["round"] == number and b["attempt"] > 0 for b in finished)
            start = perf_counter()
            rejected = 0
            while queue:
                block = queue.popleft()
                cell, malloc = block["cell"], block["malloc"]
                key = number, cell.id, malloc
                attempt = attempts[key]
                order, position = block["order"], block["position"]
                if attempt:
                    seed = f"{number}/{cell.id}/{malloc}/{attempt}"
                    order = random.Random(seed).sample(order, len(order))
                    position = len(plan) + retries
                    retries += 1
                identity = {
                    "round": number,
                    "cell": cell.id,
                    "malloc": malloc,
                    "attempt": attempt,
                    "run": run,
                }
                reasons, culprits = [], []
                for index, backend in enumerate(order):
                    sha = hashes[ENV_OF[backend]]
                    result = run_worker(
                        backend,
                        sha,
                        cell.id,
                        reference,
                        described[cell.spec.id]["output_code_points"],
                        malloc,
                    )
                    own = rejection_reasons(result, reference)
                    log.write(
                        "record",
                        {
                            "backend": backend,
                            "extension_sha256": sha or None,
                            "matrix": block["backends"][backend],
                            "matrices": block["matrices"],
                            "function": cell.function,
                            "scenario": cell.scenario,
                            "dataset": cell.spec.id,
                            "position": position,
                            "position_in_block": index,
                            **identity,
                            **result,
                            "valid": not own,
                            "reasons": own,
                        },
                    )
                    if own:
                        reasons += [f"{backend}: {r}" for r in own]
                        culprits.append(backend)
                    check_power(header["power"], result["env"])
                    check_power(header["power"], result["env"]["power_end"])
                    low = min(result["calibration_s"]) < FAST_LIMIT * reference
                    fast = fast + 1 if low else 0
                    if fast >= FAST_IN_A_ROW:
                        raise Stop(
                            f"calibration below {FAST_LIMIT} x reference in {fast} "
                            "processes in a row: wrong reference or power state"
                        )
                log.write(
                    "block",
                    {
                        **identity,
                        "valid": not reasons,
                        "reasons": reasons,
                        "culprits": culprits,
                    },
                )
                attempts[key] += 1
                if reasons:
                    rejected += 1
                    if attempts[key] < MAX_ATTEMPTS:
                        queue.append(block)
            print(
                f"round {number + 1}/{len(plans)}: {len(todo)} blocks,"
                f" {rejected} rejections, {(perf_counter() - start) / 60:.1f} min",
                flush=True,
            )
        log.write("finished", {"time": now()})
    except (Stop, KeyboardInterrupt) as error:
        reason = str(error) if isinstance(error, Stop) else "interrupted"
        log.write("stop", {"time": now(), "reason": reason})
        print(f"STOPPED: {reason}\nresume with --resume", file=sys.stderr)
        status = 2 if isinstance(error, Stop) else 130
    summary = convert(log_path, out)
    invalid = ", CAMPAIGN INVALID" if summary["campaign_invalid"] else ""
    print(
        f"wrote {out}: {summary['rejected_blocks']}/{summary['blocks']} blocks"
        f" rejected, {len(summary['cells_below_min_valid_rounds'])} cell-backends"
        f" with fewer than {MIN_VALID_ROUNDS} valid rounds{invalid}"
    )
    return status


# --- Driver: estimate and command line ----------------------------------------


def estimate(matrices, rounds, substring, folder: Path) -> int:
    """Campaign time of both scripts from the wall times of the pilot."""
    walls: list[tuple[str, str, int, float]] = []
    for script in ("latency", "throughput"):
        path = folder / f"{script}-pilot.json"
        if not path.exists():
            raise Stop(f"--estimate needs the pilot results: {path} is missing")
        for r in json.loads(path.read_text())["records"]:
            size = datasets.Spec.parse(r["dataset"]).size
            wall = r["wall_s"] + r["cooling_s"]
            walls.append((r["backend"], r["scenario"], size, wall))

    def wall(backend, cell) -> float:
        """Mean over the pilot's nearest size, same scenario and backend."""
        backend = "c" if backend.startswith("c_") else backend
        rows = [w for w in walls if w[0] == backend and w[1] == cell.scenario]
        rows = rows or [w for w in walls if w[1] == cell.scenario] or walls

        def distance(row):
            return abs(math.log(row[2] / cell.spec.size))

        nearest = min(map(distance, rows))
        chosen = [row[3] for row in rows if distance(row) == nearest]
        return sum(chosen) / len(chosen)

    total = 0.0
    for script in ("latency", "throughput"):
        seconds = processes = 0
        for number in range(max(rounds.values())):
            for block in plan_blocks(matrices, script, rounds, number, substring):
                for backend in block["backends"]:
                    seconds += wall(backend, block["cell"])
                    processes += 1
        print(f"{script}: {processes} processes, {seconds / 60:.1f} min")
        total += seconds
    print(
        f"total {total / 60:.1f} min, {total * 1.12 / 60:.1f} min with 12% repeated"
        " blocks (step 0 and reference not included)"
    )
    if total * 1.12 > 45 * 60:
        print("over 45 min: drop the expansion first, then use --rounds 7")
    return 0


def main(script: str = "latency") -> int:
    parser = argparse.ArgumentParser(description=f"{script} campaign")
    parser.add_argument("--matrix", required=True, help="comma-separated names")
    parser.add_argument("--rounds", type=int, help="override every matrix")
    parser.add_argument("--cells", help="only cells whose id contains this")
    parser.add_argument("--out", type=Path, help="result file (.json)")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--estimate", action="store_true")
    options = parser.parse_args()

    matrices = list(dict.fromkeys(options.matrix.split(",")))
    unknown = [m for m in matrices if m not in datasets.MATRICES]
    if unknown:
        parser.error(f"unknown matrix: {', '.join(unknown)}")
    if "pilot" in matrices and len(matrices) > 1:
        parser.error("the pilot is run on its own")
    matrices.sort(key=list(datasets.MATRICES).index)  # same plan for any order
    if options.rounds is not None and options.rounds < 1:
        parser.error("--rounds must be at least 1")
    rounds = {m: options.rounds or ROUNDS[m] for m in matrices}

    # Separate names per kind of campaign, and nothing is ever overwritten.
    name = script if "main" in matrices else f"{script}-{'+'.join(matrices)}"
    if options.cells:
        name += "-partial"
    out = options.out or HERE / "results" / f"{name}.json"
    if out.suffix != ".json":
        parser.error("--out must end in .json")

    os.sched_setaffinity(0, DRIVER_CPUS)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        if options.estimate:
            folder = options.out.parent if options.out else HERE / "results"
            return estimate(matrices, rounds, options.cells, folder)
        return campaign(
            script, matrices, rounds, options.cells, out.resolve(), options.resume
        )
    except Stop as error:
        print(f"STOPPED: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted before the first measurement", file=sys.stderr)
        return 130


def entry() -> int:
    """This file is also the worker."""
    if not {"--cell", "--verify", "--calibrate"} & set(sys.argv):
        return main()
    parser = argparse.ArgumentParser()
    parser.add_argument("--cell")
    parser.add_argument("--verify")
    parser.add_argument("--calibrate", action="store_true")
    parser.add_argument("--backend")
    parser.add_argument("--sha")
    parser.add_argument("--reference", type=float)
    parser.add_argument("--length", type=int)
    args = parser.parse_args()
    if args.calibrate:
        calibrate_worker()
    elif args.verify:
        verify_worker(args)
    else:
        worker(args)
    return 0


if __name__ == "__main__":
    sys.exit(entry())
