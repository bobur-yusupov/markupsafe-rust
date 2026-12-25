# Phase 6 benchmark methodology
Compares `_escape_inner` in pure Python, C and Rust. The goal is to find out which is faster where,
not to show that Rust wins. Matrix, parameters and rejection rules were fixed before the campaign.
Changes made after the pilot go into section 13; nothing changes after the first main round.

Statements marked [checked] were tested on this machine while designing this. Those quick single runs decide the design; they are not results. Times marked so were taken on
battery unless stated otherwise.

## 1. Subjects
| Name | Interpreter `.work/env/<name>/bin/python` | Role |
|---|---|---|
| `python` | pure Python fallback | comparison |
| `c` | upstream C, system Python's flags (`-O2`) | **baseline** |
| `rust` | this repository, `maturin build --release --locked` | subject |
| `c_o3` | same C source, `-O3` | sensitivity: is `-O2` against Cargo's `-O3` unfair? |
| `c_aa` | the `c` environment again under another label | A/A test, noise floor |

All use the same CPython 3.14.4. Run `verify_envs.py` before the campaign; it writes
`results/provenance.json`, whose hashes every record repeats.

Two functions, always separate: `inner` is `markupsafe._escape_inner(s)`, `escape` is
`markupsafe.escape(s)`, which adds a Python frame and copies the result into a `Markup`.

## 2. Definitions
- **Size** is the input's length in **UTF-8 bytes**, with 1 KB = 1000 bytes. The requested sizes are
  byte counts, UTF-8 is what the text occupies outside Python, and it is comparable between scripts.
  It is not neutral: Rust scans UTF-8 bytes, C scans code points. 1 MB of emoji is 1,000,000 steps
  for Rust and 250,000 for C. So always give the code points too, and ns per code point when
  comparing categories.
- **Surrogates** count 3 bytes each, as `encode("utf-8", "surrogatepass")` writes.
- **Density** is specials / input code points.
- **Kind** is CPython's storage width per code point (PEP 393).
- **Throughput** is input UTF-8 bytes / time, in MB/s (10^6). It is derived from the same
  measurements as the time, never measured twice.
- **Changed / unchanged**: density above 0 / equal to 0. Unchanged input returns the same object.

## 3. Datasets (`datasets.py`)
| Category | Kind | Ordinary text, by code points |
|---|---|---|
| `ascii` | 1 | 80% letters, 15% spaces, 5% digits and punctuation |
| `latin1` | 1 | 25% U+00C0-00FF, 60% ASCII letters, 15% spaces |
| `cyrillic` | 2 | 85% Cyrillic, 15% spaces |
| `cjk` | 2 | ideographs only |
| `emoji` | 4 | single astral code points only |
| `mixed` | 4 | 20% each: emoji, CJK, Cyrillic, Latin-1, ASCII |
| `surrogate` | 2 | 10% lone surrogates U+DC80-DCFF, otherwise ASCII |

Latin-1 is kind 1 like ASCII, but not ASCII, so Rust still needs a UTF-8 copy. Only low surrogates
are used, so they can never form a pair. Extra categories for the expansion: `surrogate_one` (one
surrogate in ASCII text) and `ascii_letters` (no spaces or digits, because these compare differently
with `<` and `>`).

- **Size is exact.** Up to 3 bytes of `x` fill the end where a wide character does not fit.
- **Density is rounded** to whole specials, at least one if density > 0. If that would change it by
  more than a third, the combination is refused (`problem(spec)`): 1% of 10 units, for example. 100%
  exists only for ASCII, since the string would contain nothing else. From 1 KB the density is
  within 10% of the target. Report `actual_density`, not the target.
- **All five specials** occur equally often. With fewer than five, the first of `< & " > '` are
  used, so 10 B at 10% has a single `<`.
- **Placement is irregular.** Long strings are a random sequence of up to 64 distinct shuffled
  blocks of 4000 code points (256,000 positions). This matters: 1 MB of ASCII at 10% took C 1.7 ms
  when a 10-character pattern was repeated, and 10.5 ms with this data [checked]. Branch prediction
  dominates.
- **Seeds** come from SHA-256 of the id, so all processes get equal content. `python datasets.py`
  must print the combined hash `146783b1e3c7cb2e...` (`49d0891236db2ebf...` before section 13).

`describe(spec)` gives the statistics to store with the results, computed on its own object.
`expected(s)` is an independent model (`str.translate`).

## 4. Cold and warm input
Rust's `PyUnicode_AsUTF8AndSize` stores a UTF-8 copy in every non-ASCII string. C and Python do not.
ASCII needs no copy, and strings with surrogates cannot have one. Both are control groups.

**Fresh objects.** `s[:]`, `str(s)` and `"".join([s])` return `s` itself. `fresh_copy(s)` joins two
halves: a new object, same kind, never encoded [checked]. `utf8_is_cached(s)` compares
`sys.getsizeof` with the size without a cache. `hash`, `==`, `len`, `count` and `encode` create no
cache.

**Fresh objects are also cold in the CPU caches, for all backends.** So "cold against warm" alone
would blame UTF-8 for ordinary cache misses. There are three measurements in two scenarios:

| Scenario | Measured | Object |
|---|---|---|
| `warm` | `warm` | the same object again and again |
| `pool` | `cold` | first pass over N fresh objects |
| `pool` | `repass` | second pass over the same N objects |

`cold` and `repass` touch the same memory in the same order. Before the first pass, `touch()` reads
every string with `hash()`, so data starts in the CPU cache where it fits. The cost of encoding is a
difference in differences, per round:

    encoding = (rust.cold - rust.repass) - (c.cold - c.repass)

N is `pool_count(spec)`: 400,000 bytes in total, at most 1000 and at least 2 objects. Up to 100 KB
the pool stays in L2 even with Rust's copies. From 1 MB it cannot, and L3 or RAM is part of the
result. A 10 MB pool needs about 40 MB plus results. Never compare `warm` of one backend with `cold`
of another.

Freeing the cached copy happens when the input dies, outside the timed passes. It is recorded
separately as `free`.

## 5. Matrix
`python datasets.py --list` prints every cell. A cell is (function, scenario, dataset) and runs once
per backend and round.

| Matrix | Cells | Content | Backends | Rounds |
|---|---|---|---|---|
| pilot | 12 | extremes | 3 | 2, not reported |
| main | 124 | see below | 3 | 8 |
| sensitivity | 24, all also in main | ASCII sizes, Cyrillic pool, emoji, `escape` | adds `c_aa`, `c_o3` | 8 |
| malloc | 3, all also in main | changed ASCII, 100 KB to 10 MB, fixed malloc policy | 3 | 8 |
| expansion | 17 | Cyrillic 1% and 50%, more surrogates, other content | 3 | 7, if time permits |

Main consists of:

- size sweep, all 7 sizes at 0% and 10%: ASCII `warm`, Cyrillic `warm` and `pool`;
- density sweep, ASCII `warm`, 1 KB and 1 MB at 0, 1, 10, 50 and 100%;
- category sweep, 100 B, 10 KB and 1 MB at 0% and 10%: six categories `warm` and `pool`, ASCII
  `pool` as control;
- `escape`: ASCII `warm` at 4 sizes, Cyrillic `pool` at 100 B and 1 MB.

**Who runs what.** `cell.script` decides, so nothing is measured twice:

| Script | Sizes | Main cells | Headline unit |
|---|---|---|---|
| `latency.py` | up to 10 KB | 77 | ns or us per call |
| `throughput.py` | from 100 KB | 47 | MB/s, plus ms per call |

Both must share one worker and one driver (put them in `latency.py` and import them). Plots over all
sizes join the two result files.

**Time.** A process took 0.37-0.55 s for most cells, of which 0.19 s is start-up and imports
[checked]. On mains it was 0.25-0.31 s. The totals below are calculated from the battery samples, so
on mains they are an upper limit:

| Part | Calculation | Minutes |
|---|---|---|
| pilot | 12 x 3 x 2 x 0.5 s | 0.6 |
| main | (104 x 0.45 + 14 x 0.7 + 6 x 1.5 s) x 3 x 8 | 26 |
| sensitivity | 24 x 2 x 8 x 0.55 s | 3.5 |
| malloc | 3 x 3 x 8 x 0.65 s | 0.8 |
| expansion | 17 x 3 x 5 x 0.5 s | 2.1 |
| repeated blocks, assumed 12% | | 4 |
| **Total** | | **37** |

The pilot must recompute this from its own wall times. If the total exceeds 45 minutes, first drop
the expansion, then go to 7 rounds. Do not drop cells after seeing results.

## 6. Timing protocol
**One process measures one cell for one backend**, so malloc history and caches do not leak between
cells. The driver replaces pyperf's manager, which would run all processes of one backend in a row.
Each worker uses pyperf's worker mode:

    taskset -c 2 <env>/bin/python -I <script> --cell <id> ...
    # in the worker, for pyperf.Runner:
    --worker --worker-task=0 --loops L -w 1 -n V --affinity=2 -q

`-I` drops the script's folder from `sys.path`; add it back explicitly. The driver and everything
else run under `taskset -c 4-11` (E-cores). Workers never run in parallel.

Steps in the worker:

1. Import everything, build the input, `gc.disable()`.
2. Spin for 100 ms, so the frequency governor ramps up. Run the calibration loop (30,000 iterations
   of `x += i & 3`, minimum of 5). If it is over 1.25 x the reference, spin on for up to 1 s.
3. Choose L: double it from 1 until one value takes 5 ms (first passes only, for `pool`). Clear all
   side data.
4. `Runner.bench_time_func` with 1 warm-up and V values. V is 10 up to 100 KB, 5 at 1 MB, and at 10
   MB 5 for `warm` and 3 for `pool`.
5. `warm` in `latency.py` only: time `callable(s)` in the same loop, as `noop`.
6. Calibration loop again. If it is over 1.25 x the reference, repeat it for up to 100 ms and keep
   the lowest: a short spike is handled by the median, a lasting slowdown is not. Then check the
   result against `expected()` on a new object up to 10 KB, above that only its length (step 0 of
   the driver did the rest).

```python
def warm(loops, f, s):
    it = repeat(None, loops)
    t0 = perf_counter()
    for _ in it:
        f(s)                    # the result is freed here, inside the timing
    return perf_counter() - t0

def pool(loops, f, s):          # returns cold; repass and free go to a side list
    for _ in range(loops):
        p = fresh_copies(s, N); touch(p)
        cold += one_pass(f, p); repass += one_pass(f, p); free += timed(p.clear)
    return cold / N             # pyperf divides by loops
```

- **Freeing the result is included**, for all backends. It is a real cost and cannot be separated in
  a loop that must not run out of memory.
- **Loop and call overhead is included** and never subtracted. `noop` was about 23 ns [checked],
  against 34 ns for the fastest real call, so ratios for 10 B understate the difference between the
  implementations. Show `noop` beside every result up to 100 B.
- **Step 0 of the driver**, untimed: for every backend and dataset, compare the output's hash with
  `expected()`. Any mismatch stops the campaign.

**Memory allocator.** glibc raises its mmap threshold after the first large `free`, so later calls
may reuse memory or fault in new pages. At 1 MB, 10%, C had 0 page faults per call, Rust 632 and
Python 803 [checked]. This is real behaviour, so the default policy is the main result. Record
`minflt` per call. The `malloc` matrix repeats three cells with

    GLIBC_TUNABLES=glibc.malloc.mmap_threshold=33554432:glibc.malloc.trim_threshold=1073741824

which gave 0 faults for all three, and made Rust about 10-15% and Python about 20% faster while C
stayed the same [checked]. Set it only in the worker's environment.

**Order.** One round contains every cell once. Shuffle the cells per round. The backends of a cell
form one block and run directly after each other, in shuffled order. Shuffle with
`random.Random(round)` and store the position. Drift then affects all backends alike, and ratios are
paired within a block.

## 7. Validity rules
Fixed in advance, and independent of backend and measured time.

**Run on mains power.** The charger was connected while this was being designed, and the calibration
loop went from 0.98 ms to 0.49 ms: everything ran twice as fast [checked]. The energy preference
changed by itself from `balance_power` to `balance_performance`. Mixing the two states would ruin the
campaign. If only battery is available, use it for the whole campaign and say so.

The **reference** is the median of 20 calibration runs at the start of the campaign. On mains the loop
moved between about 0.49, 0.54 and 0.58 ms as turbo changed [checked]. The limit below tolerates the
normal steps, because shuffled blocks spread them over all backends.

| Condition | Action |
|---|---|
| Calibration before or after stays above 1.25 x reference (steps 2 and 6) | repeat the **whole block** at the end of the round, at most twice |
| Worker failed, or output wrong | stop the campaign and investigate |
| Calibration below 0.85 x reference in 3 processes in a row | stop: the reference is wrong or the power state changed |
| Mains power changed, or governor or energy preference changed | stop; all rounds must have the same power state |
| Battery below 30% | stop |
| Fewer than 6 valid rounds for a cell | report the cell as invalid, without a number |
| More than 25% of the blocks rejected | the campaign is invalid |

Rejected blocks stay in the results with `valid: false` and the reason. Report the number of
rejections per backend; if they differ clearly, the rule is biased.

**Outliers are never removed.** Medians within a process limit their effect. As cross-checks, repeat
the analysis with all records, with only those within 1.05 x the reference, and with only those
during which `core_throttle_count` did not rise. Mention every
conclusion that changes.

Recorded but not a reason for rejection: `core_throttle_count`, `package_throttle_count`, load of CPU 3 (the SMT sibling)
from `/proc/stat`, involuntary context switches, temperature, frequency, swap.

## 8. Timing results: format
`results/latency.json` and `results/throughput.json`:

```json
{
  "schema": 1,
  "campaign": {
    "started": "ISO 8601", "finished": "ISO 8601", "git_head": "...", "provenance_sha256": "...",
    "datasets_sha256": "49d08912...", "pyperf": "2.11.0", "python": "...", "kernel": "...",
    "cpu_model": "...", "reference_calibration_s": 0.00098, "rounds": 8, "affinity": 2
  },
  "datasets": {"ascii-1000b-d10": {"the output of": "describe()"}},
  "records": [{
    "backend": "rust", "extension_sha256": "d1a85778...", "matrix": "main", "malloc": "default",
    "function": "inner", "scenario": "pool", "dataset": "cyrillic-100b-d10",
    "round": 3, "attempt": 0, "position": 57, "position_in_block": 1, "loops": 8, "pool_count": 1000,
    "warmup_s": [5.9e-7], "values_s": {"cold": [5.6e-7], "repass": [4.6e-7], "free": [3e-8]},
    "noop_s": null, "minflt_per_call": [0.0], "calibration_s": [0.00098, 0.00098],
    "valid": true, "reasons": [], "wall_s": 0.46,
    "env": {
      "ac_online": 0, "battery_status": "Discharging", "battery_percent": 69, "no_turbo": 0,
      "governor": "powersave", "energy_preference": "balance_power", "cur_freq_khz": 4300000,
      "temp_c": 52, "core_throttle_count": [442, 442], "package_throttle_count": [49103, 49103],
      "sibling_busy": 0.04, "nivcsw": 1, "loadavg": 1.4, "swap_used_kb": 0
    }
  }]
}
```

Values are seconds per call, unrounded, in measurement order. `warm` records have only the key
`warm`. **Every record contains the power state.** Write each record to a JSON Lines file at once,
so that an interrupted campaign can be examined, and convert at the end.

## 9. Statistics
**The sample is the process**, not the value: values within a process share memory layout and
frequency. With backend b, cell c and round r:

    m[b,c,r] = median of the values of that process

Report per backend and cell: n (valid rounds), mean, median and standard deviation of m, the 95%
interval of the mean, the total number of values, and separately the typical spread within a
process. No percentiles of latency: single calls were not timed.

**Speedups** are paired by round, on a log scale:

    d[r] = ln(m[c,cell,r] / m[rust,cell,r])
    speedup = exp(mean(d))
    95% interval = exp(mean(d) +- t(0.975, n-1) * stdev(d) / sqrt(n))

with t = 2.365 for n = 8. Above 1, Rust is faster. The same with `python` as numerator. As a
cross-check, compute a percentile bootstrap over rounds (10,000 resamples, fixed seed). If the two
disagree about a conclusion, call it inconclusive.

**Encoding cost** (section 4): one difference per round in ns, mean and t interval.

**Noise floor.** For each of the 24 sensitivity cells compute the speedup of `c` over `c_aa`; the
truth is 1. Per script,

    floor = max(2%, largest |speedup - 1| over the A/A cells)

**A difference is conclusive** only if the 95% interval excludes 1 **and** the speedup differs from
1 by more than the floor. Everything else is **inconclusive**, not "equal". Give speedups with at
most two decimals.

**Many comparisons.** With 124 cells, about 6 intervals per comparison would exclude 1 by chance.
The floor removes most of these. Base statements on patterns over neighbouring cells, not on one
cell.

**Compiler flags.** If `c_o3` differs conclusively from `c`, give the Rust result against both, for
the sensitivity cells.

**Averages.** Do not combine all cells into one number. The matrix is not a model of real use.
Within a group, use the geometric mean and name the group.

## 10. Memory protocol (`memory.py`)
One subprocess per measurement, on any core, after the timing campaign. Not timed.

| Step | Record |
|---|---|
| Build the input and `fresh_copy` it, delete the first, call the function once on a short non-ASCII string, `gc.collect()`, `gc.disable()` | |
| Write `5` to `/proc/self/clear_refs`, which resets VmHWM and `ru_maxrss` [checked] | **A**: baseline |
| `result = f(s)` | **B**: with input and result |
| `del result` | **C**: with input only |
| `malloc_trim(0)` | **D** |
| `del s` | **E** |

At each point: VmRSS and VmHWM (`/proc/self/status`), Anonymous and Pss (`/proc/self/smaps_rollup`),
and `uordblks + hblkhd` from `mallinfo2()` through `ctypes`, which is the memory malloc has handed
out.

    peak     = VmHWM(B) - VmRSS(A)
    held     = value(B) - value(A)
    retained = value(C) - value(A)
    overhead = (Rust - C) / C * 100      only if C is at least 1 MB

If C needs nothing, as for unchanged input, the percentage is undefined. Give MB. Report the
increments and, separately, the peak of the whole process.

**RSS is not live memory.** After Cyrillic, 10 MB, 10%, Rust's RSS stayed 36 MB higher, but only 9.8
MB were live: the UTF-8 copy. The rest was free memory that glibc kept below it, and `malloc_trim`
returned it [checked]. So use two modes:

| Mode | Setting | Answers |
|---|---|---|
| `mmap` (main) | `GLIBC_TUNABLES=glibc.malloc.mmap_threshold=131072` | what the implementation needs; RSS equals live memory |
| `default` | none | what the operating system sees with the default allocator |

The `retained` headline is live memory; show the RSS of `default` beside it.

**Matrix:** `ascii`, `latin1`, `cyrillic`, `emoji`, `surrogate` at 1 MB and 10 MB, 0% and 10%, plus
ASCII 1 MB 100%: 21 datasets x 3 backends x 2 modes x 3 repetitions = 378 processes, about 3
minutes. The values are almost deterministic: give median and range, no intervals. If the range
exceeds 5% or 256 KB, repeat five times and report it.

**Small strings.** Pages are 4 KB, so one call below about 100 KB cannot be resolved: 10 KB gave 0
everywhere [checked]. Do not report it as 0; report it as below resolution. Instead, keep many
inputs alive (`ascii`, `cyrillic`, `emoji`; 100 B and 1 KB; 0%; 10 MB in total), call the function
on each, drop the results, and divide the growth of Anonymous by their number. Compare with the
change in `sys.getsizeof`.

**tracemalloc** is a cross-check in a separate process, never combined with the measurements above,
since it needs memory itself. It sees everything allocated through Python, including the cached
UTF-8 copy, but **not** Rust's own buffer: after ASCII, 1 MB, 10% it shows Rust's peak as one
output, not two [checked]. It must not be used to compare Rust's peak with C's.

`results/memory.json` has the same `campaign` and `datasets` keys, and records of

```json
{"backend": "rust", "extension_sha256": "...", "function": "inner", "method": "os",
 "dataset": "cyrillic-10000000b-d10", "mode": "mmap", "repetition": 0,
 "points": {"A": {"rss_kb": 0, "hwm_kb": 0, "anon_kb": 0, "pss_kb": 0, "live_bytes": 0}},
 "getsizeof": [0, 0], "strings": 1, "env": {}}
```

with `method` one of `os`, `many` or `tracemalloc`, `getsizeof` of the input before and after, and
`env` as in section 8.

## 11. CPU profile (`profiling/`)
`perf_event_paranoid` is 4 and must not be changed, and valgrind is missing. **Cycles, instructions,
cache misses and branch misses are unavailable.** Say so in the report and do not estimate them. The
profiling agent chooses from:

| Method | Gives | Limits |
|---|---|---|
| Steps in a scratch Rust crate outside the repository, using the unchanged `escape.rs` | time of `to_str` (cold, cached), scan, write, creating the `str` | sums need not match the whole; compare them with `inner` |
| `objdump -d` of the installed `.so` files | whether the scan is vectorised, jumps in the loop | explains, measures nothing |
| Library in `LD_PRELOAD` that samples the instruction pointer with `setitimer(ITIMER_PROF)` | share of time per function | about 1-4 ms per sample; needs thousands of samples; inlined functions merge |
| Same content statistics, other order (periodic, shuffled) | the effect of branch prediction, indirectly | time only |
| `getrusage`, malloc policy | page faults and their cost | |

Same machine rules as section 6. Profiles explain results; the headline numbers come only from
sections 6 to 9. Profile the installed binary, and verify its hash.

## 12. Biases and limits
| Bias | Countermeasure |
|---|---|
| Drift from turbo, heat, battery | shuffled blocks, paired ratios, calibration loop |
| Hybrid CPU | pinned to P-core CPU 2; results do not hold for E-cores |
| Frequency ramp | 100 ms spin, governor untouched |
| Other processes, SMT sibling, swap | driver on E-cores, sibling load recorded, 8 rounds. Not eliminated: the desktop is in use |
| Cache state of fresh objects | `touch`, `repass`, control groups |
| Call and loop overhead | `noop` shown for small inputs |
| Malloc history | one cell per process, faults recorded, `malloc` matrix |
| Memory layout | new process per round, address randomisation on |
| Branch predictor learns small inputs | equal for all; `variant` 1-3 in the expansion shows the effect of content. Small-input times are optimistic |
| `-O2` against `-O3` | `c_o3` |
| Size in bytes favours C for wide text | code points reported as well |
| Synthetic text | none. Real HTML has clustered specials |
| Selective reporting | matrix and rules fixed here, all records kept |

**The design cannot support claims about**

- other machines, CPUs, compilers, Python versions, free-threaded Python or musl;
- absolute speed in another power state than the recorded one. Ratios may shift too;
- tail latency, or several threads;
- whole applications, templates or web requests;
- causes in terms of cache or branch misses, beyond indirect evidence;
- differences below the noise floor, or memory of one small call;
- memory of long-running processes, where fragmentation matters.

## 13. Changes to the original design
**2026-12-24, before the pilot.** No pilot or campaign data existed, only the quick design runs marked
[checked]. The reasons are properties of the machine and an arithmetic error.

- `core_throttle_count` no longer rejects a block. On the idle laptop, 15 s of calibration loops
  raised it by 1270, while the median loop stayed at 0.490 ms (reference 0.485-0.490). It rises in
  nearly every process, so the rule would have rejected almost everything without detecting slowness.
  The measured speed decides instead. The counter stays in the records for a cross-check (section 7).
- Calibration limit 1.25 instead of 1.15. The text promised to tolerate the normal turbo step of 0.58
  ms, but 0.58 / 0.49 = 1.18.
- Before each worker the driver waits until core 2 is below 80 C, at most 1 s. Stored as `cooling_s`.
- Expansion: 7 rounds instead of 5, since a cell needs 6 valid ones.
- `c` and `c_o3` turned out to have identical machine code (`.text`, `.rodata`, `.plt`). `c_o3` is
  therefore a second A/A test, and `-O2` against `-O3` is not a source of unfairness.
- `memory.py` pins each worker to one CPU, because VmHWM is up to 0.6 MB too low otherwise.

**2026-12-24, after the independent review.** All results of the main campaign were known.

- **Effect of the 1.25 limit.** It was decisive: 309 of the 1149 blocks (26.9%) contain a process above
  1.15 x the reference, so under the original limit the campaign would have been invalid by its own
  25% rule. The reviewer found no bias: such records are spread evenly (C 105, Rust 97, Python 92),
  scaling every time by its own calibration moves no ratio by more than 4.8%, and no verdict reverses.
- **New matrix `content`**, 24 cells, 8 rounds, a campaign of its own: ASCII, Latin-1 and Cyrillic at
  100 KB and 1 MB, 0% and 10%, `warm`, with and without spaces (`*_letters`). In the main datasets,
  "category" is mixed up with "has characters below `<`" (15-20% in ASCII, Latin-1, Cyrillic and
  surrogates, none in CJK, emoji and mixed), and C's scan branches on exactly these characters.
- The 14 new datasets change the combined hash from `49d0891236db2ebf` to `146783b1e3c7cb2e`. The
  original 80 are unchanged, each compared with its hash in the results.
- `run_all.sh` contains the complete run order.
