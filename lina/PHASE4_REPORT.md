# Project Lina I, Phase 4: Implementation Report

MarkupSafe native backend, C to Rust. 24 December 2026.

| | |
|---|---|
| Target | MarkupSafe `3.1.0.dev` (the brief said 3.0.3; the repository is on the development version) |
| Stack | Rust 1.100.1, edition 2024, PyO3 0.30.1, Maturin 1.17.0 |
| Tested on | CPython 3.14.4, Linux x86-64, only |
| Scope | Implementation, functional validation and code review. No performance was measured. |

Statements marked **[verified]** were confirmed by running something.
Statements marked **[read]** come from reading source code, without a test.

## 1. Executive summary

`markupsafe._speedups` is now a Rust extension containing no `unsafe` code. It
matched the C extension on every value, return type and object identity compared:
20,000 random strings in one process, 20,000 others across two isolated
environments, and all 1,114,112 Unicode code points. [verified]

The independent review found no Critical or High defects. The most serious
finding was that running out of memory killed the Python process where C raises
`MemoryError`. This is fixed and covered by tests.

Two things need your attention:

1. **The review fixes are not committed.** Commit `138853d` ("feat: draft rust")
   holds the version from before the review, including the out-of-memory abort.
   It carries your Git identity. The orchestrator did not make it, and no agent
   reported making a commit.
2. **Packaging has changed behaviour.** Installing from source without a Rust
   toolchain should now fail, where `setup.py` used to fall back to pure Python.
   See section 11.

### Definition of Done

| Criterion | Status |
|---|---|
| Temporary `add()` removed | Done |
| Rust escaping algorithm implemented | Done |
| Python loads the Rust backend | Done, asserted by provenance tests |
| Python source files unchanged | Done, `git diff` against upstream commit `63b9aa8` is empty |
| Upstream tests unchanged | Done, same check |
| Rust unit tests pass | Done, 16 of 16 |
| Relevant upstream Python tests pass | Done, 79 passed, 1 skipped, same as C |
| Differential testing performed | Done |
| Compatibility differences documented | Done, section 9 |
| Independent review completed | Done |
| Confirmed critical defects resolved | None were critical; the out-of-memory abort is fixed |

## 2. Agents and responsibilities

| Agent | Model | Why this model | Output |
|---|---|---|---|
| C analyst (read-only) | Sonnet | One short file, bounded reading | Behaviour specification |
| Rust core engineer | Sonnet | Small, precisely specified algorithm | `rust/src/escape.rs` |
| Integration engineer | Opus | Surrogates, identity and module init are the hard part | `rust/src/lib.rs` |
| Compatibility tester | Sonnet | Broad but methodical | `lina/tests/` |
| Code reviewer (read-only) | Opus | Needs judgement and independence | 5 Medium, 4 Low findings |

The core, integration and testing agents ran in parallel, each owning separate
files. The orchestrator built the C baseline, fixed the core interface before
the parallel stage, integrated the work, and wrote the review fixes and the
memory tests. The reviewer did not review those later fixes.

## 3. Architecture decisions

**The core does not know about Python.** `escape.rs` uses only the standard
library, so it can be tested without an interpreter. `lib.rs` only converts.

**There are two core functions.** `escape(&str)` serves ordinary text.
`escape_bytes(&[u8])` exists because a Python `str` may contain a lone surrogate
and a Rust `str` cannot: it must always be valid UTF-8.

**Escaping goes through UTF-8, not CPython's internal buffers.** C reads and
writes the 1, 2 or 4 byte storage directly. Doing so from Rust needs `unsafe`.
The safe route costs an extra copy. You asked for safe Rust and no premature
optimisation, so this can be revisited with Phase 6 measurements.

**A non-`str` argument raises `TypeError`.** C returns NULL without setting an
exception, and Python reports that as `SystemError: error return without
exception set`. That is an accident in the C code, so it was not reproduced. The
public API never passes a non-`str` value to this function.

## 4. Files

| File | Change |
|---|---|
| `rust/src/escape.rs` | New: algorithm and 12 unit tests |
| `rust/src/lib.rs` | Rewritten: binding and 4 tests; `add()` removed |
| `lina/tests/conftest.py` | New: compiles the C reference, loads both backends |
| `lina/tests/lina_support.py` | New: comparison helpers and an independent model |
| `lina/tests/test_rust_provenance.py` | New: 8 tests |
| `lina/tests/test_rust_differential.py` | New: 26 tests |
| `lina/tests/test_rust_api.py` | New: 22 tests |
| `lina/tests/test_rust_memory.py` | New: 24 tests |
| `lina/tests/README.md` | New: how to run, known differences |
| `lina/PHASE4_REPORT.md` | New: this report |

Unchanged: `src/markupsafe/*` sources (including `_speedups.c`), `tests/`,
`setup.py`, `pyproject.toml`, `Cargo.toml`, `Cargo.lock`. No dependency was added.

## 5. The algorithm

| Input | `&` | `<` | `>` | `"` | `'` |
|---|---|---|---|---|---|
| Output | `&amp;` | `&lt;` | `&gt;` | `&#34;` | `&#39;` |

1. **Measure.** Scan the bytes and add up how much longer the output will be. If
   the answer is zero, return the input itself.
2. **Reserve** exactly that much memory, once.
3. **Copy.** Append each unchanged run in one block, then the replacement.

```rust
for (index, replacement) in specials(input.as_bytes()) {
    output.push_str(&input[copied..index]);
    output.push_str(replacement);
    copied = index + 1;
}
output.push_str(&input[copied..]);
```

Both passes are O(n), like C. Scanning bytes instead of characters is correct
because the five characters are ASCII, and in UTF-8 every byte of a multi-byte
character is 0x80 or higher. A byte equal to `<` is therefore always a real `<`.

## 6. Memory allocation

| Case | C | Rust |
|---|---|---|
| Unchanged ASCII | none | none |
| Unchanged non-ASCII | none | UTF-8 form, cached by CPython in the input |
| Changed ASCII | output | Rust buffer, then output |
| Changed non-ASCII | output | cached UTF-8 form, Rust buffer, then output |
| Contains a surrogate | output if changed | encoded bytes; if changed, also Rust buffer, bytes copy and output |

[read] The table lists string data only.

- The UTF-8 cache stays with the input string for its lifetime. A 1,000-character
  "ä" string grew from 1,057 to 3,058 bytes. [verified]
- In the surrogate path each buffer is now released as soon as the next one
  exists. The resulting reduction in peak memory was not measured.

### Rust concepts for a C++ and Python developer

**`Cow<'_, str>` ("clone on write")** is an enum, close to
`std::variant<std::string_view, std::string>`. `Borrowed` means nothing changed
and nothing was allocated. The binding uses that to return the original object.
The `'_` is a lifetime: the compiler rejects code that lets the borrowed view
outlive the input, which in C++ would be a dangling `string_view`.

**`Result` and `?`.** Rust has no exceptions. A function that can fail returns a
`Result`, and `?` returns early on error. It is `if (!out) return NULL;` in one
character, except that the compiler warns when a `Result` is ignored.

**`try_reserve_exact`.** Ordinary Rust allocation (`String::with_capacity`)
aborts the process when memory runs out. That suits many programs, but not a
library inside someone else's Python process. `try_reserve_exact` returns the
failure as a value, which becomes `MemoryError`.

**`saturating_add`.** C++ `size_t` addition wraps on overflow, which can yield a
buffer that is too small. A saturated size stays at the maximum, which can never
be allocated, so overflow also becomes `MemoryError`.

**`Bound<'py, PyString>`** is an owned `PyObject*`. `Py_DECREF` happens when it
goes out of scope, as with a C++ smart pointer. The `'py` lifetime ties it to
being attached to the interpreter.

**`drop(x)`** ends a value's life early. Using `x` afterwards is a compile error,
so there is no use-after-free.

## 7. Python integration

- **Loading.** `from markupsafe._speedups import _escape_inner` works and
  `__init__.py` picks it up unmodified. [verified]
- **Argument.** Positional only. PyO3 checks the real type, so an object that
  fakes `__class__` as `str` gets a `TypeError`. [verified]
- **Identity.** An unchanged input is returned as the same object, including
  `""` and `str` subclasses. A changed one is an exact `str`. [verified]
- **Surrogates.** When UTF-8 conversion fails with `UnicodeEncodeError`, the
  string is encoded with Python's `surrogatepass`, escaped as bytes, and decoded.
  `\ud83d\ude00` stays two code points. The code calls `str.encode` itself, so a
  subclass that overrides `encode` cannot interfere. [verified]
- **Errors.** Every other error is passed on to Python.
- **Initialisation.** Multi-phase: re-import creates a new module and function,
  as the upstream test requires. `gil_used = false` matches the C module.
- **Linking.** The extension does not link to libpython. [verified]

## 8. Test results

Final run, after all fixes. All **[verified]**.

| Command | Directory | Result |
|---|---|---|
| `cargo fmt --check` | `rust/` | clean |
| `cargo check --locked` | `rust/` | clean |
| `cargo test --locked` | `rust/` | 16 passed, 0 failed |
| `cargo clippy --locked --all-targets -- -D warnings` | `rust/` | clean |
| `maturin develop --release` | root | built and installed |
| `python -m pytest -v` | root | 79 passed, 1 skipped |
| `python -m pytest lina/tests -v -k "not memory_error"` | root | 77 passed |
| `python -m pytest lina/tests -v -k "memory_error"` | root | 3 passed |
| `ruff check --no-fix lina`, `ruff format --check lina` | root | clean |

The last two pytest lines are one 80-test suite, split to run in parallel. The
skipped upstream test is `test_ext_init` for the pure Python backend, where it
does not apply. C skips it too.

### Proof that Rust was tested

MarkupSafe silently falls back to pure Python, so a green suite proves little by
itself. The provenance tests check that the loaded file is the installed
extension, contains a PyO3 marker that the C build lacks, and is what
`markupsafe._escape_inner` refers to. Run against the C build, the original
55-test suite failed in 8 places, all in Rust-specific tests.

### Differential testing

| Comparison | Cases | Result |
|---|---|---|
| C, Rust and an independent model, one process | 20,000 random (10,590 changed, 9,410 unchanged) | no differences |
| Separate C and Rust virtual environments | 20,000 random (4,623 unchanged) | same SHA-256, `dffdcca5…4ffce` |
| Reviewer: every code point, alone and beside a special | 1,114,112 | no differences |
| Reviewer: surrogate-heavy | 60,000 random | no differences |

Seeds are fixed. The two reviewer rows ran before the review fixes. The first two
were repeated afterwards.

### Required categories

| Category | Where |
|---|---|
| Empty, ASCII, single and consecutive specials, mixed HTML, already escaped | `test_category` |
| German, Latin-1, Cyrillic, CJK, emoji, embedded null | `test_category` |
| Isolated surrogates | `test_category`, `test_adjacent_surrogates_stay_two_code_points` |
| Large strings | `test_large`, five kinds of text |
| String subclasses | `test_str_subclass`, including hostile overrides |
| Invalid private API arguments | `test_non_str_*`, `test_wrong_call_signature` |
| Object identity, return types | checked in every comparison |
| Module initialisation | `test_reimport_creates_new_module`, subinterpreter tests |

### Do the tests catch bugs?

The reviewer made 16 deliberate changes to a copy of the code. The Python and
Rust suites together caught 10. The survivors led to `test_rust_memory.py`. A
build with a reference leak and an out-of-memory panic was then confirmed to
fail it. Changing `gil_used` remains undetectable without a free-threaded Python.

## 9. Compatibility differences

| Behaviour | C | Rust | Impact |
|---|---|---|---|
| Non-`str` to `_escape_inner` | `SystemError` | `TypeError` | Private API only; deliberate |
| Wrong argument count, keywords | `TypeError` | `TypeError`, other wording | Negligible |
| Isolated subinterpreters | loads | `ImportError`, so pure Python is used | Correct output, no native backend |
| Legacy subinterpreters | loads | loads, not officially supported by PyO3 | See section 11 |
| Peak memory | lower | higher | Matters for large strings |
| Non-ASCII input | untouched | keeps a cached UTF-8 copy | More memory for long-lived strings |
| `__text_signature__` | `($self, object, /)` | `(s, /)` | Introspection only |
| Module `__doc__`, `__all__` | `None`, absent | `''`, present | Introspection only |

Escaped output, return types and object identity do not differ.

## 10. Code review

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| M1 | Medium | Out-of-memory aborts the process | **Fixed.** Reproduced first (exit 134), now `MemoryError` |
| M2 | Medium | "Fails in subinterpreters" is true only for isolated ones | **Fixed.** Documentation corrected, legacy test added |
| M3 | Medium | No pure Python fallback at build time | **Open.** Packaging decision, section 11 |
| M4 | Medium | Higher peak memory, worst for surrogates | **Partly fixed.** Buffers released earlier; the normal path's extra copy is documented |
| M5 | Medium | Tests miss leaks and out-of-memory | **Fixed**, except `gil_used` |
| L1 | Low | Thread-safety comment gave the wrong reason | **Fixed** |
| L2 | Low | Introspection differences undocumented | **Fixed** |
| L3 | Low | `rlib` in `Cargo.toml` probably unneeded | **Left**, harmless |
| L4 | Low | A stale binary would pass provenance | **Documented:** always rebuild first |

For M1, the new tests failed in all three variants on the old build and pass on
the new one. They tighten the memory limit step by step.

## 11. Remaining limitations

- **Packaging fallback.** [read] Maturin ignores `setup.py`, which retried without
  the extension on failure and skipped it on PyPy and GraalPy. A source install
  without Rust should now fail, and PyPy would try to build the extension. The
  release workflow targets many platforms and may also need Rust set up.
- **Legacy subinterpreters.** Rust loads there and passed 300 create and destroy
  cycles, but PyO3 does not claim support.
- **Out-of-memory corner case.** [read] The first surrogate string a process
  handles creates three small cached Python strings. If memory runs out exactly
  there, PyO3 panics instead of raising `MemoryError`.
- **`cargo test --all-features` fails.** The `extension-module` feature disables
  linking to libpython. Use plain `cargo test`.
- **Not tested.** Free-threaded Python, other Python versions, PyPy, macOS,
  Windows, 32-bit systems, Maturin versions other than 1.17.0, and type-checking
  of `lina/tests` (mypy is not installed).

## 12. Recommended next steps

1. Commit the review fixes, because `138853d` still contains the abort.
2. Decide on the packaging fallback before any release. The main options are to
   require Rust for source installs, or to publish a pure Python wheel as well.
3. In Phase 6, measure unchanged and changed strings separately for ASCII,
   non-ASCII and surrogates. They take different paths, and memory should be
   measured along with time.
4. Do not assume Rust wins, least of all on non-ASCII text, where it does
   conversions that C does not.
5. Test free-threaded Python and at least one other platform before relying on
   either.

## Appendix: reproducing the results

```bash
# Rust checks
cd rust
cargo fmt --check
cargo check --locked
cargo test --locked
cargo clippy --locked --all-targets -- -D warnings
cd ..

# Build, then test
source .venv/bin/activate
maturin develop --release
python -m pytest -v
python -m pytest lina/tests -v
```

An isolated C baseline needs the original build configuration, because
`pyproject.toml` now selects Maturin:

```bash
mkdir -p /tmp/markupsafe-c
git archive 63b9aa8 | tar x -C /tmp/markupsafe-c
uv venv /tmp/venv-c
uv pip install --python /tmp/venv-c/bin/python pytest /tmp/markupsafe-c
```

An isolated Rust environment, from a wheel:

```bash
maturin build --release --out /tmp/markupsafe-wheel
uv venv /tmp/venv-rust
uv pip install --python /tmp/venv-rust/bin/python pytest /tmp/markupsafe-wheel/*.whl
```
