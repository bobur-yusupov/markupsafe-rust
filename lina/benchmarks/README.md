# Phase 6 benchmarks

Compares three implementations of MarkupSafe's `_escape_inner`: pure Python, the original C and the
Rust port. The findings are in [`../PHASE6_BENCHMARK_REPORT.md`](../PHASE6_BENCHMARK_REPORT.md), the
design and all rules in [`METHODOLOGY.md`](METHODOLOGY.md).

## Run it

Needs Linux on x86-64, CPython 3.14, gcc, Rust, maturin, uv, and Git history that contains the
upstream commit. The scripts assume a CPU 2 that is a fast core and slower or idle cores 4-11
(`WORKER_CPU` and `DRIVER_CPUS` in `latency.py`, `CPU` in `profiling/run.py`).

```bash
./setup_envs.sh     # 15 s: builds and verifies four environments. DELETES .work first
./run_all.sh        # about 1 hour, on mains power, on an idle machine
```

`run_all.sh` stops if `results/latency.json` exists, so move the old results away first. The timing
scripts never overwrite results, but `memory.py` and `profiling/run.py` do.

Then, for tables and charts (the comment in `analysis/requirements.txt` says how to create the
environment):

```bash
python3 analysis/analyse.py
.work/env/analysis/bin/python analysis/charts.py
```

Shorter checks:

```bash
python3 verify_envs.py                      # are the right binaries installed?
.work/env/rust/bin/python datasets.py       # are the inputs what they claim to be?
python3 latency.py --matrix pilot           # 25 s
python3 memory.py --quick                   # 13 s
python3 profiling/run.py --quick --out /tmp/profile.json    # 15 s
```

An interrupted timing campaign continues with the same command and `--resume`.

## Files

| Path | Content |
|---|---|
| `setup_envs.sh`, `verify_envs.py` | build the environments from clean sources, prove what is in them |
| `datasets.py` | deterministic inputs and the list of cells to measure |
| `latency.py` | timing worker and driver, inputs up to 10 KB |
| `throughput.py` | the same code for 100 KB and more |
| `memory.py` | peak, held and retained memory, one process per value |
| `profiling/` | time per step, order dependence, page faults, sampling, disassembly |
| `run_all.sh` | the complete run order |
| `results/` | raw records (`.jsonl` as written, `.json` converted) and `provenance.json` |
| `analysis/` | statistics as CSV, `ANALYSIS.md`, and the scripts |
| `charts/` | SVG and PNG |
| `.work/` | environments, wheels, build output. Ignored by Git, can be rebuilt |

`results/*-pilot.*` only tested the harness. They are not results.

Rebuilt binaries can have other hashes than those in `results/provenance.json`, because debug
information contains build paths. Do not mix results from different builds.
