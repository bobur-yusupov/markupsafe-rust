# Phase 7 report: working on Python's own text storage

Design: `PHASE7_DESIGN.md`. Baseline: `PHASE6_BENCHMARK_REPORT.md`. Raw data and scripts:
`benchmarks/phase7/`.

"C/new 2.0" means that the new Rust version is 2.0 times as fast as C. "Old" is the Rust version of Phase 6,
which converts text to UTF-8 and back. "First call" means that the string was never escaped before.

## 1. Result

- **The conversion is gone, and with it the main weakness.** On first calls with non-ASCII text, 1 to 10 KB, the
  old version ran at 0.39 (unchanged) and 0.20 (changed) of the speed of C. The new one reaches 1.59 and 1.00.
- **Memory is the same as in C.** Before, a changed 10 MB text needed up to 26 MB more, and each non-ASCII string
  kept a UTF-8 copy.
- **Behaviour is the same as in C** in every check.
- **One target is missed.** Clean ASCII text of up to 10 KB is slower than with the old version.
- **C is still faster** on strings of 10 bytes, on non-ASCII strings of 100 bytes, and on some changed text of
  1 to 10 KB.
- **The measurements from 100 KB are provisional.** The laptop was in use, and too many had to be rejected
  (section 4).

## 2. Targets

They were fixed before measuring.

| Target | Old | New | Wanted | |
|---|---|---|---|---|
| First call, non-ASCII from 1 KB, unchanged, C/Rust (15 cells) | 0.37 | 2.30 | 0.90 | met * |
| First call, non-ASCII from 1 KB, changed, C/Rust (15 cells) | 0.28 | 1.19 | 0.90 | met * |
| Worst of these cells | 0.07 | 0.79 (emoji, 10 KB, 10%) | 0.75 | met * |
| 10 and 100 B, unchanged / changed | 0.28 / 0.24 | 0.72 / 0.79 | better | met |
| Peak memory above C, changed text, largest case | 26 MB | 0 | 0.25 MB | met |
| Memory kept after the call, largest case | 10 MB | 0 | none | met |
| Clean ASCII not slower than before | | 6 of 13 rows slower | none | **missed** |
| Behaviour as in C | | no difference | none | met |

\* 8 of the 15 cells are provisional. The 7 valid ones alone also meet the targets: 1.59, 1.00 and 0.79.

## 3. Speed

### Up to 10 KB (valid)

Repeated call on ASCII text:

| Size | C/new, unchanged | C/old | old/new | C/new, 10% special | C/old | old/new |
|---|---|---|---|---|---|---|
| 10 B | 0.55 | 0.62 | 0.89 | 0.69 | 0.57 | 1.23 |
| 100 B | 1.37 | 1.52 | 0.90 | inconclusive | inconclusive | inconclusive |
| 1 KB | 1.40 | 2.12 | **0.66** | 1.31 | 1.14 | 1.16 |
| 10 KB | inconclusive | 1.61 | **0.66** | 2.17 | 1.30 | 1.66 |

Where C is faster than the new version, non-ASCII text:

- 10 B, unchanged Cyrillic: 0.40
- 100 B: 0.53 to 0.88
- 1 KB, 10% special characters: 0.88 to 0.91
- 10 KB: 0.78 to 0.90 for some emoji, Chinese, Cyrillic and mixed text

ASCII text of 1 KB with 50% and 100% special characters is slower than with the old version (0.93 and 0.74), but
not slower than C.

### 1 MB (provisional)

C/Rust:

| Text | unchanged, repeated: old → new | unchanged, first call | 10%, repeated | 10%, first call |
|---|---|---|---|---|
| ASCII | 2.57 → 2.71 | 2.53 → 2.72 | 1.17 → 1.41 | 1.16 → 1.37 |
| Latin-1 | 5.39 → 6.90 | 0.54 → 6.23 | 0.79 → 1.61 | 0.53 → 1.60 |
| Cyrillic | 3.54 → 6.53 | 0.60 → 5.95 | 0.64 → 1.71 | 0.45 → 1.58 |
| Mixed | 0.87 → 0.91 | 0.07 → 0.92 | 0.30 → 1.09 | 0.23 → 1.04 |
| Chinese | 0.69 → 2.01 | 0.19 → 2.00 | 0.53 → 1.24 | 0.37 → 1.19 |
| Emoji | 0.49 → 0.85 | 0.17 → 0.94 | 0.44 → 1.12 | 0.33 → 0.99 |
| Surrogates | 0.98 → 6.82 | 0.93 → 5.59 | 0.28 → 1.74 | 0.26 → 1.50 |

The design expected that the lead on repeated, unchanged Latin-1 and Cyrillic text might be lost. It is larger now.

The large leads over C depend on spaces, as in Phase 6. A valid separate campaign at 100 KB and 1 MB, repeated
call, with letters in place of the spaces:

| Text | unchanged, spaces | unchanged, letters | 10%, spaces | 10%, letters |
|---|---|---|---|---|
| ASCII | 2.74 / 2.82 | 1.97 / 2.08 | 1.44 / 1.35 | 1.31 / 1.24 |
| Latin-1 | 6.46 / 6.82 | 2.05 / 1.97 | 1.77 / 1.72 | 1.26 / 1.25 |
| Cyrillic | 5.70 / 6.52 | 2.05 / 1.95 | 1.82 / 1.73 | 1.33 / 1.25 |

### Why clean ASCII became slower

The counting loops of both versions consist of the same machine instructions. On text of only letters or only
spaces both take the same time. Only on mixed text do they differ: at 10 KB about 0.4 ns (old) and 0.6 to 0.7 ns
(new) per character. From 100 KB they are about equal.

So the new version does no extra work. The likely cause is how well the CPU predicts the branches of the loop, which
depends on where the compiler placed it. This was not proven with hardware counters. It also means that part of the
lead of the old version was luck, and that the next compiler version or code change can move these numbers
in either direction. A loop without such branches would remove the effect. That would be a separate step.

### Against pure Python

The new version is faster in all measured cells except `ascii-100000b-d10` (0.78, provisional) and a few that are
inconclusive or have too few rounds.

## 4. How far the numbers can be trusted

The harness, datasets and statistics are those of Phase 6. Old Rust, new Rust, C and Python ran in the same rounds. The
C, Python and old Rust builds are byte for byte those of Phase 6. The new version was also measured
against itself. The noise floor is 5.2% up to 10 KB and 5.9% above.

| Campaign | Rejected blocks | |
|---|---|---|
| up to 10 KB | 170 of 764 (22%) | valid |
| from 100 KB | 232 of 598 (39%) | **invalid**, the limit is 25% |
| unusual cases, small / large | 1 of 78 / 13 of 53 | valid |
| with and without spaces | 25 of 217 | valid |
| memory | 0 of 915 | valid, all controls passed |

The campaign from 100 KB was started three times:

1. It stopped itself in round 2, because its reference had been taken on a busy machine. Kept in `results/aborted/`.
   Since then the reference is only taken on a quiet machine.
2. Complete, 138 of 532 blocks rejected (25.9%), so invalid. **Its raw data is lost:** it was overwritten by mistake
   while moving files. Only the printed ratios remain.
3. Complete, 39% rejected, so invalid as well. All numbers from 100 KB above, except those of the campaign on spaces,
   come from this run. Three cells have fewer than the required 6 rounds.

The conclusions do not seem to depend on this, but it is no replacement for a valid run. For 56 ratios at 1 MB, runs 2 and
3 differ by 3.0% in the median and 14% at most. Using all records instead of only the valid ones changes the ratios
of run 3 by 1.2% in the median and 12.5% at most. Only `emoji-1000000b-d10`, first call, changes direction, and it is about 1.0.

One laptop, one CPU model, CPython 3.14.4.

## 5. What changed in the code

- `rust/src/escape.rs` works on `u8`, `u16` and `u32` characters and writes into a buffer of the caller. No `unsafe`
  outside its tests.
- `rust/src/lib.rs` borrows the characters of the input, creates the result with `PyUnicode_New` and fills it. All
  `unsafe` code is here, each with a reason. The separate path for surrogates is gone.
- Upstream code, upstream tests, `Cargo.toml` and dependencies are unchanged.

## 6. Validation

| Check | Result |
|---|---|
| Rust tests, Clippy, formatting | 19 passed, clean |
| Upstream tests | 79 passed, 1 skipped |
| `lina/tests` | 118 passed |
| All 1,114,112 code points, alone and with `<` | value, type, identity, size and ASCII flag as in C |
| 9.8 million random strings | the same |
| CPython's consistency check on each of these results | passed |
| Each Python allocation failing in turn | always `MemoryError` or the correct result |
| AddressSanitizer, 3,560 cases | no error; a planted error was found |
| 11 versions broken on purpose, and the old version | all detected |
| Independent review | nothing critical, no difference from C; its findings on comments and tests are fixed |

Miri was planned but is not installed, so it was not run. `escape.rs` has no `unsafe` code for it to check
outside the tests.

## 7. Open points

- **PyPy and GraalPy:** the extension cannot work there. *Fixed after this report:* it is now built as a stub that
  refuses to load, so MarkupSafe uses pure Python. GraalPy was not tried. For this, the binding code moved from `lib.rs`
  to `binding.rs`. Building from source still needs Rust and has no fallback without it.
- **Other Python versions:** only 3.14 was tested. Before 3.14, PyO3 reads the string layout itself, so 3.11 to 3.13
  must be tested before a release.
- **`Cargo.toml` should state `rust-version = "1.93"`**, which the code now needs.
- From earlier phases: the PyO3 import hang when memory runs out (M2) and the other packaging findings.
- Finding M1 of Phase 5 (replaced codec error handlers) is resolved and has a test.
- `benchmarks/profiling/` measures the steps of the old version and does not build with the new `escape.rs`.

## 8. Recommendation

Keep the new version. Compared with the old one it is faster nearly everywhere, uses less memory and has less code
that can go wrong.

It is now a realistic replacement for C, but not yet a finished one. Before that decision:

1. Fix the packaging and test Python 3.11 to 3.13.
2. Repeat the measurement from 100 KB on an idle machine.
3. Decide whether being slower than C on very short strings is acceptable. Templates often escape short strings.

## 9. Repeating it

    cd lina/benchmarks
    ./setup_envs.sh            # at the Phase 6 commit
    python3 phase7/run.py setup
    python3 phase7/run.py all  # about 65 minutes, on mains power and otherwise idle
    python3 phase7/analyse.py
