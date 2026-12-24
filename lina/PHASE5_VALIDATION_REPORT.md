# Project Lina I, Phase 5: Independent Validation Report

MarkupSafe native backend, C to Rust. 24 December 2026.

Evidence labels: **[run]** confirmed by running it, **[read]** from reading
source code only, **[assumed]** not checked. Findings marked **[run ×2]** were
found by an agent and reproduced separately by the orchestrator on clean builds.

## Update: decisions 1 and 3 applied

After this validation the owner approved the fix in section 5, and it was applied
to `rust/src/lib.rs`. **H1, H2 and M3 are fixed. M1, M2 and L1 remain.** The
sections below describe `6627a26`, before the fix.

| Check after the fix, all [run] | Result |
|---|---|
| `cargo fmt`, `check`, `clippy` | clean |
| `cargo test` | 16 passed |
| Upstream tests | 79 passed, 1 skipped |
| `lina/tests` | 84 passed, including 4 new cases for H1 and H2 (now 102, see below) |
| All code points and 60,000 random strings | byte-identical results to C |
| Every allocation in a string escape failing in turn | always `MemoryError`, next call correct |
| Python restarted 4 times in one process, two allocators | correct |

The H2 test and the plain ASCII H1 case failed on the build before the fix. The
other two H1 cases already passed there.

### Decision 3: tests added

18 more test cases close the blind spots in section 7, giving 102 in `lina/tests`.
They were checked against 17 deliberately broken builds, and every one was
caught: [run]

- the original mutations that still survived (4, 11 and 16), and number 13;
- the version that returned **unescaped** text after an error;
- leaked references and Rust buffers, extra peak memory, and panics;
- H1 and H2 each reintroduced, and the complete code before the fix.

| Change from the proposal | Reason |
|---|---|
| The expected failure for M3 became a real requirement | M3 is fixed |
| `gil_used` is read from the compiled module, not the source text | Tests what is shipped, without free-threaded Python |
| Shared assertions stay active under `python -O` | Blind spot 5. Confirmed with a broken build |

Known survivors are the missing early release of the Rust buffer (peak memory
only) and two overflow mutations that make no difference on 64-bit. Blind spot 6
is still open: CI runs neither `cargo test` nor `lina/tests`.

**Revised recommendation:** go for benchmarking all string kinds, including
surrogates, under the conditions in section 12. A release is still a no-go,
because of M1 and the packaging findings. The extension built from the fixed
source has a SHA-256 starting `d1a85778bb6e3d33`.

## 1. Summary and recommendation

In a normal Python process, the Rust backend gives exactly the same results as
C. This was confirmed for every Unicode code point and for 60,000 random strings
full of surrogates, using clean builds in separate environments.

Validation also found defects that Phase 4 missed. Two are rated High:

- **H1.** When memory is truly exhausted, the process still aborts, even for
  plain ASCII text. Phase 4 reported this as fixed. It was only partly fixed.
- **H2.** A use-after-free occurs when Python is shut down and started again in
  one process, or in one kind of subinterpreter. Only strings with surrogates
  trigger it.

C has neither problem. A small fix for both was tested in a scratch copy and is
proposed in section 5.

| Decision | Recommendation |
|---|---|
| Benchmark ASCII text | **Go** |
| Benchmark non-ASCII text without surrogates | **Go**, but see decision 2 in section 5 |
| Benchmark strings with surrogates | **No-go** until H2 is fixed, because the fix changes that path |
| Release or use in production | **No-go** |

## 2. Baseline and environment

| Item | Value |
|---|---|
| Validated commit | `6627a26c2b25d56187e1c27ea2315c7e312281d7` ("feat: validation") |
| Working tree | Clean when validation ended |
| Upstream base | `4e111271b1494995708a9e878a10829b5e10c7ba`, `main` of `pallets/markupsafe` (`git ls-remote`) |
| Package version | `3.1.0.dev`, 22 commits after 3.0.4. **Not 3.0.3** as in the project brief |
| System | Linux 7.0.0-56, x86-64, CPython 3.14.4 |
| Tools | Rust 1.100.1, PyO3 0.30.1, Maturin 1.17.0, GCC 15.2.0, uv 0.12.15 |

**Uncommitted changes.** The Phase 4 review fixes were uncommitted when this
phase began. They were committed and pushed as `6627a26`, under the owner's Git
identity, while the agents were running. Neither the orchestrator nor, as far as
their reports show, any agent did this. All agents worked from a checksummed
snapshot taken beforehand. The repository files still match it, so the results
apply to `6627a26`.

**Matching source.** [run] `_speedups.c`, `__init__.py`, `_native.py`,
`_speedups.pyi`, `setup.py` and `tests/` are identical to upstream.

**Binaries.** [run] Each environment loads exactly the file from its new wheel,
checked by SHA-256 and in `/proc/self/maps`.

| | C | Rust |
|---|---|---|
| Extension SHA-256 | `b3f0d5f0…32c8` | `7ccb1fca…486b` |
| Links to libpython | no | no |

Two clean Rust builds from the same path were byte-identical, and equal to the
extension now installed in the repository.

### Agents

| Agent | Model | Changed the repository |
|---|---|---|
| Rust reviewer | Opus | no |
| Compatibility verification | Sonnet | no |
| Packaging reviewer | Sonnet | no |
| Test quality reviewer | Sonnet | no |

## 3. Repeated test results

All **[run]**.

| Check | Result |
|---|---|
| `cargo fmt --check`, `cargo check`, `cargo clippy --all-targets -- -D warnings` | clean |
| `cargo test --locked` | 16 passed |
| Upstream tests, C | 79 passed, 1 skipped |
| Upstream tests, Rust | 79 passed, 1 skipped, same outcome per test |
| `lina/tests`, Rust | 80 passed |
| `lina/tests`, C installed instead | 8 failed, 72 passed, as intended |
| All 1,114,112 code points, alone and next to special characters | no differences |
| 60,000 surrogate-heavy random strings | no differences |
| Another 40,000 random strings, by the Rust reviewer | no differences |

- **The skip** is the extension init test under the pure Python backend, where it
  does not apply.
- **What was compared:** value, exact type, identity, result size and storage
  kind. An independent Python model agreed in every case.
- **The comparison can fail:** three deliberately wrong functions were detected.

## 4. Independent review findings

### High

**H1. True memory exhaustion aborts the process.** [run ×2]
`rust/src/lib.rs`, `memory_error()`.

- **Cause:** when the large allocation fails, the code builds a `MemoryError`
  with a text message. Building it needs a little more memory. If that is gone
  too, Rust aborts.
- **Reproduced:** escaping a 40-character ASCII string with memory exhausted
  printed `memory allocation of 71 bytes failed` and exited with 134. C raised
  `MemoryError`.
- **Why tests missed it:** they make only large allocations fail.

**H2. Use-after-free across interpreter lifetimes.** [run ×2]
`rust/src/lib.rs`, the three `intern!` calls in `escape_surrogates()`.

- **Cause:** `intern!` stores Python strings in process-wide variables and never
  clears them. When the interpreter that owns them is destroyed, they point to
  freed memory.
- **Reproduced:** after a restart, the second surrogate call failed with errors
  showing reused memory, such as `unknown error handler name 'aaaaaaa1664'`, or a
  segmentation fault. A destroyed subinterpreter with its own allocator also led
  to a segmentation fault. C was correct every time.
- **Who is affected:** programs that embed Python and restart it, or use that
  kind of subinterpreter. Ordinary Python programs are not.

### Medium

**M1. Replacing Python's codec error handlers changes the output.** [run ×2]
`to_str` and the `surrogatepass` decode in `rust/src/lib.rs`. C ignores these
handlers.

| Replaced handler | Effect in Rust |
|---|---|
| `surrogatepass` | The handler's text appears in the result **unescaped**, also through `markupsafe.escape` |
| `strict`, returning text | Surrogates are silently replaced, and the UTF-8 copy cached in the input stays wrong |
| `strict`, returning invalid bytes | An invalid Rust `str` is created, which breaks a language safety rule. Seen as a panic |

Code already running in the process must replace a built-in handler, so this is
not a remote attack. It still matters for a library whose purpose is safe output.

**M2. Import can hang forever if one allocation fails.** [run ×2] This is a
defect in PyO3: it waits on itself while creating its own exception type. It
cannot happen after a successful import. It is worth reporting upstream.

**M3. The Phase 4 out-of-memory corner case is real.** [run] If memory runs out
during the first surrogate call, PyO3 raises `PanicException`, which
`except Exception` does not catch. If memory stays exhausted, the process aborts.
The H2 fix removes this.

### Low

- **L1.** A non-`str` argument to the private function under memory exhaustion can
  panic or abort. The public API never passes one.
- **L2.** The thread-safety comment in `lib.rs` covers threads but not interpreter
  lifetime.

### Checked and clean

Integer overflow (including 32-bit, by reading), slice indexing for valid UTF-8,
reference counts on success and error paths, object identity, re-import, daemon
threads during shutdown, and concurrent first calls.

### Unnecessary allocations

Listed only, not measured: the Rust buffer that is then copied into Python, the
cached UTF-8 copy for non-ASCII input, and several temporaries in the surrogate
path.

## 5. Proposed fixes

### Decision 1: fix H1, H2 and M3 (applied, see the update above)

One small change to `rust/src/lib.rs`, with no `unsafe` and no new dependency. It
creates the exception without any Rust allocation, and creates the three strings
per call instead of keeping them globally.

```diff
--- a/rust/src/lib.rs
+++ b/rust/src/lib.rs
@@ -5,8 +5,6 @@
 
 use std::borrow::Cow;
-use std::collections::TryReserveError;
 
 use pyo3::exceptions::{PyMemoryError, PyUnicodeEncodeError};
-use pyo3::intern;
 use pyo3::prelude::*;
 use pyo3::types::{PyBytes, PyString};
@@ -29,5 +27,5 @@
     // (for ASCII strings that is the string's own buffer).
     let escaped = match s.to_str() {
-        Ok(text) => match escape::escape(text).map_err(memory_error)? {
+        Ok(text) => match escape::escape(text).map_err(|_| memory_error(py))? {
             Cow::Borrowed(_) => None,
             // `from_bytes` rather than `PyString::new`: the latter panics if
@@ -58,10 +56,14 @@
         .get_type::<PyString>()
         .call_method1(
-            intern!(py, "encode"),
-            (s, intern!(py, "utf-8"), intern!(py, "surrogatepass")),
+            PyString::from_bytes(py, b"encode")?,
+            (
+                s,
+                PyString::from_bytes(py, b"utf-8")?,
+                PyString::from_bytes(py, b"surrogatepass")?,
+            ),
         )?
         .cast_into::<PyBytes>()?;
 
-    let escaped = match escape::escape_bytes(encoded.as_bytes()).map_err(memory_error)? {
+    let escaped = match escape::escape_bytes(encoded.as_bytes()).map_err(|_| memory_error(py))? {
         Cow::Borrowed(_) => return Ok(None),
         Cow::Owned(escaped) => escaped,
@@ -81,7 +83,9 @@
 }
 
-// PyO3 has no automatic conversion for this error type.
-fn memory_error(err: TryReserveError) -> PyErr {
-    PyMemoryError::new_err(err.to_string())
+fn memory_error(py: Python<'_>) -> PyErr {
+    match py.get_type::<PyMemoryError>().call0() {
+        Ok(err) => PyErr::from_value(err),
+        Err(err) => err,
+    }
 }
```

Tested in a scratch copy: [run]

| Check on the fixed copy | Result |
|---|---|
| Rust, upstream and `lina/tests` | 16 passed; 79 passed, 1 skipped; 80 passed |
| Clippy | clean |
| H1 reproduction | `MemoryError` |
| H2 reproductions | correct, no crash |
| Every allocation in an escape call failing in turn | `MemoryError` each time (import and non-`str` calls not re-swept) |

The cost is three small strings per call, only for strings with surrogates. The
code comments about `intern!` need updating in the same change.

### Decision 2: how to handle M1 (open)

| Option | Effect | Cost |
|---|---|---|
| A. Document it | Difference remains | None |
| B. Use `str.replace` for surrogate strings | Fixes the unescaped output case. Trial copy matched C | Five scans per surrogate string. `strict` remains |
| C. Read CPython's string storage directly, like C | Should fix all of M1 and avoid the UTF-8 cache. **Not tried** | Needs `unsafe` and a redesign |

**Recommendation: A for now**, and decide between B and C after Phase 6. Option C
would replace the non-ASCII path, so non-ASCII benchmark results would then have
to be repeated.

### Decision 3: strengthen the tests (applied, see the update above)

Add the tests proposed in section 7. This does not affect production code.

## 6. Compatibility differences

| Behaviour | C | Rust | Status |
|---|---|---|---|
| Replaced codec error handlers | ignored | change the output | **New**, M1 |
| Memory exhaustion | `MemoryError` | may abort or panic | **New**, H1, M3 |
| Failed allocation during import | exception | may hang, panic or abort | **New**, M2 |
| Interpreter restart, own-allocator subinterpreter | correct | use-after-free | **New**, H2 |
| Non-`str` argument | `SystemError` | `TypeError` | Known, deliberate |
| Wrong argument count or keywords | `TypeError` | `TypeError`, other wording | Known |
| Isolated subinterpreters | loads | falls back to pure Python | Known |
| Non-ASCII input | untouched | keeps a cached UTF-8 copy | Known |
| Peak memory | lower | higher | Known |
| `__text_signature__`, module `__doc__`, `__all__` | | differ slightly | Known |

Pickling, copying, weak references, `partial`, `map`, profiling events and
behaviour at shutdown were also compared, and are the same.

## 7. Test quality

### The original 16 mutations

Phase 4's count is confirmed: 10 caught, 6 survived. Now 13 are caught.

| # | Mutation | Phase 4 | Now |
|---|---|---|---|
| 1 | Unchanged surrogate string rebuilt | caught | caught |
| 2 | Unchanged string rebuilt | caught | caught |
| 3 | `s.encode` instead of `str.encode` | caught | caught |
| 4 | All conversion errors sent to the slow path | survived | **survives** |
| 5 | U+FEFF removed | caught | caught |
| 6 | Size calculation too small | caught | caught |
| 7 | No memory reserved up front | caught | caught |
| 8 | Twice the memory reserved | caught | caught |
| 9 | Input reference leaked | survived | caught |
| 10 | Encoded bytes leaked | survived | caught |
| 11 | `gil_used = true` | survived | **survives**, needs free-threaded Python |
| 12 | Argument no longer positional-only | caught | caught |
| 13 | Constructor that panics without memory | survived | caught |
| 14 | `&quot;` instead of `&#34;` | caught | caught |
| 15 | Panic on input over 2 Mi characters | caught | caught |
| 16 | Docstring added | survived | **survives**, cosmetic |

Of 32 new mutations, 23 were caught. Two of the nine survivors make no difference
on 64-bit systems. Unmodified code passed before and after every run, and no test
was flaky.

### Blind spots, most important first

1. **Unescaped output after an error.** A version that returned the input
   *unescaped* when conversion failed passed every test.
2. **Exhausted memory and interpreter restarts.** H1, H2 and M3 went unnoticed.
3. **Leaked Rust memory.** The leak test sees only Python's memory.
4. **References leaked on error**, and extra peak memory for surrogates.
5. **Python's `-O` flag** disables the assertions in `lina_support.py`. The
   repository's pytest settings do report this loudly.
6. **CI** runs neither `cargo test` nor `lina/tests`.

The test quality agent wrote 19 test cases covering 1, 3, 4 and M3. They pass on
the current code, with the M3 panic marked as an expected failure. With the
trial fix that expected failure disappears, as it should. H1 and H2 still need
their own tests, based on the reproduction scripts.

## 8. Memory safety assessment

| Situation | Verdict |
|---|---|
| Normal process, one interpreter | **Sound.** No leaks, crashes or corruption found |
| Python restarted, or own-allocator subinterpreter destroyed | **Unsound** (H2) |
| `strict` codec handler replaced | **Unsound in principle** (M1): invalid `str`; no corruption seen |
| Out of memory | No corruption seen, but may abort, panic or hang |
| Free-threaded Python | No problem found by reading. **Not run** |

The crate contains no `unsafe` block, but that does not make it memory-safe on
its own. H2 comes from global state combined with an interpreter that can be
destroyed. Rust's compiler does not track that, and PyO3's safe interface does
not prevent it here.

## 9. Packaging assessment

Nothing here blocks local benchmarking. Items marked "yes" need a decision or fix
before a release.

| Topic | Finding | Evidence | Blocks release |
|---|---|---|---|
| Build failure | C falls back to pure Python. Rust fails the install | run | yes |
| No Rust toolchain | Maturin requests a package that downloads Rust. Disabled or offline, the install fails | request run, download read | yes |
| Maturin range `>=1.9` | 1.9.0 fails. 1.9.3 can silently link libpython. 1.9.4 works | run | yes, small |
| Source distribution | Builds and works, but lacks tests, docs, changelog and `setup.py`. `MANIFEST.in` is ignored | run | likely |
| Wheel contents | Correct, no project files leaked. Version-specific (`cp314`), not abi3 | run | no |
| Stray files | Untracked files in `src/markupsafe/` are packaged | run | no |
| CI: standard Linux, macOS, Windows tests | Should work | assumed | no |
| CI: release wheels | riscv64, 32-bit ARM musl, iOS and Android cannot download Rust automatically. Other cross-builds are not set up | partly run | yes |
| PyPy | Would now build the extension. Result unknown | read | yes |
| Licences of bundled Rust crates | Only MarkupSafe's licence is included | contents run | needs a check |

**Python versions.** [read] PyO3 supports CPython 3.9 to 3.15, which covers the
project's 3.11 to 3.15. Free-threaded Python needs 3.14 or later, so 3.13t users
lose support. Only 3.14.4 was tested.

**`cargo test --all-features`.** [run] It fails to link. The `extension-module`
feature removes the link to libpython, which a test program needs. Nothing uses
the feature and PyO3 has deprecated it. It could be removed if the minimum
Maturin version is raised to 1.9.4.

## 10. Corrections to the Phase 4 report

| Phase 4 statement | Correction |
|---|---|
| The out-of-memory abort is fixed | Only for large allocations (H1) |
| Escaped output does not differ | True only with the default codec error handlers (M1) |
| Every other error is passed on to Python | Not if the `strict` handler is replaced (M1) |
| The corner case was only read, and panics | Reproduced. It can also abort (M3) |
| A source install without Rust should fail | Maturin first tries to download Rust |
| Maturin ignores `setup.py` | True, and it also ignores `MANIFEST.in` |

The Phase 4 report itself has not been edited.

## 11. Outstanding risks

| Risk | Likelihood | Impact |
|---|---|---|
| H1: a worker process aborts under memory pressure | Low | High |
| H2: crash in a program that restarts embedded Python | Very low | High |
| M1: unescaped output after a handler is replaced | Very low | High |
| Release problems on platforms never built | High if released now | High |
| Benchmarking a stale extension | Medium | Misleading results |

**Not tested:** other Python versions, free-threaded Python, PyPy, 32-bit, macOS,
Windows, musl, real CI runs, and the automatic Rust download.

## 12. Conditions for Phase 6

1. Preferably apply decision 1 first, so that every path is stable. If not,
   exclude strings with surrogates.
2. Build a wheel with `maturin build --release --locked` and install it into a new
   environment. `uv sync` does **not** rebuild after a Rust change.
3. Record the SHA-256 of both extensions with the results.
4. Use new string objects for non-ASCII tests. After the first call the input
   holds a cached copy, so repeated calls would measure a different case.
5. Compile the C baseline with normal release flags, and record them.

Phase 6 has not been started, and nothing was optimised, committed or pushed.
