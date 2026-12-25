#!/usr/bin/env python3
"""Draw the charts from the CSV files of analyse.py (and profiling.json for chart 09).

    ../.work/env/analysis/bin/python charts.py

Needs the pinned packages in requirements.txt. Writes SVG and PNG to ../charts.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from matplotlib.ticker import FixedLocator  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402
from matplotlib.ticker import NullLocator  # noqa: E402

HERE = Path(__file__).resolve().parent
CHARTS = HERE.parent / "charts"

# One colour and marker per backend everywhere (colour-blind safe, validated).
COLOR = {"python": "#00b894", "c": "#257de0", "rust": "#f47230"}
MARKER = {"python": "^", "c": "o", "rust": "s"}
NAME = {"python": "Python", "c": "C", "rust": "Rust"}
BACKENDS = ("python", "c", "rust")
INK, MUTED, GRID, NEUTRAL = "#191919", "#666666", "#e4e4e4", "#9a9a9a"
CATEGORIES = ("ascii", "latin1", "cyrillic", "cjk", "emoji", "mixed", "surrogate")
SIZE_LABEL = {
    10: "10 B",
    100: "100 B",
    1000: "1 KB",
    10_000: "10 KB",
    100_000: "100 KB",
    1_000_000: "1 MB",
    10_000_000: "10 MB",
}

plt.rcParams.update(
    {
        "svg.hashsalt": "phase6",
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "text.color": INK,
        "axes.labelcolor": INK,
        "axes.edgecolor": "#bbbbbb",
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "axes.titlesize": 10.5,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "axes.axisbelow": True,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
    }
)


def read(name):
    with (HERE / f"{name}.csv").open() as f:
        return list(csv.DictReader(f))


TIMING = read("timing")
SPEEDUPS = read("speedups")


def num(row, key):
    return float(row[key])


def find(rows, **want):
    if rows and "campaign" in rows[0]:
        want.setdefault("campaign", "main")  # never mix campaigns
    out = [r for r in rows if all(r[k] == str(v) for k, v in want.items())]
    assert len(out) <= 1, (want, len(out))
    return out[0] if out else None


def cell(backend, category, size, density, measure="warm", function="inner"):
    return find(
        TIMING,
        backend=backend,
        category=category,
        size_bytes=size,
        density=density,
        measure=measure,
        function=function,
        malloc="default",
        variant=0,
    )


def plain(value, _=None):
    """Tick labels without scientific notation."""
    if value >= 1:
        return f"{value:,.0f}"
    return f"{value:g}"


def duration(value, _=None):
    """A time in ns with its unit."""
    for limit, unit in ((1e9, "s"), (1e6, "ms"), (1e3, "µs")):
        if value >= limit:
            return f"{value / limit:g} {unit}"
    return f"{value:g} ns"


def label(category):
    return {"ascii": "ASCII", "cjk": "CJK"}.get(category, category)


def backend_handles(line=True):
    return [
        Line2D(
            [],
            [],
            color=COLOR[b],
            marker=MARKER[b],
            markersize=7,
            linestyle="-" if line else "none",
            linewidth=2,
            label=NAME[b],
        )
        for b in BACKENDS
    ]


def finish(fig, name, title, caption, handles):
    """Title, legend and caption sit in fixed bands measured in inches."""
    width, height = fig.get_size_inches()
    fig.text(0.012, 1 - 0.10 / height, title, fontsize=13, va="top", fontweight="bold")
    fig.legend(
        handles=handles,
        loc="upper left",
        bbox_to_anchor=(0.005, 1 - 0.36 / height),
        ncols=len(handles),
        frameon=False,
        handletextpad=0.5,
        columnspacing=1.6,
    )
    fig.text(
        0.012,
        0.06 / height,
        caption,
        fontsize=8.5,
        color=MUTED,
        va="bottom",
        linespacing=1.4,
    )
    for ext in ("svg", "png"):
        meta = {"Date": None} if ext == "svg" else {"Software": None}
        fig.savefig(CHARTS / f"{name}.{ext}", dpi=100, metadata=meta)
        if ext == "svg":  # matplotlib leaves spaces at the end of lines
            path = CHARTS / f"{name}.svg"
            lines = path.read_text().splitlines()
            path.write_text("".join(f"{line.rstrip()}\n" for line in lines))
    plt.close(fig)


def layout(fig, top=0.8, bottom=0.8, left=0.75, right=0.15, **kw):
    width, height = fig.get_size_inches()
    fig.subplots_adjust(
        top=1 - top / height,
        bottom=bottom / height,
        left=left / width,
        right=1 - right / width,
        **kw,
    )


# --- 01, 02: size sweep ---------------------------------------------------------

SWEEP = (
    ("ASCII, repeated call, 0% specials", "ascii", 0, "warm"),
    ("ASCII, repeated call, 10% specials", "ascii", 10, "warm"),
    ("Cyrillic, repeated call, 0% specials", "cyrillic", 0, "warm"),
    ("Cyrillic, repeated call, 10% specials", "cyrillic", 10, "warm"),
    ("Cyrillic, first call (cold), 0% specials", "cyrillic", 0, "cold"),
    ("Cyrillic, first call (cold), 10% specials", "cyrillic", 10, "cold"),
)


def sweep(name, title, ylabel, value, caption, noop, limits, ticks, tick_label):
    fig, axes = plt.subplots(3, 2, figsize=(10, 10.9), sharex=True, sharey=True)
    layout(fig, top=1.0, bottom=1.5, left=0.85, hspace=0.18, wspace=0.08)
    for ax, (label, category, density, measure) in zip(axes.flat, SWEEP, strict=False):
        for backend in BACKENDS:
            x, y, low, high = [], [], [], []
            for size in SIZE_LABEL:
                row = cell(backend, category, size, density, measure)
                if row is None:
                    continue
                v, lo, hi = value(row)
                x.append(size)
                y.append(v)
                low.append(v - lo)
                high.append(hi - v)
            ax.errorbar(
                x,
                y,
                yerr=[low, high],
                color=COLOR[backend],
                marker=MARKER[backend],
                markersize=5.5,
                linewidth=1.8,
                capsize=2,
            )
        if noop and measure == "warm":
            points = [(s, cell("c", category, s, density)) for s in (10, 100)]
            points = [(s, num(r, "noop_ns")) for s, r in points if r]
            ax.plot(
                *zip(*points, strict=False),
                color=NEUTRAL,
                linestyle="--",
                linewidth=1.5,
                marker="x",
            )
        ax.set_title(label, loc="left")
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.xaxis.set_major_locator(FixedLocator(list(SIZE_LABEL)))
        ax.xaxis.set_major_formatter(
            FuncFormatter(lambda v, _: SIZE_LABEL.get(round(v), ""))
        )
        ax.xaxis.set_minor_locator(NullLocator())
        ax.set_ylim(*limits)
        ax.yaxis.set_major_locator(FixedLocator(ticks))
        ax.yaxis.set_major_formatter(FuncFormatter(tick_label))
        ax.yaxis.set_minor_locator(NullLocator())
    for ax in axes[:, 0]:
        ax.set_ylabel(ylabel)
    for ax in axes[-1]:
        ax.set_xlabel("input size in UTF-8 bytes (log scale)")
    handles = backend_handles()
    if noop:
        handles.append(
            Line2D(
                [],
                [],
                color=NEUTRAL,
                linestyle="--",
                marker="x",
                label="no-op call (loop + call overhead)",
            )
        )
    finish(fig, name, title, caption, handles)


def time_value(row):
    return num(row, "mean_ns"), num(row, "ci_low_ns"), num(row, "ci_high_ns")


def throughput_value(row):
    """Bytes / mean time; the interval of the time, inverted."""
    size = num(row, "input_bytes")
    return tuple(
        size / num(row, k) * 1000 for k in ("mean_ns", "ci_high_ns", "ci_low_ns")
    )


COLD = (
    "Cold: string without a cached UTF-8 copy, not a cold CPU cache.\n"
    "At 1 MB and more, the cold pass also includes allocation and page faults."
)


# --- 03: Rust-to-C speedup ------------------------------------------------------


def forest():
    sizes = (100, 10_000, 1_000_000)
    rows, y = [], 0.0
    for category in CATEGORIES:
        for size in sizes:
            rows.append((y, category, size))
            y += 1
        y += 0.5
    fig, axes = plt.subplots(1, 2, figsize=(10, 10.2), sharey=True, sharex=True)
    layout(fig, top=1.15, bottom=1.6, left=1.35, wspace=0.06)
    for ax, density in zip(axes, (0, 10), strict=False):
        for y, category, size in rows:
            for measure, offset, marker in (("warm", -0.18, "o"), ("cold", 0.18, "D")):
                r = find(
                    SPEEDUPS,
                    function="inner",
                    comparison="c/rust",
                    category=category,
                    size_bytes=size,
                    density=density,
                    measure=measure,
                    malloc="default",
                    variant=0,
                )
                if r is None:
                    continue
                floor = num(r, "floor")
                ax.fill_betweenx(
                    [y - 0.45, y + 0.45],
                    1 - floor,
                    1 + floor,
                    color="#dddddd",
                    linewidth=0,
                    zorder=1,
                )
                color = {"faster": COLOR["rust"], "slower": COLOR["c"]}.get(
                    r["verdict"], NEUTRAL
                )
                s = num(r, "speedup")
                ax.errorbar(
                    s,
                    y + offset,
                    xerr=[[s - num(r, "ci_low")], [num(r, "ci_high") - s]],
                    color=color,
                    marker=marker,
                    markersize=5,
                    capsize=2,
                    linewidth=1.4,
                    zorder=3,
                    markerfacecolor=color if measure == "warm" else "white",
                )
        ax.axvline(1, color=INK, linewidth=1, zorder=2)
        ax.set_xscale("log")
        ax.set_xlim(1 / 17, 17)
        ticks = [1 / 16, 1 / 8, 1 / 4, 1 / 2, 1, 2, 4, 8, 16]
        ax.xaxis.set_major_locator(FixedLocator(ticks))
        ax.xaxis.set_major_formatter(
            FuncFormatter(lambda v, _: f"{v:g}" if v >= 1 else f"1/{1 / v:g}")
        )
        ax.xaxis.set_minor_locator(NullLocator())
        ax.grid(axis="y", visible=False)
        ax.set_title(f"{density}% specials", loc="left")
        ax.set_xlabel("C time / Rust time (log scale)")
        ax.text(
            0.02,
            0.997,
            "← C faster",
            transform=ax.transAxes,
            va="top",
            color=MUTED,
            fontsize=9,
        )
        ax.text(
            0.98,
            0.997,
            "Rust faster →",
            transform=ax.transAxes,
            va="top",
            ha="right",
            color=MUTED,
            fontsize=9,
        )
    axes[0].set_yticks(
        [r[0] for r in rows], [f"{label(c)}  {SIZE_LABEL[s]}" for _, c, s in rows]
    )
    axes[0].set_ylim(rows[-1][0] + 0.7, -1.2)
    handles = [
        Line2D(
            [],
            [],
            color=INK,
            marker="o",
            linestyle="none",
            label="repeated call (warm)",
        ),
        Line2D(
            [],
            [],
            color=INK,
            marker="D",
            markerfacecolor="white",
            linestyle="none",
            label="first call on a new object (cold)",
        ),
        Patch(color=COLOR["rust"], label="Rust faster"),
        Patch(color=COLOR["c"], label="C faster"),
        Patch(color=NEUTRAL, label="inconclusive"),
        Patch(color="#dddddd", label="noise floor"),
    ]
    ten = {
        d: num(
            find(
                SPEEDUPS,
                function="inner",
                comparison="c/rust",
                category="ascii",
                size_bytes=10,
                density=d,
                measure="warm",
                malloc="default",
                variant=0,
            ),
            "speedup",
        )
        for d in (0, 10)
    }
    finish(
        fig,
        "03_rust_to_c_speedup",
        "Ratio of C time to Rust time by workload (_escape_inner)",
        "Geometric mean of per-round ratios, n = 8 paired rounds per point; bars: 95% "
        "t interval.\n"
        "Noise floor (A/A test): 5.3% up to 10 KB, 3.7% from 100 KB. Colour: verdict "
        "(interval "
        "excludes 1 and difference above the floor).\n"
        "Cold ASCII and surrogate strings get no cached UTF-8 copy (control groups). "
        + COLD
        + f"\n10 B is not shown: on ASCII C is faster there ({ten[0]:.2f} at 0%, "
        f"{ten[10]:.2f} "
        "at 10%, repeated call). Text with and without spaces: chart 10.",
        handles,
    )


# --- 10: with and without spaces ------------------------------------------------


def spaces():
    keys, y = [], 0.0
    for category in ("ascii", "latin1", "cyrillic"):
        for size in (100_000, 1_000_000):
            keys.append((y, category, size))
            y += 1
        y += 0.5
    fig, axes = plt.subplots(1, 2, figsize=(10, 5.4), sharey=True, sharex=True)
    layout(fig, top=1.15, bottom=1.25, left=1.35, wspace=0.06)
    for ax, density in zip(axes, (0, 10), strict=False):
        for y, category, size in keys:
            for suffix, offset, marker in (("", -0.18, "o"), ("_letters", 0.18, "D")):
                r = find(
                    SPEEDUPS,
                    campaign="content",
                    comparison="c/rust",
                    category=category + suffix,
                    size_bytes=size,
                    density=density,
                    measure="warm",
                )
                floor = num(r, "floor")
                ax.fill_betweenx(
                    [y - 0.45, y + 0.45],
                    1 - floor,
                    1 + floor,
                    color="#dddddd",
                    linewidth=0,
                    zorder=1,
                )
                color = {"faster": COLOR["rust"], "slower": COLOR["c"]}.get(
                    r["verdict"], NEUTRAL
                )
                s = num(r, "speedup")
                ax.errorbar(
                    s,
                    y + offset,
                    xerr=[[s - num(r, "ci_low")], [num(r, "ci_high") - s]],
                    color=color,
                    marker=marker,
                    markersize=6,
                    capsize=3,
                    linewidth=1.4,
                    zorder=3,
                    markerfacecolor=color if not suffix else "white",
                )
        ax.axvline(1, color=INK, linewidth=1, zorder=2)
        ax.set_xscale("log")
        ax.set_xlim(1 / 9, 9)
        ax.xaxis.set_major_locator(FixedLocator([1 / 8, 1 / 4, 1 / 2, 1, 2, 4, 8]))
        ax.xaxis.set_major_formatter(
            FuncFormatter(lambda v, _: f"{v:g}" if v >= 1 else f"1/{1 / v:g}")
        )
        ax.xaxis.set_minor_locator(NullLocator())
        ax.grid(axis="y", visible=False)
        ax.set_title(f"{density}% specials", loc="left")
        ax.set_xlabel("C time / Rust time (log scale)")
        ax.text(
            0.02,
            0.99,
            "← C faster",
            transform=ax.transAxes,
            va="top",
            color=MUTED,
            fontsize=9,
        )
        ax.text(
            0.98,
            0.99,
            "Rust faster →",
            transform=ax.transAxes,
            va="top",
            ha="right",
            color=MUTED,
            fontsize=9,
        )
    axes[0].set_yticks(
        [k[0] for k in keys], [f"{label(c)}  {SIZE_LABEL[s]}" for _, c, s in keys]
    )
    axes[0].set_ylim(keys[-1][0] + 0.6, -0.9)
    handles = [
        Line2D(
            [], [], color=INK, marker="o", linestyle="none", label="text with spaces"
        ),
        Line2D(
            [],
            [],
            color=INK,
            marker="D",
            markerfacecolor="white",
            linestyle="none",
            label="letters instead of spaces",
        ),
        Patch(color=COLOR["rust"], label="Rust faster"),
        Patch(color=COLOR["c"], label="C faster"),
        Patch(color=NEUTRAL, label="inconclusive"),
        Patch(color="#dddddd", label="noise floor"),
    ]
    finish(
        fig,
        "10_spaces",
        "Ratio of C time to Rust time, text with and without spaces",
        "Separate campaign, repeated call, _escape_inner. Geometric mean of per-round "
        "ratios, "
        "n = 8 paired rounds; bars: 95% t interval.\n"
        "Noise floor 3.7%, taken from the main campaign (no A/A cells in this one).\n"
        "ASCII with spaces also has digits and punctuation; letters-only ASCII has "
        "neither.",
        handles,
    )


# --- 04: density -----------------------------------------------------------------


def density():
    densities = (0, 1, 10, 50, 100)
    fig, axes = plt.subplots(2, 2, figsize=(10, 7.4), sharex=True, sharey=True)
    layout(fig, top=1.0, bottom=1.2, left=0.85, hspace=0.2, wspace=0.08)
    panels = (
        ("ASCII", 1000),
        ("ASCII", 1_000_000),
        ("Cyrillic", 1000),
        ("Cyrillic", 1_000_000),
    )
    for ax, (category, size) in zip(axes.flat, panels, strict=False):
        for backend in BACKENDS:
            x, y, low, high, separate = [], [], [], [], []
            for i, d in enumerate(densities):
                row = cell(backend, category.lower(), size, d)
                if row:
                    if row["matrices"] == "expansion":
                        separate.append(len(x))
                    v, lo, hi = throughput_value(row)
                    x.append(i)
                    y.append(v)
                    low.append(v - lo)
                    high.append(hi - v)
            ax.errorbar(
                x,
                y,
                yerr=[low, high],
                color=COLOR[backend],
                marker=MARKER[backend],
                markersize=6,
                linewidth=1.8,
                capsize=2,
            )
            if separate:  # open markers: measured in the separate expansion campaign
                ax.plot(
                    [x[i] for i in separate],
                    [y[i] for i in separate],
                    linestyle="none",
                    marker=MARKER[backend],
                    markersize=6,
                    markerfacecolor="white",
                    markeredgecolor=COLOR[backend],
                    markeredgewidth=1.5,
                    zorder=4,
                )
        ax.set_title(f"{category}, {SIZE_LABEL[size]}, repeated call", loc="left")
        ax.set_yscale("log")
        ax.set_xticks(range(5), [f"{d}%" for d in densities])
        ticks = [50, 100, 200, 500, 1000, 2000, 5000]
        ax.yaxis.set_major_locator(FixedLocator(ticks))
        ax.yaxis.set_major_formatter(FuncFormatter(plain))
        ax.yaxis.set_minor_locator(NullLocator())
        ax.set_ylim(40, 6000)
    for ax in axes[:, 0]:
        ax.set_ylabel("throughput, MB/s (log scale)")
    for ax in axes[-1]:
        ax.set_xlabel("target density of special characters (not to scale)")
    finish(
        fig,
        "04_density",
        "Throughput against density of the characters to escape",
        "Input bytes / mean time; n = 8 rounds (Cyrillic 1% and 50%: 7); bars: 95% "
        "interval of "
        "the mean (mostly smaller than the markers).\n"
        "Open markers (Cyrillic 1% and 50%) come from a separate campaign; the lines "
        "join "
        "two campaigns.\nCyrillic has no 100% case. At 0% every backend returns the "
        "input "
        "object itself.",
        backend_handles(),
    )


# --- 05: categories --------------------------------------------------------------


def categories():
    sizes = (100, 10_000, 1_000_000)
    fig, axes = plt.subplots(3, 2, figsize=(10, 10), sharex=True, sharey=True)
    layout(fig, top=1.0, bottom=1.3, left=0.85, hspace=0.18, wspace=0.08)
    for i, size in enumerate(sizes):
        for j, d in enumerate((0, 10)):
            ax = axes[i][j]
            for k, backend in enumerate(BACKENDS):
                for x, category in enumerate(CATEGORIES):
                    row = cell(backend, category, size, d)
                    v, lo, hi = throughput_value(row)
                    ax.errorbar(
                        x + (k - 1) * 0.22,
                        v,
                        yerr=[[v - lo], [hi - v]],
                        color=COLOR[backend],
                        marker=MARKER[backend],
                        markersize=6.5,
                        linestyle="none",
                        capsize=2,
                    )
            ax.set_title(f"{SIZE_LABEL[size]}, {d}% specials", loc="left")
            ax.set_yscale("log")
            ax.set_xticks(
                range(7), [label(c) for c in CATEGORIES], rotation=30, ha="right"
            )
            ax.set_ylim(30, 12000)
            ax.yaxis.set_major_formatter(FuncFormatter(plain))
            ax.grid(axis="x", visible=False)
    for ax in axes[:, 0]:
        ax.set_ylabel("throughput, MB/s (log scale)")
    finish(
        fig,
        "05_categories",
        "Throughput by text category, repeated call on the same object",
        "Input UTF-8 bytes / mean time; n = 8 rounds; bars: 95% interval of the mean "
        "(mostly "
        "smaller than the markers).\nPoints use the mean; ANALYSIS.md quotes medians. "
        "surrogate: 10% lone surrogates in ASCII text.\nMB/s counts "
        "bytes: wide scripts have fewer code points per MB.",
        backend_handles(line=False),
    )


# --- 06: cold against cached -----------------------------------------------------


def cold():
    sizes = (100, 10_000, 1_000_000)
    fig, axes = plt.subplots(2, 3, figsize=(10, 8.8), sharex=True, sharey=True)
    layout(fig, top=1.0, bottom=1.55, left=0.95, hspace=0.18, wspace=0.08)
    for i, d in enumerate((0, 10)):
        for j, size in enumerate(sizes):
            ax = axes[i][j]
            for y, category in enumerate(CATEGORIES):
                for k, backend in enumerate(BACKENDS):
                    a = cell(backend, category, size, d, "cold")
                    b = cell(backend, category, size, d, "repass")
                    yy = y + (k - 1) * 0.24
                    va, vb = num(a, "ns_per_code_point"), num(b, "ns_per_code_point")
                    ax.plot([va, vb], [yy, yy], color=COLOR[backend], linewidth=1.5)
                    ax.plot(
                        va,
                        yy,
                        marker=MARKER[backend],
                        color=COLOR[backend],
                        markerfacecolor="white",
                        markersize=7,
                        markeredgewidth=1.5,
                    )
                    ax.plot(
                        vb,
                        yy,
                        marker=MARKER[backend],
                        color=COLOR[backend],
                        markersize=4.5,
                    )
            ax.set_title(f"{SIZE_LABEL[size]}, {d}% specials", loc="left")
            ax.set_xscale("log")
            ax.xaxis.set_major_locator(FixedLocator([0.3, 1, 3, 10]))
            ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
            ax.xaxis.set_minor_locator(NullLocator())
            ax.grid(axis="y", visible=False)
            if i:
                ax.set_xlabel("ns per code point (log)")
    axes[0][0].set_yticks(range(7), [label(c) for c in CATEGORIES])
    axes[0][0].set_ylim(6.6, -0.6)
    handles = backend_handles(line=False) + [
        Line2D(
            [],
            [],
            color=INK,
            marker="o",
            markerfacecolor="white",
            linestyle="none",
            label="open: first pass over new objects (cold)",
        ),
        Line2D(
            [],
            [],
            color=INK,
            marker="o",
            markersize=4.5,
            linestyle="none",
            label="filled: second pass (repass)",
        ),
    ]
    finish(
        fig,
        "06_cold_vs_repass",
        "First and second call on the same new string objects",
        "Median time per code point, n = 8 rounds. 95% intervals are not drawn (see "
        "timing.csv). "
        "Both passes touch the same memory in the same order.\nOnly Rust stores a "
        "UTF-8 copy in "
        "non-ASCII strings. ASCII and surrogate strings get none (control groups).\n"
        + COLD,
        handles,
    )


# --- 07, 08: memory --------------------------------------------------------------


def memory_chart(name, title, panels, caption, height):
    rows = read("memory")
    fig, axes = plt.subplots(len(panels), 2, figsize=(10, height), squeeze=False)
    layout(fig, top=1.0, bottom=1.35, left=1.25, right=0.2, hspace=0.3, wspace=0.08)
    for i, (panel, mode, key) in enumerate(panels):
        for j, size in enumerate((1_000_000, 10_000_000)):
            ax = axes[i][j]
            keys = [
                (c, d)
                for c in ("ascii", "latin1", "cyrillic", "emoji", "surrogate")
                for d in (0, 10)
            ]
            keys.insert(2, ("ascii", 100))
            for y, (category, d) in enumerate(keys):
                for k, backend in enumerate(BACKENDS):
                    r = find(
                        rows,
                        method="os",
                        mode=mode,
                        backend=backend,
                        category=category,
                        density=d,
                        size_bytes=size,
                    )
                    yy = y + (k - 1) * 0.27
                    if r is None:
                        if k == 1:
                            ax.annotate(
                                "not measured",
                                (0, y),
                                xytext=(3, 0),
                                textcoords="offset points",
                                va="center",
                                fontsize=8,
                                color=MUTED,
                            )
                        continue
                    v = num(r, f"{key}_mb")
                    ax.barh(yy, v, height=0.23, color=COLOR[backend])
                    # the marker keeps a zero visible and tells the backends apart
                    ax.errorbar(
                        v,
                        yy,
                        xerr=[
                            [v - num(r, f"{key}_min_mb")],
                            [num(r, f"{key}_max_mb") - v],
                        ],
                        color=INK,
                        linewidth=1,
                        marker=MARKER[backend],
                        markersize=3.5,
                        markerfacecolor=COLOR[backend],
                        markeredgecolor=COLOR[backend],
                    )
            right = ax.get_xlim()[1]
            ax.set_xlim(-0.015 * right, right)
            ax.set_yticks(
                range(len(keys)),
                [f"{label(c)} {d}%" for c, d in keys] if j == 0 else [""] * len(keys),
            )
            ax.set_ylim(len(keys) - 0.4, -0.6)
            ax.grid(axis="y", visible=False)
            ax.set_title(f"{panel}, {SIZE_LABEL[size]} input", loc="left")
            ax.set_xlabel("MB (10^6 bytes)")
    finish(fig, name, title, caption, backend_handles(line=False))


# --- 09: steps -------------------------------------------------------------------


def steps():
    data = json.loads((HERE.parent / "results" / "profiling.json").read_text())
    rows = {(r["backend"], r["dataset"]): r for r in data["summary"]["steps_ns"]}
    parts = (
        (
            "get_utf8",
            "get UTF-8 (cached; surrogates: encoded on every call)",
            "#4a3aa7",
        ),
        ("count_pass", "count pass", "#1f1f1f"),
        ("write_pass_derived", "write pass (derived by difference)", "#8c8c8c"),
        ("create_str", "Rust: create the str from UTF-8", "#c9c9c9"),
        ("encode_cold", "Rust, first call only: encode UTF-8", "white"),
    )
    fig, axes = plt.subplots(1, 2, figsize=(10, 7.4), sharey=True)
    layout(fig, top=1.7, bottom=1.2, left=1.35, wspace=0.08)
    for ax, d in zip(axes, (0, 10), strict=False):
        for y, category in enumerate(CATEGORIES):
            for k, backend in enumerate(("c", "rust")):
                r = rows[backend, f"{category}-100000b-d{d}"]
                yy = y + (k - 0.5) * 0.38
                left = 0.0
                for key, _, color in parts:
                    v = r.get(key, 0) / 1000
                    if v > 0:
                        ax.barh(
                            yy,
                            v,
                            left=left,
                            height=0.32,
                            color=color,
                            edgecolor="#555555" if color == "white" else "white",
                            linewidth=0.8,
                            hatch="////" if color == "white" else None,
                        )
                        left += v
                ax.plot(
                    left,
                    yy,
                    marker=MARKER[backend],
                    color=COLOR[backend],
                    markersize=7,
                    linestyle="none",
                    zorder=3,
                    clip_on=False,
                )
        ax.set_title(f"100 KB, {d}% specials", loc="left")
        ax.set_xlabel("time per call, µs (linear; scales differ)")
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(range(7), [label(c) for c in CATEGORIES])
    axes[0].set_ylim(6.6, -0.6)
    handles = [
        Patch(
            facecolor=c,
            edgecolor="#555555",
            hatch="////" if c == "white" else None,
            label=label,
        )
        for _, label, c in parts
    ]
    fig.legend(
        handles=handles,
        loc="upper left",
        bbox_to_anchor=(0.005, 1 - 0.62 / 7.4),
        ncols=2,
        frameon=False,
        fontsize=9,
    )
    marks = [
        Line2D(
            [],
            [],
            color=COLOR[b],
            marker=MARKER[b],
            linestyle="none",
            label=f"{NAME[b]} (marker at bar end)",
        )
        for b in ("c", "rust")
    ]
    finish(
        fig,
        "09_profile_steps",
        "Time of the separate steps of one call (profiling run)",
        "Median of n = 5 processes; no intervals. Fixed malloc policy, cached UTF-8 "
        "except the "
        "hatched part. Steps timed alone need not add up to the whole call.\n"
        "C counts and writes code points directly, so it has no conversion steps. "
        "Python was not "
        "decomposed.",
        marks,
    )


def main():
    CHARTS.mkdir(exist_ok=True)
    note = (
        "n = 8 rounds (processes) per point; bars: 95% t interval of the mean (mostly "
        "smaller "
        "than the markers)."
    )
    sweep(
        "01_time_vs_size",
        "Time per call against input size",
        "time per call (log scale)",
        time_value,
        note + "\nTimes include freeing the result and the call overhead; "
        "the no-op line shows that overhead. 0% returns the input itself.\n"
        "Points are means (ANALYSIS.md quotes medians). " + COLD,
        True,
        (4, 2e8),
        [10, 100, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8],
        duration,
    )
    sweep(
        "02_throughput_vs_size",
        "Throughput against input size",
        "throughput, MB/s (log scale)",
        throughput_value,
        "Input UTF-8 bytes / mean time. " + note + "\nNot shown: overhead is "
        "not subtracted, so small inputs look slower than the escaping itself is.\n"
        "Points use the mean time (ANALYSIS.md quotes medians). " + COLD,
        False,
        (60, 6000),
        [100, 200, 500, 1000, 2000, 5000],
        plain,
    )
    forest()
    spaces()
    density()
    categories()
    cold()
    mem_note = (
        "Median of n = 3 processes; whiskers: min to max (smaller than the markers). "
        "Scales differ by panel.\n"
        "Increase over the baseline with the input already built.\n"
    )
    memory_chart(
        "07_peak_memory",
        "Peak memory of one call",
        [("peak", "mmap", "peak")],
        mem_note
        + "Fixed mmap threshold, so RSS follows live memory. Peak (VmHWM) is good to "
        "about "
        "0.25 MB. 100% was measured at 1 MB only.",
        6.4,
    )
    memory_chart(
        "08_retained_memory",
        "Memory retained after the result is freed",
        [
            ("live (mmap mode)", "mmap", "retained_live"),
            ("RSS (default malloc)", "default", "retained_rss"),
        ],
        mem_note
        + "Live = bytes malloc has handed out. RSS with the default allocator also "
        "contains "
        "freed memory that glibc keeps.\nThe input string is still alive at this "
        "point.",
        9.6,
    )
    steps()


if __name__ == "__main__":
    main()
