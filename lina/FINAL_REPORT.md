# Porting MarkupSafe's C extension to Rust: final report

Project Lina I, December 2026. This file is self-contained: it covers the whole experiment, from the first Rust
version to the final measurements, and includes the final code.

## How to read this report

- **C/Rust** means *C time divided by Rust time*. 2.0 means that Rust is twice as fast as C. Below 1, C is faster.
- **Rust v1** is the first version, written in safe Rust. **Rust v2** is the redesigned final version.
- **First call** means that a string object was never escaped before. **Repeated** means the same object again.
- **Unchanged** text contains nothing to escape. **10%** means that 10% of its characters need escaping.
- **Provisional** marks results from a measurement run that missed its own quality limit (section 8).
- **Inconclusive** means that no difference could be shown. It does not mean equal.

## 1. Summary

**Question:** can the C extension of MarkupSafe, a small Python library that escapes HTML, be replaced by Rust with
the same behaviour and at least the same speed?

**Answer:** the behaviour, yes. The speed, mostly. A release, not yet.

| | Rust v1 | Rust v2 (final) |
|---|---|---|
| Approach | safe Rust, converts text to UTF-8 and back | reads and writes Python's own string storage, as C does |
| `unsafe` code | none | a few documented places in one file |
| Output compared with C | the same, except if Python's codec error handlers are replaced | the same in every check |
| Clean ASCII, 1 KB, C/Rust | 2.12 | 1.40 |
| First call, non-ASCII, 1 to 10 KB, unchanged, C/Rust | 0.39 | 1.59 |
| First call, non-ASCII, 1 to 10 KB, 10%, C/Rust | 0.20 | 1.00 |
| Peak memory for changed text of 10 MB | about 2 to 3 times that of C | the same as C |
| Memory left behind in non-ASCII strings | 1 byte per input byte | none |

**Main lessons:**

1. Rewriting in Rust did not make the code faster by itself. The data representation decided the outcome.
2. Safe Rust did not prevent every memory error. A use-after-free came from global state in combination with an
   interpreter that can be shut down.
3. The tests of the library did not show most of the problems. Comparison with C, failing allocations and
   deliberately broken versions did.
4. The kind of text matters as much as the language. A result for "ASCII" or "Unicode" alone says little.

**Recommendation:** keep v2 and continue, but do not replace the C extension yet. Packaging, other Python versions and
one repeated measurement come first (section 10).

## 2. Background

MarkupSafe is used by the Jinja template engine, among others. Its core function replaces five characters:

| Input | `&` | `<` | `>` | `"` | `'` |
|---|---|---|---|---|---|
| Output | `&amp;` | `&lt;` | `&gt;` | `&#34;` | `&#39;` |

It exists in C (`_speedups.c`) and in pure Python. If the C extension cannot be loaded, the library silently uses the
Python version. The Rust version replaces only the C part. The Python code of the library was not changed.

Rules that a replacement must follow:

- An unchanged string is returned as the very same object. A changed one is a new, exact `str`.
- CPython stores strings with 1, 2 or 4 bytes per character. The result must have the right width.
- A Python string may contain lone surrogates, which are not valid Unicode text. They must survive unchanged.
- If memory runs out, the function raises `MemoryError`. It must not end the process.

**Setup:** MarkupSafe 3.1.0.dev, CPython 3.14.4, Rust 1.100.1 (edition 2024), PyO3 0.30.1, Maturin 1.17.0, GCC 15.2.0,
Linux x86-64, laptop with an Intel Core i5-1235U.

## 3. Course of the project

| Phase | Work | Outcome |
|---|---|---|
| Before 4 | Build system moved from setuptools to Maturin, PyO3 added | a Rust extension can be built |
| 4 | First implementation (v1), comparison with C, code review | matches C; one serious memory finding |
| 5 | Independent validation, fixes, more tests | two severe defects found and fixed |
| 6 | Benchmarks of Python, C and v1 | v1 is fast on ASCII, slow on almost everything else |
| 7 | Redesign (v2), validation again, benchmarks again | the main weakness is gone |

The work was done by AI agents under one coordinating agent. The owner approved the fixes and the redesign. Reviews
were made by separate agents that had not written the code.

## 4. Rust v1 and its validation

v1 asked CPython for the UTF-8 form of a string, escaped it as a Rust `&str`, and built a new Python string from the
result. The code was short and had no `unsafe` block. Strings with surrogates went through Python's `surrogatepass`
codec.

In a normal process it gave the same results as C for all 1,114,112 code points and for tens of thousands of random
strings. The validation in Phase 5 nevertheless found:

| ID | Severity | Defect | Status |
|---|---|---|---|
| H1 | High | With memory exhausted, the process was aborted. Creating the error message needed memory itself. | fixed in Phase 5 |
| H2 | High | Use-after-free: strings cached in global variables (`intern!`) outlived the interpreter that owned them. Only programs that restart Python, or use one kind of subinterpreter, were affected. | fixed in Phase 5 |
| M1 | Medium | If a program replaces Python's built-in codec error handlers, the output changes and may be unescaped. | removed by v2 |
| M2 | Medium | Import can hang forever if one allocation fails. This is a defect in PyO3. | open, to be reported to PyO3 |
| M3 | Medium | Running out of memory in the first call with surrogates caused a panic. | fixed in Phase 5 |
| L1 | Low | A non-string argument while memory is exhausted can abort. The public functions never pass one. | not checked again for v2 |

Phase 4 had reported H1 as fixed. That was true only for large allocations.

## 5. Benchmarks of v1

C/Rust at 1 MB, valid measurement of Phase 6:

| Text | unchanged, repeated | unchanged, first call | 10%, repeated | 10%, first call |
|---|---|---|---|---|
| ASCII | 2.59 | 2.43 | 1.11 | 1.16 |
| Latin-1 | 5.07 | 0.56 | 0.82 | 0.56 |
| Cyrillic | 3.55 | 0.62 | 0.64 | 0.47 |
| Mixed | 0.80 | 0.07 | 0.33 | 0.22 |
| Chinese, Japanese, Korean | 0.65 | 0.19 | 0.52 | 0.40 |
| Emoji | 0.50 | 0.16 | 0.46 | 0.37 |
| Lone surrogates | inconclusive | 0.90 | 0.27 | 0.28 |

Findings:

- **The conversion was the problem.** It took 38 to 82% of the time on changed non-ASCII text of 100 KB, and only 1.5% on
  ASCII. Unchanged non-ASCII text had to be converted on the first call as well.
- **Spaces slow C down.** The C loop takes an extra branch for characters below `<`, such as spaces and digits. For
  unchanged Cyrillic text, repeated call, the lead of Rust shrank from 3.39 to 1.05 without spaces.
- **Pure Python can beat C.** On large unchanged ASCII text with spaces it was about twice as fast.
- **The optimisation level of C did not matter.** `-O2` and `-O3` gave identical machine code.

## 6. Rust v2: the redesign

v2 borrows the characters directly from the Python string, as `u8`, `u16` or `u32`. It counts the extra length, creates
the result with `PyUnicode_New` and fills it. One generic function serves all three widths. No codec and no second buffer
are involved, and surrogates need no special path.

The price is `unsafe` code. It is confined to one file, `binding.rs`, and each use states why it is sound. The escaping itself, in
`escape.rs`, has no `unsafe`. The full code is in the appendix.

### Validation of v2

| Check | Result |
|---|---|
| Rust unit tests, Clippy | 19 passed, no warnings |
| Tests of the MarkupSafe project | 79 passed, 1 skipped (does not apply) |
| Own compatibility tests | 118 passed |
| All 1,114,112 code points, alone and next to `<` | value, type, identity, size and ASCII flag as in C |
| 9.8 million random strings | the same |
| CPython's internal consistency check of these results | passed |
| Each Python allocation failing in turn | `MemoryError` or the correct result |
| AddressSanitizer, 3,560 cases | no error; an error planted on purpose was found |
| 11 versions broken on purpose | all detected by the tests |
| Independent review | no memory-safety defect and no difference from C found |

Miri, a checker for undefined behaviour in Rust, was planned but not available.

## 7. Results of v2

### Targets, fixed before measuring

| Target | v1 | v2 | Wanted | |
|---|---|---|---|---|
| First call, non-ASCII from 1 KB, unchanged, C/Rust | 0.37 | 2.30 | 0.90 | met (partly provisional) |
| First call, non-ASCII from 1 KB, 10%, C/Rust | 0.28 | 1.19 | 0.90 | met (partly provisional) |
| Worst of these cases | 0.07 | 0.79 | 0.75 | met (partly provisional) |
| Non-ASCII, 10 and 100 B, unchanged / 10% | 0.28 / 0.24 | 0.72 / 0.79 | better | met |
| Peak memory above C, changed text, largest case | 26 MB | 0 | 0.25 MB | met |
| Memory kept after the call, largest case | 10 MB | 0 | none | met |
| Clean ASCII not slower than v1 | | 6 of 13 rows slower | none | **missed** |
| Same behaviour as C | | no difference found | none | met |

The first three rows cover 15 cells each for unchanged and changed text, 8 of them provisional. The 7 valid cells, 1 to
10 KB, also meet the targets on their own: 1.59, 1.00 and 0.79.

### ASCII text by size, repeated call, C/Rust

| Size | v1, unchanged | v2, unchanged | v1, 10% | v2, 10% | |
|---|---|---|---|---|---|
| 10 B | 0.62 | 0.55 | 0.57 | 0.69 | valid |
| 100 B | 1.52 | 1.37 | inconclusive | inconclusive | valid |
| 1 KB | 2.12 | 1.40 | 1.14 | 1.31 | valid |
| 10 KB | 1.61 | inconclusive | 1.30 | 2.17 | valid |
| 1 MB | 2.57 | 2.71 | 1.17 | 1.41 | provisional |

### 1 MB, v1 to v2, C/Rust (provisional)

v1 was measured again here, so its values differ slightly from section 5.

| Text | unchanged, repeated | unchanged, first call | 10%, repeated | 10%, first call |
|---|---|---|---|---|
| ASCII | 2.57 to 2.71 | 2.53 to 2.72 | 1.17 to 1.41 | 1.16 to 1.37 |
| Latin-1 | 5.39 to 6.90 | 0.54 to 6.23 | 0.79 to 1.61 | 0.53 to 1.60 |
| Cyrillic | 3.54 to 6.53 | 0.60 to 5.95 | 0.64 to 1.71 | 0.45 to 1.58 † |
| Mixed | 0.87 to 0.91 | 0.07 to 0.92 * | 0.30 to 1.09 | 0.23 to 1.04 * |
| Chinese, Japanese, Korean | 0.69 to 2.01 | 0.19 to 2.00 | 0.53 to 1.24 | 0.37 to 1.19 |
| Emoji | 0.49 to 0.85 | 0.17 to 0.94 * | 0.44 to 1.12 | 0.33 to 0.99 * |
| Lone surrogates | 0.98 * to 6.82 | 0.93 * to 5.59 | 0.28 to 1.74 | 0.26 to 1.50 |

\* inconclusive against C. † only 4 of the required 6 rounds were valid.

### With and without spaces, v2, repeated call, C/Rust (valid, 100 KB / 1 MB)

| Text | unchanged, spaces | unchanged, letters only | 10%, spaces | 10%, letters only |
|---|---|---|---|---|
| ASCII | 2.74 / 2.82 | 1.97 / 2.08 | 1.44 / 1.35 | 1.31 / 1.24 |
| Latin-1 | 6.46 / 6.82 | 2.05 / 1.97 | 1.77 / 1.72 | 1.26 / 1.25 |
| Cyrillic | 5.70 / 6.52 | 2.05 / 1.95 | 1.82 / 1.73 | 1.33 / 1.25 |

This is the best evidence for large text, because the measurement was valid. v2 leads C in every one of these cells.

### Extra peak memory for one call, 10 MB of input, 10% (valid)

| Text | Python | C | v1 | v2 |
|---|---|---|---|---|
| ASCII | 26.2 MB | 13.6 MB | 27.1 MB | 13.6 MB |
| Latin-1 | 21.4 MB | 11.1 MB | 33.9 MB | 11.1 MB |
| Cyrillic | 29.8 MB | 15.4 MB | 37.3 MB | 15.4 MB |
| Emoji | 28.5 MB | 14.7 MB | 35.5 MB | 14.7 MB |
| Lone surrogates | 44.6 MB | 23.1 MB | 49.0 MB | 23.1 MB |

### Where C is still faster than v2

- Strings of 10 bytes: 0.40 to 0.69. A call through PyO3 costs about 15 ns more than a C call.
- Non-ASCII strings of 100 bytes: 0.53 to 0.88.
- Some non-ASCII text of 1 to 10 KB, mostly with characters to escape: 0.78 to 0.91.
- Unchanged emoji and mixed text of 1 MB, repeated call: 0.85 and 0.91 (provisional).

Templates often escape short strings, so the first two points can matter in practice.

### Why clean ASCII became slower than in v1

At 1 and 10 KB, v2 takes about 1.5 times as long as v1. The counting loops of both versions consist of the same machine
instructions, and on text of only letters or only spaces they are equally fast. Only mixed text differs. The likely cause
is how well the CPU predicts the branches of the loop, which depends on where the compiler placed it. This was not proven,
because hardware counters were not available. A loop without branches would probably remove the effect.

## 8. How the measurements were made, and their limits

- Every backend was built into its own environment, and each result stores the hash of the binary.
- One process measured one case for one backend. All backends of a case ran directly after each other in random order, in
  7 or 8 rounds. Ratios were formed within a round.
- A difference counts only if its 95% interval excludes 1 and it exceeds the noise floor. The floor comes from measuring
  a build against itself: 5.2% up to 10 KB and 5.9% above for v2.
- Blocks in which the CPU ran more than 25% slower than its reference were rejected and repeated. A campaign with more
  than 25% rejected blocks counts as invalid.
- In Phase 6 a separate reviewer recomputed all ratios from the raw data and timed nine cases independently. This was not
  done for Phase 7.

**The Phase 7 measurement from 100 KB is invalid by this rule.** The laptop was in use, and 39% of the blocks were
rejected. An earlier complete run had 25.9% rejected, and its raw data was then overwritten by mistake. At 1 MB the
printed ratios of the two runs differ by 3.0% in the median and 14% at most. The conclusions are therefore plausible, but a
valid run is still needed.

Other limits:

- One laptop, one CPU model, one Python version.
- Generated text, no real templates or applications, no threads.
- The intervals are not corrected for the large number of comparisons.
- Causes that depend on CPU behaviour are inferred, not measured.

## 9. Mistakes and corrections

- Phase 4 declared the out-of-memory abort fixed. Phase 5 showed that it was only partly fixed.
- The first explanations for slow surrogates and for the speed of pure Python were wrong. The review corrected both.
- The first benchmark analysis did not notice that the lead over C depended on spaces. The review found it, and an extra
  measurement confirmed it.
- The design of v2 claimed that PyPy would fall back to pure Python. It did not: the installation failed. This was fixed afterwards.
- The raw data of one invalid benchmark run was lost, as described above.

## 10. Open points

| Point | Why it matters | Blocks a release |
|---|---|---|
| No fallback to pure Python when the build fails | The C version falls back. The Rust version fails to install. | yes |
| PyPy and GraalPy | v2 needs CPython's string storage. It is built there as a stub that refuses to load, so pure Python is used. GraalPy was not tried. | no |
| Python 3.11 to 3.13 not tested | Before 3.14, PyO3 decodes the string layout itself | yes |
| Release builds for other platforms | macOS, Windows, 32-bit, musl and others were never built or tested | yes |
| Free-threaded Python | declared as supported, but never run | should be tested |
| Isolated subinterpreters | PyO3 refuses to load there, so pure Python is used. C works. | no |
| `rust-version = "1.93"` missing in `Cargo.toml` | Older compilers fail with an unclear error | no |
| PyO3 import hang when memory runs out | rare, defect in PyO3 | no |
| Continuous integration runs neither the Rust nor the own compatibility tests | later changes could break something unnoticed | no |

**Update, 27 December 2026.** The table shows the state at the end of the experiment. Since then:

- If the Rust build fails, or Rust is missing, the pure Python version is installed. PyPy and GraalPy use it directly.
- Python 3.11 to 3.15 and free-threaded 3.14 and 3.15 match C for all code points on Linux x86-64. CI repeats the
  compatibility tests on each of them.
- A workflow builds wheels for Linux, macOS and Windows and runs the project's tests on each. Every other platform
  gets a pure Python wheel.
- `rust-version` is set, and CI runs the Rust and the compatibility tests.

The isolated subinterpreters, the PyO3 import hang and the measurement from 100 KB are still open.

Differences from C that remain on purpose: a non-string argument to the private function raises `TypeError` instead of
`SystemError`, and some introspection details differ. Neither affects the public functions.

## 11. Conclusion and next steps

The experiment shows that the C extension can be reproduced in Rust with the same behaviour, and that the result can be
as fast or faster for most text of 1 KB and more. It also shows what this takes: direct access to CPython's string
storage, a small amount of `unsafe` code, and far more validation than the original tests provide.

There is no general speed advantage that alone would justify replacing C today. Reasons could be the safe core and
easier maintenance, but neither was measured.

Suggested order:

1. Fix the packaging, including a pure Python fallback.
2. Test Python 3.11 to 3.14, free-threaded Python and other platforms.
3. Repeat the measurement from 100 KB on an idle machine.
4. Try a search that handles many characters at once. It may remove the ASCII regression and speed up all long text.
5. Measure real templates, and then decide about replacing C.

## Appendix: final code

Unit tests are left out.

### `rust/src/escape.rs`

```rust
//! HTML escaping, independent of Python.
//!
//! The five escaped characters are `&`, `<`, `>`, `"` and `'`. Everything else,
//! including NUL, is copied unchanged, and existing entities are not detected
//! (`&amp;` becomes `&amp;amp;`).
//!
//! Text is a slice with one element per character: `u8`, `u16` or `u32`, the
//! three widths in which CPython stores strings. Elements need not be valid
//! Unicode characters, so lone surrogates are copied like anything else.
//!
//! Escaping takes two O(n) passes, like the C implementation. [`extra_len`]
//! computes how much longer the output is, the caller allocates it, and
//! [`escape_into`] fills it. Nothing in this file allocates.

use std::mem::MaybeUninit;

/// One stored character.
pub trait Unit: Copy + From<u8> + Into<u32> {}

impl Unit for u8 {}
impl Unit for u16 {}
impl Unit for u32 {}

/// How many characters longer than the input the escaped output is.
///
/// This is zero if and only if nothing needs escaping.
///
/// The additions saturate instead of wrapping around. No allocation can be that
/// large, so the caller's attempt to make one fails.
pub fn extra_len<T: Unit>(input: &[T]) -> usize {
    // Each replacement takes the place of one character.
    specials(input).fold(0usize, |total, (_, replacement)| {
        total.saturating_add(replacement.len() - 1)
    })
}

/// Writes the escaped input to the start of `output`.
///
/// Returns the number of characters written. They are the first ones of
/// `output`, without gaps, so all of `output` is initialised if and only if the
/// result is `output.len()`.
///
/// # Panics
///
/// If `output` is shorter than `input.len() + extra_len(input)`.
pub fn escape_into<T: Unit>(input: &[T], output: &mut [MaybeUninit<T>]) -> usize {
    let mut written = 0;
    let mut copied = 0;
    for (index, replacement) in specials(input) {
        written += copy(&input[copied..index], &mut output[written..]);
        let target = &mut output[written..][..replacement.len()];
        for (slot, &byte) in target.iter_mut().zip(replacement) {
            slot.write(T::from(byte));
        }
        written += replacement.len();
        copied = index + 1;
    }
    written + copy(&input[copied..], &mut output[written..])
}

/// Copies all of `from` to the start of `to` and returns its length.
fn copy<T: Copy>(from: &[T], to: &mut [MaybeUninit<T>]) -> usize {
    to[..from.len()].write_copy_of_slice(from);
    from.len()
}

fn replacement<T: Unit>(unit: T) -> Option<&'static [u8]> {
    const AMP: u32 = b'&' as u32;
    const LT: u32 = b'<' as u32;
    const GT: u32 = b'>' as u32;
    const DOUBLE_QUOTE: u32 = b'"' as u32;
    const SINGLE_QUOTE: u32 = b'\'' as u32;

    match unit.into() {
        AMP => Some(b"&amp;"),
        LT => Some(b"&lt;"),
        GT => Some(b"&gt;"),
        DOUBLE_QUOTE => Some(b"&#34;"),
        SINGLE_QUOTE => Some(b"&#39;"),
        _ => None,
    }
}

/// The position and replacement of every character that needs escaping.
fn specials<T: Unit>(input: &[T]) -> impl Iterator<Item = (usize, &'static [u8])> {
    input
        .iter()
        .enumerate()
        .filter_map(|(index, &unit)| Some((index, replacement(unit)?)))
}
```

### `rust/src/binding.rs`

`lib.rs` only selects this file on CPython, and a stub that raises `ImportError` on PyPy and GraalPy.

```rust
//! The `markupsafe._speedups` extension module for CPython.
//!
//! This file reads and creates Python strings and contains all `unsafe` code.
//! The escaping itself lives in `escape.rs`, which knows nothing about Python.
//!
//! CPython stores a string as an array with 1, 2 or 4 bytes per character. Like
//! the C implementation, this works on those arrays directly. Converting to a
//! Rust `str` and back would be simpler, but it is slow for non-ASCII text, and
//! a Rust `str` cannot hold lone surrogates.

use std::mem::MaybeUninit;
use std::slice;

use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::PyString;
use pyo3::types::string::PyStringData;

use crate::escape;

// These are `//` comments on purpose: PyO3 turns `///` into the Python
// `__doc__`, and the C function has none.
//
// Taking `Bound<PyString>` makes PyO3 check the argument with PyUnicode_Check
// (the real type, not `__class__`) and raise TypeError for anything else.
// `Bound` is an owned reference, like a `PyObject *` that decrefs on drop, so
// returning `s` hands back the very same object: no copy, subclass kept.
#[pyfunction]
#[pyo3(signature = (s, /))]
fn _escape_inner(s: Bound<'_, PyString>) -> PyResult<Bound<'_, PyString>> {
    let py = s.py();

    // SAFETY: the characters are borrowed from `s`, which keeps them alive and
    // is not used in any other way meanwhile. Nothing modifies them: a `str` is
    // immutable, and CPython's in-place concatenation only applies to strings
    // without a second reference. This does not depend on the GIL.
    //
    // Before Python 3.14, PyO3 finds the characters by decoding a C bitfield
    // itself. It requires that this is tested on every platform and Python version
    // the extension is distributed for.
    //
    // `escape_text` gets the text of a Python string, as it requires.
    let escaped = unsafe {
        match s.data()? {
            PyStringData::Ucs1(text) => escape_text(py, text)?,
            PyStringData::Ucs2(text) => escape_text(py, text)?,
            PyStringData::Ucs4(text) => escape_text(py, text)?,
        }
    };

    Ok(escaped.unwrap_or(s))
}

/// A character width in which CPython stores strings.
///
/// # Safety
///
/// For the text of any Python string of this width, the result of `max_char` must
/// - make `PyUnicode_New` create a string of the same width,
/// - be at least as large as every character, and
/// - be below 0x80 if, and only if, all characters are ASCII.
unsafe trait Storage: escape::Unit {
    /// The upper limit CPython wants to know for a string with these characters.
    ///
    /// Escaping only adds ASCII, so input and output have the same limit.
    fn max_char(text: &[Self]) -> ffi::Py_UCS4;
}

// SAFETY: strings with a limit up to 0xFF use one byte per character. ASCII
// strings are a separate kind of object, so the two are told apart here.
unsafe impl Storage for u8 {
    fn max_char(text: &[u8]) -> ffi::Py_UCS4 {
        if text.is_ascii() { 0x7F } else { 0xFF }
    }
}

// SAFETY: strings with a limit from 0x100 to 0xFFFF use two bytes. CPython only
// uses this width for text that has a character above 0xFF.
unsafe impl Storage for u16 {
    fn max_char(_: &[u16]) -> ffi::Py_UCS4 {
        0xFFFF
    }
}

// SAFETY: strings with a limit from 0x10000 to 0x10FFFF use four bytes. CPython
// only uses this width for text that has a character above 0xFFFF.
unsafe impl Storage for u32 {
    fn max_char(_: &[u32]) -> ffi::Py_UCS4 {
        0x10FFFF
    }
}

/// Creates the escaped string, or returns `None` if nothing needs escaping.
///
/// # Safety
///
/// `text` must be the text of a Python string. Other values could be invalid
/// characters or be stored in a wider type than CPython would choose.
unsafe fn escape_text<'py, T: Storage>(
    py: Python<'py>,
    text: &[T],
) -> PyResult<Option<Bound<'py, PyString>>> {
    let extra = escape::extra_len(text);
    if extra == 0 {
        return Ok(None);
    }
    let len = text.len().saturating_add(extra);
    // `PyUnicode_New` raises MemoryError for every length that is too large.
    let size = ffi::Py_ssize_t::try_from(len).unwrap_or(ffi::Py_ssize_t::MAX);

    // SAFETY: the size is not negative, and the result is a new reference to a
    // `str`, or null with an exception set.
    let output = unsafe {
        Bound::from_owned_ptr_or_err(py, ffi::PyUnicode_New(size, T::max_char(text)))?
            .cast_into_unchecked::<PyString>()
    };
    // SAFETY: the new string has room for `len` characters of type `T` (see
    // `Storage`). They are uninitialised, which `MaybeUninit` allows. `len` is
    // not 0, so this is a new object and not the shared empty string. Nobody else
    // has a reference to it, so this is the only access to its characters.
    let buffer = unsafe {
        let data = ffi::PyUnicode_DATA(output.as_ptr());
        slice::from_raw_parts_mut(data.cast::<MaybeUninit<T>>(), len)
    };

    // Python code must never see uninitialised characters. `escape_into` promises
    // that as many as it returns are initialised, without gaps. If the number is
    // wrong, or it panics, the string is freed and never leaves this function.
    let written = escape::escape_into(text, buffer);
    assert_eq!(written, len, "escaped text has the wrong length");

    Ok(Some(output))
}

// `gil_used = false` is the counterpart of Py_MOD_GIL_NOT_USED in the C module:
// importing it on a free-threaded build does not turn the GIL back on. That is
// sound because the module has no state of its own, inputs are immutable, and
// each result is private to its call until it is returned.
#[pymodule(gil_used = false)]
fn _speedups(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(_escape_inner, m)?)
}
```
