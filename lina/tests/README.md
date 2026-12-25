# Rust backend compatibility tests

Compares the installed Rust `markupsafe._speedups` with the reference
`src/markupsafe/_speedups.c`, which is compiled into a temporary directory
during the test session. Covers backend provenance, fixed categories, 20,000
seeded random cases, argument errors, the public API, module initialisation,
leaks, allocation failure and interpreter lifetime.

`markupsafe` silently falls back to pure Python when the extension cannot be
imported, so the provenance tests must pass for any other result to count.

## Running

Always rebuild first (`maturin develop --release`): the provenance tests prove
that a Rust extension is loaded, not that it matches the current source. A C compiler (`CC`, default `cc`)
and the Python headers are required. Missing ones fail the run.

    python -m pytest lina/tests -v

Some memory tests need Linux, CPython's `_testcapi` module or Python 3.14, and
are skipped elsewhere. The suite takes about 30 seconds.

Add `-s -k random` to print the random case counts. `LINA_C_SOURCE` overrides
the location of the C source.

## Known differences from the C backend

- The Rust extension needs CPython's internal string storage. On PyPy and
  GraalPy it is built as a stub that raises `ImportError`, so `markupsafe` uses
  the pure Python `_native` backend there. GraalPy was not tried.
- `_escape_inner` with a non-`str` argument raises `TypeError`. C raises
  `SystemError`.
- The Rust extension does not load in isolated subinterpreters, such as those
  of `concurrent.interpreters`. It raises `ImportError`, so `markupsafe` uses
  the pure Python `_native` backend there. It does load in legacy
  subinterpreters that share the main GIL, which PyO3 does not officially
  support.
- Wrong argument counts and keywords raise `TypeError` in both, with different
  messages.
- `_escape_inner.__text_signature__` is `(s, /)`, not `($self, object, /)`. The
  module has an `__all__`, and its `__doc__` is `''`, not `None`.
