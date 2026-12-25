# Phase 6: performance of the Rust backend

Project Lina I. Measured on 24 and 25 December 2026. No production code was changed.

## 1. Executive summary

**The Rust backend is not a general speed-up over C. It is faster on clean ASCII text and slower on
most other text, and it needs more memory whenever text changes or is not ASCII.**

| Question | Answer |
|---|---|
| Is Rust faster than C? | On ASCII with little or nothing to escape, from 100 B: yes, 1.5 to 2.6 times. |
| Where is C faster? | At 10 B. On non-ASCII text with characters to escape, in every case but one. On every non-ASCII string that is escaped for the first time. |
| Worst case for Rust | Text with lone surrogates: up to 15 times slower than C, and slower than pure Python. |
| Memory | Rust's peak is 2 to 3 times C's for changed text. It leaves a UTF-8 copy in each non-ASCII string. |
| Main cause | Converting to UTF-8 and back: 38 to 82% of Rust's time on changed non-ASCII text of 100 KB. |
| Does the content matter? | Yes, a lot. Part of Rust's lead over C exists only because spaces slow C down. |

Recommendation: do not replace C with Rust on performance grounds now. The first thing to change
would be the conversion to UTF-8 (section 14).

"Rust is 2.0" below always means *C time / Rust time*: Rust is twice as fast. Below 1, C is faster.

## 2. Environment

| | |
|---|---|
| Machine | Laptop, Intel Core i5-1235U, 15 GB RAM. Workers on CPU 2, a P-core. |
| Power | Mains, governor `powersave`, preference `balance_performance`, turbo on. Constant throughout. |
| System | Ubuntu, kernel 7.0.0-56-generic, CPython 3.14.4 |
| Compilers | gcc 15.2.0, rustc 1.100.1, maturin 1.17.0, PyO3 0.30.1 |
| Harness | pyperf 2.11.0 in worker mode |

The desktop was in use, and there is no isolated CPU. No system setting was changed.

## 3. Sources and binaries

| Backend | Source | Build | SHA-256 of the extension |
|---|---|---|---|
| Python | upstream `4e11127` | extension disabled, `py3-none-any` wheel | none |
| C | upstream `4e11127` | flags of the system Python, `-O2` | `c3e1c3f941847169...` |
| C, `-O3` | the same | only `-O2` replaced by `-O3` | `92a7b38c50d6bd9a...` |
| Rust | this repository, `cc2a044` | `maturin build --release --locked`, `opt-level=3` | `d1a85778bb6e3d33...` |

- Each backend was installed from its own wheel in its own environment. The installed file equals the
  one in the wheel, and every record stores its hash. The Python files are the same in all four.
- The Rust hash is the one approved in Phase 5. The C hash differs from Phase 5 (`b3f0d5f0...`), where
  the build path and flags were different.
- **`-O2` against `-O3` is not a source of unfairness.** Both C builds have identical machine code
  (`.text`, `.rodata`, `.plt`). Only their debug information differs.

## 4. Method

[`METHODOLOGY.md`](benchmarks/METHODOLOGY.md) has the details. In short:

- Sizes are UTF-8 bytes, 10 B to 10 MB. Density is the share of characters that need escaping.
  Seven kinds of text, generated from fixed seeds.
- One process measures one case for one backend. The backends of a case run directly after each other
  in random order, in 8 rounds. Ratios are formed within a round, so drift affects all alike.
- **Repeated** means the same string again and again. **First call** means a new string object
  without cached UTF-8. The data is in the CPU cache where it fits, so "first call" shows the cost of
  conversion, not of a cold CPU.
- C was also measured against itself. The largest difference is the noise floor: **5.3%** up to 10 KB
  and **3.7%** above.
- A difference counts only if its 95% interval excludes 1 **and** it exceeds the floor. Otherwise it
  is inconclusive, which does not mean equal.
- Every output was compared with an independent model before timing.

**The rules were changed twice**, both documented in section 13 of the methodology:

1. *Before the pilot:* the limit for rejecting slow runs went from 15% to 25%, and the throttle counter
   no longer rejects runs. This mattered: with the old limit 26.9% of the blocks would have been
   rejected, more than the 25% at which a campaign counts as invalid. The reviewer found no bias:
   the slower runs are spread evenly over the backends, and no verdict reverses.
2. *After the review:* one extra campaign with and without spaces (section 5.3).

## 5. Speed

### 5.1 By kind of text

Rust relative to C, 1 MB (chart 03):

| Text | Unchanged, repeated | Unchanged, first call | 10% special, repeated | 10% special, first call |
|---|---|---|---|---|
| ASCII | **2.59** | **2.43** | **1.11** | **1.16** |
| Latin-1 | **5.07** | 0.56 | 0.82 | 0.56 |
| Cyrillic | **3.55** | 0.62 | 0.64 | 0.47 |
| Mixed | 0.80 | 0.07 | 0.33 | 0.22 |
| CJK | 0.65 | 0.19 | 0.52 | 0.40 |
| Emoji | 0.50 | 0.16 | 0.46 | 0.37 |
| Lone surrogates | 1.00 (inconclusive) | 0.90 | 0.27 | 0.28 |

A program that escapes each string once gets the "first call" columns.

![Rust against C by workload](benchmarks/charts/03_rust_to_c_speedup.png)

### 5.2 By size

ASCII, repeated call, time per call:

| Size | 0%: Python | C | Rust | Rust/C | 10%: Rust/C |
|---|---|---|---|---|---|
| 10 B | 88 ns | 17 ns | 26 ns | 0.66 | 0.61 |
| 100 B | 156 ns | 79 ns | 50 ns | 1.54 | inconclusive |
| 1 KB | 0.97 µs | 0.64 µs | 0.30 µs | 2.23 | 1.16 |
| 10 KB | 9.1 µs | 6.5 µs | 4.0 µs | 1.57 | 1.35 |
| 100 KB | 91 µs | 180 µs | 73 µs | 2.47 | 1.28 |
| 1 MB | 0.92 ms | 1.88 ms | 0.74 ms | 2.59 | 1.11 |
| 10 MB | 9.3 ms | 19.1 ms | 8.0 ms | 2.45 | 1.07 |

About 8 ns of each call are overhead of the loop and the call. Changes of the winner lie between:

| | Nothing to escape | 10% special |
|---|---|---|
| C to Rust, ASCII | 10 B and 100 B | 10 B and 1 KB |
| C to Rust, Cyrillic, repeated | 100 B and 10 KB | never |
| C to Rust, Cyrillic, first call | never | never |

![Time by size](benchmarks/charts/01_time_vs_size.png)
![Throughput by size](benchmarks/charts/02_throughput_vs_size.png)

### 5.3 The effect of spaces

C's search takes an extra branch for every character below `<`, which includes spaces and digits. Rust's
does not. ASCII, Latin-1 and Cyrillic text contains such characters, the CJK, emoji and mixed texts do
not. A separate campaign measured the same text with letters in their place, 1 MB, repeated call. For ASCII
this also removes digits and punctuation, which cost Rust time too, so only the Latin-1 and Cyrillic rows
isolate the spaces:

| Rust relative to C | With spaces | Without |
|---|---|---|
| Cyrillic, unchanged | 3.39 | 1.05 |
| Latin-1, unchanged | 5.45 | 1.57 |
| ASCII, unchanged | 2.59 | 1.97 |
| ASCII, 10% special | 1.16 | **0.89** |

Real text has spaces, so these leads are real, but their size depends on the content. **On ASCII with
many special characters there is no general winner.**

![With and without spaces](benchmarks/charts/10_spaces.png)

### 5.4 By density

Rust relative to C, repeated call:

| | 0% | 1% | 10% | 50% | 100% |
|---|---|---|---|---|---|
| ASCII 1 KB | 2.23 | 1.58 | 1.16 | inconclusive | 1.45 |
| ASCII 1 MB | 2.59 | 1.25 | 1.11 | 1.32 | 2.13 |
| Cyrillic 1 KB | inconclusive | 0.42 | 0.43 | 0.62 | |
| Cyrillic 1 MB | 3.55 | 0.59 | 0.64 | 0.85 | |

On Cyrillic, 1% of special characters is enough to turn Rust's lead or tie into a loss: the result must
then be converted back.

![Density](benchmarks/charts/04_density.png)

### 5.5 Cost of the first call

Rust creates a UTF-8 copy the first time it sees a non-ASCII string. C and Python do not. Up to 10 KB
this costs 0.5 to 1.6 ns per character of unchanged text, at 1 MB 1.8 to 6.3 ns, which then includes
allocating memory. The most expensive case is mixed text: 2.84 ms on the first call of 1 MB, 0.24 ms
on the second.

![First and repeated call](benchmarks/charts/06_cold_vs_repass.png)

### 5.6 The public function

`markupsafe.escape()` adds about 155 to 200 ns to short ASCII strings for every backend. That hides much
of the difference: at 10 B Rust is 0.93 instead of 0.66, at 1 KB 1.73 instead of 2.23.

### 5.7 Pure Python

Python is slowest on short strings, but it beats C on large unchanged text with spaces (1 MB ASCII:
0.92 ms against 1.88 ms). Without spaces C is about twice as fast as Python there. Python also beats Rust on
ASCII with 10% special characters from 10 KB, on lone surrogates, and on most first calls with large
non-ASCII text.

## 6. Memory

Extra peak for one call, 10 MB input, 10% special characters. Malloc set so that process memory equals
live memory (`mmap` mode):

| Text | Python | C | Rust | Rust against C |
|---|---|---|---|---|
| ASCII | 26.2 MB | 13.6 MB | 27.1 MB | +99% |
| Latin-1 | 21.4 MB | 11.1 MB | 33.9 MB | +206% |
| Cyrillic | 29.8 MB | 15.4 MB | 37.3 MB | +142% |
| Emoji | 28.5 MB | 14.7 MB | 35.5 MB | +141% |
| Lone surrogates | 44.6 MB | 23.0 MB | 49.1 MB | +113% |

- **With the default malloc settings** some peaks are higher: emoji 45.4 MB (+209%), surrogates 71.6 MB
  (+211%).
- **Unchanged text:** C and Python need nothing, and neither does Rust for ASCII. For Latin-1, Cyrillic
  and emoji Rust peaks at 19.9 MB, for surrogates at 10 MB.
- **Retained:** Rust keeps 1 byte per input byte for non-ASCII text without surrogates, as long as the
  input string lives. That is 113 bytes for a string of 100 B and 1024 for 1 KB. C and Python keep
  nothing.
- **Process memory** can stay higher than that, up to 48.6 MB after surrogates, though nothing is in
  use. It is free memory that glibc has not returned; `malloc_trim` releases it. It is not a leak.

![Peak memory](benchmarks/charts/07_peak_memory.png)
![Retained memory](benchmarks/charts/08_retained_memory.png)

## 7. CPU profile

Hardware counters are blocked for normal users (`perf_event_paranoid` is 4), and this was not changed.
**Cycles, instructions, cache misses and branch misses are therefore unknown.**

Measured, 100 KB, repeated call:

| Rust, 10% special | Conversion | Counting | Writing |
|---|---|---|---|
| ASCII, 413 µs | 1.5% | 44% | 55% |
| Cyrillic, 410 µs | 54% | 17% | 26% |
| Mixed, 460 µs | 65% | 13% | 19% |
| Surrogates, 1398 µs | 82% | 7% | 10% |

The steps were timed one by one and add up to 0.85 to 1.04 of the whole call, so the shares are
approximate.

- **Rust's scan is quick:** 100 KB of unchanged Cyrillic take 23 µs, against 72 µs in C. The
  conversion costs more than this saves.
- **Surrogates:** most of the time goes into decoding the result with `surrogatepass` (1055 of 1398 µs).
  The failed first attempt at UTF-8 costs only 0.2 µs.
- **No search loop uses vector instructions**, in C or Rust. C's loop has 7 conditional jumps, Rust's 3.
  CPython's own `str.replace` counts with a vectorised loop.
- **Order matters.** The same characters shuffled instead of periodic take 3.8 times as long in C and
  3.6 times in Rust (ASCII, 10%). On unchanged Cyrillic it is 3.4 times in C and 1.0 in Rust.
- **Page faults:** with malloc settings that avoid them, Rust becomes about 1.2 times faster on changed
  ASCII of 1 and 10 MB. C has none in either case.

![Time per step](benchmarks/charts/09_profile_steps.png)

## 8. Statistical analysis

- **Data:** 1149 blocks in the main and expansion campaigns, 14 rejected and repeated. 199 blocks in the
  spaces campaign, 7 rejected. Every case has at least 6 valid rounds. No outlier was removed.
- **Sample:** the median of one process. Ratios are geometric means over rounds, with 95% t intervals on
  the logarithm. A bootstrap served as a cross-check.
- **All records, including rejected ones:** no verdict changes.
- **Only records without throttling:** no verdict changes.
- **Only records within 5% of the reference speed:** 591 of 644 rows keep fewer than 6 rounds, so this
  check says little. No verdict reverses.
- **Many comparisons:** the intervals are not corrected for this. With a strict correction (Bonferroni), 57
  of 568 conclusive verdicts would become inconclusive. Of Rust's leads on ASCII with 10% special
  characters (repeated call), only the one at 100 KB would hold. Treat them as small and dependent on
  content.
- **No overall score.** The cases are chosen for coverage, many are unusual, and some share an input.
  Counting wins or averaging everything would say nothing about real use.

## 9. Independent review

A separate reviewer recomputed all 591 ratios from the raw records with their own code, and timed nine
central cases with their own loop. All nine agree, for example 2.53 against 2.59 and 3.48 against 3.55.
The reviewer's timings ran on battery, so only ratios were compared.

| Severity | Finding | Done |
|---|---|---|
| Critical | none | |
| Major | Rust's and Python's leads over C depend on spaces in the text | new campaign, section 5.3 |
| Major | wrong explanation for slow surrogates | corrected, section 7 |
| Major | wrong explanation for Python's speed (`memchr`) | corrected, section 7 |
| Major | effect of the changed 15% limit not disclosed | disclosed, section 4 |
| Minor | win counts look like a score; memory percentages without malloc mode; meaning of "cold"; chart captions; run order not stored | corrected |
| Minor | noise floor comes only from C against C; no correction for many comparisons | stated as limits |

## 10. Where Rust wins

- **Clean ASCII from 100 B:** 1.5 to 2.6 times as fast as C, on the first call too.
- **ASCII consisting only of special characters:** 1.45 (1 KB) and 2.13 (1 MB).
- **ASCII with 1% special characters:** 1.58 (1 KB) and 1.25 (1 MB).
- **Repeated escaping of the same large, unchanged Latin-1 or Cyrillic string:** up to 5 times with
  spaces, 1.0 to 1.6 times without.
- **Against pure Python:** 2.4 to 4.4 times as fast on unchanged text up to 1 KB without surrogates, on
  repeated calls.

## 11. Where C wins

- **Very short strings:** 17 ns against 26 ns at 10 B.
- **Non-ASCII text with characters to escape:** 1.2 to 15 times as fast as Rust. The one exception is ASCII
  text with a single surrogate, 10 KB, 10% special characters, repeated call: there Rust is 1.18.
- **All first calls on non-ASCII text:** 1.1 to 15 times.
- **CJK, emoji and mixed text in every measured case.**
- **Peak memory in every case that needs any**, and no memory is left behind.

## 12. Bottlenecks

1. Decoding the result from UTF-8 into a Python string (all changed non-ASCII text).
2. Encoding the input to UTF-8 (first call on non-ASCII text).
3. The `surrogatepass` codec.
4. A search that looks at one byte at a time.
5. Two copy calls and several checks for each replaced character.
6. A second buffer of the size of the result, with its page faults (large changed text).

## 13. Limits

- **One laptop, one P-core, CPython 3.14.4.** Other CPUs, compilers, Python versions, musl and
  free-threaded Python can behave differently.
- **Generated text.** Special characters are spread at random, while HTML has them in clusters. Section
  5.3 shows how much content can matter. Results for short repeated strings are optimistic, because the
  CPU can learn them.
- **No whole applications**, no templates, no tail latency, no threads.
- **The noise floor** comes only from C against C.
- **Peak memory** is accurate to about 0.25 MB, and one call below about 100 KB cannot be resolved.
- **Causes are partly inferred.** Without hardware counters, wrong branch predictions are a plausible
  explanation for the effects of spaces and order, not a measured one.

## 14. Possible optimisations

None of these was tried. The benefit is an expectation.

| Rank | Idea | Evidence | Helps | Risk |
|---|---|---|---|---|
| 1 | Read Python's own storage and write the `str` directly, as C does | conversion takes 38 to 82% of the time on changed non-ASCII text | speed and memory of all non-ASCII text | high: `unsafe`, three storage widths |
| 2 | Write ASCII results directly into the Python string | peak memory twice C's, 1.2 times faster without page faults | large changed ASCII | medium: `unsafe`. Part of 1 |
| 3 | Vectorised search | the search is about 90% of the time on clean ASCII, and no loop is vectorised | text with few special characters | low to medium |
| 4 | Cheaper replacement | writing takes 55% of the time on ASCII with 10% special characters | many special characters | low |
| 5 | Less fixed cost per call | 26 ns against 17 ns at 10 B | very short strings | low, small gain |

Idea 1 would also remove the retained UTF-8 copy, and the open Phase 5 finding that replaced codec error
handlers change the output, because no codec would be involved. It needs its own design, and the
validation of Phase 5 again.

## 15. Reproduction

```bash
cd lina/benchmarks
./setup_envs.sh
./run_all.sh
```

About one hour on an idle machine on mains power. [`benchmarks/README.md`](benchmarks/README.md) covers
requirements, tables and charts. Raw data is in `benchmarks/results/`, every quoted ratio in
`benchmarks/analysis/speedups.csv`.
