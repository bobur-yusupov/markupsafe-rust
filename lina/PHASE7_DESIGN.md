# Phase 7 design: work on Python's own text storage

Status: **approved before implementation.** Evidence: `PHASE6_BENCHMARK_REPORT.md`.

## Goal

Remove the conversion to UTF-8 and back. It takes 38 to 82% of Rust's time on changed non-ASCII text
of 100 KB, doubles the output memory, and leaves a UTF-8 copy in every non-ASCII string.

Only this one change is made, so that its effect can be measured. Faster searching (vector
instructions) is a separate, later step.

## How it works

CPython stores a `str` as an array of 1, 2 or 4 bytes per character. The C backend reads and writes
these arrays directly. Rust would do the same:

1. Borrow the characters of the input as `&[u8]`, `&[u16]` or `&[u32]` (`PyStringMethods::data`).
2. Count the extra length. If it is zero, return the input object itself.
3. Create the output with `PyUnicode_New`, with the same maximum character as C: 127, 255, 65535 or
   1114111.
4. Fill it, then return it.

One generic function covers all three widths. Lone surrogates are ordinary 16 or 32-bit values here, so
the special path for them disappears, and with it every call into a codec.

## Files

| File | Change |
|---|---|
| `rust/src/escape.rs` | generic over the character type, writes into a buffer supplied by the caller. **No `unsafe`.** `escape` and `escape_bytes` are replaced |
| `rust/src/lib.rs` | reads the storage, creates the output. All `unsafe` is here. `escape_surrogates` is deleted |
| `lina/tests/` | tests that expect the UTF-8 copy or the codec behaviour are updated, new ones added |

Not changed: `src/`, upstream tests, `setup.py`, `pyproject.toml`, `Cargo.toml` and dependencies.

## `unsafe` and why it is sound

| Use | Must hold | Why it does |
|---|---|---|
| Reading the input (`data()`) | the string is not modified or freed meanwhile | a `str` is immutable once shared, `s` holds a reference, and no Python code runs while the slice is borrowed. Also true without the GIL |
| `PyUnicode_New` | valid length and maximum character | the length is checked against `isize`, the maximum follows from the width of the input |
| Writing the output | nobody else sees it, never reads uninitialised memory, never writes past the end | the object is new and unshared. It is passed on as `&mut [MaybeUninit<T>]`, so the filling code is safe Rust with bounds checks |
| Returning the output | every character was written, and the maximum character is right | the number written is compared with the length before the object is returned. For 1-byte text, ASCII is decided by checking the input: the output has a character above 127 exactly if the input has one |

If a check fails, the unfinished object is freed and an exception is raised. It never reaches Python code.

## Behaviour

Must stay identical to C: values, result type, returning the same object if nothing changes, width of
the result, `MemoryError` when memory runs out.

Expected side effects, all in the direction of C:

- Finding M1 of Phase 5 is resolved: replaced codec error handlers can no longer change the output.
- Input strings no longer get a UTF-8 copy.
- Peak memory equals that of C.

Not solved: the PyO3 import hang (M2), the packaging findings.

New limit: `data()` does not exist for PyPy, GraalPy or the stable ABI, so the extension would no longer
compile there. *Corrected after the review:* the pure Python version is not used automatically. Nothing skips
the extension, so installing from source fails on PyPy and GraalPy until the packaging is fixed.

## Validation

1. Rust unit tests, Clippy, formatting; upstream tests; all of `lina/tests`.
2. The Phase 5 comparison with C again: all 1,114,112 code points, random strings, every width, sizes
   around boundaries.
3. Failing allocations at every position, including `PyUnicode_New`.
4. CPython's own consistency check of each result (`_PyUnicode_CheckConsistency` through a debug build
   or `_testcapi`, if available), Miri for `escape.rs`, AddressSanitizer for the extension.
5. Broken variants on purpose, for example a wrong maximum character or a missing last character. The
   tests must notice each.

## Measurement

The Phase 6 harness, with the Phase 6 Rust binary (`d1a85778...`) as a further backend. Old Rust, new Rust,
C and Python run directly after each other in the same rounds, so the comparison does not depend on the
day. The methodology, datasets, noise floor and verdict rules stay as they are.

## Proposed targets, fixed before measuring

| | Phase 6 | Target |
|---|---|---|
| First call, non-ASCII, from 1 KB, unchanged and changed (geometric mean of C/Rust, 15 cells each) | 0.37 and 0.28 | at least 0.90 each |
| Worst of these cells | 0.07 | at least 0.75 |
| The same at 10 B and 100 B (7 and 6 cells) | 0.28 and 0.25 | better than now; no fixed target |
| Peak memory against C, changed text | +99% to +206% | within 0.25 MB |
| Memory kept after the call | 1 byte per input byte | none |
| Clean ASCII, new Rust against old Rust | | not slower beyond the noise floor |
| Behaviour | | no difference from C |

Short strings have no fixed target because a PyO3 call costs about 10 to 15 ns more than a C call. At 10 B
that is more than the escaping itself, and this change does not address it.

One known loss: repeated calls on large, unchanged Latin-1 and Cyrillic text are fast today because the
UTF-8 copy exists already. Whether this lead survives is open. First calls matter more.

If the targets are missed, the result is reported as it is, and keeping C remains the recommendation.
