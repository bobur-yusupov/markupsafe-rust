# Phase 6 analysis

Produced by `analyse.py` (tables) and `charts.py` (`../charts/`). Statistics and verdicts follow METHODOLOGY.md
section 9. "C/Rust 2.0" = C time / Rust time = Rust is 2.0 times as fast. "Python/C 2.0" = C is 2.0 times as fast as
Python. Verdicts: "inconclusive" does not mean equal. Times in this text are medians of per-process medians
(`timing.csv`; charts 01, 02, 04 and 05 plot means, 06 and 07 medians). Ratios are geometric means of per-round ratios
(`speedups.csv`, key: function, measure, dataset, malloc, comparison). Group means are geometric means over the named
cells of the main matrix (`groups.csv`); the matrix is not a model of real use, and a group mean mixes sizes whose
ratios differ widely. Datasets are written `category-size-density`, e.g. `cyrillic-1000b-d10`.

One machine (i5-1235U, one P core, CPython 3.14.4, mains power). Nothing here says anything about other machines,
whole applications or tail latency.

**Read first: "category" is confounded with "has spaces".** C's scan branches on characters below `<`. They are
13.5-20% of the ascii, latin1, cyrillic and surrogate datasets (mostly spaces) and absent from cjk, emoji and mixed
(only the specials themselves). A0 shows what changes without them.

# Part A: measured findings

## A0. With and without spaces (separate campaign, `content.csv`, chart 10)
24 cells, 8 rounds, repeated call, 100 KB and 1 MB only; never merged with main rounds. Floor: the main campaign's
throughput floor (3.7%), as this campaign has no A/A cells. `*_letters` = letters instead of spaces. `ascii_letters`
also drops digits and punctuation, on which Rust branches too. Values are 100 KB / 1 MB. "*" = inconclusive after
Bonferroni.

| Input | C/Rust, spaces | C/Rust, letters | Python/C, spaces | Python/C, letters |
|---|---|---|---|---|
| ascii 0% | 2.46 / 2.59 | 2.22 / 1.97 | 0.51 / 0.49 | 1.79 / 2.01 |
| latin1 0% | 4.95 / 5.45 | 1.57 / 1.57 | 0.63 / 0.60 | 2.01 / 1.98 |
| cyrillic 0% | 3.01 / 3.39 | 1.08 / 1.05* | 0.88* / 0.79 | 2.52 / 2.59 |
| ascii 10% | 1.32 / 1.16* | 1.09* / 0.89* | 0.58 / 0.65 | 0.94 (inc.) / 1.13* |
| latin1 10% | 0.76 / 0.79* | 0.57 / 0.61 | 0.75* / 0.85* | 0.98 (inc.) / 1.16* |
| cyrillic 10% | 0.59 / 0.62 | 0.45 / 0.46 | 1.33 / 1.64 | 1.76 / 2.14 |

- C is the backend that moves in latin1 and cyrillic: `cyrillic-100000b-d0` C 71.8 -> 24.9 µs, Rust 23.6 -> 23.0 µs;
  `latin1-100000b-d0` C 119.7 -> 37.1 µs, Rust 23.2 -> 23.2 µs (`timing.csv`, campaign content). Python is unaffected
  at 0% (ascii 92 -> 91 µs).
- On ASCII both move: `ascii-100000b-d0` C 180 -> 49 µs, Rust 73 -> 23 µs. The ASCII pair therefore does not isolate
  spaces.
- The same effect by order (`profiling.json`, `summary.order_ns`, `cyrillic-100000b-d0`, shuffled / periodic): C 3.44,
  Rust 1.00, Python 1.00.
- Cross-check "all records": the two `cyrillic_letters` 0% C/Rust rows become inconclusive.

## A1. Noise floor and validity
- Floor (`noise.csv`): **5.3%** for latency (up to 10 KB; largest A/A cell `ascii-100b-d0`, c/c_aa 1.05), **3.7%** for
  throughput (`ascii-1000000b-d10`, 0.96). One A/A interval excludes 1 (`ascii-10b-d10`, 1.05), below the floor.
- The floor is measured with C against C only. Nothing shows how much Rust or Python vary between two identical
  builds. This is a limitation.
- c_o3 has the same machine code as c. Including it would raise the throughput floor to 4.3%; no verdict in
  `speedups.csv` changes. No c/c_o3 interval excludes 1.
- Rejected blocks: 7/623, 6/406, 1/78, 0/42 (`summary.rejected_blocks` of latency, throughput and the two expansion
  files), 14 of 1149 in total. Slow backend named (`summary.rejections_by_backend`): c 7, rust 3, python 3, c_o3 3,
  c_aa 2. Counts this small show no clear bias; c is highest.
- **The 1.25 calibration limit was decisive** (`calibration.csv`): 309 of 1149 blocks (26.9%) hold a process above
  1.15 x the reference, so under the original limit the campaign would have failed its 25% rule. Valid records above
  1.15 x are spread evenly (C 105, Rust 97, Python 92). Dividing every time by its own mean calibration moves no ratio
  by more than 4.8%, and no verdict changes direction. In the content campaign it is 64 of 199 blocks, and ratios move
  by up to 6.1%.
- Cells with 8 rounds everywhere in main, sensitivity and malloc, 7 in expansion (`timing.csv`, n).
- Median spread: 1.5% within a process, 3.8% between processes (stdev / time, `timing.csv`).
- No outlier was removed. Example: one Rust round of `escape` repass `cyrillic-100b-d0` took 497 ns against about 218
  ns in the other seven (`latency.json`, round 4). It widens that interval.

## A2. Time and throughput, C against Rust (charts 01-03)
No count of verdicts over all rows is given: the same input appears several times (cold and repass, `escape` and
`inner`, both malloc policies, A/A cells), so a count would not be a score.

Main matrix, `_escape_inner`, repeated call (`groups.csv`, measure "inner warm"; sizes mixed):

| Group (cells) | C/Rust | Rust faster / C faster / inconclusive |
|---|---|---|
| ASCII, unchanged (7) | 1.78 | 6 / 1 / 0 |
| ASCII, changed (13) | 1.22 | 10 / 1 / 2 |
| non-ASCII, unchanged (22) | 0.88 | 6 / 13 / 3 |
| non-ASCII, changed (21) | 0.35 | 0 / 21 / 0 |

- `ascii` datasets from 1 KB: Rust is ahead at every measured size and density except `ascii-1000b-d50` (1.05,
  inconclusive). Largest: `ascii-1000000b-d0` 2.59 (737 µs against 1.88 ms), 1.97 without spaces.
- **The ASCII 10% wins are small and depend on content.** `inner` warm, 1 KB to 10 MB: 1.16, 1.35, 1.28, 1.11, 1.07;
  with default malloc only 100 KB survives Bonferroni. Without spaces, digits and punctuation: 1.09 (100 KB), 0.89 (1
  MB), and 0.92 at 10 KB (`ascii_letters-10000b-d10`, expansion).
- ASCII 10 B: C is faster (`d0` 0.66: C 17.1 ns, Rust 26.2 ns; `d10` 0.61). The no-op call (`noop_ns`) is about 8 ns
  of each, so the gap between the implementations is larger than the ratio.
- Non-ASCII with something to escape: C is faster in all 21 cells. By category (3 sizes, Cyrillic 6): latin1 0.60,
  cyrillic 0.47, cjk 0.37, emoji 0.31, mixed 0.30, surrogate 0.14.
- Largest gaps: surrogates (`surrogate-100b-d10` 0.07: 1976 ns against 131 ns).
- Unchanged text, ranking by category, is partly a ranking by spaces: latin1 2.17 and cyrillic 1.44 have them, mixed
  0.78, cjk 0.57, emoji 0.47 do not (surrogate 0.37 has them but takes another path).
- Rust's best cases are unchanged non-ASCII text **with spaces** and a cached UTF-8 copy: `latin1-1000000b-d0` 5.07,
  `cyrillic-1000000b-d0` 3.55. Without spaces (content campaign) 1.57 and 1.05. The same cells cold: 0.56 and 0.62.
- Throughput depends strongly on size (`timing.csv`, `mb_per_s`). C on `ascii-d0`: 1550 MB/s at 10 KB, 556 at 100 KB;
  on `cyrillic-d0` 3736 and 1395. Rust on `cyrillic-d0` stays near 4300 MB/s from 10 KB to 10 MB (repeated call).

## A3. Crossover points
Only measured sizes bracket a change. No-op is about 8 ns, which matters up to 100 B. **All rows are for the main
datasets.** Without spaces, only 100 KB and 1 MB were measured (A0), so no bracket is known.

| Case (repeated call) | Change of winner lies | Without spaces, at 100 KB and 1 MB |
|---|---|---|
| C -> Rust, ASCII 0% | between 10 B and 100 B | Rust (2.22, 1.97) |
| C -> Rust, ASCII 10% | between 10 B and 1 KB (100 B inconclusive) | 1.09, 0.89: neither holds after Bonferroni |
| Latin-1 0% | Rust ahead from 10 KB (100 B inconclusive) | Rust, but 1.57 |
| C -> Rust, Cyrillic 0% | between 100 B and 10 KB (1 KB inconclusive) | 1.08, 1.05: nearly even |
| C -> Rust, Cyrillic 10%; all cold Cyrillic | none: C faster at every size | C (warm) |
| C -> Python, ASCII 0% | between 10 KB and 100 KB | none: C faster |
| C -> Python, ASCII 10% | between 1 KB and 10 KB | none seen (0.94 inc., 1.13) |
| C -> Python, Cyrillic 0% | between 10 KB and 100 KB | none: C faster |
| C -> Python, Latin-1 0% | between 10 KB and 1 MB | none: C faster |
| C -> Python, Cyrillic 10% | none: C faster at every size | none |
| Rust -> Python, ASCII 10% | between 1 KB and 10 KB | 1.03, 1.01: inconclusive |
| Rust -> Python, ASCII and Cyrillic 0% | none: Rust faster at every size | Rust |
| Rust/Python, Cyrillic 10% | not monotonic: Rust 100 B-1 KB, Python 10-100 KB, inconc. 1 MB, Rust 10 MB (1.08) | 0.79, 0.98 |

Density (chart 04), C/Rust at 0, 1, 10, 50, 100% (Cyrillic 1% and 50% from the expansion campaign):

| Input | values |
|---|---|
| ASCII 1 KB | 2.23, 1.58, 1.16, 1.05 (inc.), 1.45 |
| ASCII 1 MB | 2.59, 1.25, 1.11, 1.32, 2.13 |
| Cyrillic 1 KB | 1.03 (inc.), 0.42, 0.43, 0.62, no case |
| Cyrillic 1 MB | 3.55, 0.59, 0.64, 0.85, no case |

- On the `ascii` datasets the winner does not change with density. **This does not carry over to text without
  spaces:** letters-only ASCII at 1 MB goes from 1.97 (0%) to 0.89 (10%).
- Cyrillic: the winner changes between 0% and 1% (with spaces).
- Python/Rust, ASCII 1 MB: 1.26, 0.87, 0.76, 0.97 (inc.), 2.88. Two changes of winner.

## A4. Changed against unchanged
- Unchanged input returns the same object; no backend allocates an output (`memory.csv`; Rust's memory on unchanged
  non-ASCII is the UTF-8 copy and its construction).
- C/Rust is higher for unchanged than for changed input, both for ASCII and for non-ASCII (A2, and in all six content
  pairs). Changed non-ASCII also pays for creating the output `str` from UTF-8 in Rust (A10).

## A5. Cold, repeated, and the cost of encoding (chart 06, `encoding_cost.csv`)
"Cold" means a string with no cached UTF-8, **not** a cold CPU cache: the harness reads every object first. From 1 MB
the pool does not fit L2, and the encoding cost includes allocating the copy and its page faults. Encoding cost =
(Rust cold - repass) - (C cold - repass), per round.
- Non-ASCII, non-surrogate: positive in every cell. About 15 ns at 10 B (`cyrillic-10b-d0`), 25-67 ns at 100 B. Per
  code point, unchanged, 100 B-10 KB: 0.5-1.6 ns. At 1 MB: 1.8-6.3 ns unchanged, 2.5-6.6 ns changed. Largest per code
  point: `mixed-1000000b-d10`; largest per call: `cyrillic-10000000b-d10`, 17 ms.
- Python's and C's own cold - repass is near zero for small inputs.
- Cold, C/Rust: non-ASCII unchanged 0.34 (22 cells), changed 0.27 (21). Rust faster in none. `mixed-1000000b-d0`: 0.07
  cold, 0.80 repeated.
- Controls (ASCII, surrogate): Rust cold/repass ratios match the repeated ones. The difference in differences is not
  exactly zero there: 0.2 ns for `ascii-100b-d0`, -0.11 µs per 1000 code points for `ascii-1000000b-d10`, +0.24 for
  `surrogate-1000000b-d10`. At 1 MB changed, C's and Rust's own cold - repass differ (0.15 and 0.04 ms on ASCII), so
  read those cells as accurate to about 0.25 ns per code point.
- Freeing the input with its UTF-8 copy (outside the timing): Rust - C is about 2-3 ns at 100 B non-ASCII;
  `cyrillic-10000000b-d10` +0.50 ms (`free_rust_minus_c_ns`).

## A6. The public `escape()` (`escape_overhead.csv`)
- It adds about 155-200 ns at 10 B and 100 B ASCII to each backend (Cyrillic 100 B: 165-230 ns).
- This compresses ratios. ASCII 0%, 10 B / 100 B / 1 KB / 1 MB: C/Rust `inner` 0.66, 1.54, 2.23, 2.59; `escape` 0.93,
  1.04 (inc.), 1.73, 2.50. Python/Rust at 10 B: `inner` 3.37, `escape` 1.35.
- At 1 MB changed ASCII, `escape` adds 0.88 ms to C and nothing resolvable to Rust (-0.09 ms, interval -0.36 to 0.19).
  C/Rust is 1.11 for `inner` and 1.31 for `escape`.

## A7. Python against both (charts 01, 02, 05)
- Against C: C is faster on small inputs and on wide text (non-ASCII groups: 2.2-2.4). Python is faster than C mostly
  on large ASCII, Latin-1 and unchanged Cyrillic **with spaces**: `ascii-1000000b-d0` Python 0.92 ms, C 1.88 ms;
  `ascii-100000b-d10` 0.30 ms against 0.53 ms. Without spaces C is 1.8-2.6 times as fast as Python on the same
  unchanged inputs (A0).
- Against Rust, repeated call: unchanged ASCII 2.03, changed ASCII 1.31, unchanged non-ASCII 2.13, changed non-ASCII
  0.77 (Rust slower than pure Python on average).
- Python is faster than Rust on surrogates (`surrogate-100b-d10` 0.21), on ASCII 10% from 10 KB, and in many cold
  non-ASCII cells from 10 KB.

## A8. Malloc policy (`malloc.csv`; changed ASCII, default / fixed time)
| Size | Python | C | Rust | C/Rust default -> fixed |
|---|---|---|---|---|
| 100 KB | 0.98 | 0.98 | 1.00 | 1.28 -> 1.31 |
| 1 MB (n = 6) | 1.23 | 0.96 | 1.21 | 1.11 -> 1.35 |
| 10 MB | 1.26 | 1.01 | 1.20 | 1.07 -> 1.27 |

Default minor faults per call at 1 MB / 10 MB: Python 803 / 8318, C 0 / 0, Rust 632 / 6608; with the fixed policy all
are 0. Fault counts depend on the process's malloc history: Python on `ascii-100000b-d10` shows 0 per call in
`malloc.csv` and 52 in `profiling.json` (`summary.faults_ns`).

## A9. Memory (charts 07, 08; `memory.csv`; MB = 10^6 bytes)
3 repetitions; the largest min-max range of any value is 0.17 MB. Peaks are good to about 0.25 MB. `mmap` mode = mmap
threshold fixed at 128 KiB (RSS follows live memory); `default` = default allocator.

Peak of one call, 10 MB input. Percentages are Rust against C in the named mode.

| Input | C (both modes) | Python (mmap) | Rust, mmap | Rust, default |
|---|---|---|---|---|
| ascii 10% | 13.6 | 26.2 | 27.1 (+99%) | 27.1 (+99%) |
| latin1 10% | 11.1 | 21.4 | 33.9 (+206%) | 33.7 (+203%) |
| cyrillic 10% | 15.4 | 29.8 | 37.3 (+142%) | 36.9 (+139%) |
| emoji 10% | 14.7 | 28.5 | 35.5 (+141%) | 45.4 (+209%) |
| surrogate 10% | 23.0 | 44.6 | 49.1 (+113%) | 71.6 (+211%) |
| cyrillic, latin1, emoji 0% | 0 | 0 | 19.9 | 19.4-19.9 |
| surrogate 0% | 0 | 0 | 10.0 | 9.4 |

- Memory held with the result alive: equal for all three on ASCII and surrogates; on other non-ASCII text Rust holds 1
  byte per input byte more.
- Retained after the result is freed, live (mmap mode): Rust 1.00 MB per 1 MB of non-ASCII, non-surrogate input (the
  cached copy); everything else 0.
- RSS retained (default mode, 10 MB 10%): Rust cyrillic 36.9, latin1 33.7, emoji 19.9, surrogate 48.6; C 0. The part
  above live memory is free memory that glibc has not returned: after `malloc_trim` it is 9.4-9.9 MB (the cached copy)
  for the first three and about 0 for surrogates (`trimmed_rss_mb`).
- Small strings (bytes per string kept alive, `method=many`): Rust +113 per 100 B string and +1024 per 1 KB string
  (Cyrillic, emoji; `getsizeof` +101 and +1001). ASCII, and C and Python: 0.
- A single call below about 100 KB is below the resolution of RSS. tracemalloc rows do not see Rust's buffers and are
  not used for comparison.

## A10. Profile (`results/profiling.json`, 100 KB unless stated; chart 09)
No cycle, instruction, cache or branch counters were available.
- `summary.steps_ns`, ASCII 0%: count pass C 177 µs, Rust 64 µs.
- Rust, Cyrillic 10%, cached: share of conversion (get UTF-8 + create `str`) 0.54 of the call, 0.65 on the first call.
  Mixed 10%: 0.65 and 0.75. Latin-1 0% first call: encoding is 167 of 191 µs.
- Rust, surrogate 0%: the **successful** `surrogatepass` encode is 98 of 120 µs; the failed `to_str` before it is 0.24
  µs. Surrogate 10%: decoding the result with `surrogatepass` (`create_str`) is 1055 of 1398 µs. Surrogates at 100 B
  were not decomposed.
- For Rust the sum of the steps is 0.85-1.04 of the whole call, so shares are approximate.
- Order dependence (`summary.order_ns`, shuffled / periodic): C ASCII 3.17 (0%), 3.78 (10%); Rust 2.97, 3.57; Python
  1.00, 1.64. The `ascii_letters` control is 1.00.
- Page faults (`summary.faults_ns`, `extra_share_of_default`): Rust 0.14 at 1 MB, 0.16 at 10 MB ASCII; Python 0.20,
  0.23; C 0; Rust Cyrillic 1 MB -0.05.
- `summary.disassembly` / `profiling/disassembly.txt`: no hot loop is vectorised in any build.
- Sampling, Python unchanged (only `ascii-100000b-d0`): 99.8% in one unnamed CPython function (0x5e4ca0 in
  python3.14), which contains an SSE2 counting loop (`pcmpeqb`, `paddq`; `objdump`). `memchr` appears only in the
  samples of changed text.
- Sampling: 52% of Rust's samples for `cyrillic-100000b-d10` fall in an unnamed CPython function.

## A11. Robustness and multiple comparisons (`robustness.csv`, `speedups.csv`)
**Bonferroni** (`*_bonf` columns; m = 591 rows of the main campaign, also applied to content): 57 of 568 conclusive
main rows and 15 of 66 content rows become inconclusive. With 8 rounds this is strict.

| Check (main campaign) | Effect with the primary floor | With the floor recomputed in the check |
|---|---|---|
| all records | no verdict changes | `cjk-1000000b-d10` python/rust, warm: slower -> inconclusive (floor 5.7%) |
| within 1.05 x reference | **most rows have under 6 rounds**; 1 change: encoding cost `ascii-100b-d0` positive -> inconclusive | also `cyrillic-1000b-d0` repass and `latin1-100b-d0` warm, C/Rust: inconclusive -> Rust faster |
| no throttle count rise | no changes; 7 rows too few (10 B Cyrillic, `cyrillic-10000000b-d0` python/c) | same |

The second check is therefore weak. As information only (column `verdict_check_if_3_rounds_sufficed`): with 3 rounds
accepted, no speedup verdict flips between faster and slower.

# Part B: hypotheses (not established by these measurements)
- **Python beats C on large unchanged text with spaces** because CPython counts matches with SIMD and without
  data-dependent branches, while C's branches mispredict on spaces. Support: the SSE2 loop, the order and content
  results. Branch misses were not counted.
- **Small-input speed and the drop between 10 KB and 100 KB** come from the branch predictor learning short texts.
  Support: the order experiment.
- **Rust's sensitivity on ASCII** comes from its range check `"`..`>`, which digits and punctuation enter and spaces
  do not (`disassembly.txt`). No experiment varied only those.
- **Faults explain the malloc effect** on Rust and Python. The policy also changes `mmap`, `brk` and cache behaviour,
  so 0.14-0.23 is an upper limit for the faults.
- **The cost of `surrogatepass` decoding** lies inside CPython's decoder and error handling; the step times give the
  location, not the mechanism.
- **`escape()` closing the C/Rust gap at 1 MB** (A6) is probably allocator state: C's extra copy changes which
  allocations fault. Page faults of C differ between `inner` (0) and `escape` (633).

# Limits of this analysis
- Each dataset is one synthetic text per cell; real HTML has clustered specials. The three extra variants of
  `ascii-1000b-d10` give C/Rust 1.19, 1.14, 1.19 against 1.16.
- Verdicts use uncorrected intervals (the Bonferroni column is beside them); read patterns.
- The content matrix was added after the main results were known, and covers two sizes.
- Expansion (7 rounds) and content cells ran as separate campaigns after the main ones.
