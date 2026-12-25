#!/usr/bin/env python3
"""Derive every analysis table from the raw results (METHODOLOGY.md, sections 7-10).

    python3 analyse.py [--out DIR]

Standard library only, deterministic. Reads ../results, writes CSV files next to
this script (or into DIR). All times are in ns, MB means 10^6 bytes.

Conventions
  sample       median of the values of one process (one round)
  speedup a/b  exp(mean(ln(a[r] / b[r]))) over paired rounds; above 1, b is faster
  verdict      about b: "faster"/"slower" only if the t interval and the bootstrap
               interval exclude 1 on the same side and |speedup - 1| > floor
  floor        per script, max(2%, largest |c/c_aa - 1|) (section 9)
  campaign     "main" (main, sensitivity, malloc, expansion) or "content" (section
               13); their rounds are never merged. content uses the main
               campaign's throughput floor, having no A/A cells of its own.
  bonferroni   t interval at 1 - 0.05/m, m = number of speedup rows of the main
               campaign (also used for content); verdict_bonferroni requires the
               ordinary verdict, this interval excluding 1, and the floor
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics as st
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent / "results"
TIMING_FILES = (
    "latency",
    "throughput",
    "latency-expansion",
    "throughput-expansion",
    "throughput-content",
)
# t(0.975, df)
T975 = dict(
    enumerate(
        (
            12.706,
            4.303,
            3.182,
            2.776,
            2.571,
            2.447,
            2.365,
            2.306,
            2.262,
            2.228,
            2.201,
            2.179,
            2.160,
            2.145,
            2.131,
            2.120,
            2.110,
            2.101,
            2.093,
            2.086,
            2.080,
            2.074,
            2.069,
            2.064,
            2.060,
            2.056,
            2.052,
            2.048,
            2.045,
            2.042,
        ),
        start=1,
    )
)
BOOTSTRAP = 10_000
SEED = 20261224
MIN_ROUNDS = 6
COMPARISONS = (("c", "rust"), ("python", "rust"), ("python", "c"))
BACKEND_ORDER = ("python", "c", "rust", "c_aa", "c_o3")


def load():
    records, datasets, campaigns, summaries = [], {}, {}, {}
    for name in TIMING_FILES:
        data = json.loads((RESULTS / f"{name}.json").read_text())
        campaigns[name] = data["campaign"]
        summaries[name] = data["summary"]
        datasets.update(data["datasets"])
        script = data["campaign"]["script"]
        for r in data["records"]:
            r["script"] = script
            r["file"] = name
            r["campaign"] = "content" if name.endswith("content") else "main"
            r["reference"] = data["campaign"]["reference_calibration_s"]
            records.append(r)
    return records, datasets, campaigns, summaries


def index(records, keep):
    """{(function, scenario, dataset, malloc): {backend: {(round, attempt): record}}}"""
    cells = {}
    for r in records:
        if not keep(r):
            continue
        key = (r["function"], r["scenario"], r["dataset"], r["malloc"])
        slot = cells.setdefault(key, {}).setdefault(r["backend"], {})
        unit = (r["round"], r["attempt"])
        assert unit not in slot, (key, r["backend"], unit)
        slot[unit] = r
    return cells


def measures(scenario):
    return ("warm",) if scenario == "warm" else ("cold", "repass", "free")


def sample(record, measure):
    return st.median(record["values_s"][measure]) * 1e9


def samples(slot, measure):
    return {unit: sample(r, measure) for unit, r in slot.items()}


def mean_ci(values):
    n = len(values)
    mean = st.fmean(values)
    if n < 2:
        return mean, None, None
    half = T975[min(n - 1, 30)] * st.stdev(values) / math.sqrt(n)
    return mean, mean - half, mean + half


def beta_fraction(a, b, x):
    """Continued fraction of the incomplete beta function (Lentz)."""
    tiny = 1e-300
    c, d = 1.0, 1 / max(abs(1 - (a + b) * x / (a + 1)), tiny)
    if 1 - (a + b) * x / (a + 1) < 0:
        d = -d
    h = d
    for m in range(1, 300):
        for num in (
            m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
            -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1)),
        ):
            d = 1 + num * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + num / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1) < 1e-14:
            break
    return h


def t_two_sided_p(t, df):
    """P(|T| > t) for Student's t."""
    a, b, x = df / 2, 0.5, df / (df + t * t)
    if x >= 1:
        return 1.0
    front = math.exp(
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log(1 - x)
    )
    if x < (a + 1) / (a + b + 2):
        return front * beta_fraction(a, b, x) / a
    return 1 - front * beta_fraction(b, a, 1 - x) / b


def t_critical(alpha, df):
    low, high = 0.0, 1000.0
    for _ in range(100):
        mid = (low + high) / 2
        low, high = (mid, high) if t_two_sided_p(mid, df) > alpha else (low, mid)
    return high


def add_bonferroni(rows):
    m = sum(r["campaign"] == "main" for r in rows)
    critical = {}
    for r in rows:
        df = r["n"] - 1
        if df not in critical:
            critical[df] = t_critical(0.05 / m, df)
        half = (math.log(r["ci_high"]) - math.log(r["ci_low"])) / 2
        half *= critical[df] / T975[df]
        mean = math.log(r["speedup"])
        low, high = math.exp(mean - half), math.exp(mean + half)
        v = r["verdict"]
        if not (v == "faster" and low > 1 or v == "slower" and high < 1):
            v = v if v == "too few rounds" else "inconclusive"
        r |= {
            "bonferroni_m": m,
            "ci_low_bonf": low,
            "ci_high_bonf": high,
            "verdict_bonferroni": v,
        }


def bootstrap(d):
    rng = random.Random(SEED)
    n = len(d)
    means = sorted(sum(rng.choices(d, k=n)) / n for _ in range(BOOTSTRAP))
    return means[int(0.025 * BOOTSTRAP)], means[int(0.975 * BOOTSTRAP) - 1]


def ratio(slot_a, slot_b, measure, boot=True):
    """Paired speedup a/b with intervals, or None without two common rounds."""
    a, b = samples(slot_a, measure), samples(slot_b, measure)
    units = sorted(a.keys() & b.keys())
    if len(units) < 2:
        return {"n": len(units)}
    d = [math.log(a[u] / b[u]) for u in units]
    mean, lo, hi = mean_ci(d)
    out = {
        "n": len(units),
        "speedup": math.exp(mean),
        "ci_low": math.exp(lo),
        "ci_high": math.exp(hi),
    }
    if boot:
        lo, hi = bootstrap(d)
        out |= {"boot_low": math.exp(lo), "boot_high": math.exp(hi)}
    return out


def verdict(res, floor, min_rounds=MIN_ROUNDS):
    if res["n"] < min_rounds:
        return "too few rounds"
    s = res["speedup"]
    if abs(s - 1) > floor:
        if res["ci_low"] > 1 and res["boot_low"] > 1:
            return "faster"
        if res["ci_high"] < 1 and res["boot_high"] < 1:
            return "slower"
    return "inconclusive"


def cell_sort(datasets):
    def key(cell):
        function, scenario, dataset, malloc = cell
        d = datasets[dataset]
        return (
            function,
            scenario,
            d["category"],
            d["density"],
            d["variant"],
            d["size"],
            malloc,
        )

    return key


def write(path, rows, columns=None):
    columns = columns or list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(columns)
        for row in rows:
            out.writerow(fmt(row.get(c)) for c in columns)


def fmt(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    return value


def describe(cell, datasets):
    function, scenario, dataset, malloc = cell
    d = datasets[dataset]
    return {
        "function": function,
        "scenario": scenario,
        "dataset": dataset,
        "malloc": malloc,
        "category": d["category"],
        "size_bytes": d["size"],
        "density": d["density"],
        "variant": d["variant"],
    }


# --- timing -----------------------------------------------------------------


def timing(cells, datasets):
    rows = []
    for cell in sorted(cells, key=cell_sort(datasets)):
        d = datasets[cell[2]]
        for backend in sorted(cells[cell], key=BACKEND_ORDER.index):
            slot = cells[cell][backend]
            records = [slot[u] for u in sorted(slot)]
            for measure in measures(cell[1]):
                m = [sample(r, measure) for r in records]
                mean, lo, hi = mean_ci(m)
                median = st.median(m)
                within = [st.stdev(r["values_s"][measure]) * 1e9 for r in records]
                script = records[0]["script"]
                matrices = sorted({x for r in records for x in r["matrices"]})
                faults = None
                if measure in ("warm", "cold"):
                    faults = st.median(st.median(r["minflt_per_call"]) for r in records)
                noop = None
                if records[0]["noop_s"]:
                    noop = st.median(st.median(r["noop_s"]) for r in records) * 1e9
                rows.append(
                    describe(cell, datasets)
                    | {
                        "measure": measure,
                        "backend": backend,
                        "script": script,
                        "matrices": "+".join(matrices),
                        "n": len(m),
                        "total_values": sum(
                            len(r["values_s"][measure]) for r in records
                        ),
                        "mean_ns": mean,
                        "median_ns": median,
                        "stdev_ns": st.stdev(m),
                        "ci_low_ns": lo,
                        "ci_high_ns": hi,
                        "within_process_stdev_ns": st.median(within),
                        # derived from the median time, never measured twice
                        "mb_per_s": d["input_bytes"] / median * 1000,
                        "ns_per_code_point": median / d["input_code_points"],
                        "input_code_points": d["input_code_points"],
                        "input_bytes": d["input_bytes"],
                        "output_code_points": d["output_code_points"],
                        "output_bytes": d["output_bytes"],
                        "actual_density": d["actual_density"],
                        "minflt_per_call": faults,
                        "noop_ns": noop,
                    }
                )
    return rows


# --- noise floor and speedups ------------------------------------------------


def script_of(slot):
    return next(iter(slot.values()))["script"]


def noise(cells, datasets):
    rows = []
    for cell in sorted(cells, key=cell_sort(datasets)):
        by = cells[cell]
        for other in ("c_aa", "c_o3"):
            if other not in by:
                continue
            for measure in measures(cell[1]):
                res = ratio(by["c"], by[other], measure)
                rows.append(
                    describe(cell, datasets)
                    | {
                        "measure": measure,
                        "script": script_of(by["c"]),
                        "comparison": f"c/{other}",
                        "used_in_floor": "yes"
                        if other == "c_aa" and measure != "free"
                        else "no",
                    }
                    | res
                    | {
                        "abs_deviation": abs(res["speedup"] - 1)
                        if res["n"] > 1
                        else None
                    }
                )
    return rows


def floors(noise_rows, others=("c_aa",), min_rounds=MIN_ROUNDS):
    out = {}
    for script in ("latency", "throughput"):
        dev = [
            r["abs_deviation"]
            for r in noise_rows
            if r["script"] == script
            and r["comparison"][2:] in others
            and r["measure"] != "free"
            and r["n"] >= min_rounds
        ]
        out[script] = max([0.02, *dev])
    return out


def speedups(cells, datasets, floor, both):
    rows = []
    for cell in sorted(cells, key=cell_sort(datasets)):
        by = cells[cell]
        for base, subject in COMPARISONS:
            if base not in by or subject not in by:
                continue
            for measure in measures(cell[1]):
                if measure == "free":
                    continue
                res = ratio(by[base], by[subject], measure)
                script = script_of(by[base])
                v = verdict(res, floor[script])
                rows.append(
                    describe(cell, datasets)
                    | {
                        "measure": measure,
                        "script": script,
                        "comparison": f"{base}/{subject}",
                    }
                    | res
                    | {
                        "floor": floor[script],
                        "verdict": v,
                        "verdict_floor_with_c_o3": verdict(res, both[script]),
                    }
                )
    return rows


# --- encoding cost ------------------------------------------------------------


def paired(slot, units, what):
    return [what(slot[u]) for u in units]


def penalty(record):
    return sample(record, "cold") - sample(record, "repass")


def interval(prefix, values):
    mean, lo, hi = mean_ci(values)
    return {f"{prefix}_ns": mean, f"{prefix}_ci_low": lo, f"{prefix}_ci_high": hi}


def excludes_zero(values):
    _, lo, hi = mean_ci(values)
    return "positive" if lo > 0 else "negative" if hi < 0 else "inconclusive"


def did_values(by, a, b, what):
    units = sorted(by[a].keys() & by[b].keys())
    return [what(by[a][u]) - what(by[b][u]) for u in units]


def encoding(cells, datasets):
    rows = []
    for cell in sorted(cells, key=cell_sort(datasets)):
        if cell[1] != "pool":
            continue
        by = cells[cell]
        d = datasets[cell[2]]
        did = did_values(by, "rust", "c", penalty)
        row = describe(cell, datasets) | {
            "script": script_of(by["c"]),
            "control_group": "yes" if d["category"] in ("ascii", "surrogate") else "no",
            "n": len(did),
            "input_code_points": d["input_code_points"],
        }
        for backend in ("python", "c", "rust"):
            values = [penalty(r) for _, r in sorted(by[backend].items())]
            row |= interval(f"{backend}_cold_minus_repass", values)
        row |= interval("encoding_cost", did)
        row["encoding_cost_sign"] = excludes_zero(did)
        row["encoding_cost_ns_per_code_point"] = st.fmean(did) / d["input_code_points"]
        for backend in ("c", "rust"):
            values = [sample(r, "free") for _, r in sorted(by[backend].items())]
            row |= interval(f"{backend}_free", values)
        free = did_values(by, "rust", "c", lambda r: sample(r, "free"))
        row |= interval("free_rust_minus_c", free)
        if "c_aa" in by:
            row |= interval("aa_control_did", did_values(by, "c_aa", "c", penalty))
        rows.append(row)
    return rows


# --- robustness ---------------------------------------------------------------


def calm(r):
    return max(r["calibration_s"]) <= 1.05 * r["reference"]


def unthrottled(r):
    before, after = r["env"]["core_throttle_count"]
    return after <= before


CHECKS = {
    "all_records": lambda r: True,
    "within_1.05x_reference": lambda r: r["valid"] and calm(r),
    "no_throttle_count_rise": lambda r: r["valid"] and unthrottled(r),
}


def robustness(records, datasets, main_speedups, main_encoding, floor):
    rows, info = [], {}
    for check, keep in CHECKS.items():
        by_campaign = {
            name: index([r for r in records if r["campaign"] == name], keep)
            for name in ("main", "content")
        }
        cells = by_campaign["main"]
        recomputed = floors(noise(cells, datasets))
        kept = sum(1 for r in records if keep(r))
        info[check] = (kept, recomputed)
        for base in main_speedups:
            cell = (base["function"], base["scenario"], base["dataset"], base["malloc"])
            a, b = base["comparison"].split("/")
            by = by_campaign[base["campaign"]].get(cell, {})
            res = ratio(by.get(a, {}), by.get(b, {}), base["measure"])
            script = base["script"]
            v = verdict(res, floor[script])
            vr = verdict(res, recomputed[script])
            rows.append(
                {
                    k: base[k]
                    for k in (
                        "campaign",
                        "function",
                        "scenario",
                        "measure",
                        "dataset",
                        "malloc",
                        "comparison",
                        "script",
                    )
                }
                | {
                    "check": check,
                    "n_primary": base["n"],
                    "speedup_primary": base["speedup"],
                    "verdict_primary": base["verdict"],
                    "n_check": res["n"],
                    "speedup_check": res.get("speedup"),
                    "ci_low": res.get("ci_low"),
                    "ci_high": res.get("ci_high"),
                    "verdict_check": v,
                    "changed": change(base["verdict"], v),
                    # not a valid verdict (section 7 needs 6 rounds), only a direction
                    "verdict_check_if_3_rounds_sufficed": verdict(
                        res, floor[script], 3
                    ),
                    "floor_recomputed": recomputed[script],
                    "verdict_recomputed_floor": vr,
                    "changed_recomputed_floor": change(base["verdict"], vr),
                }
            )
        for base in main_encoding:
            cell = (base["function"], base["scenario"], base["dataset"], base["malloc"])
            by = cells.get(cell, {})
            did = (
                did_values(by, "rust", "c", penalty)
                if {"c", "rust"} <= by.keys()
                else []
            )
            v = excludes_zero(did) if len(did) >= MIN_ROUNDS else "too few rounds"
            rows.append(
                {"campaign": "main"}
                | {
                    k: base[k]
                    for k in ("function", "scenario", "dataset", "malloc", "script")
                }
                | {
                    "measure": "cold-repass",
                    "comparison": "encoding cost (rust - c, ns)",
                    "check": check,
                    "n_primary": base["n"],
                    "speedup_primary": base["encoding_cost_ns"],
                    "verdict_primary": base["encoding_cost_sign"],
                    "n_check": len(did),
                    "speedup_check": st.fmean(did) if did else None,
                    "verdict_check": v,
                    "changed": change(base["encoding_cost_sign"], v),
                }
            )
    return rows, info


def change(before, after):
    if after == "too few rounds":
        return "too few rounds"
    return "no" if before == after else "yes"


# --- group means, escape(), malloc policy, rejections ---------------------------


def geomean(values):
    return math.exp(st.fmean(map(math.log, values)))


def size_band(size):
    if size <= 100:
        return "10-100 B"
    return "1-10 KB" if size <= 10_000 else "100 KB-10 MB"


def groups(rows, datasets, timing_rows):
    main = {
        (r["function"], r["scenario"], r["dataset"], r["malloc"])
        for r in timing_rows
        if "main" in r["matrices"]
    }
    found = {}
    for r in rows:
        key = (r["function"], r["scenario"], r["dataset"], r["malloc"])
        if key not in main:
            continue
        measure = f"{r['function']} {r['measure']}"
        ascii_ = "ascii" if r["category"] == "ascii" else "non-ascii"
        changed = "changed" if r["density"] else "unchanged"
        names = [
            changed,
            f"size {size_band(r['size_bytes'])}",
            f"size {size_band(r['size_bytes'])}, {changed}",
            f"{ascii_}, {changed}",
            f"category {r['category']}, {changed}",
        ]
        for name in names:
            found.setdefault((measure, r["comparison"], name), []).append(r)
    out = []
    for (measure, comparison, name), members in sorted(found.items()):
        s = [m["speedup"] for m in members]
        v = Counter(m["verdict"] for m in members)
        out.append(
            {
                "measure": measure,
                "comparison": comparison,
                "group": name,
                "cells": len(members),
                "geomean_speedup": geomean(s),
                "min": min(s),
                "max": max(s),
                "faster": v["faster"],
                "slower": v["slower"],
                "inconclusive": v["inconclusive"],
            }
        )
    return out


def escape_overhead(cells, datasets):
    """escape() minus _escape_inner() on the same input, paired by round number."""
    rows = []
    for cell in sorted(cells, key=cell_sort(datasets)):
        if cell[0] != "escape":
            continue
        inner = cells[("inner", *cell[1:])]
        for backend in ("python", "c", "rust"):
            for measure in measures(cell[1]):
                if measure == "free":
                    continue
                pub, prv = cells[cell][backend], inner[backend]
                a = {u[0]: v for u, v in samples(pub, measure).items()}
                b = {u[0]: v for u, v in samples(prv, measure).items()}
                units = sorted(a.keys() & b.keys())
                rows.append(
                    describe(cell, datasets)
                    | {
                        "measure": measure,
                        "backend": backend,
                        "n": len(units),
                        "inner_median_ns": st.median(b.values()),
                        "escape_median_ns": st.median(a.values()),
                        "escape_over_inner": geomean([a[u] / b[u] for u in units]),
                    }
                    | interval("difference", [a[u] - b[u] for u in units])
                )
    return rows


def malloc_policy(cells, datasets):
    rows = []
    for cell in sorted(cells, key=cell_sort(datasets)):
        if cell[3] != "fixed":
            continue
        default = cells[(*cell[:3], "default")]
        for backend in ("python", "c", "rust"):
            res = ratio(default[backend], cells[cell][backend], "warm")
            row = describe(cell, datasets) | {"backend": backend, "n": res["n"]}
            del row["malloc"]
            for name, slot in (
                ("default", default[backend]),
                ("fixed", cells[cell][backend]),
            ):
                row[f"{name}_median_ns"] = st.median(samples(slot, "warm").values())
                row[f"{name}_minflt"] = st.median(
                    st.median(r["minflt_per_call"]) for r in slot.values()
                )
            row |= {
                "default_over_fixed": res["speedup"],
                "ci_low": res["ci_low"],
                "ci_high": res["ci_high"],
            }
            rows.append(row)
    return rows


def validity(records, summaries):
    rows = []
    for name, s in summaries.items():
        of_file = [r for r in records if FILE_OF(r) == name]
        for backend in BACKEND_ORDER:
            mine = [r for r in of_file if r["backend"] == backend]
            if not mine:
                continue
            rows.append(
                {
                    "file": name,
                    "backend": backend,
                    "records": len(mine),
                    "invalid_records": sum(not r["valid"] for r in mine),
                    "records_over_own_limit": sum(
                        max(r["calibration_s"]) > 1.25 * r["reference"] for r in mine
                    ),
                    "blocks_rejected_by_this_backend": s["rejections_by_backend"].get(
                        backend, 0
                    ),
                    "records_over_1.05x": sum(not calm(r) for r in mine),
                    "records_with_throttle_rise": sum(not unthrottled(r) for r in mine),
                    "file_blocks": s["blocks"],
                    "file_rejected_blocks": s["rejected_blocks"],
                }
            )
    return rows


def FILE_OF(r):
    suffix = "-expansion" if "expansion" in r["matrices"] else ""
    return r["file"] if "file" in r else r["script"] + suffix


def content_table(rows, datasets):
    """One row per pair of datasets (with spaces, letters instead) and comparison."""
    found = {(r["dataset"], r["comparison"]): r for r in rows}
    out = []
    for dataset, comparison in found:
        d = datasets[dataset]
        if d["category"].endswith("_letters"):
            continue
        twin = dataset.replace(d["category"], d["category"] + "_letters", 1)
        row = {
            "category": d["category"],
            "size_bytes": d["size"],
            "density": d["density"],
            "comparison": comparison,
        }
        for name, key in (("spaces", dataset), ("letters", twin)):
            r = found[key, comparison]
            row |= {
                f"{name}_{k}": r[k]
                for k in (
                    "n",
                    "speedup",
                    "ci_low",
                    "ci_high",
                    "verdict",
                    "verdict_bonferroni",
                )
            }
        row["floor_from_main_throughput"] = r["floor"]
        out.append(row)
    order = ("ascii", "latin1", "cyrillic")
    out.sort(
        key=lambda r: (
            r["comparison"],
            order.index(r["category"]),
            r["density"],
            r["size_bytes"],
        )
    )
    return out


# --- calibration limit (section 13) ------------------------------------------


def calibration_check(records):
    """Blocks with a process above 1.15 x the reference, and how much ratios move
    if every time is divided by its own mean calibration."""
    rows = []
    for name in TIMING_FILES:
        mine = [r for r in records if r["file"] == name]

        def slow(r):
            return max(r["calibration_s"]) > 1.15 * r["reference"]

        def unit(r):
            return (
                r["round"],
                r["attempt"],
                r["function"],
                r["scenario"],
                r["dataset"],
                r["malloc"],
            )

        row = {
            "file": name,
            "blocks": len({unit(r) for r in mine}),
            "blocks_over_1.15x": len({unit(r) for r in mine if slow(r)}),
        }
        for backend in BACKEND_ORDER:
            row[f"valid_records_over_1.15x_{backend}"] = sum(
                slow(r) and r["valid"] and r["backend"] == backend for r in mine
            )
        cells = index([r for r in mine if r["valid"]], lambda r: True)
        moves = []
        for cell, by in cells.items():
            scaled = {
                backend: {
                    u: r
                    | {
                        "values_s": {
                            m: [
                                v * r["reference"] / st.fmean(r["calibration_s"])
                                for v in values
                            ]
                            for m, values in r["values_s"].items()
                        }
                    }
                    for u, r in slot.items()
                }
                for backend, slot in by.items()
            }
            for a, b in COMPARISONS:
                for measure in measures(cell[1]):
                    if measure != "free" and a in by and b in by:
                        before = ratio(by[a], by[b], measure, boot=False)["speedup"]
                        after = ratio(scaled[a], scaled[b], measure, boot=False)[
                            "speedup"
                        ]
                        moves.append(abs(after / before - 1))
        row["max_ratio_change_when_scaled"] = max(moves)
        rows.append(row)
    return rows


# --- memory ---------------------------------------------------------------------

MEMORY = (
    "peak",
    "held_live",
    "held_rss",
    "retained_live",
    "retained_rss",
    "trimmed_rss",
)


def memory_metrics(record):
    a = record["points"]["A"]

    def delta(point, key):
        scale = 1024 if key.endswith("_kb") else 1
        return (record["points"][point][key] - a[key]) * scale

    if record["method"] == "tracemalloc":
        return {
            "peak": record["points"]["B"]["traced_peak_bytes"] - a["traced_bytes"],
            "held_live": delta("B", "traced_bytes"),
            "retained_live": delta("C", "traced_bytes"),
        }
    if record["method"] == "many":
        return {"bytes_per_string": delta("C", "anon_kb") / record["strings"]}
    return {
        "peak": (record["points"]["B"]["hwm_kb"] - a["rss_kb"]) * 1024,
        "held_live": delta("B", "live_bytes"),
        "held_rss": delta("B", "rss_kb"),
        "retained_live": delta("C", "live_bytes"),
        "retained_rss": delta("C", "rss_kb"),
        "trimmed_rss": delta("D", "rss_kb"),  # after malloc_trim(0)
    }


def memory():
    data = json.loads((RESULTS / "memory.json").read_text())
    found = {}
    for r in data["records"]:
        if r["valid"]:
            key = (r["method"], r["dataset"], r["mode"], r["backend"])
            found.setdefault(key, []).append(r)
    values = {k: [memory_metrics(r) for r in v] for k, v in found.items()}
    medians = {
        k: {m: st.median(x[m] for x in v) for m in v[0]} for k, v in values.items()
    }
    rows = []

    def order(k):
        return (
            k[0],
            data["datasets"][k[1]]["category"],
            data["datasets"][k[1]]["density"],
            data["datasets"][k[1]]["size"],
            k[2],
            BACKEND_ORDER.index(k[3]),
        )

    for key in sorted(found, key=order):
        method, dataset, mode, backend = key
        d = data["datasets"][dataset]
        row = {
            "method": method,
            "dataset": dataset,
            "category": d["category"],
            "size_bytes": d["size"],
            "density": d["density"],
            "mode": mode,
            "backend": backend,
            "n": len(found[key]),
            "input_bytes": d["input_bytes"],
            "output_bytes": d["output_bytes"],
        }
        if method == "many":
            sizes = found[key][0]["getsizeof"]
            x = [v["bytes_per_string"] for v in values[key]]
            row |= {
                "strings": found[key][0]["strings"],
                "bytes_per_string": st.median(x),
                "bytes_per_string_min": min(x),
                "bytes_per_string_max": max(x),
                "getsizeof_change": sizes[1] - sizes[0],
            }
        else:
            for m in values[key][0]:
                x = [v[m] / 1e6 for v in values[key]]
                row |= {
                    f"{m}_mb": st.median(x),
                    f"{m}_min_mb": min(x),
                    f"{m}_max_mb": max(x),
                }
            c = medians.get((method, dataset, mode, "c"))
            # tracemalloc does not see Rust's buffers, so it cannot compare.
            if backend == "rust" and method == "os" and c:
                for m in MEMORY:
                    diff = medians[key][m] - c[m]
                    row[f"{m}_rust_minus_c_mb"] = diff / 1e6
                    row[f"{m}_rust_vs_c_percent"] = (
                        diff / c[m] * 100 if c[m] >= 1e6 else None
                    )
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=HERE)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)

    records, datasets, _, summaries = load()
    main_records = [r for r in records if r["campaign"] == "main"]
    cells = index(main_records, lambda r: r["valid"])
    content = index(
        [r for r in records if r["campaign"] == "content"], lambda r: r["valid"]
    )

    def tag(name, rows):
        return [{"campaign": name} | r for r in rows]

    timing_rows = tag("main", timing(cells, datasets)) + tag(
        "content", timing(content, datasets)
    )
    noise_rows = noise(cells, datasets)
    floor = floors(noise_rows)
    both = floors(noise_rows, ("c_aa", "c_o3"))
    speedup_rows = tag("main", speedups(cells, datasets, floor, both)) + tag(
        "content", speedups(content, datasets, floor, both)
    )
    add_bonferroni(speedup_rows)
    main_speedups = [r for r in speedup_rows if r["campaign"] == "main"]
    main_timing = [r for r in timing_rows if r["campaign"] == "main"]
    encoding_rows = encoding(cells, datasets)
    robust_rows, info = robustness(
        records, datasets, speedup_rows, encoding_rows, floor
    )
    for row in noise_rows:
        row["floor_of_script"] = floor[row["script"]]
        row["floor_with_c_o3"] = both[row["script"]]

    write(out / "timing.csv", timing_rows)
    write(out / "noise.csv", noise_rows)
    write(out / "speedups.csv", speedup_rows)
    write(out / "encoding_cost.csv", encoding_rows)
    write(out / "robustness.csv", robust_rows)
    write(out / "groups.csv", groups(main_speedups, datasets, main_timing))
    content_rows = [r for r in speedup_rows if r["campaign"] == "content"]
    write(out / "content.csv", content_table(content_rows, datasets))
    write(out / "calibration.csv", calibration_check(records))
    write(out / "escape_overhead.csv", escape_overhead(cells, datasets))
    write(out / "malloc.csv", malloc_policy(cells, datasets))
    write(out / "validity.csv", validity(records, summaries))
    write(out / "memory.csv", memory())

    print("floor", floor, "with c_o3", both)
    for check, (kept, recomputed) in info.items():
        mine = [r for r in robust_rows if r["check"] == check]
        print(
            check,
            "records",
            kept,
            "of",
            len(records),
            "floor",
            recomputed,
            dict(Counter(r["changed"] for r in mine)),
            "recomputed floor",
            dict(Counter(r.get("changed_recomputed_floor") for r in mine)),
        )


if __name__ == "__main__":
    main()
