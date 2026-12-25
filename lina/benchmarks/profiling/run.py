"""Profile the installed C and Rust backends. See README.md.

usage: python3 run.py [--quick] [--out FILE]
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
from collections import Counter
from collections import defaultdict
from pathlib import Path
from statistics import median

import disasm
import symbols

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import datasets as ds  # noqa: E402

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
REPO = BENCH.parents[1]
WORK = BENCH / ".work"
TARGET = WORK / "profiling-target"
CPU = 2
FIXED_MALLOC = (
    "glibc.malloc.mmap_threshold=33554432:glibc.malloc.trim_threshold=1073741824"
)

CATEGORIES = ("ascii", "latin1", "cyrillic", "cjk", "emoji", "mixed", "surrogate")
# 100 KB is long enough that the branch predictor cannot learn the text. At 10 KB
# it partly does, and a pass that is repeated alone looks faster than it is
# within the whole call. It also applies to the 100 B cells.
STEP_CELLS = [f"{c}-100000b-d{d}" for c in CATEGORIES for d in (0, 10)] + [
    f"{c}-{size}b-d{d}"
    for c in ("ascii", "cyrillic")
    for size in (100, 1_000_000)
    for d in (0, 10)
]
ORDER_CELLS = [
    "ascii-100000b-d10",
    "ascii-100000b-d0",
    "ascii_letters-100000b-d0",  # control: no branch depends on the order
    "cyrillic-100000b-d10",
    "cyrillic-100000b-d0",
]
FAULT_CELLS = [
    "ascii-100000b-d10",
    "ascii-1000000b-d10",
    "ascii-10000000b-d10",
    "cyrillic-1000000b-d10",
]
SAMPLE_CELLS = [
    "ascii-100000b-d0",
    "ascii-100000b-d10",
    "cyrillic-100000b-d10",
    "emoji-100000b-d10",
    "surrogate-100000b-d10",
    "ascii-1000000b-d10",
]
# Iterations of the two control functions per turn: a long and a short turn, and
# a small share.
CONTROLS = [(20_000, 2_000), (1_000, 300), (2_000, 10_000)]
CONTROL_TOLERANCE = 0.03  # of the total time

UNAVAILABLE = [
    "cycles",
    "instructions",
    "cache misses",
    "branch misses",
    "any other hardware counter (perf_event_paranoid=4, not changed)",
    "names of internal functions of python3.14 and libc (both are stripped)",
]


# --- Machine ------------------------------------------------------------------


def read(path: str) -> str:
    return Path(path).read_text().strip()


def machine() -> dict:
    cpu = f"/sys/devices/system/cpu/cpu{CPU}"
    zones = {
        read(str(zone / "type")): zone for zone in Path("/sys/class/thermal").glob("t*")
    }
    return {
        "ac_online": int(read("/sys/class/power_supply/ACAD/online")),
        "battery_percent": int(read("/sys/class/power_supply/BAT1/capacity")),
        "governor": read(f"{cpu}/cpufreq/scaling_governor"),
        "energy_preference": read(f"{cpu}/cpufreq/energy_performance_preference"),
        "cur_freq_khz": int(read(f"{cpu}/cpufreq/scaling_cur_freq")),
        "temp_c": int(read(str(zones["x86_pkg_temp"] / "temp"))) / 1000,
        "core_throttle_count": int(read(f"{cpu}/thermal_throttle/core_throttle_count")),
        "loadavg": os.getloadavg()[0],
    }


POWER = ("ac_online", "governor", "energy_preference")


# --- Build --------------------------------------------------------------------


def build() -> dict:
    env = os.environ | {
        "CARGO_TARGET_DIR": str(TARGET),
        "PYO3_PYTHON": "/usr/bin/python3.14",
    }
    for name in ("RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"):
        env.pop(name, None)
    subprocess.run(
        ["cargo", "build", "--release", "--offline", "--locked", "--quiet"],
        cwd=HERE / "steps",
        env=env,
        check=True,
    )
    subprocess.run(
        [
            *("gcc", "-std=gnu11", "-O2", "-Wall", "-shared", "-fPIC"),
            *("-o", str(TARGET / "sampler.so"), str(HERE / "sampler.c")),
        ],
        check=True,
    )
    # The steps must be those of the installed module, so escape.rs must be the
    # file that was compiled into it.
    used = disasm.sha256(REPO / "rust/src/escape.rs")
    if used != disasm.sha256(WORK / "src/rust/rust/src/escape.rs"):
        raise SystemExit("rust/src/escape.rs is not the version that was installed")
    return {
        "escape_rs_sha256": used,
        "libsteps_sha256": disasm.sha256(TARGET / "release/libsteps.so"),
        "sampler_sha256": disasm.sha256(TARGET / "sampler.so"),
    }


# --- Running workers ----------------------------------------------------------


class Session:
    def __init__(self, provenance: dict, strict: bool) -> None:
        self.hashes = {
            name: env["sha256"] for name, env in provenance["environments"].items()
        }
        self.power = {key: machine()[key] for key in POWER}
        self.strict = strict  # False for a smoke test on a busy machine
        self.too_fast = 0
        self.reference = self.worker("c", {"part": "reference"})

    def worker(self, backend: str, job: dict, malloc: str = "default"):
        env = {"PATH": os.environ["PATH"], "LC_ALL": "C.UTF-8"}
        if malloc == "fixed":
            env["GLIBC_TUNABLES"] = FIXED_MALLOC
        done = subprocess.run(
            [
                *("taskset", "-c", str(CPU), str(WORK / f"env/{backend}/bin/python")),
                *("-I", str(HERE / "worker.py"), json.dumps(job)),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        if done.returncode:
            raise SystemExit(f"{backend} {job} failed:\n{done.stderr}")
        return json.loads(done.stdout)

    def record(self, backend: str, job: dict, malloc: str) -> dict:
        end = time.perf_counter() + 1.0  # cooling pause, methodology section 13
        while machine()["temp_c"] >= 80 and time.perf_counter() < end:
            time.sleep(0.05)
        before = machine()
        if any(before[key] != self.power[key] for key in POWER):
            raise SystemExit(f"power state changed from {self.power} to {before}")
        if before["battery_percent"] < 30:
            raise SystemExit("battery below 30%")
        job = job | {"backend": backend, "reference_s": self.reference}
        result = self.worker(backend, job, malloc)
        after = machine()
        if any(after[key] != self.power[key] for key in POWER):
            raise SystemExit(f"power state changed from {self.power} to {after}")
        if result["extension_sha256"] != self.hashes[backend]:
            raise SystemExit(f"{backend}: the installed binary has the wrong hash")

        slowest = max(result["calibration_s"]) / self.reference
        reasons = []
        if slowest > 1.25:
            reasons.append("calibration")
        self.too_fast = self.too_fast + 1 if slowest < 0.85 else 0
        if self.too_fast == 3 and self.strict:
            raise SystemExit("three processes faster than 0.85 x reference")
        return {
            "backend": backend,
            "part": job["part"],
            "dataset": job.get("dataset"),
            "malloc": malloc,
            **result,
            "reasons": reasons,
            "valid": not reasons or not self.strict,
            "machine": before,
            "throttle_events": after["core_throttle_count"]
            - before["core_throttle_count"],
        }

    def run(self, blocks: list, rounds: int, log) -> list[dict]:
        """Blocks are lists of (backend, job, malloc) that belong together.

        Shuffled per round. A block with a rejected record is repeated at the
        end of the round, at most twice, and all records are kept.
        """
        records = []
        for number in range(rounds):
            rng = random.Random(number)
            queue = [(block, 0) for block in rng.sample(blocks, len(blocks))]
            while queue:
                block, attempt = queue.pop(0)
                done = []
                for backend, job, malloc in rng.sample(block, len(block)):
                    record = self.record(backend, job, malloc)
                    done.append(record | {"round": number, "attempt": attempt})
                if not all(record["valid"] for record in done):
                    for record in done:
                        record["valid"] = False
                        record["reasons"] = record["reasons"] or ["block repeated"]
                    if attempt < 2:
                        queue.append((block, attempt + 1))
                for record in done:
                    log.write(json.dumps(record) + "\n")
                log.flush()
                records += done
        return records


# --- Summaries: medians over processes of the medians within each process -----


def grouped(records: list[dict], *keys: str) -> dict[tuple, list[dict]]:
    groups = defaultdict(list)
    for record in records:
        if record["valid"]:
            groups[tuple(record[key] for key in keys)].append(record)
    return dict(sorted(groups.items()))


def typical(records: list[dict], *path: str) -> float | None:
    """In ns. None if this step does not exist for the cell."""
    values = []
    for record in records:
        for key in path:
            record = record.get(key, {})
        if record:
            values.append(median(record))
    return median(values) * 1e9 if values else None


def rounded(values: dict) -> dict:
    return {
        key: round(value, 4 if "share" in key or "ratio" in key else 1)
        if isinstance(value, float)
        else value
        for key, value in values.items()
    }


def step_row(record: dict) -> dict:
    """The decomposition for one process, in ns."""
    backend, dataset = record["backend"], record["dataset"]
    t = {name: 1e9 * median(v) for name, v in record["values_s"].items()}
    for step, passes in record["pools_s"].items():
        for which, values in passes.items():
            t[f"{step}_{which}"] = 1e9 * median(values)
    call, noop = t["call"], t["noop"]
    row = {"call": call, "overhead_noop": noop}
    if backend == "rust":
        row["get_utf8"] = t["to_str"] + t.get("encode", 0)
        row["count_pass"] = t["scan"]
        if "escape" in t:
            row["rust_alloc_free"] = t["rust_alloc"]
            row["write_pass_derived"] = t["escape"] - t["scan"] - t["rust_alloc"]
            row["create_str"] = (
                t["new_str"] if "new_str" in t else t["new_bytes"] + t["decode"]
            )
            row["of_which_alloc_str"] = t["py_alloc"]
        conversion = row["get_utf8"] + row.get("create_str", 0)
        row["sum_of_steps"] = noop + conversion + t.get("escape", t["scan"])
        row["sum_to_call_ratio"] = row["sum_of_steps"] / call
        row["conversion_share"] = conversion / call
        if dataset.startswith("surrogate"):
            row["of_which_failed_to_str"] = t["to_str"]
        elif not dataset.startswith("ascii"):
            # The first call on a string that has no UTF-8 yet.
            row["encode_cold"] = t["to_str_cold"] - t["to_str_repass"]
            row["conversion_share_cold"] = (row["encode_cold"] + conversion) / t[
                "call_cold"
            ]
    elif "refused" not in t:
        row["count_pass"] = call - noop
    else:
        row["alloc_free_str"] = t["py_alloc"]
        # Raising MemoryError costs more than counting 100 characters.
        if ds.Spec.parse(dataset).size >= 1000:
            row["count_pass"] = t["refused"] - t["refused_tiny"]
            row["write_pass_derived"] = (
                call - noop - row["count_pass"] - row["alloc_free_str"]
            )
    if "memcpy" in t:
        row["for_scale_memcpy_of_output"] = t["memcpy"]
    return row | {"call_cold": t["call_cold"], "call_repass": t["call_repass"]}


def summarise_steps(records: list[dict]) -> list[dict]:
    rows = []
    for (backend, dataset), group in grouped(records, "backend", "dataset").items():
        parts = [step_row(record) for record in group]
        row = {"backend": backend, "dataset": dataset, "n": len(group)}
        row |= {key: median(part[key] for part in parts) for key in parts[0]}
        if "sum_to_call_ratio" in row:
            ratios = [part["sum_to_call_ratio"] for part in parts]
            row["sum_to_call_range"] = f"{min(ratios):.2f}-{max(ratios):.2f}"
        rows.append(rounded(row))
    return rows


def summarise_order(records: list[dict]) -> list[dict]:
    rows = []
    for (backend, dataset), group in grouped(records, "backend", "dataset").items():
        t = {name: typical(group, "values_s", name) for name in group[0]["values_s"]}
        points, specials = group[0]["code_points"], group[0]["specials"]
        row = {"backend": backend, "dataset": dataset, "n": len(group)}
        for order in ("periodic", "shuffled"):
            row[f"call_{order}"] = t[f"call_{order}"]
            if f"refused_{order}" in t:
                t[f"scan_{order}"] = t[f"refused_{order}"] - t[f"refused_tiny_{order}"]
            if f"scan_{order}" in t:
                row[f"count_pass_{order}"] = t[f"scan_{order}"]
        extra = row["call_shuffled"] - row["call_periodic"]
        row["shuffled_to_periodic_ratio"] = row["call_shuffled"] / row["call_periodic"]
        row["extra_ns_per_1000_code_points"] = 1000 * extra / points
        if specials:
            row["extra_ns_per_special"] = extra / specials
        rows.append(rounded(row))
    return rows


def summarise_faults(records: list[dict]) -> list[dict]:
    rows = []
    groups = grouped(records, "backend", "dataset")
    for (backend, dataset), group in groups.items():
        row = {"backend": backend, "dataset": dataset}
        for malloc in ("default", "fixed"):
            chosen = [r for r in group if r["malloc"] == malloc]
            row[f"n_{malloc}"] = len(chosen)
            row[f"call_{malloc}"] = typical(chosen, "values_s", "call")
            row[f"minflt_{malloc}"] = median(
                median(r["minflt_per_call"]) for r in chosen
            )
        row["extra_share_of_default"] = 1 - row["call_fixed"] / row["call_default"]
        rows.append(rounded(row))
    return rows


def attribute(record: dict, extensions: dict[str, str]) -> Counter:
    """Samples per (module, function, region)."""
    regions = {
        path: disasm.REGIONS.get(sha256, []) for path, sha256 in extensions.items()
    }
    variants: dict[str, dict[int, str]] = defaultdict(dict)
    for name, found in record["libc_variants"].items():
        for path, offsets in found.items():
            for offset in map(int, offsets):  # memcpy and memmove are one function
                known = variants[path].get(offset)
                variants[path][offset] = f"{known}/{name}" if known else name
    result: Counter = Counter()
    for path, offsets in record["offsets"].items():
        for offset, count in offsets.items():
            if not path.startswith("/"):
                result[path, "", ""] += count
                continue
            binary = symbols.binary(path)
            address = binary.address(int(offset))
            start, name = binary.function(address)
            for resolved, variant in variants.get(path, {}).items():
                if start is not None and start == binary.address(resolved):
                    name = f"{variant} (variant for this CPU)"
            region = next(
                (r for a, b, r in regions.get(path, []) if a <= address < b), ""
            )
            module = path.rsplit("/", 1)[1]
            result[module, name, region] += count
    return result


def shorten(name: str) -> str:
    """PyO3 wraps _escape_inner; its generated name is long."""
    if "_escape_inner::MakeDef" in name:
        return "_escape_inner (PyO3 wrapper with everything inlined)"
    return re.sub(r"\s+", " ", name)[:100]


def summarise_samples(records: list[dict], extensions: dict[str, str]) -> list[dict]:
    rows = []
    for (backend, dataset), group in grouped(records, "backend", "dataset").items():
        counts: Counter = sum((attribute(r, extensions) for r in group), Counter())
        total = counts.total()
        modules: Counter = Counter()
        for (module, _, _), count in counts.items():
            modules[module] += count
        rows.append(
            {
                "backend": backend,
                "dataset": dataset,
                "samples": total,
                "call_ns": round(median(r["call_s"] for r in group) * 1e9, 1),
                "slowdown_by_sampling_ratio": round(
                    median(r["call_s"] / r["call_unsampled_s"] for r in group), 4
                ),
                "modules": {m: round(c / total, 4) for m, c in modules.most_common()},
                "functions": [
                    {
                        "module": module,
                        "function": shorten(name),
                        "region": region,
                        "share": round(count / total, 4),
                    }
                    for (module, name, region), count in counts.most_common()
                    if count / total >= 0.005
                ],
            }
        )
    return rows


def check_control(records: list[dict]) -> dict:
    """Does the sampler find the known split of the control program?"""
    rows = []
    for record in records:
        found = attribute(record, {})
        a = found["sampler.so", "control_a", ""]
        b = found["sampler.so", "control_b", ""]
        rows.append(
            {
                "true_share_a": round(record["truth"], 4),
                "sampled_share_a": round(a / max(1, a + b), 4),
                "samples": record["samples"],
                "in_control_functions": round((a + b) / max(1, record["samples"]), 4),
                "mean_interval_us": round(
                    1e6 * record["seconds"] / max(1, record["samples"]), 1
                ),
            }
        )
    passed = all(
        abs(row["true_share_a"] - row["sampled_share_a"]) <= CONTROL_TOLERANCE
        and row["samples"] >= 1000
        and row["in_control_functions"] > 0.9
        for row in rows
    )
    return {"passed": passed, "tolerance": CONTROL_TOLERANCE, "runs": rows}


def table(rows: list[dict]) -> str:
    """A plain text table; the columns are the union of all keys."""
    columns = list(dict.fromkeys(key for row in rows for key in row))
    lines = [columns, *([str(row.get(c, "")) for c in columns] for row in rows)]
    widths = [max(len(line[i]) for line in lines) for i in range(len(columns))]
    return "\n".join(
        "  ".join(cell.rjust(w) for cell, w in zip(line, widths, strict=True)).rstrip()
        for line in lines
    )


# --- Main ---------------------------------------------------------------------


def blocks(part: str, cells: list[str], backends: tuple, mallocs: tuple, **extra):
    return [
        [
            (backend, {"part": part, "dataset": cell, **extra}, malloc)
            for backend in backends
            for malloc in mallocs
        ]
        for cell in cells
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="smoke test, no results")
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--all-cells", action="store_true", help="with --quick: every cell, once"
    )
    args = parser.parse_args()
    if args.quick and not args.out:
        parser.error("--quick needs --out, so that it cannot replace results")
    out = (args.out or BENCH / "results/profiling.json").resolve()
    if args.quick and out.is_relative_to(BENCH / "results"):
        parser.error("--quick must not write to results/")

    os.sched_setaffinity(0, range(4, 12))
    started = datetime.datetime.now().astimezone()
    clock = time.perf_counter()
    provenance_file = BENCH / "results/provenance.json"
    provenance = json.loads(provenance_file.read_text())
    built = build()
    extensions = {
        name: Path(env["extension"])
        for name, env in provenance["environments"].items()
        if env["extension"]
    }
    static = disasm.run(extensions)
    session = Session(provenance, strict=not args.quick)
    if not session.power["ac_online"]:
        print("warning: on battery power", file=sys.stderr)

    step_cells, order_cells, fault_cells, sample_cells = (
        STEP_CELLS,
        ORDER_CELLS,
        FAULT_CELLS,
        SAMPLE_CELLS,
    )
    rounds, fault_rounds, sample_rounds, seconds = 5, 3, 2, 1.5
    if args.quick:
        rounds, fault_rounds, sample_rounds, seconds = 1, 1, 1, 0.5
    if args.quick and not args.all_cells:
        step_cells = ["ascii-100000b-d10", "cyrillic-100000b-d0", "surrogate-100b-d10"]
        order_cells, fault_cells = order_cells[:1], fault_cells[1:2]
        sample_cells = sample_cells[1:3]

    native, everyone = ("c", "rust"), ("c", "rust", "python")
    both = ("default", "fixed")
    interval = {"interval_ns": 200_000, "seconds": seconds}
    durations = {}
    records = {}
    # Written at once, so that an interrupted run can be examined.
    log_file = WORK / "profiling-records.jsonl"
    with log_file.open("w") as log:

        def part(name: str, cells: list, count: int) -> None:
            begin = time.perf_counter()
            records[name] = session.run(cells, count, log)
            durations[name] = round(time.perf_counter() - begin, 1)
            print(f"{name}: {durations[name]} s", file=sys.stderr)

        # Steps under the fixed policy: otherwise a step's page faults would
        # depend on which other steps ran before it.
        part("steps", blocks("steps", step_cells, native, ("fixed",)), rounds)
        part("order", blocks("order", order_cells, everyone, ("fixed",)), rounds)
        part("faults", blocks("faults", fault_cells, everyone, both), fault_rounds)
        controls = [
            [("c", {"part": "control", "iterations": c, **interval}, "default")]
            for c in CONTROLS
        ]
        part("control", controls, 1)
        control = check_control(records["control"])
        records["sample"] = []
        if control["passed"]:
            sampled = blocks("sample", sample_cells, everyone, ("default",), **interval)
            part("sample", sampled, sample_rounds)

    hashes = {str(path): session.hashes[name] for name, path in extensions.items()}
    summary = {
        "steps_ns": summarise_steps(records["steps"]),
        "order_ns": summarise_order(records["order"]),
        "faults_ns": summarise_faults(records["faults"]),
        "sampling_control": control,
        "sampling": summarise_samples(records["sample"], hashes),
        "disassembly": static,
    }
    everything = [r for group in records.values() for r in group]
    for record in everything:  # large, and only useful for the summary
        record.pop("offsets", None)
        record.pop("libc_variants", None)
    result = {
        "schema": 1,
        "quick": args.quick,
        "campaign": {
            "started": started.isoformat(timespec="seconds"),
            "finished": datetime.datetime.now()
            .astimezone()
            .isoformat(timespec="seconds"),
            "wall_s": round(time.perf_counter() - clock, 1),
            "durations_s": durations,
            "affinity": CPU,
            "kernel": os.uname().release,
            "power": session.power,
            "reference_calibration_s": session.reference,
            "methodology_sha256": disasm.sha256(BENCH / "METHODOLOGY.md"),
            "provenance_sha256": hashlib.sha256(
                provenance_file.read_bytes()
            ).hexdigest(),
            "extension_sha256": session.hashes,
            **built,
        },
        "unavailable": UNAVAILABLE,
        "rejected": dict(Counter(r["backend"] for r in everything if not r["valid"])),
        "summary": summary,
        "records": everything,
    }
    out.write_text(json.dumps(result, indent=1) + "\n")

    text = [
        "SMOKE TEST, NOT A RESULT." if args.quick else "Written by run.py.",
        f"All data: {out}",
        f"Times in ns per call. Power: {session.power}. Unavailable: "
        + "; ".join(UNAVAILABLE),
    ]
    for name in ("steps_ns", "order_ns", "faults_ns"):
        for backend in everyone:
            rows = [row for row in summary[name] if row["backend"] == backend]
            if rows:
                text += ["", f"== {name}: {backend}", table(rows)]
    text += ["", f"== sampling control passed: {control['passed']}"]
    text += [table(control["runs"])]
    for row in summary["sampling"]:
        text += [
            "",
            f"== samples: {row['backend']} {row['dataset']}, n={row['samples']}",
            table(row["functions"]),
        ]
    report = out.with_suffix(".txt") if args.quick else HERE / "summary.txt"
    report.write_text("\n".join(text) + "\n")
    total = result["campaign"]["wall_s"]
    print(f"{out} and {report}, {total} s, rejected: {result['rejected']}")


if __name__ == "__main__":
    main()
