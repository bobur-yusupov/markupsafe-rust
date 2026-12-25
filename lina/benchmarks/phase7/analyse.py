#!/usr/bin/env python3
"""Compare the two Rust builds, C and Python from results/ (standard library only).

    python3 analyse.py

Writes speedups.csv, targets.csv and memory.csv next to this file and prints the
targets. The statistics are those of Phase 6 (METHODOLOGY.md, section 9), taken
from analysis/analyse.py. One rule is stricter: the noise floor also covers the new
Rust build measured against itself, not only C against C.
"""

from __future__ import annotations

import json
import math
import statistics as st
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
sys.path.insert(0, str(HERE.parent / "analysis"))

import analyse as phase6  # noqa: E402

OLD, NEW = "rust", "rust_direct"
COMPARISONS = (
    ("c", NEW), (OLD, NEW), ("python", NEW), ("c", OLD), ("python", "c"),
)  # fmt: skip


def rows_of(cells, datasets, campaign, floor):
    rows = []
    for cell in sorted(cells, key=phase6.cell_sort(datasets)):
        by = cells[cell]
        script = phase6.script_of(by["c"])
        for measure in phase6.measures(cell[1]):
            if measure == "free":
                continue
            for base, subject in COMPARISONS:
                if base not in by or subject not in by:
                    continue
                result = phase6.ratio(by[base], by[subject], measure)
                times = [
                    st.median(phase6.samples(by[b], measure).values())
                    for b in (base, subject)
                ]
                rows.append(
                    phase6.describe(cell, datasets)
                    | {"campaign": campaign, "measure": measure, "script": script}
                    | {"comparison": f"{base}/{subject}"}
                    | dict(zip(("base_ns", "subject_ns"), times, strict=True))
                    | result
                    | {"floor": floor[script]}
                    | {"verdict": phase6.verdict(result, floor[script])}
                )
    return rows


def noise_floor(cells, datasets):
    """The largest deviation of a build from itself, per script, at least 2%."""
    rows = []
    for cell in sorted(cells, key=phase6.cell_sort(datasets)):
        by = cells[cell]
        for base in ("c", NEW):
            if f"{base}_aa" not in by:
                continue
            for measure in phase6.measures(cell[1]):
                if measure != "free":
                    result = phase6.ratio(by[base], by[f"{base}_aa"], measure)
                    rows.append(
                        phase6.describe(cell, datasets)
                        | {"measure": measure, "script": phase6.script_of(by[base])}
                        | {"comparison": f"{base}/{base}_aa"}
                        | result
                    )
    floor = {
        script: max(
            [0.02] + [abs(r["speedup"] - 1) for r in rows if r["script"] == script]
        )
        for script in ("latency", "throughput")
    }
    return floor, rows


def geomean(rows):
    return math.exp(st.fmean(math.log(r["speedup"]) for r in rows))


def targets(rows, memory):
    """The targets of lina/PHASE7_DESIGN.md, which were fixed beforehand."""

    def pick(comparison, measure, large, changed):
        return [
            r
            for r in rows
            if r["campaign"] == "main"
            and r["comparison"] == comparison
            and r["function"] == "inner"
            and r["malloc"] == "default"
            and r["measure"] == measure
            and not r["category"].startswith("ascii")
            and (r["size_bytes"] >= 1000) is large
            and (r["density"] > 0) is changed
            and r["in_main"]
        ]

    out = []

    def add(name, before, after, target, met):
        out.append(
            {"target": name, "phase6_build": before, "new_build": after,
             "wanted": target, "met": met}
        )  # fmt: skip

    for large in (True, False):
        worst = []
        for changed in (False, True):
            old = pick(f"c/{OLD}", "cold", large, changed)
            new = pick(f"c/{NEW}", "cold", large, changed)
            worst += [(o, n) for o, n in zip(old, new, strict=True)]
            value = geomean(new)
            add(
                f"first call, non-ASCII, {'from 1 KB' if large else '10 and 100 B'}, "
                f"{'changed' if changed else 'unchanged'} ({len(new)} cells), C/Rust",
                geomean(old),
                value,
                ">= 0.90" if large else "better than before",
                value >= 0.90 if large else value > geomean(old),
            )
        if large:
            low = min((n for _, n in worst), key=lambda r: r["speedup"])
            add(
                f"worst of these cells (now {low['dataset']}), C/Rust",
                min(o["speedup"] for o, _ in worst),
                low["speedup"],
                ">= 0.75",
                low["speedup"] >= 0.75,
            )
    ascii_rows = [
        r
        for r in rows
        if r["comparison"] == f"{OLD}/{NEW}"
        and r["category"] == "ascii"
        and r["density"] == 0
        and r["function"] == "inner"
        and r["in_main"]
    ]
    slower = [r for r in ascii_rows if r["verdict"] == "slower"]
    low = min(ascii_rows, key=lambda r: r["speedup"])
    add(
        f"clean ASCII ({len(ascii_rows)} rows), slower than before beyond the noise",
        None,
        len(slower),
        "0",
        not slower,
    )
    add(
        f"  lowest old/new ({low['dataset']} {low['measure']})",
        None,
        low["speedup"],
        "",
        "",
    )
    for name, key, limit in (
        ("peak memory above C, changed text, MB (largest)", "peak", 0.25),
        ("memory kept after the call above C, MB (largest)", "retained_live", 0.25),
    ):
        chosen = [r for r in memory if key == "retained_live" or r["density"] > 0]
        chosen = [r for r in chosen if r["mode"] == "mmap"]
        new = max(r[f"{NEW}_{key}"] - r[f"c_{key}"] for r in chosen)
        old = max(r[f"{OLD}_{key}"] - r[f"c_{key}"] for r in chosen)
        add(name, old, new, f"<= {limit}", new <= limit)
    return out


def memory_rows():
    data = json.loads((RESULTS / "memory.json").read_text())
    rows = {}
    for r in data["summary"]:
        if r["method"] != "os":
            continue
        row = rows.setdefault(
            (r["dataset"], r["mode"]),
            {
                "dataset": r["dataset"],
                "mode": r["mode"],
                "density": data["datasets"][r["dataset"]]["density"],
            },
        )
        for key in ("peak", "retained_live", "retained_anon"):
            row[f"{r['backend']}_{key}"] = r["bytes"][key]["median"] / 1e6
    return list(rows.values())


def main() -> None:
    phase6.RESULTS = RESULTS
    records, datasets, campaigns, summaries = phase6.load()
    valid = [r for r in records if r["valid"]]
    groups = {
        name: phase6.index(valid, lambda r, name=name: r["campaign"] == name)
        for name in ("main", "content")
    }
    floor, noise = noise_floor(groups["main"], datasets)
    rows = []
    for name, cells in groups.items():
        for row in rows_of(cells, datasets, name, floor):
            cell = tuple(row[k] for k in ("function", "scenario", "dataset", "malloc"))
            slot = cells[cell]["c"]
            row["in_main"] = "main" in next(iter(slot.values()))["matrices"]
            rows.append(row)
    memory = memory_rows()
    phase6.write(HERE / "speedups.csv", rows)
    phase6.write(HERE / "noise.csv", noise)
    phase6.write(HERE / "memory.csv", memory)
    result = targets(rows, memory)
    phase6.write(HERE / "targets.csv", result)

    for name, s in summaries.items():
        print(
            f"{name}: {s['rejected_blocks']}/{s['blocks']} blocks rejected,"
            f" too few rounds: {len(s['cells_below_min_valid_rounds'])},"
            f" reference {campaigns[name]['reference_calibration_s'] * 1000:.3f} ms"
        )
    print("noise floor", {k: f"{v:.1%}" for k, v in floor.items()})
    for r in result:
        before, after = (
            f"{v:.2f}" if isinstance(v, float) else "" if v is None else str(v)
            for v in (r["phase6_build"], r["new_build"])
        )
        met = {True: "met", False: "MISSED"}.get(r["met"], "")
        print(f"{r['target']:84} {before:>6} {after:>6}  {r['wanted']:18} {met}")


if __name__ == "__main__":
    main()
